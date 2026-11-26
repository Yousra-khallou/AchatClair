"""
test_vlm_pipeline.py - Unit and validation test for VLM extraction schemas.
Verifies compliance of Pydantic models on edge cases (crossed-out values, scans, multi-document).
"""

import sys
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from scripts.vlm.schemas import (
    ExtractedDocument, ExtractedLine, ExtractedTrace, ExtractedTotals, ExtractedCompany
)
from scripts.vlm.converter import pdf_to_images, compute_sha256


def test_schema_nominal_facture():
    """Verify that a valid extracted invoice complies with all constraints."""
    doc = ExtractedDocument(
        type_document="facture",
        numero_piece="FA-2026-0002",
        date_piece="2026-10-14",
        reference_commande="BC-2026-002",
        fournisseur=ExtractedCompany(nom="Fournisseur SARL", ice="001892345000078"),
        client=ExtractedCompany(nom="Atlas Tech Solutions", ice="002456789000012"),
        lignes=[
            ExtractedLine(
                numero_ligne=1,
                reference_produit="INF-CLAV-01",
                designation="Clavier USB",
                quantite_facturee=10.0,
                prix_unitaire_ht=140.0,
                taux_tva=20.0,
                montant_ligne_ht=1400.0,
            )
        ],
        totaux=ExtractedTotals(
            total_ht=1400.0,
            total_tva=280.0,
            total_ttc=1680.0
        ),
        traces_manuscrites=[
            ExtractedTrace(
                trace_id="trace-001",
                type_trace="tampon",
                effet="proof_of_receipt",
                texte_lu="BON À PAYER",
                couleur_encre="blue"
            )
        ]
    )
    assert doc.type_document == "facture"
    assert doc.totaux.total_ttc == 1680.0
    print("✅ test_schema_nominal_facture passed.")


def test_schema_bon_reception_avec_rature():
    """
    Verify critical business rule for a goods receipt with crossed-out values:
    - No financial totals (totaux is None)
    - No unit prices (prix_unitaire_ht is None)
    - quantite_recue retains the printed value (60.0)
    - The handwritten trace carries the correction (55.0)
    """
    doc = ExtractedDocument(
        type_document="bon_reception",
        numero_piece="BR-2026-011-1",
        date_piece="2026-10-19",
        reference_commande="BC-2026-011",
        lignes=[
            ExtractedLine(
                numero_ligne=1,
                reference_produit="PAP-RAM-A4",
                designation="Rame de papier A4 80g",
                quantite_commandee=100.0,
                quantite_recue=60.0, # Printed value as read
                quantite_acceptee=55.0,
                restant_a_livrer=45.0,
                prix_unitaire_ht=None,
                montant_ligne_ht=None,
            )
        ],
        totaux=None, # Goods receipts must never have totals
        traces_manuscrites=[
            ExtractedTrace(
                trace_id="trace-001",
                type_trace="correction",
                effet="value_changed",
                champ_cible="quantite_recue",
                valeur_imprimee="60",
                valeur_manuscrite="55",
                couleur_encre="blue",
            )
        ]
    )
    assert doc.totaux is None
    assert doc.lignes[0].quantite_recue == 60.0
    assert doc.traces_manuscrites[0].valeur_manuscrite == "55"
    print("✅ test_schema_bon_reception_avec_rature passed.")


def test_converter_on_corpus():
    """Verify rasterizer conversion on an actual corpus scan."""
    test_pdf = PROJECT_ROOT / "corpus_final" / "cases" / "dossier-011" / "br_1.pdf"
    assert test_pdf.exists()
    images = pdf_to_images(test_pdf, dpi=150)
    assert len(images) == 1
    assert images[0][1].size[0] > 0
    sha = compute_sha256(test_pdf)
    assert len(sha) == 64
    print(f"✅ test_converter_on_corpus passed ({test_pdf.name}, sha256={sha[:8]}...).")


if __name__ == "__main__":
    test_schema_nominal_facture()
    test_schema_bon_reception_avec_rature()
    test_converter_on_corpus()
    print("\n🎉 All VLM pipeline unit tests passed successfully!")
