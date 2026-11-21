"""
detector.py - Détecteur autonome de nature documentaire pour la production.
Détermine automatiquement si un document reçu (PDF, image, docx) est nativement numérique,
un scan pur, ou un document mixte (avec tampons/ratures superposés), SANS aucun fichier manifest.
"""

from enum import Enum
from pathlib import Path
from typing import Dict, Any, List
from pydantic import BaseModel
import pymupdf


class DocumentNature(str, Enum):
    NATIF_PUR = "natif_pur"        # PDF vectoriel 100% numérique sans calque image
    SCAN_PUR = "scan_pur"          # Scan, photo ou image rasterisée (texte extrait < seuil)
    MIXTE = "mixte"                # PDF numérique contenant des images superposées (tampons, ratures, signatures)
    IMAGE_BRUTE = "image_brute"    # Fichier image direct (PNG, JPG, TIFF)
    DOCX = "docx"                  # Document Word bureautique
    INCONNU = "inconnu"            # Format non reconnu


class InspectionResult(BaseModel):
    """Résultat de l'analyse structurelle du fichier entrant."""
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
    Analyse un fichier entrant pour déterminer de façon autonome et déterministe
    sa nature technique et la stratégie d'ingestion optimale.
    
    Règles de classification :
      - .docx -> DOCX (extraction bureautique python-docx)
      - .png / .jpg / .jpeg / .tiff -> IMAGE_BRUTE (VLM obligatoire)
      - .pdf :
          * Si texte extrait total < min_chars_per_page -> SCAN_PUR (VLM obligatoire)
          * Si texte extrait >= min_chars_per_page ET nb_images == 0 -> NATIF_PUR (Ingestion native rapide)
          * Si texte extrait >= min_chars_per_page ET nb_images > 0 -> MIXTE (VLM recommandé pour tampons/ratures)
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Fichier introuvable : {path}")

    ext = path.suffix.lower()

    # 1. Traitement des fichiers bureautiques Word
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
            recommandation_moteur="python-docx (natif)",
        )

    # 2. Traitement des images brutes directes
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

    # 3. Traitement des fichiers PDF (Inspection du flux vectoriel et bitmap)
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
                recommandation_moteur="echec_ouverture_pdf",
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

        # Décision de classification déterministe
        seuil_texte_total = min_chars_per_page * max(1, nb_pages)
        
        if total_chars < seuil_texte_total:
            nature = DocumentNature.SCAN_PUR
            requires_vlm = True
            moteur = "vlm_gemini (multimodal - scan sans texte extractible)"
        elif total_images > 0:
            nature = DocumentNature.MIXTE
            requires_vlm = True
            moteur = "vlm_gemini (multimodal - présence de calque image/tampon/rature)"
        else:
            nature = DocumentNature.NATIF_PUR
            requires_vlm = False
            moteur = "pdfplumber (ingestion native vectorielle rapide)"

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

    # Autre format non géré
    return InspectionResult(
        fichier_nom=path.name,
        chemin_complet=str(path.resolve()),
        extension=ext,
        nature=DocumentNature.INCONNU,
        nb_pages=0,
        total_caracteres_texte=0,
        total_images_integrees=0,
        requires_vlm=False,
        recommandation_moteur="format_non_supporte",
    )
