"""Load corpus ground truth into bench without copying reference answers into prod."""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from achatclair.models import DocumentType, DossierAchat

try:
    from .db import connect_database, jsonb, parse_iso_date
except ImportError:
    from scripts.db import connect_database, jsonb, parse_iso_date


def _optional_decimal(value) -> Optional[Decimal]:
    """Store numeric deltas as numbers; descriptive deltas remain in the alert note."""
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def load_case(connection, truth_path: Path) -> bool:
    """Replace one benchmark case atomically; return False until prod has that case."""
    raw = json.loads(truth_path.read_text(encoding="utf-8"))
    dossier = DossierAchat.model_validate(raw)

    with connection:
        with connection.cursor() as cursor:
            # Ensure parent prod.dossier_achat exists to satisfy foreign key
            cursor.execute(
                """INSERT INTO prod.dossier_achat (reference_dossier, statut_global)
                   VALUES (%s, 'extraction_a_verifier')
                   ON CONFLICT (reference_dossier) DO NOTHING""",
                (dossier.case_id,),
            )

            cursor.execute(
                """INSERT INTO bench.dossier_verite
                   (reference_dossier, scenario, split, statut_attendu, politique_retenue, seed)
                   VALUES (%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (reference_dossier) DO UPDATE SET
                       scenario=EXCLUDED.scenario, split=EXCLUDED.split,
                       statut_attendu=EXCLUDED.statut_attendu,
                       politique_retenue=EXCLUDED.politique_retenue, seed=EXCLUDED.seed
                   RETURNING id""",
                (
                    dossier.case_id,
                    dossier.scenario or "unspecified",
                    dossier.split or "dev",
                    dossier.expected_status.value,
                    "A_priorite_terrain",
                    dossier.seed,
                ),
            )
            truth_id = cursor.fetchone()[0]
            # Delete children first so rerunning this loader replaces, rather than duplicates, truth rows.
            cursor.execute("DELETE FROM bench.alerte_attendue WHERE verite_id=%s", (truth_id,))
            cursor.execute("DELETE FROM bench.piece_verite WHERE verite_id=%s", (truth_id,))

            raw_docs = raw.get("documents", [])
            piece_ids: dict[str, str] = {}
            filenames: dict[str, str] = {}
            for position, document in enumerate(dossier.documents):
                raw_document = raw_docs[position] if position < len(raw_docs) else {}
                if document.type_document is None or not document.file:
                    raise ValueError(f"Ground-truth document in {truth_path} is missing type or filename.")
                expected_date = parse_iso_date(document.date)
                if not document.numero or expected_date is None:
                    raise ValueError(
                        f"Ground truth for {document.file!r} must include its expected number and date."
                    )
                filename = Path(document.file).name
                version = raw_document.get("version")
                allowed_versions = {"original", "scan_light", "scan_medium", "photo_hard", "mixed", "original_docx"}
                if version not in allowed_versions:
                    version = None
                totals = document.totaux
                cursor.execute(
                    """INSERT INTO bench.piece_verite
                       (verite_id, fichier, type_document, numero_attendu, date_attendue,
                        reference_commande_attendue, reference_bl_attendue, niveau_degradation,
                        template, total_ht_attendu, total_tva_attendu, total_ttc_attendu)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       RETURNING id""",
                    (
                        truth_id, filename, document.type_document.value, document.numero,
                        expected_date, document.reference_commande, document.reference_bl,
                        version, document.template,
                        totals.total_ht if totals else None,
                        totals.total_tva if totals else None,
                        totals.total_ttc if totals else None,
                    ),
                )
                piece_id = cursor.fetchone()[0]
                piece_ids[document.document_id] = str(piece_id)
                filenames[document.document_id] = filename

                for line_number, line in enumerate(document.lignes, start=1):
                    ordered = line.quantite_commandee
                    invoiced = None
                    received = line.quantite_recue
                    if document.type_document == DocumentType.BON_COMMANDE and ordered is None:
                        ordered = line.quantite
                    elif document.type_document == DocumentType.FACTURE:
                        invoiced = line.quantite
                    elif document.type_document == DocumentType.BON_RECEPTION and received is None:
                        received = line.quantite
                    cursor.execute(
                        """INSERT INTO bench.ligne_verite
                           (piece_id, numero_ligne, reference_produit, designation_attendue, unite_attendue,
                            quantite_commandee_attendue, quantite_facturee_attendue, quantite_recue_attendue,
                            quantite_acceptee_attendue, restant_a_livrer_attendu, prix_unitaire_ht_attendu,
                            taux_tva_attendu, montant_ligne_ht_attendu, page_attendue)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (
                            piece_id, line.numero_ligne or line_number, line.reference_produit,
                            line.designation, line.unite, ordered, invoiced, received,
                            line.quantite_acceptee, line.restant_a_livrer,
                            line.prix_unitaire_ht, line.taux_tva, line.montant_ligne_ht, line.page_source,
                        ),
                    )

            for trace_number, mark in enumerate(dossier.hand_traces, start=1):
                external_id = mark.get("document_id")
                piece_id = piece_ids.get(external_id)
                if piece_id is None:
                    continue
                cursor.execute(
                    """INSERT INTO bench.trace_verite
                       (piece_id, trace_id, type_trace, effet_attendu, champ_cible,
                        valeur_imprimee_attendue, valeur_manuscrite_attendue, texte_attendu,
                        page_attendue, bbox_attendue)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (
                        piece_id, mark.get("trace_id") or f"trace-{trace_number:03d}",
                        "tampon" if mark.get("type") == "stamp" else mark.get("type"),
                        mark.get("effect") or "none", mark.get("field"),
                        mark.get("old_value"), mark.get("new_value"), mark.get("text"),
                        mark.get("page", 1),
                        jsonb(mark.get("bbox_norm")) if mark.get("bbox_norm") is not None else None,
                    ),
                )

            for alert in dossier.expected_alerts:
                cursor.execute(
                    """INSERT INTO bench.alerte_attendue
                       (verite_id, code_regle, ligne_ref, delta_attendu, unite_attendue,
                        valeurs_attendues, documents_cibles, note_attendue)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (
                        truth_id, alert.rule, alert.line_ref, _optional_decimal(alert.delta),
                        alert.unit, jsonb(alert.values),
                        jsonb([filenames[item] for item in alert.documents if item in filenames]),
                        alert.note,
                    ),
                )
    return True


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Load expected answers into bench; production cases must be loaded first."
    )
    parser.add_argument(
        "--corpus-dir",
        type=Path,
        default=PROJECT_ROOT / "corpus_final" / "cases",
        help="Directory containing dossier-*/truth.json",
    )
    parser.add_argument("--case-id", help="Load one case only")
    parser.add_argument(
        "--split",
        choices=("dev", "eval_final", "all"),
        default="all",
        help="Benchmark split to load (default: all 30 dossiers)",
    )
    parser.add_argument(
        "--host",
        default="localhost",
        help="PostgreSQL host (default: localhost for local machine execution)",
    )
    args = parser.parse_args()

    # Configure DATABASE_URL dynamically for local execution
    import os
    db_user = os.getenv("POSTGRES_USER", "achatclair_user")
    db_pass = os.getenv("POSTGRES_PASSWORD", "achatclair_secret_pass")
    db_port = os.getenv("POSTGRES_PORT", "5432")
    db_name = os.getenv("POSTGRES_DB", "achatclair")
    os.environ["DATABASE_URL"] = f"postgresql://{db_user}:{db_pass}@{args.host}:{db_port}/{db_name}"

    candidates = [args.corpus_dir / args.case_id / "truth.json"] if args.case_id else sorted(args.corpus_dir.glob("dossier-*/truth.json"))
    connection = connect_database()
    loaded = skipped = 0
    try:
        for truth_path in candidates:
            if not truth_path.is_file():
                print(f"Missing truth file: {truth_path}")
                skipped += 1
                continue
            raw = json.loads(truth_path.read_text(encoding="utf-8"))
            split = raw.get("split", "dev")
            if args.split != "all" and split != args.split:
                continue
            if load_case(connection, truth_path):
                print(f"Loaded benchmark truth: {raw.get('case_id', truth_path.parent.name)}")
                loaded += 1
            else:
                print(f"Skipped until prod case exists: {raw.get('case_id', truth_path.parent.name)}")
                skipped += 1
    finally:
        connection.close()
    print(f"Benchmark cases loaded: {loaded}; skipped: {skipped}")


if __name__ == "__main__":
    main()
