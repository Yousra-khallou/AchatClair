"""
engine.py - Moteur de rapprochement déterministe à 3 voies (3-Way Matching).
Exécute les règles R01 à R07 et F06 sur un DossierAchat pour produire un ReconciliationResult.
"""

from decimal import Decimal
from typing import List, Dict, Optional, Set
from ..models import (
    DossierAchat, DocumentMetadata, DocumentType,
    ReconciliationResult, ReconciliationStatus, ReconciliationAlert,
    ReconciliationSummary, RuleCode, AlertSeverity, to_decimal_2places
)


class ReconciliationEngine:
    """
    Moteur de contrôle déterministe d'AchatClair.
    Principe : 'L'IA extrait, le code contrôle, l'humain valide.'
    """

    def __init__(self, price_tolerance_mad: Decimal = Decimal("0.00"), total_tolerance_mad: Decimal = Decimal("0.05")):
        self.price_tolerance = price_tolerance_mad
        self.total_tolerance = total_tolerance_mad

    def reconcile(self, dossier: DossierAchat, known_invoices_registry: Optional[Set[str]] = None) -> ReconciliationResult:
        """
        Exécute l'ensemble des règles de contrôle sur le dossier d'achat.
        """
        alerts: List[ReconciliationAlert] = []
        status = ReconciliationStatus.AUCUN_ECART

        bc = dossier.get_bon_commande()
        br_list = dossier.get_bons_reception()
        fac_list = dossier.get_factures()

        # ---------------------------------------------------------------------
        # RÈGLE R07 : Contrôle des pièces manquantes
        # ---------------------------------------------------------------------
        if bc is None or len(br_list) == 0 or len(fac_list) == 0:
            status = ReconciliationStatus.PIECES_MANQUANTES
            missing = []
            if bc is None:
                missing.append("Bon de commande")
            if len(br_list) == 0:
                missing.append("Bon de réception")
            if len(fac_list) == 0:
                missing.append("Facture")

            alerts.append(ReconciliationAlert(
                rule=RuleCode.R07_PIECES_MANQUANTES.value,
                line_ref=None,
                values={
                    "bc": "present" if bc else "absent",
                    "br": f"{len(br_list)} present(s)" if br_list else "absent",
                    "facture": f"{len(fac_list)} present(s)" if fac_list else "absent"
                },
                delta=f"Piece(s) manquante(s) : {', '.join(missing)}",
                unit="document",
                documents=[d.document_id for d in dossier.documents],
                pages=[1],
                note="Rapprochement 3-way matching incomplet : pieces obligatoires manquantes.",
                severity=AlertSeverity.CRITICAL,
                recommended_action="Réclamer la pièce manquante auprès du fournisseur ou du magasin."
            ))

        # Si les pièces minimales ne permettent pas un rapprochement ligne à ligne, on retourne
        if bc is None or len(fac_list) == 0:
            return ReconciliationResult(
                case_id=dossier.case_id,
                status=status,
                alerts=alerts
            )

        # ---------------------------------------------------------------------
        # RÈGLE F06 : Contrôle de la référence commande sur la facture
        # ---------------------------------------------------------------------
        for fac in fac_list:
            if not fac.reference_commande:
                if status == ReconciliationStatus.AUCUN_ECART:
                    status = ReconciliationStatus.EXTRACTION_A_VERIFIER
                alerts.append(ReconciliationAlert(
                    rule=RuleCode.F06_AMBIGUITE_REF.value,
                    line_ref=None,
                    values={"bc_numero": bc.numero, "facture_ref_commande": None},
                    delta="Référence commande non renseignée sur la facture",
                    unit="champ_documentaire",
                    documents=[fac.document_id],
                    pages=[1],
                    note="Rapprochement contextuel par fournisseur et produits ; confirmation requise",
                    severity=AlertSeverity.WARNING,
                    recommended_action="Vérifier la concordance de la commande avec le gestionnaire achat."
                ))

        # ---------------------------------------------------------------------
        # RÈGLE R06 : Contrôle de suspicion de doublon
        # ---------------------------------------------------------------------
        if known_invoices_registry is not None:
            for fac in fac_list:
                key = f"{dossier.supplier.ice}_{fac.numero}"
                if key in known_invoices_registry:
                    status = ReconciliationStatus.ECART_DETECTE
                    alerts.append(ReconciliationAlert(
                        rule=RuleCode.R06_DOUBLON.value,
                        line_ref=None,
                        values={"numero_facture": fac.numero, "supplier_ice": dossier.supplier.ice},
                        delta="Numéro de facture déjà enregistré",
                        unit="unicite_facture",
                        documents=[fac.document_id],
                        pages=[1],
                        note="Suspicion de doublon : même numéro de facture et même fournisseur.",
                        severity=AlertSeverity.CRITICAL,
                        recommended_action="Bloquer le paiement et vérifier le registre comptable."
                    ))

        # ---------------------------------------------------------------------
        # RÈGLE R05 : Contrôle de cohérence interne des montants facture
        # ---------------------------------------------------------------------
        for fac in fac_list:
            if fac.totaux:
                sum_lines = sum((l.montant_ligne_ht or Decimal("0.00")) for l in fac.lignes)
                calc_ttc = fac.totaux.total_ht + fac.totaux.total_tva
                if abs(fac.totaux.total_ht - sum_lines) > self.total_tolerance:
                    status = ReconciliationStatus.ECART_DETECTE
                    alerts.append(ReconciliationAlert(
                        rule=RuleCode.R05_MONTANTS.value,
                        line_ref=None,
                        values={"somme_lignes_ht": str(sum_lines), "total_ht_affiche": str(fac.totaux.total_ht)},
                        delta=str(abs(fac.totaux.total_ht - sum_lines)),
                        unit="MAD",
                        documents=[fac.document_id],
                        pages=[1],
                        note="Incohérence interne facture : la somme des lignes HT diffère du total HT.",
                        severity=AlertSeverity.CRITICAL,
                        recommended_action="Rejeter la facture pour erreur de calcul arithmétique."
                    ))
                if abs(fac.totaux.total_ttc - calc_ttc) > self.total_tolerance:
                    status = ReconciliationStatus.ECART_DETECTE
                    alerts.append(ReconciliationAlert(
                        rule=RuleCode.R05_MONTANTS.value,
                        line_ref=None,
                        values={"ht_plus_tva": str(calc_ttc), "ttc_affiche": str(fac.totaux.total_ttc)},
                        delta=str(abs(fac.totaux.total_ttc - calc_ttc)),
                        unit="MAD",
                        documents=[fac.document_id],
                        pages=[1],
                        note="Incohérence interne facture : Total HT + TVA != Total TTC.",
                        severity=AlertSeverity.CRITICAL,
                        recommended_action="Demander au fournisseur une facture rectificative."
                    ))

        # Indexation des lignes de commande (BC)
        bc_map = bc.get_lines_map()
        cumul_rec = dossier.cumul_quantites_receptionnees()
        cumul_fac = dossier.cumul_quantites_facturees()

        # ---------------------------------------------------------------------
        # RÈGLE R04 : Produit facturé non commandé
        # ---------------------------------------------------------------------
        for fac in fac_list:
            for l_fac in fac.lignes:
                key = l_fac.reference_produit if l_fac.reference_produit else l_fac.designation.strip().lower()
                if key not in bc_map:
                    status = ReconciliationStatus.ECART_DETECTE
                    alerts.append(ReconciliationAlert(
                        rule=RuleCode.R04_PRODUIT_NON_COMMANDE.value,
                        line_ref=l_fac.reference_produit,
                        values={"bc": None, "facture": str(l_fac.montant_ligne_ht)},
                        delta=str(l_fac.montant_ligne_ht),
                        unit="MAD",
                        documents=[fac.document_id],
                        pages=[l_fac.page_source],
                        note=f"Ligne facturée ('{l_fac.designation}') sans bon de commande correspondant.",
                        severity=AlertSeverity.CRITICAL,
                        recommended_action="Refuser la ligne et demander une facture rectificative."
                    ))

        # ---------------------------------------------------------------------
        # RÈGLES R01, R02, R03 : Contrôle ligne par ligne
        # ---------------------------------------------------------------------
        for key, l_bc in bc_map.items():
            ref = l_bc.reference_produit
            pu_bc = l_bc.prix_unitaire_ht or Decimal("0.00")
            qte_bc = l_bc.quantite or Decimal("0.00")

            qte_recue_totale = cumul_rec.get(key, Decimal("0.00"))
            qte_facturee_totale = cumul_fac.get(key, Decimal("0.00"))

            # R01 : Contrôle du Prix Unitaire HT
            for fac in fac_list:
                l_fac = fac.get_lines_map().get(key)
                if l_fac and l_fac.prix_unitaire_ht is not None:
                    pu_fac = l_fac.prix_unitaire_ht
                    delta_p = pu_fac - pu_bc
                    if abs(delta_p) > self.price_tolerance:
                        status = ReconciliationStatus.ECART_DETECTE
                        alerts.append(ReconciliationAlert(
                            rule=RuleCode.R01_PRIX.value,
                            line_ref=ref,
                            values={"bc": str(pu_bc), "facture": str(pu_fac)},
                            delta=str(delta_p),
                            unit="MAD par unite",
                            documents=[bc.document_id, fac.document_id],
                            pages=[l_bc.page_source, l_fac.page_source],
                            note="Écart de prix unitaire HT ; ne pas additionner avec R02.",
                            severity=AlertSeverity.WARNING,
                            recommended_action=f"Contester le surcoût de {delta_p} MAD / unité auprès du fournisseur."
                        ))

            # R02 : Quantité facturée > Quantité reçue et acceptée
            if br_list and qte_facturee_totale > qte_recue_totale:
                status = ReconciliationStatus.ECART_DETECTE
                delta_q = qte_facturee_totale - qte_recue_totale
                alerts.append(ReconciliationAlert(
                    rule=RuleCode.R02_QUANTITE.value,
                    line_ref=ref,
                    values={"reception": str(qte_recue_totale), "facture": str(qte_facturee_totale)},
                    delta=str(delta_q),
                    unit=l_bc.unite or "piece",
                    documents=[br_list[0].document_id, fac_list[0].document_id],
                    pages=[1, 1],
                    note="Quantité facturée supérieure à la quantité réceptionnée et acceptée.",
                    severity=AlertSeverity.CRITICAL,
                    recommended_action=f"Demander un avoir pour les {delta_q} unités non réceptionnées."
                ))

            # R03 : Quantité reçue > Quantité commandée
            if br_list and qte_recue_totale > qte_bc:
                status = ReconciliationStatus.ECART_DETECTE
                delta_rec = qte_recue_totale - qte_bc
                alerts.append(ReconciliationAlert(
                    rule=RuleCode.R03_RECEPTION.value,
                    line_ref=ref,
                    values={"bc": str(qte_bc), "reception": str(qte_recue_totale)},
                    delta=str(delta_rec),
                    unit=l_bc.unite or "piece",
                    documents=[bc.document_id, br_list[0].document_id],
                    pages=[l_bc.page_source, 1],
                    note="Quantité réceptionnée supérieure à la commande initiale.",
                    severity=AlertSeverity.WARNING,
                    recommended_action="Régulariser par un avenant au bon de commande ou renvoyer le surplus."
                ))

        # Synthèse globale
        tot_fac_ttc = sum((fac.totaux.total_ttc if fac.totaux else Decimal("0.00")) for fac in fac_list)
        tot_bc_ttc = bc.totaux.total_ttc if bc.totaux else Decimal("0.00")
        summary = ReconciliationSummary(
            total_ht_bc=bc.totaux.total_ht if bc.totaux else None,
            total_ttc_bc=tot_bc_ttc,
            total_ht_facture=sum((fac.totaux.total_ht if fac.totaux else Decimal("0.00")) for fac in fac_list),
            total_ttc_facture=tot_fac_ttc,
            delta_ttc=to_decimal_2places(tot_fac_ttc - tot_bc_ttc),
            nb_lignes_bc=len(bc.lignes),
            nb_lignes_receptionnees=len(cumul_rec),
            nb_lignes_facturees=len(cumul_fac),
        )

        return ReconciliationResult(
            case_id=dossier.case_id,
            status=status,
            alerts=alerts,
            summary=summary
        )
