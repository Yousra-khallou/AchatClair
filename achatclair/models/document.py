"""
document.py - Modèles Pydantic pour les lignes, totaux et pièces d'achat.
Conforme au schéma JSON commun (§ 9.1 et § 4 de la vérité terrain).
"""

from decimal import Decimal, ROUND_HALF_UP
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field, field_validator, model_validator, ConfigDict

from .common import (
    DocumentType, CompanyInfo, Provenance, to_decimal_2places, ROUND_EXP
)


class DocumentTotals(BaseModel):
    """Totaux financiers d'une pièce (BC ou Facture). Absent sur un Bon de Réception."""
    model_config = ConfigDict(populate_by_name=True)

    total_ht: Decimal = Field(..., description="Total général hors taxes en MAD")
    total_tva: Decimal = Field(..., description="Total de la taxe sur la valeur ajoutée en MAD")
    total_ttc: Decimal = Field(..., description="Total toutes taxes comprises en MAD")

    @field_validator("total_ht", "total_tva", "total_ttc", mode="before")
    @classmethod
    def parse_decimals(cls, v):
        if v is None:
            return None
        return to_decimal_2places(v)

    def is_consistent(self, tolerance: Decimal = Decimal("0.05")) -> bool:
        """Vérifie que total_ht + total_tva == total_ttc à une tolérance d'arrondi près."""
        diff = abs((self.total_ht + self.total_tva) - self.total_ttc)
        return diff <= tolerance


class DocumentLine(BaseModel):
    """
    Ligne d'article ou de prestation dans un document d'achat.
    Supporte les spécificités :
      - Bon de commande / Facture : prix_unitaire_ht, montant_ligne_ht, remise_pct
      - Bon de réception : AUCUN PRIX (null), quantite_recue, quantite_acceptee, restant_a_livrer
      - Prestation de service : reference_produit = null
    """
    model_config = ConfigDict(populate_by_name=True)

    reference_produit: Optional[str] = Field(None, description="Référence ou code article (null pour services)")
    designation: str = Field(..., description="Description / Libellé de l'article ou de la prestation")

    # Quantités
    quantite: Optional[Decimal] = Field(None, description="Quantité commandée ou facturée")
    quantite_commandee: Optional[Decimal] = Field(None, description="Pour BR : Quantité prévue sur BC")
    quantite_recue: Optional[Decimal] = Field(None, description="Pour BR : Quantité physiquement livrée")
    quantite_acceptee: Optional[Decimal] = Field(None, description="Pour BR : Quantité conforme après contrôle")
    restant_a_livrer: Optional[Decimal] = Field(None, description="Pour BR : Solde restant dû")
    unite: Optional[str] = Field("piece", description="Unité de mesure (piece, carton, rame, forfait, etc.)")

    # Tarification (Strictement null pour un Bon de Réception)
    prix_unitaire_ht: Optional[Decimal] = Field(None, description="Prix unitaire HT net (null sur BR)")
    remise_pct: Optional[Decimal] = Field(None, description="Taux de remise éventuel en %")
    taux_tva: Optional[Decimal] = Field(None, description="Taux de TVA applicable (20, 14, 10, 7)")
    montant_ligne_ht: Optional[Decimal] = Field(None, description="Montant total de la ligne HT (null sur BR)")

    # Provenance et audit
    page_source: int = Field(1, description="Page du document d'où provient la ligne")
    provenance: Optional[Provenance] = Field(None, description="Audit de localisation OCR/VLM")

    @field_validator(
        "quantite", "quantite_commandee", "quantite_recue", "quantite_acceptee",
        "restant_a_livrer", "prix_unitaire_ht", "remise_pct", "taux_tva", "montant_ligne_ht",
        mode="before"
    )
    @classmethod
    def parse_quantities_and_amounts(cls, v):
        if v is None or v == "":
            return None
        return to_decimal_2places(v)

    @property
    def effective_quantity(self) -> Decimal:
        """Retourne la quantité opérationnelle pertinente selon le contexte."""
        if self.quantite_acceptee is not None:
            return self.quantite_acceptee
        if self.quantite_recue is not None:
            return self.quantite_recue
        if self.quantite is not None:
            return self.quantite
        return Decimal("0.00")


class DocumentMetadata(BaseModel):
    """
    Représentation normalisée d'une pièce d'achat (BC, BR ou Facture).
    Sert de contrat d'échange commun entre l'extraction (OCR/LLM) et le moteur de contrôle.
    """
    model_config = ConfigDict(populate_by_name=True)

    document_id: str = Field(..., description="Identifiant unique du document (ex: doc-001)")
    type_document: DocumentType = Field(..., description="Type de pièce : bon_commande, bon_reception, facture")
    numero: str = Field(..., description="Numéro de pièce imprimé (BC-2026-001, FA-2026-0001, etc.)")
    date: str = Field(..., description="Date du document au format ISO YYYY-MM-DD")
    reference_commande: Optional[str] = Field(None, description="Numéro de commande lié (peut être absent sur facture)")
    reference_bl: Optional[str] = Field(None, description="Numéro du bon de livraison ou réception lié")
    file: Optional[str] = Field(None, description="Nom du fichier PDF ou image source")
    template: Optional[str] = Field(None, description="Identifiant du gabarit documentaire utilisé")

    supplier: Optional[CompanyInfo] = Field(None, description="Informations du fournisseur émetteur")
    buyer: Optional[CompanyInfo] = Field(None, description="Informations de l'acheteur / client")

    lignes: List[DocumentLine] = Field(default_factory=list, description="Ensemble des lignes d'articles")
    totaux: Optional[DocumentTotals] = Field(None, description="Totaux financiers (null pour bon_reception)")

    @model_validator(mode="after")
    def validate_document_integrity(self):
        """Vérifie la cohérence du modèle selon le type de pièce."""
        # Règle impérative 7 : Un bon de réception ne doit jamais contenir de prix
        if self.type_document == DocumentType.BON_RECEPTION:
            if self.totaux is not None:
                raise ValueError(f"Le Bon de Réception '{self.numero}' ne doit pas contenir de totaux financiers.")
            for l in self.lignes:
                if l.prix_unitaire_ht is not None or l.montant_ligne_ht is not None:
                    raise ValueError(f"Le Bon de Réception '{self.numero}' contient des prix sur la ligne '{l.designation}'.")
        return self

    def get_lines_map(self) -> Dict[str, DocumentLine]:
        """Indexe les lignes par référence produit (ou par désignation si réf absente)."""
        res = {}
        for l in self.lignes:
            key = l.reference_produit if l.reference_produit else l.designation.strip().lower()
            res[key] = l
        return res

