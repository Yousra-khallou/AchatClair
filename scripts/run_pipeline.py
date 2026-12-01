"""Persist a normalized dossier, run deterministic checks, and save the audit result."""

from __future__ import annotations

import argparse
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from achatclair.models import (
    DocumentType,
    DossierAchat,
    ReconciliationResult,
    ReconciliationStatus,
)
from achatclair.reconciliation.engine import ReconciliationEngine

from .db import PROJECT_ROOT, connect_database, jsonb, persist_dossier


def _has_required_values(dossier: DossierAchat) -> bool:
    """Do not let the rule engine treat missing extracted numbers as real zeroes."""
    if any(document.type_document is None for document in dossier.documents):
        return False

    for document in dossier.documents:
        if document.type_document in (DocumentType.BON_COMMANDE, DocumentType.FACTURE):
            totals = document.totaux
            if totals is None or any(
                value is None for value in (totals.total_ht, totals.total_tva, totals.total_ttc)
            ):
                return False
            if not document.lignes:
                return False
            for line in document.lignes:
                # The current reconciliation engine reads these normalized field names.
                if document.type_document == DocumentType.BON_COMMANDE:
                    if line.quantite is None and line.quantite_commandee is not None:
                        line.quantite = line.quantite_commandee
                if line.quantite is None or line.prix_unitaire_ht is None or line.montant_ligne_ht is None:
                    return False
        elif document.type_document == DocumentType.BON_RECEPTION:
            if not document.lignes:
                return False
            # R02 compares billed quantity to the quantity accepted after inspection.
            if any(line.quantite_acceptee is None for line in document.lignes):
                return False
    return True


def _existing_invoice_registry(cursor, dossier: DossierAchat) -> tuple[set[str], set[str]]:
    """Find invoice-number and file-hash duplicates from other cases before this case is inserted."""
    cursor.execute(
        """SELECT COALESCE(e.ice, LOWER(TRIM(e.raison_sociale))), d.numero_piece, d.sha256
           FROM prod.document AS d
           JOIN prod.dossier_achat AS c ON c.id = d.dossier_id
           JOIN prod.entreprise AS e ON e.id = c.fournisseur_id
           WHERE d.type_document = 'facture'
             AND c.reference_dossier <> %s
           -- Previous filter, kept for reference: AND d.numero_piece IS NOT NULL
           -- English: do not exclude numberless invoices; their SHA-256 can still detect R06 duplicates.""",
        (dossier.case_id,),
    )
    rows = cursor.fetchall()
    number_keys = {f"{supplier}_{number}" for supplier, number, _ in rows if number}
    file_hashes = {file_hash.lower() for _, _, file_hash in rows if file_hash}
    return number_keys, file_hashes


def _numeric_delta(value: Any) -> Decimal | None:
    """Keep numeric alert deltas in NUMERIC and leave descriptive deltas in the message."""
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _result_to_database(cursor, dossier: DossierAchat, result: ReconciliationResult, ids: dict) -> str:
    """Write one immutable execution, its alerts, and their document/line links."""
    summary = result.summary
    cursor.execute(
        """INSERT INTO prod.rapprochement_execution
           (dossier_id, version_moteur, version_regles, politique_correction,
            statut_resultat, delta_total_ttc, nb_alertes)
           VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        (
            ids["dossier_id"], "1.0", "2026.11", "A_priorite_terrain",
            result.status.value,
            summary.delta_ttc if summary and summary.delta_ttc is not None else Decimal("0.00"),
            len(result.alerts),
        ),
    )
    execution_id = str(cursor.fetchone()[0])

    doc_by_external_id = {document.document_id: document for document in dossier.documents}
    line_id_by_reference: dict[tuple[str, str], str] = {}
    for document in dossier.documents:
        document_id = ids["document_ids"].get(document.document_id)
        if not document_id:
            continue
        for line in document.lignes:
            key = line.reference_produit or line.designation.strip().casefold()
            line_id = ids["line_ids"].get((document.document_id, key))
            if line_id:
                line_id_by_reference[(document.document_id, key)] = line_id

    for alert in result.alerts:
        cursor.execute(
            """INSERT INTO prod.alerte_controle
               (execution_id, code_regle, severite, message_anomalie, ecart_valeur,
                unite_ecart, valeurs_comparees, action_recommandee)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (
                execution_id, alert.rule, alert.severity.value, alert.note,
                _numeric_delta(alert.delta), alert.unit, jsonb(alert.values), alert.recommended_action,
            ),
        )
        alert_id = cursor.fetchone()[0]
        for external_document_id in alert.documents:
            document = doc_by_external_id.get(external_document_id)
            document_uuid = ids["document_ids"].get(external_document_id)
            if document is None or document_uuid is None or document.type_document is None:
                continue
            role = {
                DocumentType.BON_COMMANDE: "bc",
                DocumentType.BON_RECEPTION: "br",
                DocumentType.FACTURE: "facture",
            }[document.type_document]
            line_uuid = None
            if alert.line_ref:
                line_uuid = line_id_by_reference.get((external_document_id, alert.line_ref))
            cursor.execute(
                """INSERT INTO prod.alerte_ligne
                   (alerte_id, document_id, ligne_document_id, role)
                   VALUES (%s, %s, %s, %s)""",
                (alert_id, document_uuid, line_uuid, role),
            )

    cursor.execute(
        "UPDATE prod.dossier_achat SET statut_global=%s, updated_at=CURRENT_TIMESTAMP WHERE id=%s",
        (result.status.value, ids["dossier_id"]),
    )
    return execution_id


def run_pipeline(json_path: Path, source_root: Path) -> tuple[ReconciliationResult, str]:
    """Validate input, persist source data, run checks only with complete required values."""
    raw = json.loads(json_path.read_text(encoding="utf-8"))
    dossier = DossierAchat.model_validate(raw)
    connection = connect_database()
    try:
        with connection:
            with connection.cursor() as cursor:
                known_invoices, known_hashes = _existing_invoice_registry(cursor, dossier)
                ids = persist_dossier(cursor, dossier, raw, source_root)
                cursor.execute(
                    "SELECT fichier_nom, sha256 FROM prod.document WHERE dossier_id=%s AND type_document='facture'",
                    (ids["dossier_id"],),
                )
                hashes_by_filename = {filename: file_hash for filename, file_hash in cursor.fetchall()}
                hashes_by_document_id = {
                    document.document_id: hashes_by_filename.get(Path(document.file).name)
                    for document in dossier.documents
                    if document.type_document == DocumentType.FACTURE and document.file
                }
                if _has_required_values(dossier):
                    result = ReconciliationEngine().reconcile(
                        dossier,
                        known_invoices_registry=known_invoices,
                        known_invoice_hashes=known_hashes,
                        invoice_hashes=hashes_by_document_id,
                    )
                else:
                    # Missing or uncertain extraction values must trigger review, not fabricated comparisons.
                    result = ReconciliationResult(
                        case_id=dossier.case_id,
                        status=ReconciliationStatus.EXTRACTION_A_VERIFIER,
                        alerts=[],
                    )
                execution_id = _result_to_database(cursor, dossier, result, ids)
        return result, execution_id
    finally:
        connection.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Load a normalized dossier JSON, run deterministic reconciliation, and save its audit record."
    )
    parser.add_argument("json_file", type=Path, help="JSON matching the shared DossierAchat model")
    parser.add_argument(
        "--source-root",
        type=Path,
        default=PROJECT_ROOT,
        help="Root directory used to locate original source files",
    )
    args = parser.parse_args()

    result, execution_id = run_pipeline(args.json_file, args.source_root.resolve())
    print(f"Case: {result.case_id}")
    print(f"Status: {result.status.value}")
    print(f"Alerts: {len(result.alerts)}")
    print(f"Execution: {execution_id}")


if __name__ == "__main__":
    main()
