"""
reconciliation.py - Modèles pour les alertes, règles de contrôle et résultats de rapprochement.
Conforme au schéma d'alertes (§ 4 et § 6 du cahier des charges AchatClair).
"""

from decimal import Decimal
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field, ConfigDict

from .common import (
    RuleCode, ReconciliationStatus, AlertSeverity, TraceEffect
)


class ReconciliationAlert(BaseModel):
    """
    Alerte levée par le moteur de contrôle déterministe lors du 3-way matching.
    Indique la règle enfreinte, la ligne concernée, les valeurs comparées et la traçabilité documentaire.
    """
    model_config = ConfigDict(populate_by_name=True)

    rule: str = Field(..., description="Code de la règle : R01, R02, R03, R04, R05, R06, R07, F06")
    line_ref: Optional[str] = Field(None, description="Référence de l'article concerné (null si global au document)")
    values: Dict[str, Any] = Field(default_factory=dict, description="Valeurs comparées (ex: {'bc': '100.00', 'facture': '110.00'})")
    delta: Optional[str] = Field(None, description="Écart calculé (ex: '10.00' MAD ou '+2' unités)")
    unit: Optional[str] = Field(None, description="Unité de l'écart : MAD, piece, document, etc.")
    documents: List[str] = Field(default_factory=list, description="Identifiants des pièces sources comparées ['doc-001', 'doc-003']")
    pages: List[int] = Field(default_factory=list, description="Pages sources correspondantes [1, 1]")
    note: str = Field(..., description="Explication métier claire de l'anomalie détectée")
    severity: AlertSeverity = Field(AlertSeverity.WARNING, description="Niveau de gravité : info, warning, critical")
    recommended_action: Optional[str] = Field(None, description="Action préconisée (ex: 'Émettre un avoir fournisseur de 10.00 MAD')")


class ReconciliationSummary(BaseModel):
    """Synthèse financière et opérationnelle du rapprochement pour l'interface de validation."""
    total_ht_bc: Optional[Decimal] = None
    total_ttc_bc: Optional[Decimal] = None
    total_ht_facture: Optional[Decimal] = None
    total_ttc_facture: Optional[Decimal] = None
    delta_ttc: Optional[Decimal] = None
    nb_lignes_bc: int = 0
    nb_lignes_receptionnees: int = 0
    nb_lignes_facturees: int = 0
    taux_couverture_reception_pct: float = 100.0


class HumanValidation(BaseModel):
    """Journal d'audit de la validation humaine (Principe 'L'humain valide')."""
    is_validated: bool = False
    decision: Optional[str] = Field(None, description="'approuve_pour_paiement', 'bloque_pour_avoir', 'rejet'")
    validator_name: Optional[str] = None
    validation_date: Optional[str] = None
    comment: Optional[str] = None


class ReconciliationResult(BaseModel):
    """
    Résultat complet de l'évaluation ou du rapprochement d'un dossier d'achat.
    Conserve les alertes, le statut final, la synthèse et l'état de validation humaine.
    """
    model_config = ConfigDict(populate_by_name=True)

    case_id: str = Field(..., description="Identifiant du dossier d'achat (ex: dossier-007)")
    status: ReconciliationStatus = Field(..., description="Statut global : aucun_ecart_detecte, ecart_detecte, etc.")
    alerts: List[ReconciliationAlert] = Field(default_factory=list, description="Liste des alertes détectées")
    summary: Optional[ReconciliationSummary] = Field(None, description="Synthèse financière comparée")
    validation_humaine: HumanValidation = Field(default_factory=HumanValidation)

