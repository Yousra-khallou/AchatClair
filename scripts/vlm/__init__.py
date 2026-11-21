"""
Module VLM AchatClair - Extraction multimodale pour documents d'achat non natifs (scans, photos, dégradations).
"""

from .schemas import ExtractedDocument, ExtractedLine, ExtractedTrace, ExtractedTotals, ExtractedCompany
from .converter import pdf_to_images, compute_sha256
from .extractor import VLMExtractor
from .detector import inspect_document, DocumentNature, InspectionResult

__all__ = [
    "ExtractedDocument",
    "ExtractedLine",
    "ExtractedTrace",
    "ExtractedTotals",
    "ExtractedCompany",
    "pdf_to_images",
    "compute_sha256",
    "VLMExtractor",
    "inspect_document",
    "DocumentNature",
    "InspectionResult",
]
