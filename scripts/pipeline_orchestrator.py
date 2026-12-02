"""
scripts/pipeline_orchestrator.py - Global Ingestion, Routing, and Reconciliation Orchestrator.

This script unifies the complete document lifecycle for AchatClair:
1. Retrieval of raw purchase documents from MinIO ('achats-raw' bucket) or local directory.
2. Intelligent routing:
   - Pure vector/text documents (NATIF_PUR, DOCX) -> Fast native extraction.
   - Scanned, photographed, or mixed documents with stamps/ink/corrections (SCAN_PUR, MIXTE, IMAGE_BRUTE) -> VLM (Gemini Vision).
3. Pydantic normalization into the canonical pivot model (DossierAchat).
4. Storage of extracted artifacts in MinIO ('achats-processed' bucket).
5. Deterministic 3-Way Matching evaluation (Rules R01-R07, F06).
6. Transactional persistence into PostgreSQL relational database ('prod.*' schema).

Usage:
  # Display help
  python scripts/pipeline_orchestrator.py --help

  # Process a dossier from MinIO in dry-run mode (in-memory simulation, no database write)
  python scripts/pipeline_orchestrator.py --dossier dossier-002 --source minio --dry-run

  # Full production execution
  python scripts/pipeline_orchestrator.py --dossier dossier-002 --source minio --host localhost
"""

from __future__ import annotations

import os
import sys
import json
import argparse
from pathlib import Path
from decimal import Decimal
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone

import time

from dotenv import load_dotenv

# Project root setup
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

load_dotenv()

# AchatClair modules
from achatclair.storage import MinIOClient
from scripts.vlm.detector import inspect_document, DocumentNature, InspectionResult
from scripts.vlm.extractor import VLMExtractor
from scripts.vlm.schemas import ExtractedDocument
from achatclair.models import (
    DossierAchat,
    CompanyInfo,
    DocumentMetadata,
    DocumentLine,
    DocumentTotals,
    DocumentType,
    ReconciliationStatus,
)
from achatclair.reconciliation.engine import ReconciliationEngine
from scripts.db import connect_database, persist_dossier
from scripts.run_pipeline import _existing_invoice_registry, _result_to_database
from scripts.metrics_log import emit
# English: the existing orchestrator already owns reconciliation; this adds email dispatch only after its DB commit.
from scripts.email_notifications import prepare_alert_notifications, send_pending_alert_notifications


class PipelineOrchestrator:
    """Unified orchestrator for document ingestion, routing, and 3-way matching."""

    def __init__(self, host: str = "localhost", dry_run: bool = False, minio_alias: str = "myminio"):
        self.host = host
        self.dry_run = dry_run
        self.minio = MinIOClient(alias=minio_alias)
        self.vlm_extractor = None  # Initialized on demand if VLM is required
        self.engine = ReconciliationEngine(
            price_tolerance_mad=Decimal(os.getenv("PRICE_TOLERANCE_MAD", "0.00")),
            total_tolerance_mad=Decimal(os.getenv("TOTAL_TOLERANCE_MAD", "0.05")),
        )

    def _get_vlm_extractor(self) -> Any:
        if self.vlm_extractor is None:
            # Previous provider switch kept for reference:
            # provider = os.getenv("VLM_PROVIDER", "ollama").strip().lower()
            # if provider == "ollama":
            #     from scripts.vlm.ollama_extractor import OllamaVLMExtractor
            #     self.vlm_extractor = OllamaVLMExtractor()
            # elif provider == "gemini":
            #     self.vlm_extractor = VLMExtractor(model_name=os.getenv("GEMINI_MODEL", "gemini-3.5-flash"), temperature=0.0)
            # English: restore the pipeline's original Gemini VLM route; the teammate's .env has no provider selector.
            self.vlm_extractor = VLMExtractor(
                model_name=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
                temperature=0.0,
            )
        return self.vlm_extractor

    def fetch_dossier_files(self, dossier_id: str, source: str) -> Dict[str, Path]:
        """
        Retrieve local file paths for the given purchase dossier.
        If source is MinIO, files are synchronized into a local cache directory.
        """
        files_map: Dict[str, Path] = {}
        if source == "minio":
            dest_dir = PROJECT_ROOT / "data" / "from_minio" / dossier_id
            dest_dir.mkdir(parents=True, exist_ok=True)
            filenames = self.minio.list_files_in_dossier(dossier_id, bucket="achats-raw")
            # Exclude truth.json (strictly reserved for the benchmark test bench)
            document_files = [f for f in filenames if not f.endswith("truth.json")]
            
            print(f"📦 MinIO: {len(document_files)} raw documents found for {dossier_id}.")
            for filename in document_files:
                local_path = dest_dir / filename
                if not local_path.exists():
                    self.minio.download_file(dossier_id, filename, local_path, bucket="achats-raw")
                files_map[filename] = local_path
        else:
            source_dir = PROJECT_ROOT / "corpus_final" / "cases" / dossier_id
            if not source_dir.exists():
                raise FileNotFoundError(f"Source directory not found: {source_dir}")
            for p in source_dir.iterdir():
                if p.is_file() and not p.name.endswith("truth.json"):
                    files_map[p.name] = p
        return files_map

    def route_and_extract_document(self, file_path: Path) -> Dict[str, Any]:
        t0 = time.perf_counter()
        raw_data = self._route_and_extract_document_impl(file_path)
        extra = raw_data.pop("_metrics", None) or {}
        emit("document", file=file_path.name, engine=raw_data.get("moteur_extraction"),
             nature=raw_data.get("nature_detectee"), seconds=round(time.perf_counter() - t0, 2),
             lines=len(raw_data.get("lignes") or []), **extra)
        return raw_data

    def _route_and_extract_document_impl(self, file_path: Path) -> Dict[str, Any]:
        """
        Intelligent routing:
        - Analyzes physical document structure (PyMuPDF).
        - Dispatches to native fast extraction or multimodal VLM.
        """
        inspection: InspectionResult = inspect_document(file_path)
        print(f"  🔍 Inspection [{file_path.name}] : Nature={inspection.nature.value.upper()} "
              f"(Pages={inspection.nb_pages}, Chars={inspection.total_caracteres_texte}, Images={inspection.total_images_integrees})")

        if inspection.requires_vlm:
            # Previous provider-aware route kept for reference:
            # provider = os.getenv("VLM_PROVIDER", "ollama").strip().lower()
            # print(f"     🚀 [ROUTING] -> Dispatched to Multimodal VLM ({provider}) [Stamps/Corrections/Scans]")
            # English: the teammate's original pipeline sends scanned and mixed documents to Gemini.
            print(f"     🚀 [ROUTING] -> Dispatched to Multimodal VLM (Gemini) [Stamps/Corrections/Scans]")
            extractor = self._get_vlm_extractor()
            result = extractor.extract_document(file_path)
            raw_data = result.get("donnees_extraites", {})
            # Previous dynamic label kept for reference:
            # raw_data["moteur_extraction"] = f"vlm_{provider}:{os.getenv('VLM_MODEL', os.getenv('GEMINI_MODEL', 'gemini-3.5-flash'))}"
            # English: store the actual Gemini model used for audit and comparison.
            raw_data["moteur_extraction"] = f"vlm_gemini:{os.getenv('GEMINI_MODEL', 'gemini-3.5-flash-lite')}"
            raw_data["nature_detectee"] = inspection.nature.value
            return raw_data
        else:
            if os.getenv("NATIVE_ENGINE", "local") == "gemini":
                print(f"     ⚡ [ROUTING] -> Native path via Gemini (old behaviour)")
                extractor = self._get_vlm_extractor()
                result = extractor.extract_document(file_path)
                raw_data = result.get("donnees_extraites", {})
                raw_data["moteur_extraction"] = "native_vector_vlm"
            else:
                print(f"     ⚡ [ROUTING] -> Native pipeline (Markdown + local LLM)")
                from scripts.LLM.native_extractor import extract_native
                raw_data = extract_native(file_path)
                raw_data["moteur_extraction"] = "native_md_llm:" + os.getenv("OLLAMA_MODEL", "qwen2.5:3b-instruct")
            raw_data["nature_detectee"] = inspection.nature.value
            return raw_data

    def assemble_dossier(self, dossier_id: str, extracted_docs: List[Dict[str, Any]], source_files: Dict[str, Path]) -> DossierAchat:
        """Harmonize and assemble extracted documents into the canonical DossierAchat schema."""
        documents_metadata = []
        supplier_info = None
        buyer_info = None
        hand_traces = []

        for idx, doc_data in enumerate(extracted_docs):
            filename = doc_data.get("file_name", f"doc_{idx}.pdf")
            doc_type_str = doc_data.get("type_document", "facture")
            
            # Document type mapping
            doc_type = {
                "bon_commande": DocumentType.BON_COMMANDE,
                "bon_reception": DocumentType.BON_RECEPTION,
                "facture": DocumentType.FACTURE,
            }.get(doc_type_str, DocumentType.FACTURE)

            # Company Identification (resolved from first available piece)
            if not supplier_info and doc_data.get("fournisseur"):
                f = doc_data["fournisseur"]
                supplier_info = CompanyInfo(
                    name=f.get("nom") or "Supplier Not Specified",
                    ice=f.get("ice"),
                    if_fiscal=f.get("if_fiscal"),
                    rc=f.get("rc"),
                    address=f.get("adresse"),
                    phone=f.get("telephone"),
                )
            if not buyer_info and doc_data.get("client"):
                c = doc_data["client"]
                buyer_info = CompanyInfo(
                    name=c.get("nom") or "Buyer Not Specified",
                    ice=c.get("ice"),
                    if_fiscal=c.get("if_fiscal"),
                    rc=c.get("rc"),
                    address=c.get("adresse"),
                    phone=c.get("telephone"),
                )

            # Financial Totals
            totaux = None
            if doc_data.get("totaux"):
                t = doc_data["totaux"]
                totaux = DocumentTotals(
                    total_ht=Decimal(str(t.get("total_ht", 0.0))),
                    total_tva=Decimal(str(t.get("total_tva", 0.0))),
                    total_ttc=Decimal(str(t.get("total_ttc", 0.0))),
                )

            # Line items
            lignes = []
            for l in doc_data.get("lignes", []):
                lignes.append(
                    DocumentLine(
                        numero_ligne=l.get("numero_ligne"),
                        reference_produit=l.get("reference_produit"),
                        designation=l.get("designation", "Article"),
                        quantite=Decimal(str(l.get("quantite_commandee") or l.get("quantite_facturee") or l.get("quantite_recue") or 0.0)),
                        quantite_commandee=Decimal(str(l["quantite_commandee"])) if l.get("quantite_commandee") is not None else None,
                        quantite_recue=Decimal(str(l["quantite_recue"])) if l.get("quantite_recue") is not None else None,
                        quantite_acceptee=Decimal(str(l["quantite_acceptee"])) if l.get("quantite_acceptee") is not None else (Decimal(str(l["quantite_recue"])) if l.get("quantite_recue") is not None else None),
                        restant_a_livrer=Decimal(str(l["restant_a_livrer"])) if l.get("restant_a_livrer") is not None else None,
                        unite=l.get("unite", "piece"),
                        prix_unitaire_ht=Decimal(str(l["prix_unitaire_ht"])) if l.get("prix_unitaire_ht") is not None else None,
                        remise_pct=Decimal(str(l["remise_pct"])) if l.get("remise_pct") is not None else None,
                        taux_tva=Decimal(str(l["taux_tva"])) if l.get("taux_tva") is not None else None,
                        montant_ligne_ht=Decimal(str(l["montant_ligne_ht"])) if l.get("montant_ligne_ht") is not None else None,
                        page_source=l.get("page_source", 1),
                    )
                )

            # Annotated handwritten traces
            for tm in doc_data.get("traces_manuscrites", []):
                hand_traces.append({
                    "document_id": f"doc-{idx+1:03d}",
                    "file": filename,
                    "type_trace": tm.get("type_trace", "correction"),
                    "effet": tm.get("effet", "value_changed"),
                    "champ_cible": tm.get("champ_cible", "quantite"),
                    "valeur_imprimee": tm.get("valeur_imprimee"),
                    "valeur_manuscrite": tm.get("valeur_manuscrite"),
                    "texte_lu": tm.get("texte_lu"),
                })

            doc_metadata = DocumentMetadata(
                document_id=f"doc-{idx+1:03d}",
                type_document=doc_type,
                numero=doc_data.get("numero", f"NUM-{idx+1}"),
                date=doc_data.get("date", "2026-11-20"),
                reference_commande=doc_data.get("reference_commande"),
                reference_bl=doc_data.get("reference_bl"),
                file=filename,
                totaux=totaux,
                lignes=lignes,
                moteur_extraction=doc_data.get("moteur_extraction", "vlm_gemini"),
            )
            documents_metadata.append(doc_metadata)

        if not supplier_info:
            supplier_info = CompanyInfo(name=f"Fournisseur {dossier_id}")
        if not buyer_info:
            buyer_info = CompanyInfo(name=f"Acheteur {dossier_id}")

        return DossierAchat(
            case_id=dossier_id,
            currency="MAD",
            supplier=supplier_info,
            buyer=buyer_info,
            documents=documents_metadata,
            hand_traces=hand_traces,
        )

    def process_dossier(self, dossier_id: str, source: str = "minio") -> Dict[str, Any]:
        """Execute the complete end-to-end orchestration for a given purchase dossier."""
        print(f"\n{'='*75}")
        print(f" ▶ PROCESSING START: {dossier_id} (Source: {source.upper()})")
        print(f"{'='*75}")

        # 1. Retrieve raw documents
        source_files = self.fetch_dossier_files(dossier_id, source)
        if not source_files:
            print(f"❌ No source documents found for dossier {dossier_id}.")
            return {"status": "error", "message": "No documents found"}

        # 2. Routing and extraction
        extracted_docs = []
        for filename, filepath in source_files.items():
            print(f"\n📄 Processing piece: {filename}")
            doc_data = self.route_and_extract_document(filepath)
            doc_data["file_name"] = filename
            extracted_docs.append(doc_data)

            # Persist extracted JSON to MinIO in achats-processed
            if not self.dry_run:
                self.minio.upload_processed_json(
                    dossier_id=dossier_id,
                    filename=f"{Path(filename).stem}_extracted.json",
                    data=doc_data,
                    bucket="achats-processed"
                )

        # 3. Assemble normalized DossierAchat
        dossier: DossierAchat = self.assemble_dossier(dossier_id, extracted_docs, source_files)
        raw_dossier_dict = dossier.model_dump(mode="json")

        if not self.dry_run:
            self.minio.upload_processed_json(
                dossier_id=dossier_id,
                filename="dossier_normalise.json",
                data=raw_dossier_dict,
                bucket="achats-processed"
            )

        # The old call evaluated the dossier before looking up prior invoices:
        # reconciliation_result = self.engine.evaluate(dossier)
        # That meant R06 could not see invoices already stored in PostgreSQL.
        # In dry-run mode there is no database lookup; in production, load the
        # duplicate registries first and pass them into the deterministic rules.
        print(f"\n⚖️  Evaluating 3-Way Matching Rules (R01-R07, F06)...")
        if self.dry_run:
            reconciliation_result = self.engine.evaluate(dossier)
        else:
            print(f"\n💾 Persisting to PostgreSQL ({self.host}:5432)...")
            os.environ["DATABASE_URL"] = (
                f"postgresql://{os.getenv('POSTGRES_USER', 'achatclair_user')}:"
                f"{os.getenv('POSTGRES_PASSWORD', 'achatclair_secret_pass')}@"
                f"{self.host}:{os.getenv('POSTGRES_PORT', '5432')}/"
                f"{os.getenv('POSTGRES_DB', 'achatclair')}"
            )
            source_root = (PROJECT_ROOT / "data" / "from_minio") if source == "minio" else (PROJECT_ROOT / "corpus_final" / "cases")
            # English: mark pre-existing alerts before this run so only newly detected issues are emailed.
            email_notifications_ready = False
            try:
                prepare_alert_notifications(os.environ["DATABASE_URL"])
                email_notifications_ready = True
            except Exception as exc:
                # Email setup must never prevent documents from being stored or checked.
                print(f"⚠️ Email notification setup unavailable; continuing without email: {exc}")
            conn = connect_database()
            try:
                with conn:
                    with conn.cursor() as cur:
                        known_invoices, known_hashes = _existing_invoice_registry(cur, dossier)
                        reconciliation_result = self.engine.reconcile(
                            dossier,
                            known_invoices_registry=known_invoices,
                            known_invoice_hashes=known_hashes,
                        )
                        ids = persist_dossier(cur, dossier, raw_dossier_dict, source_root)
                        execution_id = _result_to_database(cur, dossier, reconciliation_result, ids)
                        print(f"✅ Dossier successfully persisted in PostgreSQL (Execution ID: {execution_id})")
            finally:
                conn.close()
            # Previous behavior ended after PostgreSQL persistence with no automatic alert email.
            # English: send new critical/warning findings only after the transaction has committed.
            if email_notifications_ready:
                try:
                    send_pending_alert_notifications(os.environ["DATABASE_URL"])
                except Exception as exc:
                    print(f"⚠️ Alert email dispatch failed; PostgreSQL results remain saved: {exc}")
        if self.dry_run:
            print(f"\n🧪 [SIMULATION MODE] In-memory execution, no database writes.")

        print(f"   Reconciliation Status: {reconciliation_result.status.value.upper()}")
        print(f"   Alerts Count         : {len(reconciliation_result.alerts)}")
        for alert in reconciliation_result.alerts:
            print(f"   ⚠️ [{alert.rule}] ({alert.severity.value}) : {alert.note}")

        print(f"\n{'='*75}")
        print(f" ✔ PROCESSING COMPLETED: {dossier_id} -> {reconciliation_result.status.value.upper()}")
        print(f"{'='*75}\n")
        return {
            "dossier_id": dossier_id,
            "status": reconciliation_result.status.value,
            "nb_alerts": len(reconciliation_result.alerts),
        }


def parse_args():
    parser = argparse.ArgumentParser(
        description="AchatClair Pipeline Orchestrator : MinIO -> Routing -> VLM/Native -> 3-Way Matching -> PostgreSQL"
    )
    parser.add_argument(
        "--dossier",
        type=str,
        default="dossier-002",
        help="Purchase case identifier to process (e.g., dossier-002)"
    )
    parser.add_argument(
        "--source",
        choices=["minio", "local"],
        default="minio",
        help="Raw documents source: 'minio' ('achats-raw' bucket) or 'local' (default: minio)"
    )
    parser.add_argument(
        "--host",
        type=str,
        default="localhost",
        help="PostgreSQL host (default: localhost for local run, postgres for Docker container)"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Execute routing and matching in memory without writing to MinIO or PostgreSQL"
    )
    return parser.parse_args()


def main():
    args = parse_args()
    orchestrator = PipelineOrchestrator(host=args.host, dry_run=args.dry_run)
    result = orchestrator.process_dossier(args.dossier, source=args.source)
    if result.get("status") == "error":
        sys.exit(1)          # tell Airflow that this run failed

if __name__ == "__main__":
    main()
