"""Step 4 - quality of the PDF/DOCX -> Markdown converter (independent of the LLM).

Idea: if a ground-truth value is not present in the Markdown, NO LLM can extract it.
So we measure, using truth.json:
  1. value_recall : % of ground-truth values (refs, dates, totals, quantities, prices...) found in the Markdown
  2. row_integrity: % of table lines whose reference AND numbers are on the SAME Markdown line
                    (a broken table makes the LLM mix up columns)
  3. token_recall / token_precision vs the PDF's raw text layer (nothing lost, nothing invented)
and we compare against a naive baseline (plain text extraction without Markdown structure)."""
import csv
import importlib.util
import re
from collections import Counter, OrderedDict
from pathlib import Path

import fitz
import mammoth

from scripts.LLM.common import MD, RAW, RESULTS, blank, to_number
from scripts.LLM.docx_utils import body_text
from scripts.LLM.schema import LINE_FIELDS, NUM_FIELDS, norm_date, norm_str

spec = importlib.util.spec_from_file_location("evaluate_mod", Path(__file__).with_name("03_evaluate.py"))
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)                      # reuse the truth.json loader of step 3

HEADER_CHECK = ["numero_piece", "reference_commande", "reference_bl",
                "date_piece", "total_ht", "total_tva", "total_ttc"]
LINE_NUMS = ["quantite_commandee", "quantite_facturee", "quantite_recue", "quantite_acceptee",
             "restant_a_livrer", "prix_unitaire_ht", "montant_ligne_ht"]   # taux_tva: document-level
MONTHS = ["janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout",
          "septembre", "octobre", "novembre", "decembre"]
NUM_RE = re.compile(r"\d{1,3}(?:[ \u00a0\u202f.,]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?")


# ------------------------------------------------------------ text helpers
def numbers_in(text, loose=False):
    """Numbers found in a text. loose=True (used for the source ceiling) also returns the sub-numbers of
    '10 115,00' (-> 10, 115.00) because in flat text two neighbouring cells look like one number."""
    vals = []
    for m in NUM_RE.finditer(text):
        s = m.group()
        cands = [s]
        if loose and re.search(r"[ \u00a0\u202f]", s):
            toks = re.split(r"[ \u00a0\u202f]+", s)
            cands += [" ".join(toks[i:j]) for i in range(len(toks)) for j in range(i + 1, len(toks) + 1)]
        for c in cands:
            v = to_number(c.replace(" ", "").replace("\u00a0", "").replace("\u202f", ""))
            if v is not None:
                vals.append(v)
            if re.fullmatch(r"\d{1,3}[.,]\d{3}", c):          # '1,650' may be 1650
                vals.append(float(c[:-4] + c[-3:]))
    return vals


def has_number(nums, x):
    x = to_number(x)
    return x is not None and any(abs(v - x) <= 0.011 for v in nums)


def padded(s):
    return f" {s} "


def has_string(text_n, x):
    x = norm_str(x)
    return bool(x) and padded(x) in padded(text_n)


def has_designation(text_n, x):
    toks = norm_str(x).split()
    if not toks:
        return False
    words = set(text_n.split())
    return sum(t in words for t in toks) / len(toks) >= 0.9


def has_date(text_n, x):
    iso = norm_date(x)
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", iso or "")
    if not m:
        return has_string(text_n, x)
    y, mo, d = m.groups()
    forms = {f"{d} {mo} {y}", f"{int(d)} {int(mo)} {y}", f"{y} {mo} {d}",
             f"{int(d)} {MONTHS[int(mo) - 1]} {y}", f"{d} {MONTHS[int(mo) - 1]} {y}"}
    return any(padded(f) in padded(text_n) for f in forms)


def present(field, truth_value, text, text_n, nums):
    if field == "taux_tva":      # a bare '20' appears everywhere by chance: require '20 %' / '20%'
        want = to_number(truth_value)
        pcts = [to_number(m) for m in re.findall(r"(\d+(?:[.,]\d+)?)\s*%", text)]
        return want is not None and any(p is not None and abs(p - want) <= 0.011 for p in pcts)
    if field in NUM_FIELDS:
        return has_number(nums, truth_value)
    if field == "date_piece":
        return has_date(text_n, truth_value)
    if field == "designation":
        return has_designation(text_n, truth_value)
    if field == "unite" and len(norm_str(truth_value).split()) == 1:   # rouleau ~ rouleaux
        u = norm_str(truth_value)
        return any(w.startswith(u) for w in text_n.split())
    return has_string(text_n, truth_value)


def row_ok(line, text_lines, src_nums, src_n):
    anchor = norm_str(line.get("reference_produit")) or None
    if not anchor or not has_string(src_n, anchor):
        return None
    vals = [line[f] for f in LINE_NUMS
            if blank(line.get(f)) is not None and has_number(src_nums, line[f])]
    for tl in text_lines:
        if padded(anchor) in padded(norm_str(tl)):
            nums = numbers_in(tl)
            if all(has_number(nums, v) for v in vals):
                return True
    return False


def row_failures(truth, md_text, s_nums, s_n, dossier, fichier):
    """Explain every table row whose reference and numbers are NOT on the same Markdown line."""
    out, lines = [], md_text.split("\n")
    for ln in truth.get("lignes") or []:
        anchor = norm_str(ln.get("reference_produit")) or None
        if not anchor or not has_string(s_n, anchor):
            continue
        vals = [(f, ln[f]) for f in LINE_NUMS if blank(ln.get(f)) is not None and has_number(s_nums, ln[f])]
        cand = [l for l in lines if padded(anchor) in padded(norm_str(l))]
        rec = {"dossier": dossier, "fichier": fichier, "reference": ln.get("reference_produit")}
        if not cand:
            out.append({**rec, "problem": "reference not on any line", "missing": "", "md_line": ""})
            continue
        best = None
        for l in cand:
            nums = numbers_in(l)
            miss = [f"{f}={v}" for f, v in vals if not has_number(nums, v)]
            if best is None or len(miss) < len(best[0]):
                best = (miss, l)
        if best[0]:
            out.append({**rec, "problem": "values not on the reference line",
                        "missing": "; ".join(best[0]), "md_line": best[1][:250]})
    return out


def raw_text(path):
    if path.suffix.lower() == ".pdf":
        doc = fitz.open(path)
        t = "\n".join(p.get_text("text") for p in doc)
        doc.close()
        return t
    return body_text(path)     # independent of mammoth, keeps line breaks


def source_flat(path):
    """Every word of the text layer on ONE line (reading-order independent): the ceiling."""
    if path.suffix.lower() == ".pdf":
        doc = fitz.open(path)
        t = " ".join(w[4] for p in doc for w in p.get_text("words"))
        doc.close()
        return t
    return raw_text(path).replace("\n", " ")


def tokens(t):
    return re.findall(r"\w+", t.lower())


# ------------------------------------------------------------ evaluation
def evaluate_text(truth, text, src_nums=(), src_n="", loose=False):
    """Return (list of (scope, field, found, truth_value)), (row_ok list)."""
    text_n, nums, tl = norm_str(text), numbers_in(text, loose), text.split("\n")
    res = []
    for f in HEADER_CHECK:
        v = blank(truth.get(f))
        if v is not None:
            res.append(("header", f, present(f, v, text, text_n, nums), v))
    rows = []
    for ln in truth.get("lignes") or []:
        for f in LINE_FIELDS:
            v = blank(ln.get(f))
            if v is not None:
                res.append(("line", f, present(f, v, text, text_n, nums), v))
        r = row_ok(ln, tl, src_nums, src_n)
        if r is not None:
            rows.append(r)
    return res, rows


def pct(a, b):
    return f"{100 * a / b:5.1f}%" if b else "  n/a "


def ratio(a, b):
    return round(100 * a / b, 2) if b else ""


def main():
    tot = Counter()                      # global counters
    fld = OrderedDict()                  # field -> [total, in_source, in_md, in_both]
    typ = {}
    rows_md = rows_plain = [0, 0]
    rows_md, rows_plain = [0, 0], [0, 0]
    lost, absent, n_docs, perfect, fails = [], [], 0, 0, []
    tok_ov = tok_raw = tok_md = 0

    for md_path in sorted(MD.rglob("*.md")):
        rel = md_path.relative_to(MD)
        fichier = md_path.name[:-3]
        truth = ev.load_truth(rel.parent).get(fichier)
        src = RAW / rel.parent / fichier
        if truth is None or not src.exists():
            continue
        n_docs += 1
        md_text = md_path.read_text(encoding="utf-8")
        plain = raw_text(src)
        flat = source_flat(src)
        s_nums, s_n = numbers_in(flat, loose=True), norm_str(flat)
        res_src, _ = evaluate_text(truth, flat, loose=True)
        res_md, r_md = evaluate_text(truth, md_text, s_nums, s_n)
        res_pl, r_pl = evaluate_text(truth, plain, s_nums, s_n)
        fails += row_failures(truth, md_text, s_nums, s_n, rel.parent.as_posix(), fichier)
        rows_md[0] += sum(r_md); rows_md[1] += len(r_md)
        rows_plain[0] += sum(r_pl); rows_plain[1] += len(r_pl)
        dtype = truth.get("type_document") or "?"
        doc_ok = True
        for (scope, f, in_src, v), (_, _, in_md, _), (_, _, in_pl, _) in zip(res_src, res_md, res_pl):
            d = fld.setdefault(f, [0, 0, 0, 0, 0])
            d[0] += 1; d[1] += in_src; d[2] += in_md; d[3] += in_src and in_md; d[4] += in_pl
            t = typ.setdefault(dtype, [0, 0])
            t[1] += in_src; t[0] += in_src and in_md
            rec = {"dossier": rel.parent.as_posix(), "fichier": fichier, "field": f, "truth_value": v}
            if not in_src:
                absent.append(rec)                 # not in the text layer: not the converter's fault
            elif not in_md:
                lost.append(rec)                   # in the text layer, lost by the converter
                doc_ok = False
        perfect += doc_ok and all(r_md)
        a, b = Counter(tokens(plain)), Counter(tokens(md_text))
        tok_ov += sum((a & b).values()); tok_raw += sum(a.values()); tok_md += sum(b.values())

    if not n_docs:
        raise SystemExit("No document evaluated (need data/md + truth.json).")
    RESULTS.mkdir(exist_ok=True)
    T = sum(d[0] for d in fld.values())
    S = sum(d[1] for d in fld.values())
    M = sum(d[2] for d in fld.values())
    B = sum(d[3] for d in fld.values())
    P = sum(d[4] for d in fld.values())

    print(f"\n=== CONVERTER QUALITY | {n_docs} documents | {T} ground-truth values ===\n")
    print(f"1. Values present in the PDF/DOCX text layer (ceiling) : {pct(S, T)}  ({S}/{T})")
    print(f"   -> the other {T - S} values are NOT in the document text (not printed, or image): "
          f"no converter can recover them")
    print(f"2. CONVERSION RECALL (found in Markdown / present in source): {pct(B, S)}  ({B}/{S})   <-- key metric")
    print(f"   baseline plain text (no Markdown)                         : {pct(P, T)} of all values")
    print(f"3. Row integrity, Markdown (table rows kept on one row)      : {pct(*rows_md)}  ({rows_md[0]}/{rows_md[1]})")
    print(f"   Row integrity, plain-text baseline                        : {pct(*rows_plain)}")
    print(f"4. Documents with zero conversion loss and all rows intact   : {perfect}/{n_docs} ({100 * perfect / n_docs:.1f}%)")
    print(f"5. Token recall / precision vs raw text layer                : "
          f"{100 * tok_ov / max(tok_raw, 1):.1f}% / {100 * tok_ov / max(tok_md, 1):.1f}%")

    print("\n--- Per field: in source | in Markdown | conversion recall ---")
    for f, d in fld.items():
        print(f"  {f:22s} n={d[0]:4d}   source {pct(d[1], d[0])}   markdown {pct(d[2], d[0])}   "
              f"conversion {pct(d[3], d[1])}")
    print("\n--- Conversion recall per document type ---")
    for t, (ok, den) in typ.items():
        print(f"  {t:16s} {pct(ok, den)} ({ok}/{den})")

    rep = RESULTS / "conversion_report.csv"
    if rep.exists():
        secs = [float(r["seconds"]) for r in csv.DictReader(open(rep, encoding="utf-8"))
                if r["status"] == "converted" and r.get("seconds")]
        if secs:
            print(f"\nConversion time: mean {sum(secs) / len(secs):.2f}s/file ({len(secs)} files, CPU)")

    with open(RESULTS / "converter_summary.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["metric", "value_pct"])
        w.writerows([["values_in_source_text_layer", ratio(S, T)], ["conversion_recall", ratio(B, S)],
                     ["markdown_all_values_pct", ratio(M, T)], ["plain_all_values_pct", ratio(P, T)],
                     ["row_integrity_markdown", ratio(*rows_md)], ["row_integrity_plain", ratio(*rows_plain)]])
    for name, data in (("converter_loss.csv", lost), ("values_not_in_source.csv", absent)):
        with open(RESULTS / name, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["dossier", "fichier", "field", "truth_value"])
            w.writeheader(); w.writerows(data)
    with open(RESULTS / "converter_row_failures.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["dossier", "fichier", "reference", "problem", "missing", "md_line"])
        w.writeheader(); w.writerows(fails)
    print(f"\nRows not intact: {len(fails)} -> results/converter_row_failures.csv (open it to see why)")
    print(f"\nSaved in results/: converter_summary.csv, converter_loss.csv ({len(lost)} values lost by the "
          f"converter), values_not_in_source.csv ({len(absent)} values absent from the text layer)")


if __name__ == "__main__":
    main()