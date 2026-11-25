"""Shared PostgreSQL helpers for the AchatClair production and benchmark loaders."""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional

import psycopg2
from psycopg2.extras import Json

from achatclair.models import DocumentType, DossierAchat


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def connect_database():
    """Connect using the Compose DATABASE_URL so scripts share the app's settings."""
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is missing; load the project .env before running this script.")
    return psycopg2.connect(database_url)


def jsonb(value: Any) -> Json:
    """Serialize JSONB values consistently, including Decimal and Unicode text."""
    return Json(value, dumps=lambda item: json.dumps(item, ensure_ascii=False, default=str))


def parse_iso_date(value: Optional[str]) -> Optional[date]:
    """Convert the shared YYYY-MM-DD contract to PostgreSQL DATE without guessing formats."""
    if value is None or value == "":
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"Expected an ISO date (YYYY-MM-DD), received: {value!r}") from exc


def resolve_original_file(file_value: Optional[str], case_id: str, source_root: Path) -> Optional[Path]:
    """Find the local original when available; MinIO-only imports can provide sha256 instead."""
    if not file_value:
        return None

    requested = Path(file_value)
    candidates = [requested] if requested.is_absolute() else [
        source_root / case_id / requested,
        source_root / requested,
        PROJECT_ROOT / requested,
    ]
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved.is_file():
            return resolved
    return None


def sha256_file(path: Path) -> str:
    """Hash in chunks so large source documents do not need to fit in memory."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_sha256(value: str) -> str:
    """Reject malformed hashes before they reach the NOT NULL database column."""
    normalized = value.strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", normalized):
        raise ValueError(f"Invalid SHA-256 value: {value!r}")
    return normalized


def infer_source_format(document, source_path: Optional[Path]) -> Optional[str]:
    """Infer formats that are unambiguous; leave PDF scan status NULL unless explicitly supplied."""
    if document.source_format:
        return document.source_format
    suffix = (source_path.suffix if source_path else Path(document.file or "").suffix).lower()
    known_formats = {
        ".docx": "docx",
        ".jpg": "jpg",
        ".jpeg": "jpeg",
        ".png": "png",
    }
    if suffix in known_formats:
        return known_formats[suffix]
    # A PDF extension alone does not prove whether the page contains native text or a scan.
    return None


def _company_code(company, role: str) -> str:
    """Build a stable fallback key when a source document has no ICE identifier."""
    identity = company.name.strip().casefold().encode("utf-8")
    digest = hashlib.sha256(identity).hexdigest()[:20]
    return f"{role[:3].upper()}-{digest}"


def _merged_role(old_role: Optional[str], new_role: str) -> str:
    """Retain both roles when the same identified company is buyer and supplier."""
    if old_role in (None, new_role):
        return new_role
    return "les_deux"


def upsert_company(cursor, company, role: str) -> str:
    """Find a company by ICE or stable fallback key, then refresh its available details."""
    fallback_code = _company_code(company, role)
    if company.ice:
        cursor.execute(
            "SELECT id, ice, type_tiers FROM prod.entreprise WHERE ice = %s OR code_interne = %s FOR UPDATE",
            (company.ice, fallback_code),
        )
    else:
        cursor.execute(
            "SELECT id, ice, type_tiers FROM prod.entreprise WHERE code_interne = %s FOR UPDATE",
            (fallback_code,),
        )
    existing = cursor.fetchone()
    values = (
        company.name,
        company.ice,
        company.if_fiscal,
        company.rc,
        company.patente,
        company.cnss,
        company.rib,
        company.address,
        company.city,
        company.phone,
        company.email,
        company.capital,
    )

    if existing:
        company_id, existing_ice, old_role = existing
        if existing_ice and company.ice and existing_ice != company.ice:
            raise ValueError(f"Company identity conflict for {company.name!r}.")
        cursor.execute(
            """UPDATE prod.entreprise
               SET raison_sociale=%s, ice=COALESCE(%s, ice), if_fiscal=%s, rc=%s,
                   patente=%s, cnss=%s, rib=%s, adresse=%s, ville=%s,
                   telephone=%s, email=%s, capital=%s, type_tiers=%s
               WHERE id=%s RETURNING id""",
            (*values, _merged_role(old_role, role), company_id),
        )
        return str(cursor.fetchone()[0])

    cursor.execute(
        """INSERT INTO prod.entreprise
           (code_interne, raison_sociale, ice, if_fiscal, rc, patente, cnss, rib,
            adresse, ville, telephone, email, capital, type_tiers)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
           RETURNING id""",
        (fallback_code, *values, role),
    )
    return str(cursor.fetchone()[0])


def _line_key(line) -> str:
    return line.reference_produit or line.designation.strip().casefold()


def _bbox_json(line):
    """Store coordinates in the SQL contract order [x0, y0, x1, y1]."""
    if not line.provenance or not line.provenance.bbox:
        return None
    box = line.provenance.bbox
    return [box.xmin, box.ymin, box.xmax, box.ymax]


def _source_hash(document, source_path: Optional[Path]) -> str:
    computed = sha256_file(source_path) if source_path else None
    supplied = validate_sha256(document.sha256) if document.sha256 else None
    if computed and supplied and computed != supplied:
        raise ValueError(f"SHA-256 mismatch for source file {document.file!r}.")
    if computed or supplied:
        return computed or supplied
    raise FileNotFoundError(
        f"Cannot hash {document.file!r}; provide the original file under --source-root or a valid sha256 field."
    )


def _document_needs_review(document) -> bool:
    """Route uncertain or incomplete records to review instead of labeling them fully extracted."""
    if document.type_document is None or not document.numero or not document.date:
        return True
    if document.type_document in (DocumentType.BON_COMMANDE, DocumentType.FACTURE):
        totals = document.totaux
        if totals is None or any(
            value is None for value in (totals.total_ht, totals.total_tva, totals.total_ttc)
        ):
            return True
        if not document.lignes or any(
            line.quantite is None or line.prix_unitaire_ht is None or line.montant_ligne_ht is None
            for line in document.lignes
        ):
            return True
    if document.type_document == DocumentType.BON_RECEPTION:
        if not document.lignes or any(line.quantite_acceptee is None for line in document.lignes):
            return True
    return False


def persist_dossier(cursor, dossier: DossierAchat, raw_dossier: dict, source_root: Path):
    """Persist normalized production data once and return IDs needed by reconciliation alerts."""
    supplier_id = upsert_company(cursor, dossier.supplier, "fournisseur")
    buyer_id = upsert_company(cursor, dossier.buyer, "acheteur")
    cursor.execute(
        """INSERT INTO prod.dossier_achat
           (reference_dossier, fournisseur_id, acheteur_id, devise, statut_global)
           VALUES (%s, %s, %s, %s, 'extraction_a_verifier')
           ON CONFLICT (reference_dossier) DO UPDATE SET
               fournisseur_id=EXCLUDED.fournisseur_id,
               acheteur_id=EXCLUDED.acheteur_id,
               devise=EXCLUDED.devise,
               updated_at=CURRENT_TIMESTAMP
           RETURNING id""",
        (dossier.case_id, supplier_id, buyer_id, dossier.currency),
    )
    dossier_uuid = cursor.fetchone()[0]

    raw_documents = {
        item.get("document_id"): item
        for item in raw_dossier.get("documents", [])
        if isinstance(item, dict)
    }
    document_ids: dict[str, str] = {}
    line_ids: dict[tuple[str, str], str] = {}
    fresh_documents: set[str] = set()

    for document in dossier.documents:
        if not document.file:
            raise ValueError(f"Document {document.document_id!r} has no source filename.")
        source_path = resolve_original_file(document.file, dossier.case_id, source_root)
        file_hash = _source_hash(document, source_path)
        filename = Path(document.file).name
        raw_document = raw_documents.get(document.document_id, document.model_dump(mode="json"))

        cursor.execute(
            """SELECT id, sha256, json_brut_extraction
               FROM prod.document WHERE dossier_id=%s AND fichier_nom=%s FOR UPDATE""",
            (dossier_uuid, filename),
        )
        existing = cursor.fetchone()
        if existing:
            doc_uuid, old_hash, old_raw = existing
            if old_hash != file_hash or old_raw != raw_document:
                raise ValueError(
                    f"{filename!r} already exists with different source or extraction data. "
                    "Reprocessing needs an explicit versioned workflow; this loader will not overwrite history."
                )
        else:
            doc_date = parse_iso_date(document.date)
            source_format = infer_source_format(document, source_path)
            process_status = "a_relire" if _document_needs_review(document) else "extrait"
            totals = document.totaux
            cursor.execute(
                """INSERT INTO prod.document
                   (dossier_id, fichier_nom, type_document, numero_piece, date_piece,
                    reference_commande, reference_bl, sha256, source_format, s3_chemin,
                    statut_traitement, total_ht, total_tva, total_ttc,
                    moteur_extraction, version_moteur_extraction, json_brut_extraction, date_extraction)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   RETURNING id""",
                (
                    dossier_uuid,
                    filename,
                    document.type_document.value if document.type_document else None,
                    document.numero,
                    doc_date,
                    document.reference_commande,
                    document.reference_bl,
                    file_hash,
                    source_format,
                    document.s3_chemin,
                    process_status,
                    totals.total_ht if totals else None,
                    totals.total_tva if totals else None,
                    totals.total_ttc if totals else None,
                    document.moteur_extraction,
                    document.version_moteur_extraction,
                    jsonb(raw_document),
                    datetime.now(timezone.utc),
                ),
            )
            doc_uuid = cursor.fetchone()[0]
            fresh_documents.add(document.document_id)

            for position, line in enumerate(document.lignes, start=1):
                line_number = line.numero_ligne or position
                ordered = line.quantite_commandee
                invoiced = None
                received = line.quantite_recue
                if document.type_document == DocumentType.BON_COMMANDE and ordered is None:
                    ordered = line.quantite
                elif document.type_document == DocumentType.FACTURE:
                    invoiced = line.quantite
                elif document.type_document == DocumentType.BON_RECEPTION and received is None:
                    received = line.quantite
                confidence = line.provenance.confidence if line.provenance else None
                cursor.execute(
                    """INSERT INTO prod.ligne_document
                       (document_id, numero_ligne, reference_produit, designation, unite,
                        quantite_commandee, quantite_facturee, quantite_recue, quantite_acceptee,
                        restant_a_livrer, prix_unitaire_ht, remise_pct, taux_tva, montant_ligne_ht,
                        page_source, bbox_normalisee, score_confiance_ia)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       RETURNING id""",
                    (
                        doc_uuid, line_number, line.reference_produit, line.designation, line.unite,
                        ordered, invoiced, received, line.quantite_acceptee, line.restant_a_livrer,
                        line.prix_unitaire_ht, line.remise_pct, line.taux_tva, line.montant_ligne_ht,
                        line.page_source, jsonb(_bbox_json(line)) if _bbox_json(line) else None, confidence,
                    ),
                )
                line_uuid = str(cursor.fetchone()[0])
                line_ids[(document.document_id, _line_key(line))] = line_uuid

        document_ids[document.document_id] = str(doc_uuid)
        if existing:
            cursor.execute(
                """SELECT id, reference_produit, designation FROM prod.ligne_document
                   WHERE document_id=%s ORDER BY numero_ligne NULLS LAST""",
                (doc_uuid,),
            )
            for line_uuid, product_ref, description in cursor.fetchall():
                line_ids[(document.document_id, product_ref or (description or "").strip().casefold())] = str(line_uuid)

    _persist_traces(cursor, dossier, document_ids, fresh_documents)
    return {
        "dossier_id": str(dossier_uuid),
        "document_ids": document_ids,
        "line_ids": line_ids,
        "fresh_documents": fresh_documents,
    }


def _persist_traces(cursor, dossier: DossierAchat, document_ids: dict[str, str], fresh_documents: set[str]) -> None:
    """Store recognized handwritten marks while preserving their raw description in texte_lu."""
    allowed_types = {"signature", "tampon", "note", "correction", "date_fill", "checkbox"}
    allowed_effects = {
        "none", "occludes_value", "value_changed", "reserve_note",
        "proof_of_receipt", "no_proof_of_receipt", "injection_text",
    }
    doc_by_file = {Path(doc.file).name: doc.document_id for doc in dossier.documents if doc.file}
    for mark in dossier.hand_traces:
        external_id = mark.get("document_id") or doc_by_file.get(Path(mark.get("file", "")).name)
        if external_id not in document_ids or external_id not in fresh_documents:
            continue
        trace_type = mark.get("type_trace") or mark.get("type")
        if trace_type == "stamp":
            trace_type = "tampon"
        if trace_type not in allowed_types:
            trace_type = None
        effect = mark.get("effect") or mark.get("effet") or "none"
        if effect not in allowed_effects:
            effect = "none"
        bbox = mark.get("bbox_norm") or mark.get("bbox")
        trace_text = mark.get("text") or mark.get("texte_lu")
        if trace_text is None:
            trace_text = json.dumps(mark, ensure_ascii=False, default=str)
        cursor.execute(
            """INSERT INTO prod.trace_manuscrite
               (document_id, trace_id, type_trace, effet, champ_cible, valeur_imprimee,
                valeur_manuscrite, texte_lu, couleur_encre, page, bbox_normalisee)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                document_ids[external_id], mark.get("trace_id"), trace_type, effect,
                mark.get("field") or mark.get("champ_cible"),
                mark.get("old_value") or mark.get("valeur_imprimee"),
                mark.get("new_value") or mark.get("valeur_manuscrite"),
                trace_text, mark.get("ink") or mark.get("couleur_encre"),
                mark.get("page", 1), jsonb(bbox) if bbox is not None else None,
            ),
        )
