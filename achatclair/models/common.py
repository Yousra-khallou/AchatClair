"""
common.py - Types de base, énumérations et structures transversales pour AchatClair.
Garantit les types stricts, la sérialisation Decimal et la traçabilité spatiale/OCR.
"""

from enum import Enum
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field, field_validator, ConfigDict


ROUND_EXP = Decimal("0.01")


def to_decimal_2places(val: Any) -> Optional[Decimal]:
    """Convertit et arrondit à 2 décimales selon ROUND_HALF_UP."""
    if val is None or val == "":
        return None
    return Decimal(str(val)).quantize(ROUND_EXP, rounding=ROUND_HALF_UP)


class DocumentType(str, Enum):
    """Types de pièces d'achat prises en charge par AchatClair."""
    BON_COMMANDE = "bon_commande"
    BON_RECEPTION = "bon_reception"
    FACTURE = "facture"


class ReconciliationStatus(str, Enum):
    """Statut global du rapprochement pour un dossier d'achat."""
    AUCUN_ECART = "aucun_ecart_detecte"
    ECART_DETECTE = "ecart_detecte"
    PIECES_MANQUANTES = "pieces_manquantes"
    EXTRACTION_A_VERIFIER = "extraction_a_verifier"


class RuleCode(str, Enum):
    """Codes des règles déterministes de contrôle d'AchatClair (§ 6 Cahier des Charges)."""
    R01_PRIX = "R01"                     # PU facture != PU commande
    R02_QUANTITE = "R02"                 # Cumul facturé > Cumul reçu et accepté
    R03_RECEPTION = "R03"                # Physically received quantity > ordered quantity
    R04_PRODUIT_NON_COMMANDE = "R04"     # Invoiced or received line absent from the purchase order
    R05_MONTANTS = "R05"                 # Incohérence interne (Lignes != HT ou HT + TVA != TTC)
    R06_DOUBLON = "R06"                  # Doublon SHA-256 ou même (fournisseur, n° facture)
    R07_PIECES_MANQUANTES = "R07"        # BC, BR ou Facture manquant
    F06_REFERENCE_PRODUIT_MANQUANTE = "F06"  # Product reference missing from a document line


class AlertSeverity(str, Enum):
    """Niveau de sévérité d'une anomalie détectée."""
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class TraceEffect(str, Enum):
    """Effet d'une trace manuscrite ou tampon (§ 7.2 du cahier des charges)."""
    NONE = "none"
    OCCLUDES_VALUE = "occludes_value"
    VALUE_CHANGED = "value_changed"
    RESERVE_NOTE = "reserve_note"
    PROOF_OF_RECEIPT = "proof_of_receipt"
    NO_PROOF_OF_RECEIPT = "no_proof_of_receipt"
    INJECTION_TEXT = "injection_text"


class BoundingBox(BaseModel):
    """Coordonnées spatiales normalisées [ymin, xmin, ymax, xmax] ∈ [0.0, 1.0]."""
    ymin: float = Field(ge=0.0, le=1.0)
    xmin: float = Field(ge=0.0, le=1.0)
    ymax: float = Field(ge=0.0, le=1.0)
    xmax: float = Field(ge=0.0, le=1.0)

    @field_validator("ymax")
    @classmethod
    def check_height(cls, v, info):
        ymin = info.data.get("ymin", 0.0)
        if v < ymin:
            raise ValueError(f"ymax ({v}) doit être >= ymin ({ymin})")
        return v

    @field_validator("xmax")
    @classmethod
    def check_width(cls, v, info):
        xmin = info.data.get("xmin", 0.0)
        if v < xmin:
            raise ValueError(f"xmax ({v}) doit être >= xmin ({xmin})")
        return v


class Provenance(BaseModel):
    """Métadonnées de provenance et d'audit pour chaque valeur extraite."""
    page: int = Field(ge=1, description="Numéro de page source (1-based)")
    bbox: Optional[BoundingBox] = Field(None, description="Bounding box normalisée dans le document")
    confidence: Optional[float] = Field(None, ge=0.0, le=1.0, description="Score de confiance du moteur OCR/VLM")
    engine: Optional[str] = Field(None, description="Moteur utilisé : native, mineru, vlm_qwen, docling")
    raw_text: Optional[str] = Field(None, description="Texte brut extrait avant normalisation")


class CompanyInfo(BaseModel):
    """
    Identité d'une entreprise (Fournisseur ou Acheteur).
    Intègre les identifiants fiscaux et légaux marocains (ICE, IF, RC, Patente).
    """
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(..., description="Raison sociale de l'entreprise")
    ice: Optional[str] = Field(None, description="Identifiant Commun de l'Entreprise (15 chiffres)")
    if_fiscal: Optional[str] = Field(None, alias="if", description="Identifiant Fiscal (7 à 8 chiffres)")
    rc: Optional[str] = Field(None, description="Registre du Commerce (ex: RC Casablanca 123456)")
    patente: Optional[str] = Field(None, description="Numéro de Patente")
    cnss: Optional[str] = Field(None, description="Numéro d'affiliation CNSS")
    address: Optional[str] = Field(None, description="Adresse du siège ou établissement")
    city: Optional[str] = Field(None, description="Ville (Casablanca, Rabat, etc.)")
    postal_code: Optional[str] = Field(None, description="Code postal")
    phone: Optional[str] = Field(None, description="Téléphone professionnel")
    email: Optional[str] = Field(None, description="Email de contact")
    bank_name: Optional[str] = Field(None, description="Établissement bancaire")
    rib: Optional[str] = Field(None, description="RIB Bancaire (24 chiffres)")
    capital: Optional[str] = Field(None, description="Capital social en MAD")

