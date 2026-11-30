"""Extraction of pure-text PDFs / DOCX with the project's own pipeline:
Markdown conversion -> local LLM (Ollama) -> normalised JSON, returned in the dictionary format
that pipeline_orchestrator.assemble_dossier() expects."""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.setdefault("ACHATCLAIR_RAW", "/tmp")    # common.py only needs an existing folder in this context

from schema import build_schema, detect_doc_type, normalize_output   # noqa: E402


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_convert = _load("llm_convert", "01_convert_to_md.py")     # pdf_to_md / docx_to_md
_extract = _load("llm_extract", "02_extract_llm.py")       # prompts + post_ollama

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://host.docker.internal:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:3b-instruct")
OLLAMA_THREADS = int(os.getenv("OLLAMA_THREADS", "0"))


def to_orchestrator_format(d: dict) -> dict:
    """Our schema -> the keys used by assemble_dossier(). Missing values are left out (never invented here)."""
    if not d.get("type_document"):
        raise ValueError("document type not recognised (neither the title rule nor the LLM found it)")
    out = {"type_document": d["type_document"], "lignes": [], "traces_manuscrites": []}
    for ours, theirs in (("numero_piece", "numero"), ("date_piece", "date"),
                         ("reference_commande", "reference_commande")):
        if d.get(ours) is not None:
            out[theirs] = d[ours]
    totals = {k: d.get(k) for k in ("total_ht", "total_tva", "total_ttc")}
    if all(v is not None for v in totals.values()):
        out["totaux"] = totals
    else:
        out["totaux"] = None          # BR has no totals; otherwise incomplete totals are not used
        if d["type_document"] != "bon_reception":
            print(f"    [warning] incomplete totals for a {d['type_document']}: {totals}")
    for i, line in enumerate(d.get("lignes") or [], 1):
        row = {k: v for k, v in line.items() if v is not None}
        row.setdefault("numero_ligne", i)
        row.setdefault("page_source", 1)
        out["lignes"].append(row)
    return out


def extract_native(path) -> dict:
    path = Path(path)
    md = _convert.docx_to_md(path) if path.suffix.lower() == ".docx" else _convert.pdf_to_md(path)
    dtype = detect_doc_type(md)
    schema = build_schema(dtype)
    system = _extract.BASE + _extract.TYPE_RULES.get(dtype, _extract.GENERIC)
    print(f"    [native] {path.name}: type={dtype}, model={OLLAMA_MODEL}, markdown={len(md)} chars")
    raw = _extract.post_ollama(OLLAMA_MODEL, md, OLLAMA_URL, schema, system, OLLAMA_THREADS)
    out = to_orchestrator_format(normalize_output(raw, dtype))
    st = dict(_extract.LAST_STATS)
    out["_metrics"] = {                     # popped and printed by the orchestrator, never stored
        "model": OLLAMA_MODEL, "md_chars": len(md),
        "prompt_tokens": st.get("prompt_eval_count"), "output_tokens": st.get("eval_count"),
        "ollama_total_s": round((st.get("total_duration") or 0) / 1e9, 2),
        "ollama_load_s": round((st.get("load_duration") or 0) / 1e9, 2),
        "ollama_gen_s": round((st.get("eval_duration") or 0) / 1e9, 2)}
    return out