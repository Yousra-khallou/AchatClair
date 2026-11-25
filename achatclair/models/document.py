"""Pydantic models for purchase-document lines, totals, and metadata."""

from decimal import Decimal
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .common import DocumentType, CompanyInfo, Provenance, to_decimal_2places


class DocumentTotals(BaseModel):
    """Financial totals; values may be absent when they cannot be read."""

    model_config = ConfigDict(populate_by_name=True)

    total_ht: Optional[Decimal] = Field(None, description="Net total excluding tax")
    total_tva: Optional[Decimal] = Field(None, description="Total value-added tax")
    total_ttc: Optional[Decimal] = Field(None, description="Gross total including tax")

    @field_validator("total_ht", "total_tva", "total_ttc", mode="before")
    @classmethod
    def parse_decimals(cls, value):
        return None if value is None else to_decimal_2places(value)

    def is_consistent(self, tolerance: Decimal = Decimal("0.05")) -> Optional[bool]:
        """Return None when a total is missing instead of reporting a false mismatch."""
        if self.total_ht is None or self.total_tva is None or self.total_ttc is None:
            return None
        return abs((self.total_ht + self.total_tva) - self.total_ttc) <= tolerance


class DocumentLine(BaseModel):
    """One item or service line, with fields specific to each document type."""

    model_config = ConfigDict(populate_by_name=True)

    numero_ligne: Optional[int] = Field(None, ge=1, description="Document line number, if available")
    reference_produit: Optional[str] = Field(None, description="Product reference; NULL for services")
    designation: str = Field(..., description="Item or service description")

    # Separate quantity fields retain their meaning across purchase orders, receipts, and invoices.
    quantite: Optional[Decimal] = Field(None, description="Ordered or invoiced quantity")
    quantite_commandee: Optional[Decimal] = Field(None, description="Ordered quantity, when shown on a receipt")
    quantite_recue: Optional[Decimal] = Field(None, description="Physically received quantity")
    quantite_acceptee: Optional[Decimal] = Field(None, description="Accepted quantity after inspection")
    restant_a_livrer: Optional[Decimal] = Field(None, description="Remaining quantity due")
    unite: Optional[str] = Field("piece", description="Unit of measure, such as piece, box, or service")

    # Goods receipts do not carry prices, so all price fields remain optional.
    prix_unitaire_ht: Optional[Decimal] = Field(None, description="Net unit price excluding tax")
    remise_pct: Optional[Decimal] = Field(None, description="Discount percentage, if shown")
    taux_tva: Optional[Decimal] = Field(None, description="Applicable tax rate")
    montant_ligne_ht: Optional[Decimal] = Field(None, description="Line total excluding tax")

    # Provenance lets reviewers trace extracted values to a page and region.
    page_source: int = Field(1, description="Source page number")
    provenance: Optional[Provenance] = Field(None, description="Source location and extraction details")

    @field_validator(
        "quantite", "quantite_commandee", "quantite_recue", "quantite_acceptee",
        "restant_a_livrer", "prix_unitaire_ht", "remise_pct", "taux_tva", "montant_ligne_ht",
        mode="before",
    )
    @classmethod
    def parse_quantities_and_amounts(cls, value):
        if value is None or value == "":
            return None
        return to_decimal_2places(value)

    @property
    def effective_quantity(self) -> Decimal:
        """Use the accepted quantity first, then received, then the generic quantity."""
        if self.quantite_acceptee is not None:
            return self.quantite_acceptee
        if self.quantite_recue is not None:
            return self.quantite_recue
        if self.quantite is not None:
            return self.quantite
        return Decimal("0.00")


class DocumentMetadata(BaseModel):
    """Normalized purchase document shared by extraction, storage, and reconciliation."""

    model_config = ConfigDict(populate_by_name=True)

    document_id: str = Field(..., description="Stable identifier for this document within its case")
    type_document: Optional[DocumentType] = Field(None, description="Document type, or NULL when uncertain")
    numero: Optional[str] = Field(None, description="Printed document number, if readable")
    date: Optional[str] = Field(None, description="Document date in ISO YYYY-MM-DD format, if readable")
    reference_commande: Optional[str] = Field(None, description="Related purchase-order number, if shown")
    reference_bl: Optional[str] = Field(None, description="Related delivery or receipt number, if shown")
    file: Optional[str] = Field(None, description="Source filename resolved by the database loader")
    template: Optional[str] = Field(None, description="Document-template identifier, if known")
    source_format: Optional[Literal["pdf_numerique", "pdf_scan", "docx", "jpg", "jpeg", "png"]] = Field(
        None,
        description="Input format; identify scanned PDFs explicitly when known",
    )
    moteur_extraction: Optional[str] = Field(None, description="Extraction engine name for auditability")
    version_moteur_extraction: Optional[str] = Field(None, description="Extraction engine version for reproducibility")
    sha256: Optional[str] = Field(None, description="SHA-256 of the original file, if already computed")
    s3_chemin: Optional[str] = Field(None, description="Object-storage key for the original file")

    supplier: Optional[CompanyInfo] = Field(None, description="Supplier information, when document-specific")
    buyer: Optional[CompanyInfo] = Field(None, description="Buyer information, when document-specific")
    lignes: List[DocumentLine] = Field(default_factory=list, description="Document line items")
    totaux: Optional[DocumentTotals] = Field(None, description="Financial totals; NULL for goods receipts")

    @model_validator(mode="after")
    def validate_document_integrity(self):
        """Reject prices on goods receipts while allowing an uncertain document type."""
        if self.type_document == DocumentType.BON_RECEPTION:
            if self.totaux is not None:
                raise ValueError(f"Goods receipt '{self.numero}' must not contain financial totals.")
            for line in self.lignes:
                if line.prix_unitaire_ht is not None or line.montant_ligne_ht is not None:
                    raise ValueError(
                        f"Goods receipt '{self.numero}' contains prices on line '{line.designation}'."
                    )
        return self

    def get_lines_map(self) -> Dict[str, DocumentLine]:
        """Index lines by product reference, falling back to normalized description."""
        return {
            line.reference_produit or line.designation.strip().lower(): line
            for line in self.lignes
        }
