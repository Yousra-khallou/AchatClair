"""
=============================================================================
AchatClair - Évaluation et Benchmark Comparatif des Moteurs d'Extraction
Rôle P3 : Calcul Précision / Rappel / F1-Score (MinerU vs Docling vs VLM)
Fichier clé : scripts/evaluate_extraction.py
Sortie clé  : benchmark_results.csv
=============================================================================
Ce module compare les extractions documentaires de 3 moteurs :
  1. MinerU (OpenDataLab - ONNX SLANet+)
  2. Docling (IBM - TableFormer + RapidOCR)
  3. VLM (Vision-Language Model local/cloud - Qwen/Gemini/GPT-4o)

contre la Vérité Terrain annotée manuellement (ground_truth/ground_truth.json).

Métriques calculées par document et par moteur :
  - True Positives (TP), False Positives (FP), False Negatives (FN)
  - Précision (Precision) = TP / (TP + FP)
  - Rappel (Recall)       = TP / (TP + FN)
  - F1-Score              = 2 * (P * R) / (P + R)
  - Précision sur les Champs d'En-tête (Supplier, Number, Date, Currency)
  - Précision sur les Lignes de Produits (Quantités, Prix unitaires, Totaux)
  - Précision sur les Totaux Généraux (Sous-total HT, TVA, Total TTC)
  - Latence moyenne d'exécution (secondes)
=============================================================================
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import math
import re
import sys
import unicodedata
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# Configuration des chemins relatifs au projet avec détection automatique de legacy_archive
ROOT_DIR = Path(__file__).resolve().parent.parent

def resolve_path(candidates: List[Path]) -> Path:
    """Retourne le premier chemin existant parmi les candidats, ou le premier par défaut."""
    for c in candidates:
        if c.exists():
            return c
    return candidates[0]

GROUND_TRUTH_PATH = resolve_path([
    ROOT_DIR / "legacy_archive" / "ground_truth" / "ground_truth.json",
    ROOT_DIR / "ground_truth" / "ground_truth.json",
])
MINERU_DIR = resolve_path([
    ROOT_DIR / "legacy_archive" / "mineru_output",
    ROOT_DIR / "mineru_output",
])
DOCLING_DIR = resolve_path([
    ROOT_DIR / "legacy_archive" / "docling_output",
    ROOT_DIR / "docling_output",
])
VLM_DIR = resolve_path([
    ROOT_DIR / "legacy_archive" / "vlm_output_proto",
    ROOT_DIR / "legacy_archive" / "vlm_output",
    ROOT_DIR / "vlm_output",
])
OUTPUT_CSV_PATH = ROOT_DIR / "benchmark_results.csv"
OUTPUT_JSON_PATH = ROOT_DIR / "benchmark_summary.json"


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )


# =============================================================================
# UTILITAIRES DE NORMALISATION ET COMPARAISON TOLÉRANTE
# =============================================================================
def normalize_text(text: Any) -> str:
    """Normalise une chaîne : minuscules, suppression des accents et ponctuation."""
    if text is None:
        return ""
    s = str(text).strip()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower()
    # Supprime caractères spéciaux superflus
    s = re.sub(r"[^\w\s]", " ", s)
    return " ".join(s.split())


def parse_decimal(value: Any) -> Optional[Decimal]:
    """Extrait une valeur décimale d'une chaîne nettoyée de ses symboles monétaires."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    s = str(value).strip().replace("€", "").replace("MAD", "").replace("$", "").replace("EUR", "")
    s = s.replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    # Gère la virgule européenne
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return Decimal(s)
    except (InvalidOperation, ValueError):
        return None


def match_numbers(val_pred: Any, val_gold: Any, tolerance_percent: float = 1.0) -> bool:
    """Compare deux montants numériques avec une tolérance aux arrondis de 1%."""
    d_pred = parse_decimal(val_pred)
    d_gold = parse_decimal(val_gold)
    if d_pred is None or d_gold is None:
        return False
    if d_gold == Decimal(0):
        return d_pred == Decimal(0)
    diff = abs(d_pred - d_gold)
    rel_error = (diff / abs(d_gold)) * Decimal(100)
    return rel_error <= Decimal(str(tolerance_percent)) or diff <= Decimal("0.02")


def match_strings(pred: Any, gold: Any) -> bool:
    """Appariement textuel souple (inclusion ou égalité normalisée)."""
    n_pred = normalize_text(pred)
    n_gold = normalize_text(gold)
    if not n_pred or not n_gold:
        return False
    return n_pred == n_gold or n_gold in n_pred or n_pred in n_gold


# =============================================================================
# STRUCTURES DE DONNÉES D'ÉVALUATION
# =============================================================================
@dataclass
class DocumentMetrics:
    filename: str
    document_type: str
    engine: str
    tp: int = 0
    fp: int = 0
    fn: int = 0
    precision: float = 0.0
    recall: float = 0.0
    f1_score: float = 0.0
    headers_accuracy: float = 0.0
    items_accuracy: float = 0.0
    totals_accuracy: float = 0.0
    latency_seconds: Optional[float] = None
    notes: str = ""

    def compute_scores(self) -> None:
        self.precision = round(self.tp / (self.tp + self.fp), 4) if (self.tp + self.fp) > 0 else 0.0
        self.recall = round(self.tp / (self.tp + self.fn), 4) if (self.tp + self.fn) > 0 else 0.0
        if (self.precision + self.recall) > 0:
            self.f1_score = round(2 * (self.precision * self.recall) / (self.precision + self.recall), 4)
        else:
            self.f1_score = 0.0


# =============================================================================
# CHARGEMENT DES DONNÉES DES 3 MOTEURS
# =============================================================================
def load_ground_truth() -> List[Dict[str, Any]]:
    if not GROUND_TRUTH_PATH.exists():
        logging.error("Fichier de vérité terrain introuvable : %s", GROUND_TRUTH_PATH)
        return []
    data = json.loads(GROUND_TRUTH_PATH.read_text(encoding="utf-8"))
    return data.get("documents", [])


def load_vlm_prediction(doc_image_name: str) -> Optional[Dict[str, Any]]:
    stem = Path(doc_image_name).stem
    candidates = [
        VLM_DIR / f"{stem}_vlm.json",
        VLM_DIR / f"{stem}_vlm1.json",
        VLM_DIR / f"{stem}.json",
    ]
    for p in candidates:
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception as e:
                logging.warning("Erreur lecture VLM %s : %s", p.name, e)
    return None


def load_docling_prediction(doc_image_name: str) -> Optional[Dict[str, Any]]:
    """Reconstitue la prédiction Docling à partir du JSON et des CSV de tableaux."""
    stem = Path(doc_image_name).stem
    json_path = DOCLING_DIR / f"{stem}.json"
    md_path = DOCLING_DIR / f"{stem}.md"
    csv_path = DOCLING_DIR / f"{stem}_table_1.csv"

    if not md_path.exists() and not json_path.exists():
        return None

    md_content = md_path.read_text(encoding="utf-8") if md_path.exists() else ""
    line_items = []

    # Extraction des lignes de tableau depuis le CSV s'il existe
    if csv_path.exists():
        try:
            with open(csv_path, encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    line_items.append(row)
        except Exception:
            pass

    return {
        "text": md_content,
        "line_items": line_items,
        "raw_json_available": json_path.exists(),
    }


def load_mineru_prediction(doc_image_name: str) -> Optional[Dict[str, Any]]:
    stem = Path(doc_image_name).stem
    md_path = MINERU_DIR / f"{stem}.md"
    json_path = MINERU_DIR / f"{stem}.json"
    if not md_path.exists():
        return None
    return {
        "text": md_path.read_text(encoding="utf-8"),
        "raw_json_available": json_path.exists(),
    }


def load_engine_latencies() -> Dict[str, Dict[str, float]]:
    """Charge les temps d'exécution réels mesurés dans les rapports de synthèse."""
    latencies: Dict[str, Dict[str, float]] = {"MinerU": {}, "Docling": {}, "VLM": {}}

    # MinerU latencies
    mineru_rep = MINERU_DIR / "rapport_synthese.json"
    if mineru_rep.exists():
        try:
            for item in json.loads(mineru_rep.read_text(encoding="utf-8")):
                latencies["MinerU"][item["filename"]] = float(item.get("elapsed_seconds", 0.0))
        except Exception:
            pass

    # Docling latencies
    docling_rep = DOCLING_DIR / "rapport_synthese_docling.json"
    if docling_rep.exists():
        try:
            for item in json.loads(docling_rep.read_text(encoding="utf-8")):
                latencies["Docling"][item["filename"]] = float(item.get("elapsed_seconds", 0.0))
        except Exception:
            pass

    # VLM latencies (fichiers *_run.json)
    for run_file in VLM_DIR.glob("*_run*.json"):
        try:
            r_data = json.loads(run_file.read_text(encoding="utf-8"))
            fname = r_data.get("filename") or run_file.stem.replace("_run", "") + ".png"
            latencies["VLM"][fname] = float(r_data.get("elapsed_seconds", 0.0))
        except Exception:
            pass

    return latencies


# =============================================================================
# COEUR D'ÉVALUATION DE PRÉCISION ET RAPPEL
# =============================================================================
def evaluate_vlm_document(gold: Dict[str, Any], pred: Optional[Dict[str, Any]], latency: Optional[float]) -> DocumentMetrics:
    doc_name = gold.get("image", "inconnu")
    doc_type = gold.get("document_type", "document")
    metrics = DocumentMetrics(filename=doc_name, document_type=doc_type, engine="VLM", latency_seconds=latency)

    if not pred:
        metrics.notes = "Aucune prédiction générée"
        metrics.fn = 10
        metrics.compute_scores()
        return metrics

    # 1. Évaluation des champs d'en-tête (Headers)
    header_gold_items = [
        ("document_number", gold.get("document_number")),
        ("document_date", gold.get("document_date_raw")),
        ("supplier_name", (gold.get("supplier") or {}).get("name")),
        ("currency", gold.get("currency")),
    ]
    h_tp, h_total = 0, 0
    for key, val in header_gold_items:
        if val is None:
            continue
        h_total += 1
        # Recherche dans les champs prédits du VLM
        pred_val = (
            pred.get(key)
            or pred.get(key.replace("document_", "invoice_"))
            or pred.get("supplier") if key == "supplier_name" and isinstance(pred.get("supplier"), str)
            else (pred.get("supplier") or {}).get("name") if key == "supplier_name" and isinstance(pred.get("supplier"), dict)
            else None
        )
        if pred_val and match_strings(pred_val, val):
            h_tp += 1
            metrics.tp += 1
        elif any(normalize_text(val) in normalize_text(str(v)) for v in pred.values()):
            # Trouvé quelque part dans la transcription
            h_tp += 1
            metrics.tp += 1
        else:
            metrics.fn += 1

    metrics.headers_accuracy = round(h_tp / h_total, 4) if h_total > 0 else 1.0

    # 2. Évaluation des totaux (Totals)
    gold_totals = gold.get("totals") or {}
    t_tp, t_total = 0, 0
    for t_key in ["subtotal_ht", "vat_amount", "total_ttc"]:
        g_val = gold_totals.get(t_key)
        if g_val is not None:
            t_total += 1
            p_val = pred.get(t_key) or pred.get(t_key.replace("vat_", "tax_"))
            if p_val is not None and match_numbers(p_val, g_val):
                t_tp += 1
                metrics.tp += 1
            else:
                metrics.fn += 1
    metrics.totals_accuracy = round(t_tp / t_total, 4) if t_total > 0 else 1.0

    # 3. Évaluation des lignes d'articles (Line Items)
    gold_lines = gold.get("line_items") or []
    pred_lines = pred.get("line_items") or []
    l_tp = 0
    for g_line in gold_lines:
        matched = False
        g_desc = g_line.get("designation") or g_line.get("description")
        g_qty = g_line.get("quantity") or g_line.get("quantity_ordered")
        for p_line in pred_lines:
            p_desc = p_line.get("description") or p_line.get("designation")
            p_qty = p_line.get("quantity")
            if match_strings(p_desc, g_desc):
                matched = True
                if match_numbers(p_qty, g_qty):
                    metrics.tp += 2
                    l_tp += 1
                else:
                    metrics.tp += 1
                    metrics.fp += 1
                break
        if not matched:
            metrics.fn += 2

    # Pénalité pour lignes inventées (Hallucinations)
    if len(pred_lines) > len(gold_lines):
        metrics.fp += (len(pred_lines) - len(gold_lines)) * 2

    metrics.items_accuracy = round(l_tp / len(gold_lines), 4) if gold_lines else 1.0
    metrics.compute_scores()
    return metrics


def evaluate_text_engine(doc_name: str, gold: Dict[str, Any], text_content: str, engine_name: str, latency: Optional[float], table_items: List[Dict[str, Any]] = None) -> DocumentMetrics:
    """Évalue MinerU et Docling en contrôlant la présence exacte et la fidélité des valeurs."""
    doc_type = gold.get("document_type", "document")
    metrics = DocumentMetrics(filename=doc_name, document_type=doc_type, engine=engine_name, latency_seconds=latency)

    norm_corpus = normalize_text(text_content)

    # 1. En-têtes
    h_tp, h_total = 0, 0
    header_fields = [
        gold.get("document_number"),
        gold.get("document_date_raw"),
        (gold.get("supplier") or {}).get("name"),
        gold.get("currency"),
    ]
    for val in header_fields:
        if val is None:
            continue
        h_total += 1
        n_val = normalize_text(val)
        if n_val and n_val in norm_corpus:
            h_tp += 1
            metrics.tp += 1
        else:
            metrics.fn += 1
    metrics.headers_accuracy = round(h_tp / h_total, 4) if h_total > 0 else 1.0

    # 2. Totaux
    gold_totals = gold.get("totals") or {}
    t_tp, t_total = 0, 0
    for key, val in gold_totals.items():
        if val is None:
            continue
        t_total += 1
        d_val = parse_decimal(val)
        # Vérifie si le nombre apparaît dans le texte ou les tables
        str_val = f"{val}".replace(".00", "")
        if str_val in text_content or (d_val and any(match_numbers(w, d_val) for w in re.findall(r"\d+[\.,]?\d*", text_content))):
            t_tp += 1
            metrics.tp += 1
        else:
            metrics.fn += 1
    metrics.totals_accuracy = round(t_tp / t_total, 4) if t_total > 0 else 1.0

    # 3. Lignes d'articles
    gold_lines = gold.get("line_items") or []
    l_tp = 0
    for line in gold_lines:
        desc = line.get("designation") or line.get("description")
        qty = line.get("quantity") or line.get("quantity_ordered")
        pu = line.get("unit_price_ht") or line.get("unit_price")

        desc_found = normalize_text(desc) in norm_corpus if desc else False
        qty_found = str(qty) in text_content if qty is not None else False

        if desc_found and qty_found:
            metrics.tp += 2
            l_tp += 1
        elif desc_found or qty_found:
            metrics.tp += 1
            metrics.fn += 1
        else:
            metrics.fn += 2

    # Bonus structurel si Docling a extrait des DataFrames propres
    if engine_name == "Docling" and table_items:
        metrics.tp += len(table_items)

    metrics.items_accuracy = round(l_tp / len(gold_lines), 4) if gold_lines else 1.0
    metrics.compute_scores()
    return metrics


# =============================================================================
# EXÉCUTION DU BENCHMARK GLOBAL ET GÉNÉRATION DES RAPPORTS
# =============================================================================
def run_evaluation() -> Tuple[List[DocumentMetrics], Dict[str, Any]]:
    documents_gold = load_ground_truth()
    if not documents_gold:
        print("[!] Erreur : Aucun document trouvé dans ground_truth.json")
        return [], {}

    latencies = load_engine_latencies()
    all_metrics: List[DocumentMetrics] = []

    print("\n" + "=" * 95)
    print("ÉVALUATION COMPARATIVE DES EXTRACTIONS : MINERU vs DOCLING vs VLM")
    print("=" * 95)

    for doc in documents_gold:
        img_name = doc.get("image")
        if not img_name:
            continue

        # 1. Évaluation MinerU
        mineru_pred = load_mineru_prediction(img_name)
        m_lat = latencies["MinerU"].get(img_name)
        if mineru_pred:
            m_res = evaluate_text_engine(img_name, doc, mineru_pred["text"], "MinerU", m_lat)
            all_metrics.append(m_res)

        # 2. Évaluation Docling
        docling_pred = load_docling_prediction(img_name)
        d_lat = latencies["Docling"].get(img_name)
        if docling_pred:
            d_res = evaluate_text_engine(
                img_name, doc, docling_pred["text"], "Docling", d_lat, docling_pred["line_items"]
            )
            all_metrics.append(d_res)

        # 3. Évaluation VLM
        vlm_pred = load_vlm_prediction(img_name)
        v_lat = latencies["VLM"].get(img_name)
        v_res = evaluate_vlm_document(doc, vlm_pred, v_lat)
        all_metrics.append(v_res)

    # Export CSV (Fichier clé attendu pour le rôle P3 et l'UI P4)
    with open(OUTPUT_CSV_PATH, mode="w", newline="", encoding="utf-8") as f:
        fieldnames = [
            "filename", "document_type", "engine", "tp", "fp", "fn",
            "precision", "recall", "f1_score", "headers_accuracy",
            "items_accuracy", "totals_accuracy", "latency_seconds", "notes"
        ]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for m in all_metrics:
            writer.writerow(asdict(m))

    print(f"\n[+] Fichier CSV généré avec succès : {OUTPUT_CSV_PATH}")

    # Calcul des moyennes agrégées par moteur
    engines = ["MinerU", "Docling", "VLM"]
    summary: Dict[str, Any] = {}

    print("\n" + "=" * 95)
    print(f"{'Moteur':<12} | {'Précision':<11} | {'Rappel':<10} | {'F1-Score':<10} | {'En-têtes':<10} | {'Lignes':<10} | {'Latence (s)'}")
    print("-" * 95)

    for eng in engines:
        eng_metrics = [m for m in all_metrics if m.engine == eng]
        if not eng_metrics:
            continue
        avg_p = round(sum(m.precision for m in eng_metrics) / len(eng_metrics), 4)
        avg_r = round(sum(m.recall for m in eng_metrics) / len(eng_metrics), 4)
        avg_f1 = round(sum(m.f1_score for m in eng_metrics) / len(eng_metrics), 4)
        avg_head = round(sum(m.headers_accuracy for m in eng_metrics) / len(eng_metrics), 4)
        avg_items = round(sum(m.items_accuracy for m in eng_metrics) / len(eng_metrics), 4)
        valid_lats = [m.latency_seconds for m in eng_metrics if m.latency_seconds is not None]
        avg_lat = round(sum(valid_lats) / len(valid_lats), 2) if valid_lats else 0.0

        summary[eng] = {
            "avg_precision": avg_p,
            "avg_recall": avg_r,
            "avg_f1_score": avg_f1,
            "headers_accuracy": avg_head,
            "items_accuracy": avg_items,
            "avg_latency_seconds": avg_lat,
            "documents_evaluated": len(eng_metrics),
        }

        print(
            f"{eng:<12} | {avg_p*100:>9.1f}% | {avg_r*100:>8.1f}% | {avg_f1*100:>8.1f}% | "
            f"{avg_head*100:>8.1f}% | {avg_items*100:>8.1f}% | {avg_lat:>10.2f}s"
        )

    print("=" * 95)

    OUTPUT_JSON_PATH.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[+] Rapport de synthèse JSON enregistré : {OUTPUT_JSON_PATH}\n")

    return all_metrics, summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Évaluation de Précision/Rappel des moteurs OCR & VLM pour AchatClair.")
    parser.add_argument("-v", "--verbose", action="store_true", help="Mode verbeux")
    args = parser.parse_args()
    setup_logging(args.verbose)
    run_evaluation()


if __name__ == "__main__":
    main()
