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

    def reconcile(
        self,
        dossier: DossierAchat,
        known_invoices_registry: Optional[Set[str]] = None,
        known_invoice_hashes: Optional[Set[str]] = None,
        invoice_hashes: Optional[Dict[str, str]] = None,
    ) -> ReconciliationResult:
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

        # F06 follows the report: flag line items that have no product reference.
        for document in dossier.documents:
            for line in document.lignes:
                if not line.reference_produit:
                    if status == ReconciliationStatus.AUCUN_ECART:
                        status = ReconciliationStatus.EXTRACTION_A_VERIFIER
                    alerts.append(ReconciliationAlert(
                        rule=RuleCode.F06_REFERENCE_PRODUIT_MANQUANTE.value,
                        line_ref=line.designation,
                        values={"product_reference": None, "description": line.designation},
                        delta="Référence produit absente",
                        unit="champ_documentaire",
                        documents=[document.document_id],
                        pages=[line.page_source],
                        note="Ligne sans référence article, selon la règle F06 du rapport.",
                        severity=AlertSeverity.INFO,
                        recommended_action="Vérifier la référence produit dans le bon de commande."
                    ))

        # Si les pièces minimales ne permettent pas un rapprochement ligne à ligne, on retourne
        if bc is None or len(fac_list) == 0:
            return ReconciliationResult(
                case_id=dossier.case_id,
                status=status,
                alerts=alerts
            )

        # ---------------------------------------------------------------------
        # RÈGLE R06 : Contrôle de suspicion de doublon
        # ---------------------------------------------------------------------
        seen_number_keys: Set[str] = set()
        seen_hashes: Set[str] = set()
        registered_hashes = known_invoice_hashes or set()
        invoice_hashes = invoice_hashes or {}
        for fac in fac_list:
            supplier_identity = dossier.supplier.ice or dossier.supplier.name.strip().casefold()
            number_key = f"{supplier_identity}_{fac.numero}" if fac.numero else None
            file_hash = invoice_hashes.get(fac.document_id) or fac.sha256
            duplicate_number = bool(
                number_key and (
                    (known_invoices_registry is not None and number_key in known_invoices_registry)
                    or number_key in seen_number_keys
                )
            )
            duplicate_hash = bool(
                file_hash and (file_hash in registered_hashes or file_hash in seen_hashes)
            )
            if number_key:
                seen_number_keys.add(number_key)
            if file_hash:
                seen_hashes.add(file_hash)
            if duplicate_number or duplicate_hash:
                status = ReconciliationStatus.ECART_DETECTE
                reason = "Même numéro fournisseur/facture" if duplicate_number else "Même empreinte SHA-256"
                alerts.append(ReconciliationAlert(
                    rule=RuleCode.R06_DOUBLON.value,
                    line_ref=None,
                    values={
                        "numero_facture": fac.numero,
                        "supplier_ice": dossier.supplier.ice,
                        "sha256": file_hash,
                    },
                    delta=f"Facture déjà enregistrée : {reason}",
                    unit="unicite_facture",
                    documents=[fac.document_id],
                    pages=[1],
                    note="Suspicion de doublon : même numéro fournisseur/facture ou même empreinte SHA-256.",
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
        # ---------------------------------------------------------------------
        # R04 checks both billed items and received items against the purchase order.
        # ---------------------------------------------------------------------
        for source_document in [*br_list, *fac_list]:
            for item_line in source_document.lignes:
                key = item_line.reference_produit if item_line.reference_produit else item_line.designation.strip().lower()
                if key not in bc_map:
                    status = ReconciliationStatus.ECART_DETECTE
                    is_invoice = source_document.type_document == DocumentType.FACTURE
                    alerts.append(ReconciliationAlert(
                        rule=RuleCode.R04_PRODUIT_NON_COMMANDE.value,
                        line_ref=item_line.reference_produit or item_line.designation,
                        values={"bc": None, "facture" if is_invoice else "reception": item_line.designation},
                        delta="Article absent du bon de commande",
                        unit="article",
                        documents=[bc.document_id, source_document.document_id],
                        pages=[1, item_line.page_source],
                        note=f"Ligne de {'facture' if is_invoice else 'réception'} ('{item_line.designation}') sans correspondance au bon de commande.",
                        severity=AlertSeverity.CRITICAL,
                        recommended_action="Refuser la ligne et demander une facture rectificative."
                    ))

        # ---------------------------------------------------------------------
        # RÈGLES R01, R02, R03 : Contrôle ligne par ligne
        # ---------------------------------------------------------------------
        for key, l_bc in bc_map.items():
            ref = l_bc.reference_produit
            pu_bc = l_bc.prix_unitaire_ht or Decimal("0.00")
            qte_bc = l_bc.quantite or l_bc.quantite_commandee or Decimal("0.00")

            qte_acceptee_totale = cumul_rec.get(key, Decimal("0.00"))
            qte_recue_totale = sum(
                (line.quantite_recue if line.quantite_recue is not None else line.quantite or Decimal("0.00"))
                for receipt in br_list
                for line in receipt.lignes
                if (line.reference_produit or line.designation.strip().lower()) == key
            )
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
            if br_list and qte_facturee_totale > qte_acceptee_totale:
                status = ReconciliationStatus.ECART_DETECTE
                delta_q = qte_facturee_totale - qte_acceptee_totale
                alerts.append(ReconciliationAlert(
                    rule=RuleCode.R02_QUANTITE.value,
                    line_ref=ref,
                    values={"reception_acceptee": str(qte_acceptee_totale), "facture": str(qte_facturee_totale)},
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
