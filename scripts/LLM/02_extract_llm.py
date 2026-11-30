"""Step 2 - Markdown -> JSON with an LLM (local Ollama by default, or the Anthropic API).
1) the document type is detected with a cheap text rule (title of the document);
2) the LLM gets a prompt + JSON schema limited to the fields that exist for that type (faster, fewer errors);
3) the output is normalised and fields that do not apply to the type are forced to null."""
import argparse
import csv
import json
import os
import time

import requests

from scripts.LLM.common import MD, PRED, dossier_split
from scripts.LLM.schema import build_schema, detect_doc_type, normalize_output

LAST_STATS: dict = {}      # statistics of the last Ollama call (tokens, durations)

BASE = """You are a precise information-extraction engine for Moroccan purchasing documents.
The documents are in French. Return ONLY a JSON object that follows the given schema.

Rules:
- Copy values exactly as printed. NEVER guess, compute or infer. If a field is not on the document, use null.
- Numbers are plain JSON numbers, dot as decimal separator, no thousands separator, no currency
  (e.g. "1 650,00 MAD" -> 1650.0). A percentage like "20 %" -> 20.
- Dates are ISO format YYYY-MM-DD.
- numero_piece = the document's OWN number (BC-..., BR-..., FA-...).
- reference_commande = the purchase-order number (BC-...) printed on the document.
- total_ht, total_tva, total_ttc = totals exactly as printed; null if not printed (do not compute them).
- lignes: one object per article row of the table, in order.
  reference_produit = article code (null if the row has none). unite = unit as printed (piece, rame, carton...).
- If a printed value is crossed out and replaced by handwriting that you can see in the text, keep the PRINTED value.
"""
TYPE_RULES = {
    "bon_commande": "This document is a bon_commande (purchase order). quantite_commandee = ordered quantity. "
                    "prix_unitaire_ht, taux_tva (only if printed on the line), remise_pct (discount %, null if none), "
                    "montant_ligne_ht = line total excl. tax.",
    "facture": "This document is a facture (invoice). quantite_facturee = invoiced quantity. "
               "prix_unitaire_ht, taux_tva (only if printed on the line), remise_pct (discount %, null if none), "
               "montant_ligne_ht = line total excl. tax.",
    "bon_reception": "This document is a bon_reception (goods receipt): it has NO prices. "
                     "quantite_commandee only if a 'commandee' column is printed; quantite_recue = received quantity; "
                     "quantite_acceptee = accepted / conforming quantity; restant_a_livrer = remaining to deliver.",
}
GENERIC = ("First decide the document type: bon_commande, bon_reception or facture (set type_document). "
           "Quantities: bon_commande -> quantite_commandee only; bon_reception -> quantite_recue, quantite_acceptee, "
           "restant_a_livrer (and quantite_commandee only if printed); facture -> quantite_facturee only. "
           "A bon_reception has no prices. remise_pct = discount % printed on the line (null if none).")


def post_ollama(model, md, url, schema, system, threads):
    opts = {"temperature": 0, "num_ctx": 8192}
    if threads:
        opts["num_thread"] = threads
    r = requests.post(f"{url}/api/chat", timeout=3600, json={
        "model": model, "stream": False, "format": schema, "options": opts, "keep_alive": "30m",
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": f"Document (Markdown):\n\n{md}"}]})
    if r.status_code != 200:
        raise RuntimeError(f"Ollama {r.status_code}: {r.text[:300]}")
    data = r.json()
    LAST_STATS.clear()
    LAST_STATS.update({k: data.get(k) for k in ("prompt_eval_count", "eval_count", "total_duration",
                                               "load_duration", "eval_duration")})
    return json.loads(data["message"]["content"])


def post_anthropic(model, md, schema, system):
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=300, headers={
        "x-api-key": os.environ["ANTHROPIC_API_KEY"],
        "anthropic-version": "2023-06-01", "content-type": "application/json"}, json={
        "model": model, "max_tokens": 4000, "temperature": 0, "system": system,
        "messages": [{"role": "user", "content": f"Document (Markdown):\n\n{md}"}],
        "tools": [{"name": "record_extraction", "description": "Record the extracted fields.",
                   "input_schema": schema}],
        "tool_choice": {"type": "tool", "name": "record_extraction"}})
    if r.status_code != 200:
        raise RuntimeError(f"Anthropic {r.status_code}: {r.text[:300]}")
    for block in r.json()["content"]:
        if block["type"] == "tool_use":
            return block["input"]
    raise ValueError("no tool_use block in response")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["ollama", "anthropic"], default="ollama")
    ap.add_argument("--model", default="qwen2.5:3b-instruct")
    ap.add_argument("--ollama-url", default="http://localhost:11434")
    ap.add_argument("--split", choices=["dev", "eval_final"], help="only dossiers of this split")
    ap.add_argument("--limit", type=int, default=0, help="only the first N files (test run)")
    ap.add_argument("--threads", type=int, default=0, help="CPU threads for Ollama (try your physical core count)")
    ap.add_argument("--overwrite", action="store_true")
    a = ap.parse_args()

    tag = a.model.replace(":", "_").replace("/", "_")
    out_root = PRED / tag
    files = sorted(MD.rglob("*.md"))
    if a.split:
        files = [f for f in files if dossier_split(f.relative_to(MD).parent) == a.split]
    if not files:
        raise SystemExit("No file selected. Check that 01_convert_to_md.py was run, that RAW in common.py points to "
                         "the corpus, and that truth.json has a 'split' key.")
    if a.limit:
        files = files[:a.limit]
    log = []
    for i, md_path in enumerate(files, 1):
        rel = md_path.relative_to(MD)
        out = out_root / rel.with_suffix(".json")
        if out.exists() and not a.overwrite:
            print(f"[{i}/{len(files)}] skip (exists) {rel}")
            continue
        md = md_path.read_text(encoding="utf-8")
        dtype = detect_doc_type(md)
        schema = build_schema(dtype)
        system = BASE + TYPE_RULES.get(dtype, GENERIC)
        t0, status = time.time(), "ok"
        for attempt in (1, 2):
            try:
                raw = post_ollama(a.model, md, a.ollama_url, schema, system, a.threads) if a.backend == "ollama" \
                    else post_anthropic(a.model, md, schema, system)
                result = normalize_output(raw, dtype)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                status = "ok"
                break
            except Exception as e:  # noqa
                status = f"error: {e}"
        print(f"[{i}/{len(files)}] {status[:150]:8s} {time.time() - t0:5.0f}s  type={dtype}  {rel}")
        log.append({"file": rel.as_posix(), "type_detected": dtype, "status": status,
                    "seconds": round(time.time() - t0, 1)})
    if log:
        out_root.mkdir(parents=True, exist_ok=True)
        with open(out_root / "_run_log.csv", "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["file", "type_detected", "status", "seconds"])
            if f.tell() == 0:
                w.writeheader()
            w.writerows(log)


if __name__ == "__main__":
    main()