"""
=============================================================================
AchatClair - Comparaison des 2 Schémas PostgreSQL : BENCH vs PROD
=============================================================================
Mission : Comparer les données réelles de vérité terrain (schéma `bench`)
          avec les données extraites et calculées par le pipeline d'ingestion
          et le moteur de rapprochement (schéma `prod`).

Les 4 niveaux de comparaison :
  1. Dossiers (`bench.dossier_verite` vs `prod.dossier_achat` / `prod.rapprochement_execution`)
     -> Exactitude du statut global (`aucun_ecart_detecte`, `ecart_detecte`, etc.)
  2. Pièces & En-têtes (`bench.piece_verite` vs `prod.document`)
     -> Précision / Rappel / F1 sur type, numéro, date, références, totaux HT/TVA/TTC
     -> Ventilation par moteur d'extraction et par niveau de dégradation
  3. Lignes d'articles (`bench.ligne_verite` vs `prod.ligne_document`)
     -> Précision / Rappel / F1 sur référence, désignation, quantités, prix, montants
  4. Alertes métier R01-R07 (`bench.alerte_attendue` vs `prod.alerte_controle`)
     -> Précision / Rappel / F1 des alertes de bout en bout + exactitude des deltas

Livrables générés à la racine (ou dans `--output-dir`) :
  - benchmark_db_summary.json   : Synthèse globale JSON
  - benchmark_db_dossiers.csv   : Comparaison dossier par dossier
  - benchmark_db_fields.csv     : Précision / Rappel / F1 par champ (en-têtes & lignes)
  - benchmark_db_alerts.csv     : Précision / Rappel / F1 par règle (R01..R07, F06)

Usage :
  python scripts/compare_bench_prod.py
  python scripts/compare_bench_prod.py --split dev
  python scripts/compare_bench_prod.py --output-dir scripts/results
=============================================================================
"""

from __future__ import annotations

import argparse
import csv
import difflib
import json
import os
import re
import sys
import unicodedata
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    from scripts.db import connect_database
except ImportError:
    from db import connect_database


# =============================================================================
# UTILITAIRES DE NORMALISATION ET CHARGEMENT .ENV
# =============================================================================
def load_dotenv_if_needed() -> None:
    """Charge .env à la racine du projet si DATABASE_URL n'est pas déjà défini."""
    if os.getenv("DATABASE_URL"):
        return
    env_path = PROJECT_ROOT / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def norm_text(value: Any) -> str:
    """Normalise une chaîne (minuscules, sans accents, espaces simples)."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKD", str(value).strip())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"\s+", " ", text.lower())
    return text.strip()


def norm_code(value: Any) -> str:
    """Normalise un identifiant (numéro de pièce, référence commande/produit)."""
    if value is None:
        return ""
    return re.sub(r"[\s\-_/]+", "", norm_text(value))


def to_decimal(value: Any) -> Optional[Decimal]:
    if value is None or value == "":
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value).replace(" ", "").replace(",", "."))
    except (InvalidOperation, ValueError):
        return None


def match_decimal(pred: Any, gold: Any, tol: Decimal = Decimal("0.01")) -> bool:
    dp, dg = to_decimal(pred), to_decimal(gold)
    if dp is None or dg is None:
        return False
    return abs(dp - dg) <= tol


def match_date(pred: Any, gold: Any) -> bool:
    if pred is None or gold is None:
        return False
    if isinstance(pred, datetime):
        pred = pred.date()
    if isinstance(gold, datetime):
        gold = gold.date()
    if isinstance(pred, date) and isinstance(gold, date):
        return pred == gold
    return str(pred)[:10] == str(gold)[:10]


def match_designation(pred: Any, gold: Any, threshold: float = 0.85) -> bool:
    np, ng = norm_text(pred), norm_text(gold)
    if not np or not ng:
        return False
    if np == ng or ng in np or np in ng:
        return True
    return difflib.SequenceMatcher(None, np, ng).ratio() >= threshold


# =============================================================================
# COMPTEURS PRÉCISION / RAPPEL / F1
# =============================================================================
@dataclass
class ScoreCounter:
    tp: int = 0  # Extrait et exact
    fp: int = 0  # Extrait mais faux ou halluciné (absent de bench)
    fn: int = 0  # Présent dans bench mais manqué/NULL dans prod
    tn: int = 0  # Absent dans bench et absent dans prod

    def record(self, is_match_fn, pred: Any, gold: Any) -> str:
        """Compare une valeur prod (pred) contre bench (gold) et met à jour TP/FP/FN/TN."""
        p_empty = pred is None or (isinstance(pred, str) and pred.strip() == "")
        g_empty = gold is None or (isinstance(gold, str) and gold.strip() == "")

        if g_empty and p_empty:
            self.tn += 1
            return "TN"
        if g_empty and not p_empty:
            self.fp += 1
            return "FP_HALLUC"
        if not g_empty and p_empty:
            self.fn += 1
            return "FN_MISSING"
        if is_match_fn(pred, gold):
            self.tp += 1
            return "TP"
        self.fp += 1
        self.fn += 1
        return "FP_MISMATCH"

    @property
    def precision(self) -> float:
        denom = self.tp + self.fp
        return round(self.tp / denom, 4) if denom > 0 else 0.0

    @property
    def recall(self) -> float:
        denom = self.tp + self.fn
        return round(self.tp / denom, 4) if denom > 0 else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return round(2 * p * r / (p + r), 4) if (p + r) > 0 else 0.0


# =============================================================================
# REQUÊTES D'EXTRACTION DEPUIS BENCH ET PROD
# =============================================================================
def fetch_bench_dossiers(cursor, split_filter: Optional[str] = None) -> List[Dict[str, Any]]:
    query = """
        SELECT id, reference_dossier, scenario, split, statut_attendu, politique_retenue
        FROM bench.dossier_verite
    """
    params: Tuple[Any, ...] = ()
    if split_filter:
        query += " WHERE split = %s"
        params = (split_filter,)
    query += " ORDER BY reference_dossier"
    cursor.execute(query, params)
    cols = [desc[0] for desc in cursor.description]
    return [dict(zip(cols, row)) for row in cursor.fetchall()]


def fetch_prod_dossiers(cursor) -> Dict[str, Dict[str, Any]]:
    """Charge l'état prod de chaque dossier avec sa dernière exécution de rapprochement."""
    cursor.execute("""
        SELECT
            d.id AS dossier_id,
            d.reference_dossier,
            d.statut_global,
            e.id AS last_execution_id,
            e.statut_resultat AS last_exec_statut,
            e.delta_total_ttc,
            e.nb_alertes
        FROM prod.dossier_achat d
        LEFT JOIN LATERAL (
            SELECT id, statut_resultat, delta_total_ttc, nb_alertes
            FROM prod.rapprochement_execution
            WHERE dossier_id = d.id
            ORDER BY date_execution DESC
            LIMIT 1
        ) e ON TRUE
    """)
    cols = [desc[0] for desc in cursor.description]
    return {row[1]: dict(zip(cols, row)) for row in cursor.fetchall()}


def fetch_bench_pieces(cursor, verite_id: str) -> Dict[str, Dict[str, Any]]:
    cursor.execute("""
        SELECT id, fichier, type_document, numero_attendu, date_attendue,
               reference_commande_attendue, reference_bl_attendue,
               niveau_degradation, template,
               total_ht_attendu, total_tva_attendu, total_ttc_attendu
        FROM bench.piece_verite
        WHERE verite_id = %s
        ORDER BY fichier
    """, (verite_id,))
    cols = [desc[0] for desc in cursor.description]
    return {row[1]: dict(zip(cols, row)) for row in cursor.fetchall()}


def fetch_prod_pieces(cursor, dossier_id: str) -> Dict[str, Dict[str, Any]]:
    cursor.execute("""
        SELECT id, fichier_nom, type_document, numero_piece, date_piece,
               reference_commande, reference_bl, statut_traitement,
               total_ht, total_tva, total_ttc, moteur_extraction
        FROM prod.document
        WHERE dossier_id = %s
        ORDER BY fichier_nom
    """, (dossier_id,))
    cols = [desc[0] for desc in cursor.description]
    return {row[1]: dict(zip(cols, row)) for row in cursor.fetchall()}


def fetch_bench_lignes(cursor, piece_id: str) -> List[Dict[str, Any]]:
    cursor.execute("""
        SELECT numero_ligne, reference_produit, designation_attendue, unite_attendue,
               quantite_commandee_attendue, quantite_facturee_attendue,
               quantite_recue_attendue, quantite_acceptee_attendue,
               restant_a_livrer_attendu, prix_unitaire_ht_attendu,
               taux_tva_attendu, montant_ligne_ht_attendu
        FROM bench.ligne_verite
        WHERE piece_id = %s
        ORDER BY COALESCE(numero_ligne, 9999), reference_produit
    """, (piece_id,))
    cols = [desc[0] for desc in cursor.description]
    return [dict(zip(cols, row)) for row in cursor.fetchall()]


def fetch_prod_lignes(cursor, document_id: str) -> List[Dict[str, Any]]:
    cursor.execute("""
        SELECT numero_ligne, reference_produit, designation, unite,
               quantite_commandee, quantite_facturee,
               quantite_recue, quantite_acceptee,
               restant_a_livrer, prix_unitaire_ht,
               taux_tva, montant_ligne_ht
        FROM prod.ligne_document
        WHERE document_id = %s
        ORDER BY COALESCE(numero_ligne, 9999), reference_produit
    """, (document_id,))
    cols = [desc[0] for desc in cursor.description]
    return [dict(zip(cols, row)) for row in cursor.fetchall()]


def fetch_bench_alertes(cursor, verite_id: str) -> List[Dict[str, Any]]:
    cursor.execute("""
        SELECT code_regle, ligne_ref, delta_attendu, unite_attendue
        FROM bench.alerte_attendue
        WHERE verite_id = %s
    """, (verite_id,))
    cols = [desc[0] for desc in cursor.description]
    return [dict(zip(cols, row)) for row in cursor.fetchall()]


def fetch_prod_alertes(cursor, execution_id: Optional[str]) -> List[Dict[str, Any]]:
    if not execution_id:
        return []
    cursor.execute("""
        SELECT DISTINCT
            a.id,
            a.code_regle,
            a.ecart_valeur,
            a.unite_ecart,
            l.reference_produit AS ligne_ref
        FROM prod.alerte_controle a
        LEFT JOIN prod.alerte_ligne al ON al.alerte_id = a.id
        LEFT JOIN prod.ligne_document l ON l.id = al.ligne_document_id
        WHERE a.execution_id = %s
    """, (execution_id,))
    cols = [desc[0] for desc in cursor.description]
    # Dédoublonner par (alerte_id, code_regle) en gardant ligne_ref si présente
    by_alert: Dict[str, Dict[str, Any]] = {}
    for row in cursor.fetchall():
        rec = dict(zip(cols, row))
        aid = str(rec["id"])
        if aid not in by_alert or (by_alert[aid]["ligne_ref"] is None and rec["ligne_ref"] is not None):
            by_alert[aid] = rec
    return list(by_alert.values())


# =============================================================================
# APPARIEMENT DES LIGNES ET DES ALERTES
# =============================================================================
def match_lines(
    bench_lines: List[Dict[str, Any]],
    prod_lines: List[Dict[str, Any]],
) -> Tuple[List[Tuple[Dict[str, Any], Optional[Dict[str, Any]]]], List[Dict[str, Any]]]:
    """Apparie chaque ligne bench à sa meilleure ligne prod (par ref produit, puis numéro, puis désignation)."""
    used_prod_idx = set()
    pairs: List[Tuple[Dict[str, Any], Optional[Dict[str, Any]]]] = []

    for b in bench_lines:
        b_ref = norm_code(b.get("reference_produit"))
        b_num = b.get("numero_ligne")
        b_des = b.get("designation_attendue")
        matched_idx: Optional[int] = None

        # 1. Par référence produit exacte
        if b_ref:
            for idx, p in enumerate(prod_lines):
                if idx in used_prod_idx:
                    continue
                if norm_code(p.get("reference_produit")) == b_ref:
                    matched_idx = idx
                    break

        # 2. Sinon par désignation similaire
        if matched_idx is None:
            for idx, p in enumerate(prod_lines):
                if idx in used_prod_idx:
                    continue
                if match_designation(p.get("designation"), b_des):
                    matched_idx = idx
                    break

        # 3. Sinon par numéro de ligne
        if matched_idx is None and b_num is not None:
            for idx, p in enumerate(prod_lines):
                if idx in used_prod_idx:
                    continue
                if p.get("numero_ligne") == b_num:
                    matched_idx = idx
                    break

        if matched_idx is not None:
            used_prod_idx.add(matched_idx)
            pairs.append((b, prod_lines[matched_idx]))
        else:
            pairs.append((b, None))

    extra_prod = [p for idx, p in enumerate(prod_lines) if idx not in used_prod_idx]
    return pairs, extra_prod


def evaluate_alerts_for_dossier(
    bench_alerts: List[Dict[str, Any]],
    prod_alerts: List[Dict[str, Any]],
    rule_counters: Dict[str, ScoreCounter],
    global_alert_counter: ScoreCounter,
) -> Tuple[int, int, int]:
    """Compare les alertes attendues (`bench`) aux alertes générées (`prod`). Retourne (tp, fp, fn)."""
    used_prod = set()
    tp = 0
    fn = 0

    for ba in bench_alerts:
        code = ba["code_regle"]
        b_ref = norm_code(ba.get("ligne_ref"))
        found_idx: Optional[int] = None

        # 1. Correspondance exacte (code_regle + ligne_ref)
        for idx, pa in enumerate(prod_alerts):
            if idx in used_prod:
                continue
            if pa["code_regle"] != code:
                continue
            p_ref = norm_code(pa.get("ligne_ref"))
            if b_ref and p_ref == b_ref:
                found_idx = idx
                break

        # 2. Sinon correspondance sur code_regle seul (si ligne_ref absent ou non rattaché)
        if found_idx is None:
            for idx, pa in enumerate(prod_alerts):
                if idx in used_prod:
                    continue
                if pa["code_regle"] == code and (not b_ref or not norm_code(pa.get("ligne_ref"))):
                    found_idx = idx
                    break

        if found_idx is not None:
            used_prod.add(found_idx)
            tp += 1
            rule_counters[code].tp += 1
            global_alert_counter.tp += 1
        else:
            fn += 1
            rule_counters[code].fn += 1
            global_alert_counter.fn += 1

    fp = 0
    for idx, pa in enumerate(prod_alerts):
        if idx not in used_prod:
            fp += 1
            code = pa["code_regle"]
            rule_counters[code].fp += 1
            global_alert_counter.fp += 1

    return tp, fp, fn


# =============================================================================
# PIPELINE PRINCIPAL DE COMPARAISON BENCH vs PROD
# =============================================================================
def compare_databases(split_filter: Optional[str], output_dir: Path) -> Dict[str, Any]:
    load_dotenv_if_needed()
    connection = connect_database()

    field_counters: Dict[str, ScoreCounter] = defaultdict(ScoreCounter)
    degradation_counters: Dict[str, ScoreCounter] = defaultdict(ScoreCounter)
    engine_counters: Dict[str, ScoreCounter] = defaultdict(ScoreCounter)
    rule_counters: Dict[str, ScoreCounter] = defaultdict(ScoreCounter)
    global_alert_counter = ScoreCounter()

    dossier_rows: List[Dict[str, Any]] = []
    status_matches = 0
    status_evaluated = 0
    ingested_dossiers = 0

    try:
        with connection.cursor() as cursor:
            bench_dossiers = fetch_bench_dossiers(cursor, split_filter=split_filter)
            prod_dossiers = fetch_prod_dossiers(cursor)

            if not bench_dossiers:
                print("[!] Aucun dossier trouvé dans `bench.dossier_verite`.")
                print("    Exécutez d'abord `load_bench.py` pour charger la vérité terrain.")
                return {}

            for bd in bench_dossiers:
                ref = bd["reference_dossier"]
                pd_rec = prod_dossiers.get(ref)
                b_pieces = fetch_bench_pieces(cursor, str(bd["id"]))
                b_alerts = fetch_bench_alertes(cursor, str(bd["id"]))

                if not pd_rec:
                    dossier_rows.append({
                        "reference_dossier": ref,
                        "split": bd["split"],
                        "scenario": bd["scenario"],
                        "ingere_dans_prod": False,
                        "statut_attendu": bd["statut_attendu"],
                        "statut_prod": "NON_INGERE",
                        "statut_exact": False,
                        "pieces_bench": len(b_pieces),
                        "pieces_prod": 0,
                        "alertes_bench": len(b_alerts),
                        "alertes_prod": 0,
                        "alertes_tp": 0,
                        "alertes_fp": 0,
                        "alertes_fn": len(b_alerts),
                    })
                    continue

                p_pieces = fetch_prod_pieces(cursor, str(pd_rec["dossier_id"]))
                p_alerts = fetch_prod_alertes(cursor, pd_rec.get("last_execution_id"))

                has_extracted_docs = any(
                    doc.get("statut_traitement") in ("extrait", "a_relire")
                    for doc in p_pieces.values()
                )
                if has_extracted_docs or p_pieces:
                    ingested_dossiers += 1

                # 1. Comparaison du statut global du dossier
                prod_status = pd_rec.get("last_exec_statut") or pd_rec.get("statut_global")
                status_ok = (prod_status == bd["statut_attendu"])
                if pd_rec.get("last_execution_id") is not None:
                    status_evaluated += 1
                    if status_ok:
                        status_matches += 1

                # 2. Comparaison des pièces et de leurs lignes
                for fname, bp in b_pieces.items():
                    pp = p_pieces.get(fname)
                    deg = bp.get("niveau_degradation") or "non_specifie"
                    eng = (pp.get("moteur_extraction") if pp else None) or "inconnu"

                    header_checks = [
                        ("piece.type_document", lambda a, b: norm_text(a) == norm_text(b), pp.get("type_document") if pp else None, bp.get("type_document")),
                        ("piece.numero", lambda a, b: norm_code(a) == norm_code(b), pp.get("numero_piece") if pp else None, bp.get("numero_attendu")),
                        ("piece.date", match_date, pp.get("date_piece") if pp else None, bp.get("date_attendue")),
                        ("piece.reference_commande", lambda a, b: norm_code(a) == norm_code(b), pp.get("reference_commande") if pp else None, bp.get("reference_commande_attendue")),
                        ("piece.reference_bl", lambda a, b: norm_code(a) == norm_code(b), pp.get("reference_bl") if pp else None, bp.get("reference_bl_attendue")),
                        ("piece.total_ht", match_decimal, pp.get("total_ht") if pp else None, bp.get("total_ht_attendu")),
                        ("piece.total_tva", match_decimal, pp.get("total_tva") if pp else None, bp.get("total_tva_attendu")),
                        ("piece.total_ttc", match_decimal, pp.get("total_ttc") if pp else None, bp.get("total_ttc_attendu")),
                    ]
                    for field_name, cmp_fn, p_val, g_val in header_checks:
                        field_counters[field_name].record(cmp_fn, p_val, g_val)
                        degradation_counters[deg].record(cmp_fn, p_val, g_val)
                        if pp:
                            engine_counters[eng].record(cmp_fn, p_val, g_val)

                    # 3. Comparaison des lignes
                    b_lignes = fetch_bench_lignes(cursor, str(bp["id"]))
                    p_lignes = fetch_prod_lignes(cursor, str(pp["id"])) if pp else []
                    pairs, extra_prod = match_lines(b_lignes, p_lignes)

                    for bl, pl in pairs:
                        line_checks = [
                            ("ligne.reference_produit", lambda a, b: norm_code(a) == norm_code(b), pl.get("reference_produit") if pl else None, bl.get("reference_produit")),
                            ("ligne.designation", match_designation, pl.get("designation") if pl else None, bl.get("designation_attendue")),
                            ("ligne.quantite_commandee", match_decimal, pl.get("quantite_commandee") if pl else None, bl.get("quantite_commandee_attendue")),
                            ("ligne.quantite_facturee", match_decimal, pl.get("quantite_facturee") if pl else None, bl.get("quantite_facturee_attendue")),
                            ("ligne.quantite_recue", match_decimal, pl.get("quantite_recue") if pl else None, bl.get("quantite_recue_attendue")),
                            ("ligne.quantite_acceptee", match_decimal, pl.get("quantite_acceptee") if pl else None, bl.get("quantite_acceptee_attendue")),
                            ("ligne.prix_unitaire_ht", match_decimal, pl.get("prix_unitaire_ht") if pl else None, bl.get("prix_unitaire_ht_attendu")),
                            ("ligne.taux_tva", match_decimal, pl.get("taux_tva") if pl else None, bl.get("taux_tva_attendu")),
                            ("ligne.montant_ligne_ht", match_decimal, pl.get("montant_ligne_ht") if pl else None, bl.get("montant_ligne_ht_attendu")),
                        ]
                        for field_name, cmp_fn, p_val, g_val in line_checks:
                            field_counters[field_name].record(cmp_fn, p_val, g_val)
                            degradation_counters[deg].record(cmp_fn, p_val, g_val)
                            if pp:
                                engine_counters[eng].record(cmp_fn, p_val, g_val)

                    # Lignes supplémentaires inventées dans prod (FP)
                    for extra in extra_prod:
                        field_counters["ligne.designation"].fp += 1
                        if pp:
                            engine_counters[eng].fp += 1

                # 4. Comparaison des alertes
                a_tp, a_fp, a_fn = evaluate_alerts_for_dossier(
                    b_alerts, p_alerts, rule_counters, global_alert_counter
                )

                dossier_rows.append({
                    "reference_dossier": ref,
                    "split": bd["split"],
                    "scenario": bd["scenario"],
                    "ingere_dans_prod": bool(p_pieces),
                    "statut_attendu": bd["statut_attendu"],
                    "statut_prod": prod_status,
                    "statut_exact": status_ok,
                    "pieces_bench": len(b_pieces),
                    "pieces_prod": len(p_pieces),
                    "alertes_bench": len(b_alerts),
                    "alertes_prod": len(p_alerts),
                    "alertes_tp": a_tp,
                    "alertes_fp": a_fp,
                    "alertes_fn": a_fn,
                })

    finally:
        connection.close()

    # =========================================================================
    # EXPORT DES RÉSULTATS CSV & JSON
    # =========================================================================
    output_dir.mkdir(parents=True, exist_ok=True)

    dossiers_csv = output_dir / "benchmark_db_dossiers.csv"
    if dossier_rows:
        with dossiers_csv.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(dossier_rows[0].keys()))
            writer.writeheader()
            writer.writerows(dossier_rows)

    fields_csv = output_dir / "benchmark_db_fields.csv"
    with fields_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f, fieldnames=["champ", "tp", "fp", "fn", "tn", "precision", "recall", "f1_score"]
        )
        writer.writeheader()
        for field_name, cnt in sorted(field_counters.items()):
            writer.writerow({
                "champ": field_name,
                "tp": cnt.tp, "fp": cnt.fp, "fn": cnt.fn, "tn": cnt.tn,
                "precision": cnt.precision, "recall": cnt.recall, "f1_score": cnt.f1,
            })

    alerts_csv = output_dir / "benchmark_db_alerts.csv"
    with alerts_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f, fieldnames=["code_regle", "tp", "fp", "fn", "precision", "recall", "f1_score"]
        )
        writer.writeheader()
        for code, cnt in sorted(rule_counters.items()):
            writer.writerow({
                "code_regle": code,
                "tp": cnt.tp, "fp": cnt.fp, "fn": cnt.fn,
                "precision": cnt.precision, "recall": cnt.recall, "f1_score": cnt.f1,
            })

    summary = {
        "split_filter": split_filter or "all",
        "dossiers_bench": len(dossier_rows),
        "dossiers_ingeres_prod": ingested_dossiers,
        "status_accuracy": round(status_matches / status_evaluated, 4) if status_evaluated > 0 else 0.0,
        "status_matches": status_matches,
        "status_evaluated": status_evaluated,
        "alerts_global": {
            "tp": global_alert_counter.tp,
            "fp": global_alert_counter.fp,
            "fn": global_alert_counter.fn,
            "precision": global_alert_counter.precision,
            "recall": global_alert_counter.recall,
            "f1_score": global_alert_counter.f1,
        },
        "by_degradation": {
            k: {"precision": v.precision, "recall": v.recall, "f1": v.f1, "tp": v.tp, "fp": v.fp, "fn": v.fn}
            for k, v in sorted(degradation_counters.items())
        },
        "by_engine": {
            k: {"precision": v.precision, "recall": v.recall, "f1": v.f1, "tp": v.tp, "fp": v.fp, "fn": v.fn}
            for k, v in sorted(engine_counters.items())
        },
    }

    summary_json = output_dir / "benchmark_db_summary.json"
    summary_json.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    # =========================================================================
    # AFFICHAGE SYNTHÉTIQUE CONSOLE
    # =========================================================================
    print("\n" + "=" * 88)
    print("COMPARAISON POSTGRESQL : BENCH (VÉRITÉ TERRAIN) vs PROD (INGESTION + RÈGLES)")
    print("=" * 88)
    print(f"Dossiers dans bench : {len(dossier_rows)} | Ingérés dans prod : {ingested_dossiers}")
    print(f"Exactitude du statut global : {status_matches}/{status_evaluated} ({summary['status_accuracy']*100:.1f}%)")
    print(
        f"Alertes de bout en bout     : P={global_alert_counter.precision*100:.1f}% | "
        f"R={global_alert_counter.recall*100:.1f}% | F1={global_alert_counter.f1*100:.1f}% "
        f"(TP={global_alert_counter.tp}, FP={global_alert_counter.fp}, FN={global_alert_counter.fn})"
    )

    print("\n--- Précision / Rappel par Champ (bench vs prod) ---")
    print(f"{'Champ':<28} | {'TP':>4} | {'FP':>4} | {'FN':>4} | {'Précision':>9} | {'Rappel':>8} | {'F1':>8}")
    print("-" * 80)
    for field_name, cnt in sorted(field_counters.items()):
        print(
            f"{field_name:<28} | {cnt.tp:>4} | {cnt.fp:>4} | {cnt.fn:>4} | "
            f"{cnt.precision*100:>8.1f}% | {cnt.recall*100:>7.1f}% | {cnt.f1*100:>7.1f}%"
        )

    if rule_counters:
        print("\n--- Précision / Rappel par Règle Métier (Alertes) ---")
        print(f"{'Règle':<10} | {'TP':>4} | {'FP':>4} | {'FN':>4} | {'Précision':>9} | {'Rappel':>8} | {'F1':>8}")
        print("-" * 65)
        for code, cnt in sorted(rule_counters.items()):
            print(
                f"{code:<10} | {cnt.tp:>4} | {cnt.fp:>4} | {cnt.fn:>4} | "
                f"{cnt.precision*100:>8.1f}% | {cnt.recall*100:>7.1f}% | {cnt.f1*100:>7.1f}%"
            )

    print("\n[+] Fichiers générés :")
    print(f"    - {dossiers_csv}")
    print(f"    - {fields_csv}")
    print(f"    - {alerts_csv}")
    print(f"    - {summary_json}")
    print("=" * 88 + "\n")

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compare les schémas PostgreSQL `bench` (vérité terrain) et `prod` (ingestion)."
    )
    parser.add_argument(
        "--split",
        choices=["dev", "eval_final"],
        default=None,
        help="Filtrer sur un split spécifique (dev ou eval_final).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT,
        help="Répertoire où écrire les CSV et le JSON de synthèse (défaut: racine du projet).",
    )
    args = parser.parse_args()
    compare_databases(split_filter=args.split, output_dir=args.output_dir)


if __name__ == "__main__":
    main()
