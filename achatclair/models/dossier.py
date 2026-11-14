"""
dossier.py - Modèle complet d'un dossier d'achat (DossierAchat) conforme à la vérité terrain.
Gère les regroupements de pièces, les cumuls (réceptions et factures partielles) et la sérialisation JSON.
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
    Dossier d'achat complet regroupant le Bon de Commande, le(s) Bon(s) de Réception et la/les Facture(s).
    Correspond exactement au schéma de vérité terrain (truth.json) et sert de structure pivot pour le rapprochement.
    """
    model_config = ConfigDict(populate_by_name=True)

    case_id: str = Field(..., description="Identifiant unique du dossier (ex: dossier-001)")
    scenario: Optional[str] = Field(None, description="Nom du scénario de test (ex: S02_prix)")
    split: Optional[str] = Field("dev", description="Ensemble d'évaluation : dev ou eval_final")
    seed: Optional[int] = Field(None, description="Seed aléatoire de génération pour reproductibilité")
    currency: str = Field("MAD", description="Devise des montants (Dirham marocain)")
    rounding_rule: str = Field("ROUND_HALF_UP, 2 decimales, par ligne", description="Règle d'arrondi comptable")

    supplier: CompanyInfo = Field(..., description="Fournisseur rattaché au dossier")
    buyer: CompanyInfo = Field(..., description="Acheteur / Établissement client")

    documents: List[DocumentMetadata] = Field(default_factory=list, description="Liste des 3 pièces liées")
    expected_alerts: List[ReconciliationAlert] = Field(default_factory=list, description="Vérité terrain des anomalies injectées")
    expected_status: ReconciliationStatus = Field(ReconciliationStatus.AUCUN_ECART, description="Statut attendu du dossier")
    hand_traces: List[Dict[str, Any]] = Field(default_factory=list, description="Traces manuscrites annotées présentes")

    # =========================================================================
    # ACCESSEURS MÉTIER POUR LE MOTEUR DE RAPPROCHEMENT
    # =========================================================================

    def get_bon_commande(self) -> Optional[DocumentMetadata]:
        """Retourne le bon de commande principal du dossier."""
        for d in self.documents:
            if d.type_document == DocumentType.BON_COMMANDE:
                return d
        return None

    def get_bons_reception(self) -> List[DocumentMetadata]:
        """Retourne l'ensemble des bons de réception (gère les réceptions partielles)."""
        return [d for d in self.documents if d.type_document == DocumentType.BON_RECEPTION]

    def get_factures(self) -> List[DocumentMetadata]:
        """Retourne l'ensemble des factures du dossier (gère la facturation échelonnée)."""
        return [d for d in self.documents if d.type_document == DocumentType.FACTURE]

    def cumul_quantites_receptionnees(self) -> Dict[str, Decimal]:
        """
        Calcule le cumul des quantités reçues et acceptées par article (Règle R02 / S10).
        Clé : référence produit (ou désignation normalisée si réf absente).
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
        Calcule le cumul des quantités facturées par article sur l'ensemble des factures.
        """
        cumul = {}
        for fac in self.get_factures():
            for l in fac.lignes:
                key = l.reference_produit if l.reference_produit else l.designation.strip().lower()
                qty = l.quantite if l.quantite is not None else Decimal("0.00")
                cumul[key] = cumul.get(key, Decimal("0.00")) + qty
        return cumul

    # =========================================================================
    # SÉRIALISATION / DÉSÉRIALISATION
    # =========================================================================

    @classmethod
    def from_truth_json(cls, json_path: Path) -> "DossierAchat":
        """Charge un dossier d'achat directement à partir d'un fichier truth.json."""
        with open(json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return cls.model_validate(data)

    def to_truth_json(self, output_path: Path) -> None:
        """Exporte le dossier au format JSON conforme."""
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(self.model_dump_json(indent=2, by_alias=True))

