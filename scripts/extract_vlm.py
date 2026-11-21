"""
extract_vlm.py - Ingestion VLM de production avec auto-détection intelligente.

Fonctionne de façon 100% autonome en production SANS manifest.csv :
- Inspecte le flux binaire de chaque PDF (texte vectoriel vs calque image).
- Détecte automatiquement les scans purs et les documents mixtes (tampons, ratures).
- Déclenche l'extraction VLM uniquement sur les pièces non natives qui en ont besoin.
- Supporte également le mode d'audit avec manifest pour le banc de test.

Usage:
  # Mode Production : inspection et extraction automatique sur un dossier ou sous-dossiers
  python scripts/extract_vlm.py --input-dir corpus_final/cases
  python scripts/extract_vlm.py --input-dir corpus_final/cases --dry-run
  
  # Traiter un fichier PDF spécifique
  python scripts/extract_vlm.py --pdf corpus_final/cases/dossier-002/facture.pdf
"""

import os
import sys
import argparse
import json
from pathlib import Path
from typing import List, Dict, Any, Optional
import pandas as pd
from dotenv import load_dotenv

# Assurer l'accès aux modules du projet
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
        description="Ingestion VLM avec auto-détection des PDF non nativement numériques (Production Ready)."
    )
    # Mode 1 : Répertoire ou fichier direct
    parser.add_argument(
        "--input-dir",
        type=Path,
        default=PROJECT_ROOT / "corpus_final" / "cases",
        help="Répertoire racine à analyser (parcourt tous les sous-dossiers et fichiers PDF/images)"
    )
    parser.add_argument(
        "--pdf",
        type=Path,
        default=None,
        help="Chemin vers un fichier PDF unique à analyser et extraire"
    )
    parser.add_argument(
        "--dossier",
        type=str,
        default=None,
        help="Filtrer sur un nom de dossier précis (ex: dossier-002, dossier-011)"
    )
    # Mode 2 : Utiliser le manifest si spécifié explicitement
    parser.add_argument(
        "--use-manifest",
        action="store_true",
        help="Forcer le filtrage via corpus_final/manifest.csv au lieu de l'auto-détection"
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=PROJECT_ROOT / "corpus_final" / "manifest.csv",
        help="Chemin vers le manifest (utilisé uniquement si --use-manifest est activé)"
    )
    # Paramètres d'extraction
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "vlm_output",
        help="Répertoire de destination des JSON extraits (défaut: vlm_output/)"
    )
    parser.add_argument(
        "--model",
        type=str,
        default=os.getenv("GEMINI_MODEL", "gemini-3.5-flash"),
        help="Modèle VLM Gemini à solliciter (défaut: gemini-2.5-flash)"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Mode simulation : inspecte et classifie tous les fichiers sans appeler l'API Gemini"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ré-extraire même si le fichier JSON de sortie existe déjà"
    )
    return parser.parse_args()


def discover_files_autonomously(input_dir: Path, target_dossier: Optional[str] = None) -> List[Path]:
    """Découvre tous les fichiers PDF et images dans le répertoire sans aucun manifest."""
    files = []
    if not input_dir.exists():
        raise FileNotFoundError(f"Répertoire introuvable : {input_dir}")

    for root, _, filenames in os.walk(input_dir):
        rel_root = Path(root).relative_to(input_dir)
        # Si un dossier spécifique est demandé, filtrer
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
    print(" AchatClair - Ingestion VLM Autonome (Auto-Détection de Scans/Photos)")
    print("=" * 75)
    print(f"Modèle VLM            : {args.model}")
    print(f"Répertoire de sortie  : {args.output_dir}")
    print(f"Mode dry-run          : {args.dry_run}")
    print(f"Auto-détection        : {'Désactivée (manifest)' if args.use_manifest else 'Activée (100% autonome)'}")
    print("-" * 75)

    # 1. Collecte des fichiers
    candidates: List[Path] = []
    if args.pdf:
        if not args.pdf.exists():
            print(f"❌ Fichier spécifié introuvable : {args.pdf}")
            sys.exit(1)
        candidates = [args.pdf]
    elif args.use_manifest:
        # Mode avec manifest (bench)
        if not args.manifest.exists():
            print(f"❌ Manifest introuvable : {args.manifest}")
            sys.exit(1)
        df = pd.read_csv(args.manifest)
        non_native = df[df["version"].isin(["scan_light", "scan_medium", "photo_hard", "mixed"])]
        if args.dossier:
            non_native = non_native[non_native["dossier"] == args.dossier]
        for _, row in non_native.iterrows():
            candidates.append(args.input_dir / row["dossier"] / row["fichier"])
    else:
        # Mode production 100% autonome
        candidates = discover_files_autonomously(args.input_dir, args.dossier)

    print(f"Fichiers découverts à analyser : {len(candidates)}\n")

    # 2. Phase d'inspection autonome
    print("🔍 [PHASE 1] Inspection autonome de la nature des documents...")
    targets_for_vlm: List[tuple[Path, InspectionResult]] = []
    skipped_native: List[tuple[Path, InspectionResult]] = []

    for file_path in candidates:
        inspection = inspect_document(file_path)
        if inspection.requires_vlm:
            targets_for_vlm.append((file_path, inspection))
        else:
            skipped_native.append((file_path, inspection))

    print(f"  -> Documents requérant le VLM (Scans purs ou Mixtes) : {len(targets_for_vlm)}")
    print(f"  -> Documents natifs vectoriels (ignorés par le VLM)   : {len(skipped_native)}")
    print("-" * 75)

    if not targets_for_vlm:
        print("Aucun document scanné ou mixte détecté nécessitant le VLM.")
        return

    # 3. Initialisation de l'extracteur VLM si exécution réelle
    extractor = None
    if not args.dry_run:
        try:
            extractor = VLMExtractor(model_name=args.model)
        except ValueError as e:
            print(f"[ERREUR CONFIGURATION] {e}")
            print("\nConseil : Pour tester la classification sans clé API, lancez :")
            print("  python scripts/extract_vlm.py --dry-run")
            sys.exit(1)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    success_count = 0
    failure_count = 0
    results_summary = []

    # 4. Phase de traitement VLM
    print(f"\n🚀 [PHASE 2] Traitement des {len(targets_for_vlm)} documents identifiés...\n")

    for file_path, inspection in targets_for_vlm:
        # Déduire le case_id du dossier parent si possible
        case_id = file_path.parent.name if file_path.parent.name.startswith("dossier-") else "general"
        out_case_dir = args.output_dir / case_id
        out_case_dir.mkdir(parents=True, exist_ok=True)
        out_json_path = out_case_dir / f"{file_path.stem}_extracted.json"

        label = f"[{case_id}] {file_path.name} ({inspection.nature.value} | texte={inspection.total_caracteres_texte}c, imgs={inspection.total_images_integrees})"

        # Ne sauter que si le document a déjà été extrait avec succès
        if out_json_path.exists() and not args.force and not args.dry_run:
            try:
                with open(out_json_path, "r", encoding="utf-8") as f:
                    prev = json.load(f)
                if prev.get("statut_traitement") == "extrait":
                    print(f"⏩ {label} : Déjà extrait avec succès (utiliser --force pour écraser)")
                    continue
            except Exception:
                pass

        if args.dry_run:
            sha256 = compute_sha256(file_path)
            print(f"✅ [DRY-RUN AUTO-DETECTED] {label}")
            print(f"    ↳ Décision : {inspection.recommandation_moteur}")
            print(f"    ↳ Hash     : {sha256[:12]}... | Sortie prévue : {out_json_path.name}")
            success_count += 1
        else:
            print(f"🤖 Extraction VLM : {label} ...", end="", flush=True)
            try:
                result = extractor.extract_document(
                    pdf_path=file_path,
                    context_notes=f"Nature détectée: {inspection.nature.value}"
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
                    print(f" ÉCHEC ({result.get('erreur_message')})")
                    failure_count += 1

                results_summary.append({
                    "case_id": case_id,
                    "fichier": file_path.name,
                    "nature": inspection.nature.value,
                    "statut": statut,
                    "duree_ms": duree
                })
            except Exception as e:
                print(f" ERREUR ({e})")
                failure_count += 1

    # Rapport final
    print("\n" + "=" * 75)
    print(" BILAN DE L'INGESTION VLM AUTONOME")
    print("=" * 75)
    print(f"Documents inspectés au total : {len(candidates)}")
    print(f"Documents natifs ignorés     : {len(skipped_native)}")
    print(f"Documents traités par VLM    : {len(targets_for_vlm)}")
    print(f"Succès                       : {success_count}")
    print(f"Échecs                       : {failure_count}")
    if results_summary:
        summary_path = args.output_dir / "autonomous_ingestion_summary.json"
        with open(summary_path, "w", encoding="utf-8") as f:
            json.dump(results_summary, f, indent=2)
        print(f"Synthèse enregistrée         : {summary_path}")
    print("=" * 75)


if __name__ == "__main__":
    run_pipeline()
