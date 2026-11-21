"""
Module de test et d'extraction OCR avec MinerU pour AchatClair.
Traite l'ensemble des images de test (Bons de commande, Bons de réception, Factures)
et extrait le texte ainsi que la structure au format Markdown et JSON.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

from mineru.parser.mineru_parser import MinerUParser


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )


def process_image(
    parser: MinerUParser,
    image_path: Path,
    output_dir: Path,
) -> Dict[str, Any]:
    """Parse une image unique avec MinerU et enregistre le Markdown et le JSON."""
    logging.info("Traitement de l'image : %s", image_path.name)
    start_time = time.time()

    result = parser.parse(image_path)
    elapsed = time.time() - start_time

    md_content = result.markdown()
    json_dict = result.to_dict()

    # Sauvegarder le Markdown
    md_file = output_dir / f"{image_path.stem}.md"
    md_file.write_text(md_content, encoding="utf-8")

    # Sauvegarder le JSON
    json_file = output_dir / f"{image_path.stem}.json"
    json_file.write_text(json.dumps(json_dict, ensure_ascii=False, indent=2), encoding="utf-8")

    num_pages = len(result.middle_json.pages) if result.middle_json else 0
    total_blocks = sum(len(p.blocks) for p in result.middle_json.pages) if result.middle_json else 0

    logging.info(
        "Succès pour %s en %.2fs (%d blocs détectés). Sauvegardé dans %s",
        image_path.name,
        elapsed,
        total_blocks,
        md_file.name,
    )

    return {
        "filename": image_path.name,
        "elapsed_seconds": round(elapsed, 2),
        "pages": num_pages,
        "total_blocks": total_blocks,
        "markdown_file": str(md_file),
        "json_file": str(json_file),
        "markdown_preview": md_content[:300].replace("\n", " ").strip(),
    }


def run_tests(
    input_dir: Path = Path("image_test"),
    output_dir: Path = Path("mineru_output"),
    tier: str = "basic",
) -> List[Dict[str, Any]]:
    """Traite toutes les images du dossier d'entrée avec le moteur MinerU."""
    output_dir.mkdir(parents=True, exist_ok=True)

    supported_exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"}
    image_files = sorted(
        [f for f in input_dir.iterdir() if f.is_file() and f.suffix.lower() in supported_exts]
    )

    if not image_files:
        logging.warning("Aucune image trouvée dans %s", input_dir)
        return []

    logging.info("Initialisation du parseur MinerU (tier: %s)...", tier)
    parser = MinerUParser(tier=tier)

    results: List[Dict[str, Any]] = []
    print("\n" + "=" * 70)
    print(f"Lancement du test MinerU OCR sur {len(image_files)} image(s)")
    print("=" * 70)

    for img_path in image_files:
        try:
            res = process_image(parser, img_path, output_dir)
            results.append(res)
        except Exception as exc:
            logging.error("Erreur lors du traitement de %s : %s", img_path.name, exc, exc_info=True)
            results.append({
                "filename": img_path.name,
                "error": str(exc),
            })

    # Enregistrer le rapport récapitulatif
    summary_file = output_dir / "rapport_synthese.json"
    summary_file.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n" + "=" * 70)
    print("RÉCAPITULATIF DES EXTRACTIONS MINERU OCR")
    print("=" * 70)
    print(f"{'Fichier':<25} | {'Temps (s)':<10} | {'Blocs':<8} | {'Statut'}")
    print("-" * 70)
    for r in results:
        if "error" in r:
            print(f"{r['filename']:<25} | {'N/A':<10} | {'N/A':<8} | ERREUR: {r['error'][:25]}")
        else:
            print(f"{r['filename']:<25} | {r['elapsed_seconds']:<10.2f} | {r['total_blocks']:<8} | OK")
    print("=" * 70)
    print(f"Rapport complet généré dans : {summary_file}\n")

    return results


def main() -> None:
    cli_parser = argparse.ArgumentParser(description="Test MinerU OCR sur documents d'achats.")
    cli_parser.add_argument(
        "--input-dir",
        "-i",
        type=Path,
        default=Path("image_test"),
        help="Répertoire contenant les images de test",
    )
    cli_parser.add_argument(
        "--output-dir",
        "-o",
        type=Path,
        default=Path("mineru_output"),
        help="Répertoire où sauvegarder les résultats extraits",
    )
    cli_parser.add_argument(
        "--tier",
        "-t",
        default="basic",
        choices=["flash", "basic", "standard", "advanced"],
        help="Tier d'extraction MinerU (défaut: basic pour tableaux structurés SLANet+)",
    )
    cli_parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Mode verbeux",
    )

    args = cli_parser.parse_args()
    setup_logging(args.verbose)
    run_tests(input_dir=args.input_dir, output_dir=args.output_dir, tier=args.tier)


if __name__ == "__main__":
    main()

