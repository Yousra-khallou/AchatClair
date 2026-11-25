"""Step 3 - compare LLM JSON with the ground truth: precision / recall / F1 per field. (no pandas)"""
import argparse
import csv
import difflib
import json
import sys
from collections import Counter, OrderedDict

from scripts.LLM.common import MD, PRED, RAW, RESULTS, blank, dossier_split, to_number
from scripts.LLM.schema import (HEADER_DATE, HEADER_FIELDS, LINE_FIELDS, NUM_FIELDS,
                    norm_date, norm_str, norm_type)

# ---------------------------------------------------------------- truth loading
PIECE_KEYS = ["pieces", "documents", "files", "fichiers"]
LINE_KEYS = ["lignes", "lines", "items", "articles"]
FILE_KEYS = ["fichier", "file", "filename", "nom_fichier"]
ALIAS = {"numero_piece": ["numero_attendu", "numero"], "type_document": ["type"],
         "date_piece": ["date_attendue", "date"]}


def pick(d, field):
    for k in [field] + ALIAS.get(field, []) + [field + "_attendu", field + "_attendue"]:
        if k in d:
            return d[k]
    return None


def first(d, keys):
    for k in keys:
        if k in d:
            return d[k]
    return None


def normalize_truth_piece(p):
    """Real truth.json format: lines of a BC / invoice use a generic 'quantite'; totals are in 'totaux'."""
    dtype = norm_type(first(p, ["type_document", "type"]))
    out = {f: pick(p, f) for f in HEADER_FIELDS}
    tot = p.get("totaux") or {}
    for f in ("total_ht", "total_tva", "total_ttc"):
        if out.get(f) is None:
            out[f] = tot.get(f)
    lignes = []
    for ln in first(p, LINE_KEYS) or []:
        d = {f: pick(ln, f) for f in LINE_FIELDS + ["numero_ligne"]}
        q = ln.get("quantite")
        if q is not None:
            if dtype == "bon_commande" and d.get("quantite_commandee") is None:
                d["quantite_commandee"] = q
            elif dtype == "facture" and d.get("quantite_facturee") is None:
                d["quantite_facturee"] = q
        lignes.append(d)
    out["lignes"] = lignes
    return out


_cache = {}


def load_truth(dossier_dir):
    path = RAW / dossier_dir / "truth.json"
    if path in _cache:
        return _cache[path]
    res = {}
    if path.exists():
        t = json.loads(path.read_text(encoding="utf-8"))
        pieces = first(t, PIECE_KEYS)
        if pieces is None:
            sys.exit(f"{path}: cannot find the pieces list. Top-level keys = {list(t)}. "
                     f"Adapt PIECE_KEYS / LINE_KEYS / ALIAS at the top of 03_evaluate.py")
        if isinstance(pieces, dict):
            pieces = [{**v, "fichier": k} for k, v in pieces.items()]
        for p in pieces:
            name = first(p, FILE_KEYS)
            if name:
                res[str(name).split("/")[-1]] = normalize_truth_piece(p)
    _cache[path] = res
    return res


# ---------------------------------------------------------------- comparison
def same(field, a, b):
    if field in NUM_FIELDS:
        fa, fb = to_number(a), to_number(b)
        return fa is not None and fb is not None and abs(fa - fb) <= 0.011
    if field in HEADER_DATE:
        return norm_date(a) == norm_date(b)
    if field == "type_document":
        return norm_type(a) == norm_type(b)
    if field == "designation":
        return difflib.SequenceMatcher(None, norm_str(a), norm_str(b)).ratio() >= 0.85
    return norm_str(a) == norm_str(b)


def score(ctx, scope, field, t, p):
    t, p = blank(t), blank(p)
    if t is None and p is None:
        kind = "TN"
    elif t is None:
        kind = "HALLUC"      # predicted a value that is not on the document
    elif p is None:
        kind = "MISSING"     # value on the document but LLM returned null
    elif same(field, t, p):
        kind = "TP"
    else:
        kind = "WRONG"
    return {**ctx, "scope": scope, "field": field, "truth": t, "pred": p, "kind": kind}


def align(tl, pl):
    used, pairs, unmatched_t = set(), [], []
    for t in tl:
        ref = norm_str(t.get("reference_produit"))
        j = next((i for i, p in enumerate(pl) if i not in used and ref
                  and norm_str(p.get("reference_produit")) == ref), None)
        if j is None:
            best, bj = 0.0, None
            for i, p in enumerate(pl):
                if i in used:
                    continue
                r = difflib.SequenceMatcher(None, norm_str(t.get("designation")),
                                            norm_str(p.get("designation"))).ratio()
                if r > best:
                    best, bj = r, i
            if best >= 0.8:
                j = bj
        if j is None:
            unmatched_t.append(t)
        else:
            used.add(j)
            pairs.append((t, pl[j]))
    return pairs, unmatched_t, [p for i, p in enumerate(pl) if i not in used]


def eval_piece(ctx, truth, pred):
    rows = [score(ctx, "header", f, truth.get(f), pred.get(f)) for f in HEADER_FIELDS]
    tl, pl = truth.get("lignes") or [], pred.get("lignes") or []
    pairs, ut, up = align(tl, pl)
    for t, p in pairs:
        rows += [score(ctx, "line", f, t.get(f), p.get(f)) for f in LINE_FIELDS]
    for t in ut:
        rows += [score(ctx, "line", f, t.get(f), None) for f in LINE_FIELDS]
    for p in up:
        rows += [score(ctx, "line", f, None, p.get(f)) for f in LINE_FIELDS]
    return rows, (len(tl), len(pl), len(pairs))


# ---------------------------------------------------------------- metrics
COLS = ["n_truth_values", "TP", "wrong", "missing", "halluc",
        "precision", "recall", "F1", "null_accuracy"]


def prf(rows):
    k = Counter(r["kind"] for r in rows)
    tp, wrong, miss, hal, tn = k["TP"], k["WRONG"], k["MISSING"], k["HALLUC"], k["TN"]
    fp, fn = hal + wrong, miss + wrong
    nan = float("nan")
    p = tp / (tp + fp) if tp + fp else nan
    r = tp / (tp + fn) if tp + fn else nan
    f1 = 2 * p * r / (p + r) if p == p and r == r and p + r > 0 else nan
    na = tn / (tn + hal) if tn + hal else nan
    return OrderedDict(n_truth_values=tp + wrong + miss, TP=tp, wrong=wrong, missing=miss,
                       halluc=hal, precision=p, recall=r, F1=f1, null_accuracy=na)


def group(rows, key, order=None):
    g = OrderedDict()
    for r in rows:
        g.setdefault(r[key], []).append(r)
    keys = [k for k in order if k in g] if order else list(g)
    return OrderedDict((k, prf(g[k])) for k in keys)


def fmt(v):
    if isinstance(v, float):
        return "  -  " if v != v else f"{v:.3f}"
    return str(v)


def show(title, table):
    print(f"\n--- {title} ---")
    w = max([len(str(k)) for k in table] + [5])
    print(f"{'':{w}s} " + " ".join(f"{c:>14s}" for c in COLS))
    for k, m in table.items():
        print(f"{str(k):{w}s} " + " ".join(f"{fmt(m[c]):>14s}" for c in COLS))


def write_csv(path, table, key_name):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow([key_name] + COLS)
        for k, m in table.items():
            w.writerow([k] + [round(m[c], 4) if isinstance(m[c], float) else m[c] for c in COLS])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="qwen2.5:3b-instruct")
    ap.add_argument("--extractable-only", action="store_true",
                    help="ignore truth values that are not printed in the document "
                         "(results/values_not_in_source.csv, made by 04_eval_converter.py)")
    ap.add_argument("--split", choices=["dev", "eval_final"], help="evaluate only this split (truth.json 'split')")
    ap.add_argument("--only-predicted", action="store_true",
                    help="evaluate only files that have a prediction (use it for partial runs)")
    a = ap.parse_args()
    tag = a.model.replace(":", "_").replace("/", "_")
    out_tag = tag + ("_extractable" if a.extractable_only else "") + (f"_{a.split}" if a.split else "")
    skip = set()
    if a.extractable_only:
        p_skip = RESULTS / "values_not_in_source.csv"
        if not p_skip.exists():
            sys.exit("Run 04_eval_converter.py first (it creates results/values_not_in_source.csv)")
        with open(p_skip, encoding="utf-8") as f:
            skip = {(r["dossier"], r["fichier"], r["field"], str(r["truth_value"])) for r in csv.DictReader(f)}

    rows, line_stats, no_pred, no_truth = [], [0, 0, 0], [], []
    for md_path in sorted(MD.rglob("*.md")):
        rel = md_path.relative_to(MD)
        if a.split and dossier_split(rel.parent) != a.split:
            continue
        fichier = md_path.name[:-3]
        truth = load_truth(rel.parent).get(fichier)
        if truth is None:
            no_truth.append(rel.as_posix())
            continue
        pred_path = PRED / tag / rel.with_suffix(".json")
        if a.only_predicted and not pred_path.exists():
            continue
        pred = json.loads(pred_path.read_text(encoding="utf-8")) if pred_path.exists() else {}
        if not pred:
            no_pred.append(rel.as_posix())
        ctx = {"dossier": rel.parent.as_posix(), "fichier": fichier,
               "doc_type": norm_type(truth.get("type_document"))}
        r, ls = eval_piece(ctx, truth, pred)
        if skip:
            r = [x for x in r if (x["dossier"], x["fichier"], x["field"], str(x["truth"])) not in skip]
        rows += r
        line_stats = [x + y for x, y in zip(line_stats, ls)]

    if not rows:
        sys.exit("Nothing evaluated: check data/md, data/pred/<model> and the truth.json files.")
    RESULTS.mkdir(exist_ok=True)

    per_field = group(rows, "field", HEADER_FIELDS + LINE_FIELDS)
    per_type = group(rows, "doc_type")
    overall = prf(rows)
    n_t, n_p, n_m = line_stats
    errors = [r for r in rows if r["kind"] not in ("TP", "TN")]
    doc_ok = OrderedDict()
    for r in rows:
        key = (r["dossier"], r["fichier"])
        doc_ok[key] = doc_ok.get(key, True) and r["kind"] in ("TP", "TN")
    n_docs, n_ok = len(doc_ok), sum(doc_ok.values())

    print(f"\n=== MODEL: {a.model}{' (extractable values only)' if skip else ''} | documents evaluated: {n_docs} ===")
    show("Overall (micro, all fields)", OrderedDict(all=overall))
    show("Per field", per_field)
    show("Per document type", per_type)
    print(f"\n--- Lines --- truth={n_t} predicted={n_p} matched={n_m} "
          f"line_recall={n_m / max(n_t, 1):.3f} line_precision={n_m / max(n_p, 1):.3f}")
    print(f"--- Documents 100% correct: {n_ok}/{n_docs} ({n_ok / n_docs:.1%})")
    if no_pred:
        print(f"WARNING: {len(no_pred)} documents have no prediction (counted as missing - use --only-predicted for a partial run): {no_pred[:5]}...")
    if no_truth:
        print(f"WARNING: {len(no_truth)} md files have no truth entry (ignored): {no_truth[:5]}...")

    write_csv(RESULTS / f"{out_tag}_per_field.csv", per_field, "field")
    write_csv(RESULTS / f"{out_tag}_per_doctype.csv", per_type, "doc_type")
    with open(RESULTS / f"{out_tag}_errors.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["dossier", "fichier", "doc_type", "scope", "field",
                                          "truth", "pred", "kind"])
        w.writeheader()
        w.writerows(errors)
    print(f"\nSaved to results/: {out_tag}_per_field.csv, {out_tag}_per_doctype.csv, {out_tag}_errors.csv")


if __name__ == "__main__":
    main()