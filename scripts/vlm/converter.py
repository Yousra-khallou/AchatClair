"""
converter.py - PDF-to-image conversion and cryptographic hashing utilities.
Uses PyMuPDF (pymupdf / fitz) for high-fidelity rasterization without external poppler dependencies.
"""

import hashlib
from pathlib import Path
from typing import List, Tuple
from PIL import Image
import pymupdf


def compute_sha256(file_path: Path) -> str:
    """Compute the SHA-256 hash of a binary file."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def pdf_to_images(pdf_path: Path, dpi: int = 200) -> List[Tuple[int, Image.Image]]:
    """
    Convert each page of a PDF document into a high-resolution PIL Image.
    
    Args:
        pdf_path: Path to the PDF file.
        dpi: Sampling resolution (200 DPI recommended for OCR/VLM document extraction).
        
    Returns:
        List of tuples (1-based page number, PIL Image).
    """
    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF file not found: {pdf_path}")
        
    doc = pymupdf.open(str(pdf_path))
    images = []
    
    zoom = dpi / 72.0  # Base PDF resolution is 72 DPI
    mat = pymupdf.Matrix(zoom, zoom)
    
    for page_idx in range(len(doc)):
        page = doc[page_idx]
        pix = page.get_pixmap(matrix=mat, alpha=False)
        img = pix.pil_image()
        images.append((page_idx + 1, img))
        
    doc.close()
    return images
