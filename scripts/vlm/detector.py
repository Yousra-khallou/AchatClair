"""
detector.py - Autonomous document nature detector for production.
Deterministically classifies incoming documents (PDF, image, docx) as native digital,
pure scan, or mixed (containing overlaid stamps, ink, or handwritten corrections),
WITHOUT any manifest.csv dependency.
"""

from enum import Enum
from pathlib import Path
from typing import Dict, Any, List
from pydantic import BaseModel
import pymupdf


class DocumentNature(str, Enum):
    NATIF_PUR = "natif_pur"        # 100% vector digital PDF without any raster image layer
    SCAN_PUR = "scan_pur"          # Scan, photograph or rasterized image (extracted text < threshold)
    MIXTE = "mixte"                # Digital vector PDF containing overlaid bitmap images (stamps, signatures, corrections)
    IMAGE_BRUTE = "image_brute"    # Direct raster image file (PNG, JPG, TIFF)
    DOCX = "docx"                  # Office Word document
    INCONNU = "inconnu"            # Unrecognized format


class InspectionResult(BaseModel):
    """Result of the physical structural analysis of an incoming document."""
    fichier_nom: str
    chemin_complet: str
    extension: str
    nature: DocumentNature
    nb_pages: int
    total_caracteres_texte: int
    total_images_integrees: int
    requires_vlm: bool
    recommandation_moteur: str
    details_pages: List[Dict[str, Any]] = []


def inspect_document(file_path: Path, min_chars_per_page: int = 50) -> InspectionResult:
    """
    Analyzes an incoming file to deterministically establish its technical nature
    and the optimal ingestion strategy.
    
    Classification rules:
      - .docx -> DOCX (Office native extraction via python-docx)
      - .png / .jpg / .jpeg / .tiff -> IMAGE_BRUTE (VLM required)
      - .pdf:
          * If total extracted characters < min_chars_per_page -> SCAN_PUR (VLM required)
          * If total text >= min_chars_per_page AND nb_images == 0 -> NATIF_PUR (Fast native parser)
          * If total text >= min_chars_per_page AND nb_images > 0 -> MIXTE (VLM recommended for stamps/corrections)
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")

    ext = path.suffix.lower()

    # 1. Word office documents
    if ext == ".docx":
        return InspectionResult(
            fichier_nom=path.name,
            chemin_complet=str(path.resolve()),
            extension=ext,
            nature=DocumentNature.DOCX,
            nb_pages=1,
            total_caracteres_texte=0,
            total_images_integrees=0,
            requires_vlm=False,
            recommandation_moteur="python-docx (native)",
        )

    # 2. Direct raster image files
    if ext in [".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"]:
        return InspectionResult(
            fichier_nom=path.name,
            chemin_complet=str(path.resolve()),
            extension=ext,
            nature=DocumentNature.IMAGE_BRUTE,
            nb_pages=1,
            total_caracteres_texte=0,
            total_images_integrees=1,
            requires_vlm=True,
            recommandation_moteur="vlm_gemini (multimodal)",
        )

    # 3. PDF documents (vector stream and bitmap layer inspection)
    if ext == ".pdf":
        try:
            doc = pymupdf.open(str(path))
        except Exception as e:
            return InspectionResult(
                fichier_nom=path.name,
                chemin_complet=str(path.resolve()),
                extension=ext,
                nature=DocumentNature.INCONNU,
                nb_pages=0,
                total_caracteres_texte=0,
                total_images_integrees=0,
                requires_vlm=True,
                recommandation_moteur="pdf_open_failure",
            )

        total_chars = 0
        total_images = 0
        details = []

        for idx, page in enumerate(doc):
            p_text = page.get_text().strip()
            p_chars = len(p_text)
            p_images = len(page.get_images())
            total_chars += p_chars
            total_images += p_images
            details.append({
                "page": idx + 1,
                "caracteres": p_chars,
                "images": p_images
            })

        nb_pages = len(doc)
        doc.close()

        # Deterministic classification decision
        seuil_texte_total = min_chars_per_page * max(1, nb_pages)
        
        if total_chars < seuil_texte_total:
            nature = DocumentNature.SCAN_PUR
            requires_vlm = True
            moteur = "vlm_gemini (multimodal - scan without extractable text)"
        elif total_images > 0:
            nature = DocumentNature.MIXTE
            requires_vlm = True
            moteur = "vlm_gemini (multimodal - overlaid bitmap/stamp/handwritten trace)"
        else:
            nature = DocumentNature.NATIF_PUR
            requires_vlm = False
            moteur = "pdfplumber (fast native vector ingestion)"

        return InspectionResult(
            fichier_nom=path.name,
            chemin_complet=str(path.resolve()),
            extension=ext,
            nature=nature,
            nb_pages=nb_pages,
            total_caracteres_texte=total_chars,
            total_images_integrees=total_images,
            requires_vlm=requires_vlm,
            recommandation_moteur=moteur,
            details_pages=details
        )

    # Unhandled formats
    return InspectionResult(
        fichier_nom=path.name,
        chemin_complet=str(path.resolve()),
        extension=ext,
        nature=DocumentNature.INCONNU,
        nb_pages=0,
        total_caracteres_texte=0,
        total_images_integrees=0,
        requires_vlm=False,
        recommandation_moteur="unsupported_format",
    )
