"""
app.py - Interface Utilisateur Streamlit pour AchatClair.
Visualisation côte-à-côte, examen des alertes de rapprochement et validation humaine.
Principe : 'L'IA extrait. Le code contrôle. L'humain valide.'
"""

import json
from pathlib import Path
from decimal import Decimal
# pyrefly: ignore[missing-import]
import streamlit as st
import pandas as pd

from achatclair.models import DossierAchat, ReconciliationStatus
from achatclair.reconciliation import ReconciliationEngine

# Configuration de la page
st.set_page_config(
    page_title="AchatClair - Rapprochement 3-Way Matching",
    page_icon="⚖️",
    layout="wide",
    initial_sidebar_state="expanded"
)

st.title("⚖️ AchatClair - Automatisation Documentaire & Rapprochement 3-Way")
st.caption("Principe directeur : **L'IA extrait. Le code contrôle. L'humain valide.** (Version 1.0)")

# Initialisation du moteur
engine = ReconciliationEngine(price_tolerance_mad=Decimal("0.00"), total_tolerance_mad=Decimal("0.05"))

# Sidebar : Sélection du dossier
cases_dir = Path("corpus_final/cases") if Path("corpus_final/cases").exists() else Path("corpus/cases")
available_cases = [f.name for f in sorted(cases_dir.iterdir()) if f.is_dir() and (f / "truth.json").exists()]

st.sidebar.header("📁 Navigation Dossiers")
if not available_cases:
    st.error("Aucun dossier trouvé dans corpus/cases. Lancez d'abord la génération.")
    st.stop()

selected_case = st.sidebar.selectbox("Choisir un dossier d'achat :", available_cases, index=1)

# Chargement du dossier
case_path = cases_dir / selected_case / "truth.json"
dossier = DossierAchat.from_truth_json(case_path)

# En-tête du dossier sélectionné
col1, col2, col3, col4 = st.columns(4)
with col1:
    st.metric("Dossier ID", dossier.case_id)
with col2:
    st.metric("Scénario", dossier.scenario or "Standard")
with col3:
    st.metric("Split", dossier.split.upper())
with col4:
    st.metric("Fournisseur", dossier.supplier.name[:25] + "...")

st.markdown("---")

# Exécution du rapprochement
result = engine.reconcile(dossier)

# Affichage du statut
status_colors = {
    ReconciliationStatus.AUCUN_ECART: "🟢 Aucun écart détecté (Conforme)",
    ReconciliationStatus.ECART_DETECTE: "🔴 Écart détecté (Anomalie à arbitrer)",
    ReconciliationStatus.PIECES_MANQUANTES: "🟠 Pièces manquantes (Incomplet)",
    ReconciliationStatus.EXTRACTION_A_VERIFIER: "🟡 Extraction à vérifier (Doute IA / Réf)"
}
st.subheader(f"Statut Rapprochement : {status_colors.get(result.status, result.status.value)}")

# Section Alertes si écart
if result.alerts:
    st.warning(f"⚠️ **{len(result.alerts)} anomalie(s) détectée(s) par le moteur de contrôle :**")
    for alert in result.alerts:
        with st.expander(f"[{alert.rule}] Ligne : {alert.line_ref or 'Globale'} — {alert.note}", expanded=True):
            c_a, c_b = st.columns([2, 1])
            with c_a:
                st.write(f"**Valeurs comparées :** `{json.dumps(alert.values, ensure_ascii=False)}`")
                if alert.delta:
                    st.write(f"**Écart constaté :** `{alert.delta}` {alert.unit or ''}")
                st.write(f"**Pièces concernées :** {', '.join(alert.documents)} (Pages : {alert.pages})")
            with c_b:
                st.info(f"💡 **Action préconisée :**\n{alert.recommended_action or 'Vérification manuelle requise.'}")
else:
    st.success("✅ **3-Way Matching parfait :** Les prix, quantités et totaux concordent rigoureusement.")

st.markdown("---")

# Affichage côte-à-côte des 3 pièces
st.subheader("📄 Examen Côte-à-Côte des 3 Pièces Documentaires")

tab_bc, tab_br, tab_fac = st.tabs(["🛒 Bon de Commande (BC)", "📦 Bon de Réception (BR)", "🧾 Facture Fournisseur"])

bc = dossier.get_bon_commande()
br_list = dossier.get_bons_reception()
fac_list = dossier.get_factures()

with tab_bc:
    if bc:
        st.write(f"**Numéro :** `{bc.numero}` | **Date :** `{bc.date}`")
        df_bc = pd.DataFrame([{
            "Réf": l.reference_produit or "-",
            "Désignation": l.designation,
            "Qté": l.quantite,
            "Unité": l.unite,
            "P.U. HT (MAD)": l.prix_unitaire_ht,
            "Total HT (MAD)": l.montant_ligne_ht
        } for l in bc.lignes])
        st.dataframe(df_bc, use_container_width=True)
        if bc.totaux:
            st.write(f"**Total HT :** {bc.totaux.total_ht} MAD | **TVA :** {bc.totaux.total_tva} MAD | **Total TTC :** {bc.totaux.total_ttc} MAD")
    else:
        st.warning("Bon de commande absent.")

with tab_br:
    if br_list:
        for idx, br in enumerate(br_list, 1):
            st.write(f"**BR n°{idx} :** `{br.numero}` | **Date :** `{br.date}`")
            df_br = pd.DataFrame([{
                "Réf": l.reference_produit or "-",
                "Désignation": l.designation,
                "Qté Cde": l.quantite_commandee or l.quantite,
                "Qté Reçue": l.quantite_recue or l.quantite,
                "Qté Acceptée": l.quantite_acceptee or l.quantite,
                "Unité": l.unite
            } for l in br.lignes])
            st.dataframe(df_br, use_container_width=True)
    else:
        st.error("❌ Aucun Bon de Réception rattaché à ce dossier.")

with tab_fac:
    if fac_list:
        for idx, fac in enumerate(fac_list, 1):
            st.write(f"**Facture n°{idx} :** `{fac.numero}` | **Date :** `{fac.date}` | **Réf Cde :** `{fac.reference_commande or 'Non renseignée'}`")
            df_fac = pd.DataFrame([{
                "Réf": l.reference_produit or "-",
                "Désignation": l.designation,
                "Qté Facturée": l.quantite,
                "Unité": l.unite,
                "P.U. Facturé (MAD)": l.prix_unitair
                
# Section Validation Humaine
st.subheader("👤 Décision & Validation Humaine")
col_v1, col_v2, col_v3 = st.columns([1, 1, 2])

with col_v1:
    if st.button("✅ Approuver pour Paiement", type="primary", use_container_width=True):
        st.success(f"Dossier {dossier.case_id} validé par l'opérateur. Ordre de virement transmis.")

with col_v2:
    if st.button("🚫 Bloquer pour Litige / Avoir", use_container_width=True):
        st.error(f"Dossier {dossier.case_id} bloqué. Demande d'avoir initiée auprès de {dossier.supplier.name}.")

with col_v3:
    st.text_input("Commentaire de validation :", placeholder="Ex: Écart de 20 MAD accepté suite à accord commercial")

