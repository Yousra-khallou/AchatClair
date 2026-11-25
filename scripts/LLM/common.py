import os
import re
from pathlib import Path

ROOT = Path(os.environ.get("ACHATCLAIR_ROOT", Path(__file__).resolve().parent))
RAW = Path(os.environ.get("ACHATCLAIR_RAW", ROOT.parent / "corpus_final" / "cases"))   # corpus: dossier-001/... + truth.json
MD = ROOT / "data" / "md"        # output of step 1
PRED = ROOT / "data" / "pred"    # output of step 2 (one sub-folder per model)
RESULTS = ROOT / "results"       # output of step 3


def blank(v):
    """Empty-ish values become None."""
    if v is None:
        return None
    if isinstance(v, str) and v.strip().lower() in ("", "null", "none", "n/a"):
        return None
    return v


def to_number(x):
    """'1 650,00 MAD' -> 1650.0 ; '1,650.00' -> 1650.0 ; 20 -> 20.0 ; junk -> None"""
    x = blank(x)
    if x is None or isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = re.sub(r"[^\d,.\-]", "", str(x))
    if not s or set(s) <= set("-.,"):
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


_split_cache = {}


def dossier_split(dossier):
    """'dev' or 'eval_final', read from RAW/<dossier>/truth.json (None if unknown)."""
    import json
    p = RAW / str(dossier) / "truth.json"
    if p not in _split_cache:
        try:
            _split_cache[p] = json.loads(p.read_text(encoding="utf-8")).get("split")
        except Exception:  # noqa
            _split_cache[p] = None
    return _split_cache[p]


if not RAW.exists():
    raise SystemExit(f"Corpus folder not found: {RAW}\nEdit RAW in scripts/common.py (it must contain dossier-001, dossier-002, ...)")