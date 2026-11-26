"""
extract_vlm.py - Autonomous production VLM ingestion with intelligent auto-detection.

Operates 100% autonomously in production WITHOUT manifest.csv:
- Inspects binary stream of each PDF (vector text vs image raster layer).
- Automatically detects pure scans and mixed documents (stamps, corrections, ink).
- Dispatches VLM extraction only to non-native documents requiring it.
- Also supports audit mode with manifest for the benchmark evaluation bench.

Usage:
  # Production mode: autonomous inspection and extraction on directory or subdirectories
  python scripts/extract_vlm.py --input-dir corpus_final/cases
  python scripts/extract_vlm.py --input-dir corpus_final/cases --dry-run
  
  # Process a single specific PDF document
  python scripts/extract_vlm.py --pdf corpus_final/cases/dossier-002/facture.pdf
"""

import os
import sys
import argparse
import json
from pathlib import Path
from typing import List, Dict, Any, Optional
import pandas as pd
# pyrefly: ignore[missing-import]
from dotenv import load_dotenv

# Ensure access to project root modules
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from scripts.vlm import (
    VLMExtractor, 
    inspect_document, 
    DocumentNature, 
    InspectionResult,
    compute_sha256,
    pdf_to_images
)

load_dotenv()


def parse_args():
    parser = argparse.ArgumentParser(
        description="VLM Ingestion with auto-detection of non-native PDFs (Production Ready)."
    )
    # Mode 1: Directory or direct file
    parser.add_argument(
        "--input-dir",
        type=Path,
        default=PROJECT_ROOT / "corpus_final" / "cases",
        help="Root directory to analyze (walks all subdirectories and PDF/image files)"
    )
    parser.add_argument(
        "--pdf",
        type=Path,
        default=None,
        help="Path to a single PDF document to inspect and extract"
    )
    parser.add_argument(
        "--dossier",
        type=str,
        default=None,
        help="Filter on a specific dossier name (e.g., dossier-002, dossier-011)"
    )
    # Mode 2: Explicit manifest mode
    parser.add_argument(
        "--use-manifest",
        action="store_true",
        help="Force filtering via corpus_final/manifest.csv instead of autonomous detection"
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=PROJECT_ROOT / "corpus_final" / "manifest.csv",
        help="Path to manifest file (used only when --use-manifest is active)"
    )
    # Extraction parameters
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "vlm_output",
        help="Destination directory for extracted JSON files (default: vlm_output/)"
    )
    parser.add_argument(
        "--model",
        type=str,
        default=os.getenv("GEMINI_MODEL", "gemini-3.5-flash"),
        help="Gemini VLM model identifier (default: gemini-3.5-flash)"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulation mode: inspect and classify all files without calling Gemini API"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-extract even if destination JSON file already exists"
    )
    return parser.parse_args()


def discover_files_autonomously(input_dir: Path, target_dossier: Optional[str] = None) -> List[Path]:
    """Discover all PDF and image files in the directory tree without manifest dependency."""
    files = []
    if not input_dir.exists():
        raise FileNotFoundError(f"Directory not found: {input_dir}")

    for root, _, filenames in os.walk(input_dir):
        rel_root = Path(root).relative_to(input_dir)
        # Filter by specific target dossier if requested
        if target_dossier and target_dossier not in str(rel_root):
            continue

        for fname in filenames:
            ext = Path(fname).suffix.lower()
            if ext in [".pdf", ".png", ".jpg", ".jpeg", ".tiff"]:
                files.append(Path(root) / fname)

    return sorted(files)


def run_pipeline():
    args = parse_args()

    print("=" * 75)
    print(" AchatClair - Autonomous VLM Ingestion (Auto-Detection of Scans/Photos)")
    print("=" * 75)
    print(f"VLM Model             : {args.model}")
    print(f"Output Directory      : {args.output_dir}")
    print(f"Dry-run Mode          : {args.dry_run}")
    print(f"Auto-detection        : {'Disabled (manifest)' if args.use_manifest else 'Enabled (100% autonomous)'}")
    print("-" * 75)

    # 1. Collect candidate files
    candidates: List[Path] = []
    if args.pdf:
        if not args.pdf.exists():
            print(f"❌ Specified file not found: {args.pdf}")
            sys.exit(1)
        candidates = [args.pdf]
    elif args.use_manifest:
        # Benchmark manifest mode
        if not args.manifest.exists():
            print(f"❌ Manifest not found: {args.manifest}")
            sys.exit(1)
        df = pd.read_csv(args.manifest)
        non_native = df[df["version"].isin(["scan_light", "scan_medium", "photo_hard", "mixed"])]
        if args.dossier:
            non_native = non_native[non_native["dossier"] == args.dossier]
        for _, row in non_native.iterrows():
            candidates.append(args.input_dir / row["dossier"] / row["fichier"])
    else:
        # 100% autonomous production mode
        candidates = discover_files_autonomously(args.input_dir, args.dossier)

    print(f"Files discovered for analysis: {len(candidates)}\n")

    # 2. Autonomous inspection phase
    print("🔍 [PHASE 1] Autonomous inspection of physical document nature...")
    targets_for_vlm: List[tuple[Path, InspectionResult]] = []
    skipped_native: List[tuple[Path, InspectionResult]] = []

    for file_path in candidates:
        inspection = inspect_document(file_path)
        if inspection.requires_vlm:
            targets_for_vlm.append((file_path, inspection))
        else:
            skipped_native.append((file_path, inspection))

    print(f"  -> Documents requiring VLM (Pure scans or Mixed): {len(targets_for_vlm)}")
    print(f"  -> Native digital vector documents (skipped by VLM) : {len(skipped_native)}")
    print("-" * 75)

    if not targets_for_vlm:
        print("No scanned or mixed documents detected requiring VLM.")
        return

    # 3. Initialize VLM extractor if executing real calls
    extractor = None
    if not args.dry_run:
        try:
            extractor = VLMExtractor(model_name=args.model)
        except ValueError as e:
            print(f"[CONFIGURATION ERROR] {e}")
            print("\nTip: To test classification without an API key, run:")
            print("  python scripts/extract_vlm.py --dry-run")
            sys.exit(1)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    success_count = 0
    failure_count = 0
    results_summary = []

    # 4. VLM processing phase
    print(f"\n🚀 [PHASE 2] Processing {len(targets_for_vlm)} identified documents...\n")

    for file_path, inspection in targets_for_vlm:
        # Derive case_id from parent directory name if applicable
        case_id = file_path.parent.name if file_path.parent.name.startswith("dossier-") else "general"
        out_case_dir = args.output_dir / case_id
        out_case_dir.mkdir(parents=True, exist_ok=True)
        out_json_path = out_case_dir / f"{file_path.stem}_extracted.json"

        label = f"[{case_id}] {file_path.name} ({inspection.nature.value} | text={inspection.total_caracteres_texte}c, imgs={inspection.total_images_integrees})"

        # Skip only if document was already extracted successfully
        if out_json_path.exists() and not args.force and not args.dry_run:
            try:
                with open(out_json_path, "r", encoding="utf-8") as f:
                    prev = json.load(f)
                if prev.get("statut_traitement") == "extrait":
                    print(f"⏩ {label} : Already extracted successfully (use --force to overwrite)")
                    continue
            except Exception:
                pass

        if args.dry_run:
            sha256 = compute_sha256(file_path)
            print(f"✅ [DRY-RUN AUTO-DETECTED] {label}")
            print(f"    ↳ Decision : {inspection.recommandation_moteur}")
            print(f"    ↳ Hash     : {sha256[:12]}... | Target output: {out_json_path.name}")
            success_count += 1
        else:
            print(f"🤖 VLM Extraction: {label} ...", end="", flush=True)
            try:
                result = extractor.extract_document(
                    pdf_path=file_path,
                    context_notes=f"Nature detected: {inspection.nature.value}"
                )
                result["case_id"] = case_id
                result["nature_detectee"] = inspection.nature.value
                result["inspection_technique"] = inspection.model_dump()

                with open(out_json_path, "w", encoding="utf-8") as f:
                    json.dump(result, f, indent=2, ensure_ascii=False)

                statut = result.get("statut_traitement", "extrait")
                duree = result.get("duree_ms", 0)

                if statut == "extrait":
                    print(f" OK ({duree} ms) -> {out_json_path.name}")
                    success_count += 1
                else:
                    print(f" FAILED ({result.get('erreur_message')})")
                    failure_count += 1

                results_summary.append({
                    "case_id": case_id,
                    "fichier": file_path.name,
                    "nature": inspection.nature.value,
                    "statut": statut,
                    "duree_ms": duree
                })
            except Exception as e:
                print(f" ERROR ({e})")
                failure_count += 1

    # Final summary report
    print("\n" + "=" * 75)
    print(" AUTONOMOUS VLM INGESTION SUMMARY")
    print("=" * 75)
    print(f"Total documents inspected: {len(candidates)}")
    print(f"Native documents skipped : {len(skipped_native)}")
    print(f"Documents processed by VLM: {len(targets_for_vlm)}")
    print(f"Success                  : {success_count}")
    print(f"Failures                 : {failure_count}")
    if results_summary:
        summary_path = args.output_dir / "autonomous_ingestion_summary.json"
        with open(summary_path, "w", encoding="utf-8") as f:
            json.dump(results_summary, f, indent=2)
        print(f"Summary saved to         : {summary_path}")
    print("=" * 75)


if __name__ == "__main__":
    run_pipeline()
