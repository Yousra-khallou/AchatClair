"""
schemas.py - Pydantic models for VLM structured extraction (Gemini / Multimodal).
Aligned with the PostgreSQL prod.* database schema (init.sql) and AchatClair business models.
Compatible with Google Gemini Developer API (without unsupported additionalProperties).
"""

from typing import Optional, List, Literal
from pydantic import BaseModel, Field


class KeyValue(BaseModel):
    """Key-value pair to capture any non-standard metadata or unmapped field."""
    cle: str = Field(..., description="Name of the mention or property (e.g., payment_terms, rib, carrier_name)")
    valeur: str = Field(..., description="Extracted textual value")


class ExtractedCompany(BaseModel):
    """Company identification details (supplier or buyer/client)."""
    nom: Optional[str] = Field(None, description="Company legal name or trade name")
    ice: Optional[str] = Field(None, description="Moroccan Common Enterprise Identifier (15 digits)")
    if_fiscal: Optional[str] = Field(None, description="Moroccan Tax Identification Number")
    rc: Optional[str] = Field(None, description="Trade Register number and city (e.g., RC Casablanca 12345)")
    adresse: Optional[str] = Field(None, description="Physical address or headquarters")
    telephone: Optional[str] = Field(None, description="Contact phone number")


class ExtractedTotals(BaseModel):
    """Financial totals. Strictly NULL for Goods Receipts (Bon de Réception)."""
    total_ht: float = Field(..., description="Grand total excluding tax in MAD (dirhams)")
    total_tva: float = Field(..., description="Total VAT amount in MAD")
    total_ttc: float = Field(..., description="Grand total including all taxes in MAD")


class ExtractedLine(BaseModel):
    """Article or service line item within the document."""
    numero_ligne: int = Field(..., description="Line sequence number (1, 2, 3...)")
    reference_produit: Optional[str] = Field(None, description="Product code or reference (NULL for service)")
    designation: str = Field(..., description="Clear description of the product or service")
    unite: Optional[str] = Field("piece", description="Unit of measurement (piece, carton, etc.)")

    # Quantities per document type
    quantite_commandee: Optional[float] = Field(None, description="Ordered quantity (on PO, or recalled on receipt)")
    quantite_facturee: Optional[float] = Field(None, description="Billed quantity (on invoice)")
    quantite_recue: Optional[float] = Field(
        None, 
        description="On receipt: physically received quantity printed originally (even if crossed out)"
    )
    quantite_acceptee: Optional[float] = Field(None, description="On receipt: accepted quantity after inspection")
    restant_a_livrer: Optional[float] = Field(None, description="On receipt: remaining quantity due")

    # Pricing (Strictly NULL on Goods Receipts)
    prix_unitaire_ht: Optional[float] = Field(None, description="Net unit price in MAD (NULL on receipt)")
    remise_pct: Optional[float] = Field(None, description="Discount percentage if any")
    taux_tva: Optional[float] = Field(None, description="VAT percentage rate (e.g., 20, 14, 10, 7)")
    montant_ligne_ht: Optional[float] = Field(None, description="Total net line amount in MAD (NULL on receipt)")

    page_source: int = Field(1, description="Source page number of this line item")
    bbox_normalisee: Optional[List[float]] = Field(
        None, 
        description="Normalized bounding box [x0, y0, x1, y1] with coordinates in [0, 1]"
    )
    score_confiance: Optional[float] = Field(1.0, description="Estimated confidence score between 0.0 and 1.0")

    # Additional line attributes (e.g., batch number, serial number, expiration date)
    attributs_additionnels: List[KeyValue] = Field(
        default_factory=list,
        description="Extra unanticipated line details (e.g., 'serial_number', 'batch_no', 'warranty')"
    )


class ExtractedTrace(BaseModel):
    """Handwritten mark, rubber stamp, signature, or correction detected on the document."""
    trace_id: Optional[str] = Field(None, description="Unique trace identifier (e.g., trace-001)")
    type_trace: Literal['correction', 'signature', 'tampon', 'note', 'date_fill', 'checkbox', 'autre'] = Field(
        ..., 
        description="Nature of the mark"
    )
    effet: Literal['value_changed', 'occludes_value', 'reserve_note', 'proof_of_receipt', 'none'] = Field(
        'none',
        description="Business impact: 'value_changed' for handwriting altering a number, 'proof_of_receipt' for stamp/signature"
    )
    champ_cible: Optional[str] = Field(
        None, 
        description="Impacted target field (e.g., 'quantite_recue', 'total_ttc', 'date_reception')"
    )
    valeur_imprimee: Optional[str] = Field(
        None, 
        description="Original printed value that was crossed out or modified (e.g., '60')"
    )
    valeur_manuscrite: Optional[str] = Field(
        None, 
        description="New handwritten value written by pen (e.g., '55')"
    )
    texte_lu: Optional[str] = Field(
        None, 
        description="Raw transcription of stamp text, note, or annotation"
    )
    couleur_encre: Optional[str] = Field(
        None, 
        description="Apparent ink color (blue, red, black, etc.)"
    )
    page: int = Field(1, description="Page number where the trace appears")
    bbox_normalisee: Optional[List[float]] = Field(
        None, 
        description="Normalized bounding box coordinates [x0, y0, x1, y1] in [0, 1]"
    )


class ExtractedDocument(BaseModel):
    """Purchase document extracted via VLM (Purchase Order, Goods Receipt, or Invoice)."""
    type_document: Literal['bon_commande', 'bon_reception', 'facture'] = Field(
        ..., 
        description="Purchase document type"
    )
    numero_piece: str = Field(..., description="Official document identifier (e.g., BC-2026-002, BR-2026-002, FA-2026-0002)")
    date_piece: str = Field(..., description="Document date in ISO format YYYY-MM-DD")
    reference_commande: Optional[str] = Field(None, description="Referenced Purchase Order number")
    reference_bl: Optional[str] = Field(None, description="Referenced Delivery Note / Goods Receipt number")

    fournisseur: Optional[ExtractedCompany] = Field(None, description="Document issuer / supplier")
    client: Optional[ExtractedCompany] = Field(None, description="Recipient / buyer")

    lignes: List[ExtractedLine] = Field(default_factory=list, description="Itemized article and service lines")
    totaux: Optional[ExtractedTotals] = Field(
        None, 
        description="Financial totals (required for PO and Invoice, STRICTLY NULL for Goods Receipt)"
    )
    traces_manuscrites: List[ExtractedTrace] = Field(
        default_factory=list, 
        description="Stamps, signatures, and handwritten notes or corrections"
    )

    # Safety net for unexpected fields in production
    champs_additionnels: List[KeyValue] = Field(
        default_factory=list,
        description="Any extra field or legal mention not present in standard schema (e.g., 'payment_method', 'iban', 'carrier')"
    )
