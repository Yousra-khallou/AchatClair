"""
converter.py - Utilitaires de conversion PDF vers images et hachage cryptographique.
Utilise PyMuPDF (pymupdf / fitz) pour un rendu d'image haute fidélité sans dépendance poppler externe.
"""

import hashlib
from pathlib import Path
from typing import List, Tuple
from PIL import Image
import pymupdf


def compute_sha256(file_path: Path) -> str:
    """Calcule le hash SHA-256 d'un fichier binaire."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def pdf_to_images(pdf_path: Path, dpi: int = 200) -> List[Tuple[int, Image.Image]]:
    """
    Convertit chaque page d'un document PDF en image PIL haute résolution.
    
    Args:
        pdf_path: Chemin absolu ou relatif vers le fichier PDF.
        dpi: Résolution d'échantillonnage (200 DPI recommandé pour OCR/VLM).
        
    Returns:
        Liste de tuples (numero_page_base_1, PIL_Image).
    """
    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        raise FileNotFoundError(f"Fichier PDF introuvable : {pdf_path}")
        
    doc = pymupdf.open(str(pdf_path))
    images = []
    
    zoom = dpi / 72.0  # Résolution de base PDF = 72 DPI
    mat = pymupdf.Matrix(zoom, zoom)
    
    for page_idx in range(len(doc)):
        page = doc[page_idx]
        pix = page.get_pixmap(matrix=mat, alpha=False)
        img = pix.pil_image()
        images.append((page_idx + 1, img))
        
    doc.close()
    return images
