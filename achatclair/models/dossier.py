"""
dossier.py - Complete purchase dossier model (DossierAchat) conforming to ground truth.
Handles document groupings, cumulative partial receipts/invoices, and JSON serialization.
"""

import json
from pathlib import Path
from decimal import Decimal
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field, ConfigDict

from .common import (
    CompanyInfo, ReconciliationStatus, DocumentType
)
from .document import DocumentMetadata, DocumentLine
from .reconciliation import ReconciliationAlert


class DossierAchat(BaseModel):
    """
    Complete purchase dossier grouping Purchase Order, Goods Receipt(s), and Invoice(s).
    Matches the ground truth schema (truth.json) and serves as the pivot structure for 3-way matching.
    """
    model_config = ConfigDict(populate_by_name=True)

    case_id: str = Field(..., description="Unique dossier identifier (e.g., dossier-001)")
    scenario: Optional[str] = Field(None, description="Test scenario name (e.g., S02_prix)")
    split: Optional[str] = Field("dev", description="Evaluation split: dev or eval_final")
    seed: Optional[int] = Field(None, description="Random generation seed for reproducibility")
    currency: str = Field("MAD", description="Monetary currency (Moroccan Dirham)")
    rounding_rule: str = Field("ROUND_HALF_UP, 2 decimales, par ligne", description="Accounting rounding rule")

    supplier: CompanyInfo = Field(..., description="Supplier company associated with the case")
    buyer: CompanyInfo = Field(..., description="Buyer / Purchasing client company")

    documents: List[DocumentMetadata] = Field(default_factory=list, description="List of linked documents")
    expected_alerts: List[ReconciliationAlert] = Field(default_factory=list, description="Ground truth of expected anomalies")
    expected_status: ReconciliationStatus = Field(ReconciliationStatus.AUCUN_ECART, description="Expected reconciliation status")
    hand_traces: List[Dict[str, Any]] = Field(default_factory=list, description="Annotated handwritten traces present")

    # =========================================================================
    # BUSINESS ACCESSORS FOR 3-WAY MATCHING RECONCILIATION
    # =========================================================================

    def get_bon_commande(self) -> Optional[DocumentMetadata]:
        """Return the primary Purchase Order of the case."""
        for d in self.documents:
            if d.type_document == DocumentType.BON_COMMANDE:
                return d
        return None

    def get_bons_reception(self) -> List[DocumentMetadata]:
        """Return all Goods Receipts (handles partial deliveries)."""
        return [d for d in self.documents if d.type_document == DocumentType.BON_RECEPTION]

    def get_factures(self) -> List[DocumentMetadata]:
        """Return all Invoices (handles installment and partial invoicing)."""
        return [d for d in self.documents if d.type_document == DocumentType.FACTURE]

    def cumul_quantites_receptionnees(self) -> Dict[str, Decimal]:
        """
        Calculate cumulative accepted and received quantities per article (Rule R02 / S10).
        Key: product reference (or normalized description if reference is missing).
        """
        cumul = {}
        for br in self.get_bons_reception():
            for l in br.lignes:
                key = l.reference_produit if l.reference_produit else l.designation.strip().lower()
                qty = l.effective_quantity
                cumul[key] = cumul.get(key, Decimal("0.00")) + qty
        return cumul

    def cumul_quantites_facturees(self) -> Dict[str, Decimal]:
        """
        Calculate cumulative billed quantities per article across all invoices.
        """
        cumul = {}
        for fac in self.get_factures():
            for l in fac.lignes:
                key = l.reference_produit if l.reference_produit else l.designation.strip().lower()
                qty = l.quantite if l.quantite is not None else Decimal("0.00")
                cumul[key] = cumul.get(key, Decimal("0.00")) + qty
        return cumul

    # =========================================================================
    # SERIALIZATION / DESERIALIZATION
    # =========================================================================

    @classmethod
    def from_truth_json(cls, json_path: Path) -> "DossierAchat":
        """Load a purchase dossier directly from a truth.json file."""
        with open(json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return cls.model_validate(data)

    def to_truth_json(self, output_path: Path) -> None:
        """Export the dossier to a compliant JSON file."""
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(self.model_dump_json(indent=2, by_alias=True))
