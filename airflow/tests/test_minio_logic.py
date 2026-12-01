import sys, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "dags"))
from minio_logic import fingerprint, group_by_dossier, is_document, next_state, should_process

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
def obj(key, age_s=600, etag='"a"', size=10):
    return {"Key": key, "LastModified": NOW - timedelta(seconds=age_s), "ETag": etag, "Size": size}

class T(unittest.TestCase):
    def test_documents_only(self):
        self.assertTrue(is_document("d1/bc.pdf")); self.assertTrue(is_document("d1/scan.JPG"))
        self.assertFalse(is_document("d1/truth.json")); self.assertFalse(is_document("d1/~$bc.docx"))
        self.assertFalse(is_document("d1/notes.txt")); self.assertFalse(is_document("d1/"))

    def test_grouping_ignores_root_and_truth(self):
        g = group_by_dossier([obj("d1/bc.pdf"), obj("d1/br.pdf"), obj("d1/truth.json"), obj("loose.pdf"), obj("d2/f.pdf")])
        self.assertEqual(sorted(g), ["d1", "d2"]); self.assertEqual(len(g["d1"]), 2)

    def test_waits_for_quiet_period(self):
        objs = [obj("d1/bc.pdf", age_s=600), obj("d1/br.pdf", age_s=10)]   # one file uploaded 10 s ago
        self.assertFalse(should_process(objs, None, NOW, 120, 3)[0])
        self.assertTrue(should_process([obj("d1/bc.pdf", 600), obj("d1/br.pdf", 300)], None, NOW, 120, 3)[0])

    def test_not_reprocessed_when_done(self):
        objs = [obj("d1/bc.pdf")]
        st = next_state(objs, None, True, NOW)
        self.assertFalse(should_process(objs, st, NOW, 120, 3)[0])

    def test_reprocessed_when_a_file_is_added_or_replaced(self):
        objs = [obj("d1/bc.pdf")]; st = next_state(objs, None, True, NOW)
        self.assertTrue(should_process(objs + [obj("d1/facture.pdf")], st, NOW, 120, 3)[0])          # late invoice
        self.assertTrue(should_process([obj("d1/bc.pdf", etag='"b"')], st, NOW, 120, 3)[0])          # file replaced

    def test_failure_retried_then_abandoned(self):
        objs = [obj("d1/bc.pdf")]; st = None
        for attempt in range(1, 4):
            self.assertTrue(should_process(objs, st, NOW, 120, 3)[0], f"attempt {attempt} must run")
            st = next_state(objs, st, False, NOW)
        self.assertEqual(st["attempts"], 3)
        self.assertFalse(should_process(objs, st, NOW, 120, 3)[0])                                    # gave up
        self.assertTrue(should_process(objs + [obj("d1/br.pdf")], st, NOW, 120, 3)[0])                # new files -> try again

    def test_fingerprint_is_order_independent(self):
        a, b = obj("d1/a.pdf"), obj("d1/b.pdf")
        self.assertEqual(fingerprint([a, b]), fingerprint([b, a]))

if __name__ == "__main__":
    unittest.main(verbosity=2)
