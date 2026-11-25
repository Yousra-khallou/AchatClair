"""Extraction schema (derived from the bench / prod tables of the design report)."""
import re
import unicodedata
from datetime import datetime

from scripts.LLM.common import blank, to_number

DOC_TYPES = ["bon_commande", "bon_reception", "facture"]

HEADER_STR = ["numero_piece", "reference_commande"]
HEADER_DATE = ["date_piece"]
HEADER_NUM = ["total_ht", "total_tva", "total_ttc"]
HEADER_FIELDS = ["type_document"] + HEADER_STR + HEADER_DATE + HEADER_NUM

LINE_STR = ["reference_produit", "designation", "unite"]
LINE_NUM = ["quantite_commandee", "quantite_facturee", "quantite_recue",
            "quantite_acceptee", "restant_a_livrer", "prix_unitaire_ht",
            "taux_tva", "remise_pct", "montant_ligne_ht"]
LINE_FIELDS = LINE_STR + LINE_NUM

NUM_FIELDS = set(HEADER_NUM + LINE_NUM + ["numero_ligne"])


def _nullable(t):
    return {"anyOf": [{"type": t}, {"type": "null"}]}


HEADER_BY_TYPE = {
    "bon_commande": ["numero_piece", "date_piece", "reference_commande", "total_ht", "total_tva", "total_ttc"],
    "facture": ["numero_piece", "date_piece", "reference_commande", "total_ht", "total_tva", "total_ttc"],
    "bon_reception": ["numero_piece", "date_piece", "reference_commande"],
}
LINE_BY_TYPE = {
    "bon_commande": ["reference_produit", "designation", "unite", "quantite_commandee",
                     "prix_unitaire_ht", "taux_tva", "remise_pct", "montant_ligne_ht"],
    "facture": ["reference_produit", "designation", "unite", "quantite_facturee",
                "prix_unitaire_ht", "taux_tva", "remise_pct", "montant_ligne_ht"],
    "bon_reception": ["reference_produit", "designation", "unite", "quantite_commandee",
                      "quantite_recue", "quantite_acceptee", "restant_a_livrer"],
}


def detect_doc_type(md):
    """Cheap rule-based document type from the title (first 700 characters). None if unsure."""
    head = " " + norm_str(md[:700]) + " "
    pats = {"bon_commande": [" bon de commande "], "bon_reception": [" bon de reception ", " bon de livraison "],
            "facture": [" facture "]}
    hits = [(head.index(p), t) for t, ps in pats.items() for p in ps if p in head]
    return min(hits)[1] if hits else None


def build_schema(doc_type=None):
    if doc_type in LINE_BY_TYPE:      # smaller schema: only the fields that exist for this document type
        props = {f: (_nullable("string") if f in HEADER_STR + HEADER_DATE else _nullable("number"))
                 for f in HEADER_BY_TYPE[doc_type]}
        lp = {f: (_nullable("string") if f in LINE_STR else _nullable("number")) for f in LINE_BY_TYPE[doc_type]}
        props["lignes"] = {"type": "array", "items": {"type": "object", "properties": lp,
                                                      "required": list(lp), "additionalProperties": False}}
        return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}
    line_props = {"numero_ligne": _nullable("integer")}
    line_props.update({f: _nullable("string") for f in LINE_STR})
    line_props.update({f: _nullable("number") for f in LINE_NUM})
    props = {"type_document": {"anyOf": [{"type": "string", "enum": DOC_TYPES}, {"type": "null"}]}}
    props.update({f: _nullable("string") for f in HEADER_STR + HEADER_DATE})
    props.update({f: _nullable("number") for f in HEADER_NUM})
    props["lignes"] = {"type": "array", "items": {
        "type": "object", "properties": line_props,
        "required": list(line_props), "additionalProperties": False}}
    return {"type": "object", "properties": props,
            "required": list(props), "additionalProperties": False}


def strip_accents(s):
    s = unicodedata.normalize("NFKD", str(s))
    return "".join(c for c in s if not unicodedata.combining(c))


def norm_str(s):
    s = blank(s)
    if s is None:
        return ""
    return re.sub(r"[^a-z0-9]+", " ", strip_accents(s).casefold()).strip()


def norm_type(x):
    s = norm_str(x)
    if not s:
        return None
    if "command" in s or s in ("bc", "po"):
        return "bon_commande"
    if "recep" in s or "livraison" in s or s in ("br", "bl"):
        return "bon_reception"
    if "fact" in s or "invoice" in s:
        return "facture"
    return None


def norm_date(x):
    x = blank(x)
    if x is None:
        return None
    s = str(x).strip()[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return s


def _s(v):
    v = blank(v)
    return None if v is None else str(v).strip()


def normalize_output(d, doc_type=None):
    """Force the LLM output into the exact schema (all keys present, right types, null if missing).
    Fields that do not exist for the document type are forced to null (business rule)."""
    d = d if isinstance(d, dict) else {}
    out = {"type_document": doc_type or norm_type(d.get("type_document"))}
    ok_hdr = HEADER_BY_TYPE.get(out["type_document"])
    ok_line = LINE_BY_TYPE.get(out["type_document"])
    for f in HEADER_STR:
        out[f] = _s(d.get(f))
    out["date_piece"] = norm_date(d.get("date_piece"))
    for f in HEADER_NUM:
        out[f] = to_number(d.get(f))
    lignes = []
    for ln in d.get("lignes") or []:
        if not isinstance(ln, dict):
            continue
        row = {"numero_ligne": None}
        n = to_number(ln.get("numero_ligne"))
        row["numero_ligne"] = int(n) if n is not None else None
        for f in LINE_STR:
            row[f] = _s(ln.get(f))
        for f in LINE_NUM:
            row[f] = to_number(ln.get(f))
        lignes.append(row)
    if ok_hdr:
        for f in HEADER_STR + HEADER_DATE + HEADER_NUM:
            if f not in ok_hdr:
                out[f] = None
    if ok_line:
        for row in lignes:
            for f in LINE_FIELDS:
                if f not in ok_line:
                    row[f] = None
    out["lignes"] = lignes
    return out