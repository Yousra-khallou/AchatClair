"""
engine.py - Deterministic 3-Way Matching reconciliation engine.
Executes business rules R01 through R07 and F06 on a DossierAchat to produce a ReconciliationResult.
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
    Deterministic control engine for AchatClair.
    Core principle: 'AI extracts, code controls, human validates.'
    """

    def __init__(
        self,
        price_tolerance_mad: Decimal = Decimal("0.00"),
        total_tolerance_mad: Decimal = Decimal("0.05"),
        **kwargs,
    ):
        self.price_tolerance = kwargs.get("price_tolerance", price_tolerance_mad)
        self.total_tolerance = kwargs.get("total_tolerance", total_tolerance_mad)

    def reconcile(
        self,
        dossier: DossierAchat,
        known_invoices_registry: Optional[Set[str]] = None,
        known_invoice_hashes: Optional[Set[str]] = None,
        invoice_hashes: Optional[Dict[str, str]] = None,
    ) -> ReconciliationResult:
        """
        Execute all 3-way matching control rules on the purchase dossier.
        """
        alerts: List[ReconciliationAlert] = []
        status = ReconciliationStatus.AUCUN_ECART

        bc = dossier.get_bon_commande()
        br_list = dossier.get_bons_reception()
        fac_list = dossier.get_factures()

        # ---------------------------------------------------------------------
        # RULE R07: Missing mandatory documents control
        # ---------------------------------------------------------------------
        if bc is None or len(br_list) == 0 or len(fac_list) == 0:
            status = ReconciliationStatus.PIECES_MANQUANTES
            missing = []
            if bc is None:
                missing.append("Purchase Order")
            if len(br_list) == 0:
                missing.append("Goods Receipt")
            if len(fac_list) == 0:
                missing.append("Invoice")

            alerts.append(ReconciliationAlert(
                rule=RuleCode.R07_PIECES_MANQUANTES.value,
                line_ref=None,
                values={
                    "bc": "present" if bc else "absent",
                    "br": f"{len(br_list)} present(s)" if br_list else "absent",
                    "facture": f"{len(fac_list)} present(s)" if fac_list else "absent"
                },
                delta=f"Missing document(s): {', '.join(missing)}",
                unit="document",
                documents=[d.document_id for d in dossier.documents],
                pages=[1],
                note="Incomplete 3-way matching: mandatory documents missing.",
                severity=AlertSeverity.CRITICAL,
                recommended_action="Request missing piece from supplier or warehouse."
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
                        delta="Missing product reference",
                        unit="document_field",
                        documents=[document.document_id],
                        pages=[line.page_source],
                        note="Line item missing product reference code (F06).",
                        severity=AlertSeverity.INFO,
                        recommended_action="Verify product reference against the purchase order."
                    ))

        # If baseline pieces do not allow line-by-line reconciliation, return early
        if bc is None or len(fac_list) == 0:
            return ReconciliationResult(
                case_id=dossier.case_id,
                status=status,
                alerts=alerts
            )

        # ---------------------------------------------------------------------
        # RULE R06: Duplicate invoice suspicion control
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
                reason = "Identical supplier/invoice number" if duplicate_number else "Identical SHA-256 fingerprint"
                alerts.append(ReconciliationAlert(
                    rule=RuleCode.R06_DOUBLON.value,
                    line_ref=None,
                    values={
                        "numero_facture": fac.numero,
                        "supplier_ice": dossier.supplier.ice,
                        "sha256": file_hash,
                    },
                    delta=f"Invoice already registered: {reason}",
                    unit="invoice_uniqueness",
                    documents=[fac.document_id],
                    pages=[1],
                    note="Duplicate suspicion: duplicate invoice number or identical file fingerprint.",
                    severity=AlertSeverity.CRITICAL,
                    recommended_action="Block payment and inspect accounting ledger."
                ))

        # ---------------------------------------------------------------------
        # RULE R05: Internal invoice arithmetic consistency control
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
                        note="Internal invoice inconsistency: sum of line items != Total HT.",
                        severity=AlertSeverity.CRITICAL,
                        recommended_action="Reject invoice for arithmetic calculation error."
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
                        note="Internal invoice inconsistency: Total HT + VAT != Total TTC.",
                        severity=AlertSeverity.CRITICAL,
                        recommended_action="Request a corrected invoice from the supplier."
                    ))

        # Indexing purchase order lines (BC)
        bc_map = bc.get_lines_map()
        # ---------------------------------------------------------------------
        # RULE R04: Both billed items and received items against the purchase order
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
                        delta="Article missing from purchase order",
                        unit="article",
                        documents=[bc.document_id, source_document.document_id],
                        pages=[1, item_line.page_source],
                        note=f"{'Invoice' if is_invoice else 'Receipt'} item ('{item_line.designation}') without matching Purchase Order line.",
                        severity=AlertSeverity.CRITICAL,
                        recommended_action="Refuse the line and request a revised invoice."
                    ))

        # Cumulative totals across receipts and invoices
        cumul_rec = dossier.cumul_quantites_receptionnees()
        cumul_fac = dossier.cumul_quantites_facturees()

        # ---------------------------------------------------------------------
        # RULES R01, R02, R03: Line-by-line 3-way matching controls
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

            # R01: Unit price control (PO vs Invoice)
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
                            unit="MAD per unit",
                            documents=[bc.document_id, fac.document_id],
                            pages=[l_bc.page_source, l_fac.page_source],
                            note="Unit price discrepancy (HT); do not add with R02.",
                            severity=AlertSeverity.WARNING,
                            recommended_action=f"Dispute price overcharge of {delta_p} MAD / unit with supplier."
                        ))

            # R02: Invoiced quantity > Accepted received quantity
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
                    note="Invoiced quantity exceeds accepted and inspected received quantity.",
                    severity=AlertSeverity.CRITICAL,
                    recommended_action=f"Request credit note for {delta_q} unreceived units."
                ))

            # R03: Received quantity > Ordered quantity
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
                    note="Received quantity exceeds initial purchase order quantity.",
                    severity=AlertSeverity.WARNING,
                    recommended_action="Regularize via purchase order amendment or return surplus."
                ))

        # Global totals summary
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

    def evaluate(self, dossier: DossierAchat) -> ReconciliationResult:
        """Alias for reconcile method to ensure API compatibility."""
        return self.reconcile(dossier)
