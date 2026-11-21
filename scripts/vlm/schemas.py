"""
schemas.py - Modèles Pydantic pour l'extraction structurée VLM (Gemini / Multimodal).
Aligné avec le schéma PostgreSQL prod.* (init.sql) et le modèle métier AchatClair.
Utilise des structures compatibles avec l'API Google Gemini Developer (sans additionalProperties).
"""

from typing import Optional, List, Literal
from pydantic import BaseModel, Field


class KeyValue(BaseModel):
    """Paire clé-valeur pour capturer toute métadonnée ou mention non standard."""
    cle: str = Field(..., description="Nom de la mention ou du champ (ex: mode_reglement, rib, nom_transporteur)")
    valeur: str = Field(..., description="Valeur textuelle extraite")


class ExtractedCompany(BaseModel):
    """Informations sur une entreprise (fournisseur ou acheteur/client)."""
    nom: Optional[str] = Field(None, description="Raison sociale ou dénomination commerciale")
    ice: Optional[str] = Field(None, description="Identifiant Commun de l'Entreprise marocain (15 chiffres)")
    if_fiscal: Optional[str] = Field(None, description="Identifiant Fiscal marocain")
    rc: Optional[str] = Field(None, description="Numéro du Registre de Commerce et ville (ex: RC Casablanca 12345)")
    adresse: Optional[str] = Field(None, description="Adresse physique ou siège social")
    telephone: Optional[str] = Field(None, description="Numéro de téléphone de contact")


class ExtractedTotals(BaseModel):
    """Totaux financiers. Strictement NULL pour un Bon de Réception."""
    total_ht: float = Field(..., description="Total général hors taxes en MAD (dirhams)")
    total_tva: float = Field(..., description="Montant total de la TVA en MAD")
    total_ttc: float = Field(..., description="Total général toutes taxes comprises en MAD")


class ExtractedLine(BaseModel):
    """Ligne d'article ou de prestation dans le document."""
    numero_ligne: int = Field(..., description="Numéro d'ordre de la ligne (1, 2, 3...)")
    reference_produit: Optional[str] = Field(None, description="Référence ou code article (NULL si prestation)")
    designation: str = Field(..., description="Désignation ou description claire du produit/service")
    unite: Optional[str] = Field("piece", description="Unité de mesure (piece, rame, carton, forfait, etc.)")

    # Quantités selon le type de pièce
    quantite_commandee: Optional[float] = Field(None, description="Quantité commandée (sur BC, ou rappelée sur BR)")
    quantite_facturee: Optional[float] = Field(None, description="Quantité facturée (sur Facture)")
    quantite_recue: Optional[float] = Field(
        None, 
        description="Sur BR : Quantité physique livrée imprimée d'origine (même si raturée !)"
    )
    quantite_acceptee: Optional[float] = Field(None, description="Sur BR : Quantité acceptée après contrôle")
    restant_a_livrer: Optional[float] = Field(None, description="Sur BR : Solde restant à livrer")

    # Tarification (Strictement NULL sur Bon de Réception)
    prix_unitaire_ht: Optional[float] = Field(None, description="Prix unitaire HT en MAD (NULL sur BR)")
    remise_pct: Optional[float] = Field(None, description="Pourcentage de remise éventuelle")
    taux_tva: Optional[float] = Field(None, description="Taux de TVA en pourcentage (ex: 20, 14, 10, 7)")
    montant_ligne_ht: Optional[float] = Field(None, description="Montant total HT de la ligne en MAD (NULL sur BR)")

    page_source: int = Field(1, description="Page du document contenant cette ligne")
    bbox_normalisee: Optional[List[float]] = Field(
        None, 
        description="Boîte englobante normalisée [x0, y0, x1, y1] avec coordonnées dans [0, 1]"
    )
    score_confiance: Optional[float] = Field(1.0, description="Niveau de confiance estimé entre 0.0 et 1.0")

    # Attributs supplémentaires spécifiques à la ligne (ex: numéro de lot, numéro de série, date péremption)
    attributs_additionnels: List[KeyValue] = Field(
        default_factory=list,
        description="Détails supplémentaires imprévus sur la ligne (ex: 'num_serie', 'num_lot', 'garantie')"
    )


class ExtractedTrace(BaseModel):
    """Trace manuscrite, tampon, visa ou rature détectée sur le document."""
    trace_id: Optional[str] = Field(None, description="Identifiant unique de la trace (ex: trace-001)")
    type_trace: Literal['correction', 'signature', 'tampon', 'note', 'date_fill', 'checkbox', 'autre'] = Field(
        ..., 
        description="Nature de la trace"
    )
    effet: Literal['value_changed', 'occludes_value', 'reserve_note', 'proof_of_receipt', 'none'] = Field(
        'none',
        description="Effet métier : 'value_changed' si rature/correction modifiant un chiffre, 'proof_of_receipt' pour tampon/visa, 'none' sinon"
    )
    champ_cible: Optional[str] = Field(
        None, 
        description="Nom du champ impacté (ex: 'quantite_recue', 'total_ttc', 'date_reception')"
    )
    valeur_imprimee: Optional[str] = Field(
        None, 
        description="Valeur imprimée d'origine qui a été raturée ou corrigée (ex: '60')"
    )
    valeur_manuscrite: Optional[str] = Field(
        None, 
        description="Nouvelle valeur manuscrite inscrite à la main (ex: '55')"
    )
    texte_lu: Optional[str] = Field(
        None, 
        description="Transcription textuelle brute du tampon, de la note ou de l'annotation"
    )
    couleur_encre: Optional[str] = Field(
        None, 
        description="Couleur apparente de l'encre (blue, red, black, etc.)"
    )
    page: int = Field(1, description="Page sur laquelle apparaît la trace")
    bbox_normalisee: Optional[List[float]] = Field(
        None, 
        description="Boîte englobante normalisée [x0, y0, x1, y1] dans [0, 1]"
    )


class ExtractedDocument(BaseModel):
    """Document d'achat extrait par le VLM (Bon de Commande, Bon de Réception ou Facture)."""
    type_document: Literal['bon_commande', 'bon_reception', 'facture'] = Field(
        ..., 
        description="Type de pièce d'achat"
    )
    numero_piece: str = Field(..., description="Numéro officiel de la pièce (ex: BC-2026-002, BR-2026-002, FA-2026-0002)")
    date_piece: str = Field(..., description="Date du document au format YYYY-MM-DD")
    reference_commande: Optional[str] = Field(None, description="Numéro du Bon de Commande référencé")
    reference_bl: Optional[str] = Field(None, description="Numéro du Bon de Livraison/Réception référencé")

    fournisseur: Optional[ExtractedCompany] = Field(None, description="Émetteur de la pièce")
    client: Optional[ExtractedCompany] = Field(None, description="Destinataire / Acheteur")

    lignes: List[ExtractedLine] = Field(default_factory=list, description="Articles et lignes de prestations")
    totaux: Optional[ExtractedTotals] = Field(
        None, 
        description="Totaux financiers (obligatoire pour BC et Facture, STRICTEMENT NULL pour Bon de Réception)"
    )
    traces_manuscrites: List[ExtractedTrace] = Field(
        default_factory=list, 
        description="Tampons, signatures et annotations/ratures manuscrites"
    )

    # Filet de sécurité pour les champs imprévus en production
    champs_additionnels: List[KeyValue] = Field(
        default_factory=list,
        description="Tout champ ou mention légale supplémentaire non prévu dans le schéma standard (ex: 'mode_reglement', 'delai_paiement', 'iban', 'banque', 'nom_transporteur', 'penalites_retard', 'adresse_livraison')"
    )
