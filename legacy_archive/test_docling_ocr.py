"""
Module de test et d'extraction OCR avec Docling (IBM) pour AchatClair.
Traite l'ensemble des documents d'achats (Bons de commande, Bons de réception, Factures)
en formats images (PNG, JPG) et PDF, extrait le texte et les tableaux au format Markdown,
JSON Docling et exports CSV individuels des tableaux.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import pandas as pd
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import (
        PdfPipelineOptions,
        TableStructureOptions,
    )
    from docling.document_converter import (
        DocumentConverter,
        FormatOption,
        ImageFormatOption,
        PdfFormatOption,
    )
    DOCLING_AVAILABLE = True
except ImportError as err:
    DOCLING_AVAILABLE = False
    _IMPORT_ERROR = str(err)


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )


def create_docling_converter(
    do_ocr: bool = True,
    accurate_tables: bool = True,
    ocr_engine: str = "rapidocr",
) -> DocumentConverter:
    """Configure et initialise le DocumentConverter de Docling."""
    pipeline_options = PdfPipelineOptions()
    pipeline_options.do_ocr = do_ocr
    pipeline_options.do_table_structure = True

    # Mode de structure de tableau (accurate vs fast)
    if hasattr(pipeline_options, "table_structure_options"):
        try:
            from docling.datamodel.pipeline_options import TableFormerMode
            pipeline_options.table_structure_options.mode = (
                TableFormerMode.ACCURATE if accurate_tables else TableFormerMode.FAST
            )
        except (ImportError, AttributeError):
            pipeline_options.table_structure_options.mode = "accurate" if accurate_tables else "fast"

    # Configuration du moteur OCR si spécifié
    if ocr_engine.lower() == "tesseract":
        try:
            from docling.datamodel.pipeline_options import TesseractOcrOptions
            pipeline_options.ocr_options = TesseractOcrOptions()
        except ImportError:
            logging.warning("TesseractOcrOptions non disponible, utilisation du moteur par défaut.")
    elif ocr_engine.lower() == "easyocr":
        try:
            from docling.datamodel.pipeline_options import EasyOcrOptions
            pipeline_options.ocr_options = EasyOcrOptions()
        except ImportError:
            logging.warning("EasyOcrOptions non disponible, utilisation du moteur par défaut.")

    format_options: Dict[InputFormat, FormatOption] = {
        InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options),
        InputFormat.IMAGE: ImageFormatOption(pipeline_options=pipeline_options),
    }

    return DocumentConverter(format_options=format_options)


def process_single_document(
    converter: DocumentConverter,
    file_path: Path,
    output_dir: Path,
) -> Dict[str, Any]:
    """Parse un document unique (image ou PDF) avec Docling."""
    logging.info("Traitement du document : %s", file_path.name)
    start_time = time.time()

    conv_result = converter.convert(file_path)
    elapsed = time.time() - start_time

    doc = conv_result.document

    # 1. Export Markdown
    md_content = doc.export_to_markdown()
    md_file = output_dir / f"{file_path.stem}.md"
    md_file.write_text(md_content, encoding="utf-8")

    # 2. Export JSON Docling
    json_dict = doc.export_to_dict()
    json_file = output_dir / f"{file_path.stem}.json"
    json_file.write_text(json.dumps(json_dict, ensure_ascii=False, indent=2), encoding="utf-8")

    # 3. Export des tableaux détectés au format CSV
    tables_meta: List[Dict[str, Any]] = []
    for idx, table in enumerate(doc.tables):
        try:
            df = table.export_to_dataframe(doc=doc)
            csv_filename = f"{file_path.stem}_table_{idx + 1}.csv"
            csv_path = output_dir / csv_filename
            df.to_csv(csv_path, index=False, encoding="utf-8-sig")

            tables_meta.append({
                "table_index": idx + 1,
                "rows": int(df.shape[0]),
                "columns": int(df.shape[1]),
                "column_names": [str(c) for c in df.columns],
                "csv_file": str(csv_path.name),
            })
        except Exception as table_err:
            logging.warning("Erreur export tableau %d pour %s : %s", idx + 1, file_path.name, table_err)
            tables_meta.append({
                "table_index": idx + 1,
                "error": str(table_err),
            })

    total_pages = len(doc.pages) if hasattr(doc, "pages") and doc.pages else 1

    logging.info(
        "Succès pour %s en %.2fs (%d tableau(x) extrait(s)). Sauvegardé dans %s",
        file_path.name,
        elapsed,
        len(tables_meta),
        md_file.name,
    )

    return {
        "filename": file_path.name,
        "elapsed_seconds": round(elapsed, 2),
        "pages": total_pages,
        "tables_count": len(tables_meta),
        "tables": tables_meta,
        "markdown_file": str(md_file),
        "json_file": str(json_file),
        "markdown_preview": md_content[:300].replace("\n", " ").strip(),
    }


def run_docling_tests(
    input_dir: Path = Path("image_test"),
    output_dir: Path = Path("docling_output"),
    ocr_engine: str = "rapidocr",
    accurate_tables: bool = True,
) -> List[Dict[str, Any]]:
    """Traite tous les documents d'entrée avec Docling."""
    if not DOCLING_AVAILABLE:
        logging.error(
            "Le package 'docling' n'est pas encore installé dans votre environnement Python.\n"
            "Erreur: %s\n"
            "Pour l'installer, exécutez dans votre terminal :\n"
            "    pip install docling pandas\n",
            _IMPORT_ERROR,
        )
        return []

    output_dir.mkdir(parents=True, exist_ok=True)

    supported_exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".pdf"}
    doc_files = sorted(
        [f for f in input_dir.iterdir() if f.is_file() and f.suffix.lower() in supported_exts]
    )

    if not doc_files:
        logging.warning("Aucun document trouvé dans %s", input_dir)
        return []

    logging.info(
        "Initialisation de Docling DocumentConverter (OCR: %s, Accurate Tables: %s)...",
        ocr_engine,
        accurate_tables,
    )
    converter = create_docling_converter(
        do_ocr=True,
        accurate_tables=accurate_tables,
        ocr_engine=ocr_engine,
    )

    results: List[Dict[str, Any]] = []
    print("\n" + "=" * 75)
    print(f"Lancement du test Docling OCR sur {len(doc_files)} document(s)")
    print("=" * 75)

    for doc_path in doc_files:
        try:
            res = process_single_document(converter, doc_path, output_dir)
            results.append(res)
        except Exception as exc:
            logging.error("Erreur lors du traitement de %s : %s", doc_path.name, exc, exc_info=True)
            results.append({
                "filename": doc_path.name,
                "error": str(exc),
            })

    # Enregistrer le rapport récapitulatif
    summary_file = output_dir / "rapport_synthese_docling.json"
    summary_file.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    # Affichage du tableau récapitulatif
    print("\n" + "=" * 75)
    print("RÉCAPITULATIF DES EXTRACTIONS DOCLING OCR")
    print("=" * 75)
    print(f"{'Fichier':<25} | {'Temps (s)':<10} | {'Tableaux':<10} | {'Statut'}")
    print("-" * 75)
    for r in results:
        if "error" in r:
            print(f"{r['filename']:<25} | {'N/A':<10} | {'N/A':<10} | ERREUR: {r['error'][:25]}")
        else:
            print(
                f"{r['filename']:<25} | {r['elapsed_seconds']:<10.2f} | "
                f"{r['tables_count']:<10} | OK"
            )
    print("=" * 75)
    print(f"Rapport complet généré dans : {summary_file}\n")

    return results


def main() -> None:
    cli_parser = argparse.ArgumentParser(
        description="Test Docling OCR & TableFormer sur les documents d'achats AchatClair."
    )
    cli_parser.add_argument(
        "--input-dir",
        "-i",
        type=Path,
        default=Path("image_test"),
        help="Répertoire contenant les images/PDFs de test",
    )
    cli_parser.add_argument(
        "--output-dir",
        "-o",
        type=Path,
        default=Path("docling_output"),
        help="Répertoire de sortie des résultats Docling",
    )
    cli_parser.add_argument(
        "--ocr-engine",
        default="rapidocr",
        choices=["rapidocr", "easyocr", "tesseract"],
        help="Moteur OCR sous-jacent de Docling (défaut: rapidocr)",
    )
    cli_parser.add_argument(
        "--fast-tables",
        action="store_true",
        help="Utiliser le mode rapide plutôt qu'accurate pour la reconnaissance des tableaux",
    )
    cli_parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Mode verbeux / debug",
    )

    args = cli_parser.parse_args()
    setup_logging(args.verbose)

    run_docling_tests(
        input_dir=args.input_dir,
        output_dir=args.output_dir,
        ocr_engine=args.ocr_engine,
        accurate_tables=not args.fast_tables,
    )


if __name__ == "__main__":
    main()
