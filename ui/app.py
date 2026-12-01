"""AchatClair single-page review dashboard backed directly by PostgreSQL."""

from __future__ import annotations

import json
import os
import sys
from contextlib import contextmanager
from html import escape
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import psycopg2
from psycopg2.extras import RealDictCursor, Json
import streamlit as st

# Streamlit starts Python with /app/ui on sys.path; add the project root so shared modules under /app/scripts resolve.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))



DATABASE_URL = os.getenv("DATABASE_URL", "")

# Previous dashboard-polling approach retained for reference:
# from scripts.email_notifications import start_alert_email_worker
# English: notifications now dispatch from the pipeline after PostgreSQL commits each new result.
from scripts.email_notifications import prepare_alert_notifications, send_pending_alert_notifications


@contextmanager
def database_connection(database_url: str):
    """Open one short-lived connection and always release it after the query."""
    connection = psycopg2.connect(database_url, connect_timeout=4)
    try:
        with connection:
            yield connection
    finally:
        connection.close()

st.set_page_config(
    page_title="AchatClair | Purchase Control",
    layout="wide",
    initial_sidebar_state="collapsed",
)


def svg_icon(name: str, color: str = "currentColor", size: int = 22) -> str:
    """Return a small inline SVG icon so the interface never relies on emoji."""
    paths = {
        "file": '<path d="M13 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M13 2v7h7M8 13h8M8 17h8"/>',
        "check": '<path d="m5 12 4 4L19 6"/>',
        "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
        "alert": '<path d="m10.3 3.9-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.7-3.1l-8-14a2 2 0 0 0-3.4 0Z"/><path d="M12 9v4m0 4h.01"/>',
        "arrow": '<path d="M7 17 17 7M7 7h10v10"/>',
        "search": '<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>',
        "chevron": '<path d="m9 18 6-6-6-6"/>',
        "refresh": '<path d="M20 7v5h-5M4 17v-5h5"/><path d="M5.6 9a7 7 0 0 1 11.6-2L20 12M4 12l2.8 5a7 7 0 0 0 11.6-2"/>',
        "shield": '<path d="M12 22s8-4 8-11V5l-8-3-8 3v6c0 7 8 11 8 11Z"/><path d="m9 12 2 2 4-4"/>',
    }
    return (
        f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="1.7" stroke-linecap="round" '
        f'stroke-linejoin="round" aria-hidden="true">{paths.get(name, paths["file"])}</svg>'
    )


def apply_styles():
    st.markdown("""<style>
    .stApp {background:#f4f3ee;color:#18343a;}
    .block-container {max-width:1320px;padding:2.5rem 2.5rem 3rem;}
    [data-testid="stSidebar"] {background:#183f3b;}
    [data-testid="stSidebar"] * {color:#eef5ef !important;}
    [data-testid="stSidebar"] [role="radiogroup"] {gap:12px;}
    [data-testid="stSidebar"] [data-testid="stMarkdownContainer"] h2 {color:white!important;}
    h1,h2,h3 {letter-spacing:-.035em;color:#18343a;}
    .section-head {margin:24px 0 12px;}
    .section-title {font-size:21px;font-weight:700;color:#18343a;}
    .section-caption,.comparison-note {font-size:14px;color:#536963;line-height:1.6;}
    .metric-card {background:white;border:1px solid #e0e7e1;border-radius:12px;padding:20px;min-height:140px;}
    .metric-top {display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:14px;color:#536963;}
    .metric-icon {display:grid;place-items:center;width:36px;height:36px;border-radius:9px;flex-shrink:0;}
    .metric-value {font-size:34px;font-weight:750;margin-top:12px;color:#18343a;}
    .metric-foot {font-size:12px;color:#536963;}
    .source-card,.panel,.review-file-card {background:white;border:1px solid #dce5df;border-radius:12px;padding:18px;}
    .source-card.missing {border-style:dashed;}
    .source-title,.review-section-title {font-weight:700;font-size:15px;margin-bottom:10px;}
    .source-file {font-size:14px;font-weight:600;overflow-wrap:anywhere;margin-top:10px;}
    .source-meta,.review-file-meta {font-size:13px;color:#536963;display:block;}
    .source-missing {color:#9a641b;font-size:14px;}
    .alert-card {display:flex;gap:12px;background:white;border:1px solid #e0e7e1;border-left:4px solid #c76b43;border-radius:8px;padding:16px;margin:10px 0;}
    .alert-title {font-size:15px;font-weight:700;}.alert-detail {font-size:14px;line-height:1.65;color:#536963;overflow-wrap:anywhere;}
    .alert-severity {font-size:12px;font-weight:600;margin-left:auto;}.alert-icon {flex-shrink:0;}
    .review-file-card {display:flex;gap:12px;align-items:center;}.review-file-name {font-weight:700;display:block;}
    .review-hint,.review-line-label {background:#edf5ef;padding:12px;border-radius:8px;color:#34564e;margin:8px 0;}
    .empty-state {text-align:center;color:#536963;}.footer-note {display:flex;justify-content:space-between;color:#64748b;font-size:12px;margin-top:32px;}
    .stButton button, [data-testid="stFormSubmitButton"] button {border-radius:8px;min-height:42px;font-weight:600;}
    button[kind="primary"] {background:#176a60!important;color:white!important;border-color:#176a60!important;}
    [data-testid="stDialog"] [role="dialog"] {background:white;color:#18343a;}
    [data-testid="stVerticalBlockBorderWrapper"] {border-color:#e0e7e1;border-radius:12px;}

    .stApp {color-scheme:light;}
    [data-testid="stMain"] {background:#f4f3ee;color:#18343a;}
    [data-testid="stMain"] p, [data-testid="stMain"] label, [data-testid="stMain"] h1, [data-testid="stMain"] h2, [data-testid="stMain"] h3 {color:#18343a;}
    [data-testid="stSidebar"] {background:#fafbf8;border-right:1px solid #dce5df;}
    [data-testid="stSidebar"] * {color:#18343a !important;}
    [data-testid="stSidebar"] [data-testid="stMarkdownContainer"] h2 {color:#18343a!important;}
    [data-testid="stHeader"] {background:#f4f3ee;}
    [data-baseweb="input"], [data-baseweb="input"] > div, [data-baseweb="select"] > div, [data-baseweb="textarea"], input, textarea {background:#fff!important;color:#18343a!important;border-color:#d3dfd7!important;}
    [data-baseweb="select"] *, [data-baseweb="input"] *, [data-baseweb="textarea"] * {color:#18343a!important;}
    [data-baseweb="popover"], [role="listbox"], [role="option"] {background:white!important;color:#18343a!important;}
    [role="option"] * {color:#18343a!important;}
    [role="option"]:hover {background:#e7f1eb!important;}
    .stButton button, [data-testid="stFormSubmitButton"] button {background:#fff!important;color:#176a60!important;border:1px solid #bfd3c8!important;}
    .stButton button *, [data-testid="stFormSubmitButton"] button * {color:inherit!important;}
    .stButton button[kind="primary"], [data-testid="stFormSubmitButton"] button[kind="primary"] {background:#176a60!important;color:white!important;border-color:#176a60!important;}
    .stButton button:hover {border-color:#176a60!important;}
    [data-testid="stDialog"], [data-testid="stDialog"] [role="dialog"], [data-testid="stDialogContent"] {background:#fff!important;color:#18343a!important;color-scheme:light;}
    [data-testid="stDialog"] p, [data-testid="stDialog"] label {color:#18343a!important;}
    .ac-hero {background:linear-gradient(112deg,#153c3a,#205a51 65%,#70865e);border-radius:18px;padding:25px 30px;margin:0 0 22px;color:#fff;}
    .ac-hero strong {display:block;font-size:29px;letter-spacing:-.03em;color:white;}
    .ac-hero span {display:block;color:#e0ebe2;font-size:14px;margin-top:8px;}
    .ac-table-wrap {overflow:auto;max-height:490px;border:1px solid #dce5df;border-radius:12px;background:white;margin:10px 0 18px;}
    .ac-table {border-collapse:separate;border-spacing:0;width:100%;font-size:14px;color:#18343a;background:white;}
    .ac-table th {position:sticky;top:0;z-index:1;background:#eaf2ed;color:#34564e;text-align:left;font-weight:650;padding:13px 16px;border-bottom:1px solid #dce5df;}
    .ac-table td {padding:14px 16px;border-bottom:1px solid #edf0ed;vertical-align:top;overflow-wrap:anywhere;min-width:100px;max-width:380px;}
    .ac-table tr:last-child td {border-bottom:0;}.ac-table tbody tr:hover td {background:#f5faf6;}
    .ac-tag {display:inline-block;padding:5px 9px;border-radius:6px;font-size:12px;font-weight:650;background:#eef1ef;color:#536963;}
    .ac-tag.good {background:#e5f3e9;color:#176044;}.ac-tag.bad {background:#fbe9e6;color:#a13d36;}.ac-tag.warn {background:#fff1d8;color:#80570e;}

    /* English: align the app chrome with the supplied mockup and keep the workspace bright and compact. */
    .block-container {max-width:1380px;padding:1.1rem 2rem 2.5rem;}
    [data-testid="stSidebar"], [data-testid="collapsedControl"] {display:none!important;}
    [data-testid="stHeader"] {background:transparent;}
    .brand-lockup {display:flex;align-items:center;gap:12px;min-height:56px;}
    .brand-mark {display:grid;place-items:center;width:52px;height:52px;border-radius:15px;background:#176a60;color:#fff;font-size:14px;font-weight:800;box-shadow:0 8px 18px #123e3324;}
    .brand-name {font-size:19px;font-weight:750;color:#18343a;line-height:1.1;}
    .brand-sub {font-size:11px;letter-spacing:.13em;color:#78908a;margin-top:5px;}
    .connection-pill {display:inline-flex;align-items:center;gap:9px;float:right;background:#fff;border:1px solid #dce5df;border-radius:24px;padding:10px 14px;color:#536963;font-size:13px;white-space:nowrap;}
    .connection-dot {width:9px;height:9px;border-radius:50%;background:#d99a36;box-shadow:0 0 0 4px #fff0d5;}
    .ac-hero {position:relative;overflow:hidden;min-height:205px;display:flex;flex-direction:column;justify-content:center;background:linear-gradient(112deg,#153c3a,#205a51 65%,#70865e);border-radius:22px;padding:30px 36px;margin:16px 0 24px;color:#fff;box-shadow:0 16px 36px #23483b1f;}
    .ac-hero:after,.ac-hero:before {content:"";position:absolute;border:1px solid #d5e5ca38;border-radius:50%;pointer-events:none;}
    .ac-hero:before {width:290px;height:290px;right:9%;top:-180px;}
    .ac-hero:after {width:205px;height:205px;right:12%;top:-138px;}
    .ac-hero .hero-kicker {font-size:11px;font-weight:750;letter-spacing:.18em;color:#d7e5d1;text-transform:uppercase;margin-bottom:12px;}
    .ac-hero strong {position:relative;z-index:1;display:block;font-size:30px;letter-spacing:-.035em;color:white;}
    .ac-hero span {position:relative;z-index:1;display:block;max-width:660px;color:#e0ebe2;font-size:14px;line-height:1.65;margin-top:9px;}
    .metric-card {min-height:132px;border-radius:15px;padding:18px 20px;box-shadow:0 4px 14px #23483b08;}
    .metric-value {font-size:32px;}
    .section-head {margin:24px 0 10px;}
    .priority-row {padding:8px 0;border-bottom:1px solid #e5ebe6;}
    .priority-row:last-child {border-bottom:0;}
    .document-missing {font-size:12px;color:#956b2b;line-height:1.5;}
    .ac-tag.neutral {background:#eaf0f2;color:#42606c;}
    .stButton button {transition:background .16s ease,border-color .16s ease,transform .16s ease;}
    .stButton button:hover {transform:translateY(-1px);}
    @media (max-width:800px) {
      .block-container {padding:1rem 1rem 2rem;}
      .ac-hero {min-height:175px;padding:24px;border-radius:17px;}
      .ac-hero strong {font-size:24px;}
      .brand-sub {display:none;}
    }
    </style>""",unsafe_allow_html=True)


def _missing_fields(document: dict[str, Any]) -> list[str]:
    """List only absent database fields relevant to this document type."""
    missing = []
    for key, label in (("numero_piece", "Document number"), ("date_piece", "Document date")):
        if not document.get(key):
            missing.append(label)
    if document.get("type_document") in ("bon_commande", "facture"):
        for key, label in (("total_ht", "Subtotal (excl. tax)"), ("total_tva", "Tax total"), ("total_ttc", "Total (incl. tax)")):
            if document.get(key) is None:
                missing.append(label)
    if not document.get("type_document"):
        missing.append("Document type")
    if document.get("incomplete_line_count", 0):
        missing.append(f"Missing line-item data ({document['incomplete_line_count']})")
    if document.get("type_document") and not document.get("line_count", 0):
        missing.append("No line items were extracted")
    return missing


def _missing_line_fields(document_type: str | None, line: dict[str, Any]) -> list[tuple[str, str]]:
    """Return only line values required by the current document type and missing from PostgreSQL."""
    requirements = {
        "bon_commande": [("quantite_commandee", "Ordered quantity"), ("prix_unitaire_ht", "Unit price excl. tax"),
                          ("montant_ligne_ht", "Line amount excl. tax")],
        "facture": [("quantite_facturee", "Invoiced quantity"), ("prix_unitaire_ht", "Unit price excl. tax"),
                    ("montant_ligne_ht", "Line amount excl. tax")],
        "bon_reception": [("quantite_acceptee", "Accepted quantity")],
    }
    return [(key, label) for key, label in requirements.get(document_type or "", []) if line.get(key) is None]


@st.cache_data(ttl=10, show_spinner=False)
def get_dashboard_data(database_url: str) -> dict[str, Any]:
    """Load purchase-case summaries; the dashboard is organized around buying decisions, not file counts."""
    if not database_url:
        raise RuntimeError("DATABASE_URL is not configured for Streamlit.")
    with database_connection(database_url) as connection:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute("""
                WITH latest_execution AS (
                    SELECT DISTINCT ON (dossier_id) id, dossier_id, date_execution, statut_resultat
                    FROM prod.rapprochement_execution
                    ORDER BY dossier_id, date_execution DESC, id DESC
                ), line_review AS (
                    SELECT d.id AS document_id, COUNT(l.id) AS line_count,
                           COUNT(l.id) FILTER (WHERE
                             (d.type_document='bon_commande' AND (l.quantite_commandee IS NULL OR l.prix_unitaire_ht IS NULL OR l.montant_ligne_ht IS NULL)) OR
                             (d.type_document='facture' AND (l.quantite_facturee IS NULL OR l.prix_unitaire_ht IS NULL OR l.montant_ligne_ht IS NULL)) OR
                             (d.type_document='bon_reception' AND l.quantite_acceptee IS NULL)
                           ) AS incomplete_line_count
                    FROM prod.document d LEFT JOIN prod.ligne_document l ON l.document_id=d.id
                    GROUP BY d.id,d.type_document
                ), document_summary AS (
                    SELECT d.dossier_id, COUNT(*) AS document_count,
                           COUNT(*) FILTER (WHERE statut_traitement='a_relire' OR numero_piece IS NULL OR date_piece IS NULL
                             OR type_document IS NULL
                             OR (type_document IN ('bon_commande','facture') AND (total_ht IS NULL OR total_tva IS NULL OR total_ttc IS NULL))
                             OR COALESCE(lr.line_count,0)=0 OR COALESCE(lr.incomplete_line_count,0)>0) AS documents_to_review,
                           COUNT(*) FILTER (WHERE d.statut_traitement='echec_extraction') AS failed_documents,
                           SUM(d.total_ttc) FILTER (WHERE d.type_document='facture') AS invoice_total,
                           MAX(d.numero_piece) FILTER (WHERE d.type_document='facture') AS invoice_number,
                           BOOL_OR(d.type_document='bon_commande') AS has_purchase_order,
                           BOOL_OR(d.type_document='bon_reception') AS has_goods_receipt,
                           BOOL_OR(d.type_document='facture') AS has_invoice
                    FROM prod.document d
                    LEFT JOIN line_review lr ON lr.document_id=d.id
                    GROUP BY d.dossier_id
                ), alert_summary AS (
                    SELECT execution_id, COUNT(*) AS alert_count,
                           COUNT(*) FILTER (WHERE severite='critical') AS critical_count,
                           COUNT(*) FILTER (WHERE severite='warning') AS warning_count,
                           COUNT(*) FILTER (WHERE severite='info') AS information_count
                    FROM prod.alerte_controle GROUP BY execution_id
                )
                SELECT c.id::text AS id, c.reference_dossier, c.devise,
                       COALESCE(s.raison_sociale, 'Supplier not identified') AS supplier_name,
                       COALESCE(ds.document_count, 0) AS document_count,
                       COALESCE(ds.documents_to_review, 0) AS documents_to_review,
                       COALESCE(ds.failed_documents, 0) AS failed_documents,
                       ds.invoice_total, ds.invoice_number,
                       COALESCE(ds.has_purchase_order, FALSE) AS has_purchase_order,
                       COALESCE(ds.has_goods_receipt, FALSE) AS has_goods_receipt,
                       COALESCE(ds.has_invoice, FALSE) AS has_invoice,
                       le.id::text AS execution_id, le.date_execution, le.statut_resultat,
                       COALESCE(a.alert_count, 0) AS alert_count,
                       COALESCE(a.critical_count, 0) AS critical_count,
                       COALESCE(a.warning_count, 0) AS warning_count,
                       COALESCE(a.information_count, 0) AS information_count,
                       primary_alert.code_regle AS primary_alert_code,
                       primary_alert.message_anomalie AS primary_alert_message,
                       vh.decision AS human_decision, vh.validateur_nom
                FROM prod.dossier_achat c
                LEFT JOIN prod.entreprise s ON s.id=c.fournisseur_id
                LEFT JOIN document_summary ds ON ds.dossier_id=c.id
                LEFT JOIN latest_execution le ON le.dossier_id=c.id
                LEFT JOIN alert_summary a ON a.execution_id=le.id
                LEFT JOIN LATERAL (
                    SELECT ac.code_regle, ac.message_anomalie
                    FROM prod.alerte_controle ac
                    WHERE ac.execution_id=le.id
                    ORDER BY CASE ac.severite WHEN 'critical' THEN 1 WHEN 'warning' THEN 2 ELSE 3 END, ac.code_regle
                    LIMIT 1
                ) primary_alert ON TRUE
                LEFT JOIN prod.validation_humaine vh ON vh.execution_id=le.id
                ORDER BY COALESCE(le.date_execution, c.updated_at, c.created_at) DESC
            """)
            cases = [dict(row) for row in cursor.fetchall()]

    for case in cases:
        if case["critical_count"]:
            case["status_label"], case["status_class"] = "Critical discrepancy", "case-critical"
        elif case["warning_count"]:
            case["status_label"], case["status_class"] = "Discrepancy to review", "case-review"
        elif case["failed_documents"]:
            case["status_label"], case["status_class"] = "Processing failed", "case-neutral"
        elif case["documents_to_review"]:
            case["status_label"], case["status_class"] = "Extraction needs review", "case-review"
        elif case["statut_resultat"] == "pieces_manquantes":
            case["status_label"], case["status_class"] = "Required document missing", "case-review"
        elif case["statut_resultat"] == "aucun_ecart_detecte":
            case["status_label"], case["status_class"] = "No discrepancy found", "case-clear"
        elif case["statut_resultat"] == "extraction_a_verifier":
            case["status_label"], case["status_class"] = "Extraction needs review", "case-review"
        elif case["statut_resultat"] == "ecart_detecte":
            case["status_label"], case["status_class"] = "Discrepancy detected", "case-review"
        else:
            case["status_label"], case["status_class"] = "Awaiting processing", "case-neutral"
        is_anomaly = bool(case["critical_count"] or case["warning_count"] or case["statut_resultat"] == "ecart_detecte")
        is_review = bool(
            case["failed_documents"] or case["documents_to_review"]
            or case["statut_resultat"] in ("pieces_manquantes", "extraction_a_verifier")
        )
        is_pending = case["statut_resultat"] is None and not is_review
        case["dashboard_group"] = "anomaly" if is_anomaly else "review" if is_review else "pending" if is_pending else "clear"
        case["needs_action"] = bool(
            case["critical_count"] or case["warning_count"] or case["failed_documents"]
            or case["documents_to_review"] or case["statut_resultat"] in ("pieces_manquantes", "extraction_a_verifier", "ecart_detecte")
        )

    kpis = {
        "total_cases": len(cases),
        "anomaly_cases": sum(case["dashboard_group"] == "anomaly" for case in cases),
        "review_cases": sum(case["dashboard_group"] == "review" for case in cases),
        "clear_cases": sum(case["dashboard_group"] == "clear" for case in cases),
    }
    return {"kpis": kpis, "cases": cases}


@st.cache_data(ttl=10, show_spinner=False)
def get_case_detail(database_url: str, case_id: str) -> dict[str, Any]:
    """Load one case's source documents, lines, current alerts, and saved human decision."""
    with database_connection(database_url) as connection:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute("""
                WITH latest_execution AS (
                    SELECT DISTINCT ON (dossier_id) id, dossier_id, statut_resultat
                    FROM prod.rapprochement_execution
                    WHERE dossier_id=%s::uuid
                    ORDER BY dossier_id, date_execution DESC, id DESC
                )
                SELECT c.id::text AS id,c.reference_dossier,c.devise,
                       COALESCE(s.raison_sociale,'Supplier not identified') AS supplier_name,
                       le.id::text AS execution_id,le.statut_resultat,
                       vh.decision AS human_decision,vh.validateur_nom,vh.date_validation,vh.commentaire
                FROM prod.dossier_achat c
                LEFT JOIN prod.entreprise s ON s.id=c.fournisseur_id
                LEFT JOIN latest_execution le ON le.dossier_id=c.id
                LEFT JOIN prod.validation_humaine vh ON vh.execution_id=le.id
                WHERE c.id=%s::uuid
            """, (case_id, case_id))
            case_row = cursor.fetchone()
            if not case_row:
                return {}
            case = dict(case_row)
            cursor.execute("""
                SELECT id::text AS id,fichier_nom AS name,type_document,numero_piece,date_piece,
                       total_ht,total_tva,total_ttc,statut_traitement,created_at,date_extraction
                FROM prod.document WHERE dossier_id=%s::uuid
                ORDER BY CASE type_document WHEN 'bon_commande' THEN 1 WHEN 'bon_reception' THEN 2 WHEN 'facture' THEN 3 ELSE 4 END, created_at
            """, (case_id,))
            documents = [dict(row) for row in cursor.fetchall()]
            for document in documents:
                cursor.execute("""
                    SELECT id::text AS id,numero_ligne,reference_produit,designation,unite,
                           quantite_commandee,quantite_facturee,quantite_recue,quantite_acceptee,
                           restant_a_livrer,prix_unitaire_ht,remise_pct,taux_tva,montant_ligne_ht
                    FROM prod.ligne_document WHERE document_id=%s::uuid
                    ORDER BY numero_ligne NULLS LAST,id
                """, (document["id"],))
                document["lines"] = [dict(line) for line in cursor.fetchall()]
                document["type_label"] = {
                    "bon_commande": "Purchase order", "bon_reception": "Goods receipt", "facture": "Invoice"
                }.get(document["type_document"], "Uncertain document type")
                document["missing"] = _missing_fields({
                    **document,
                    "line_count": len(document["lines"]),
                    "incomplete_line_count": sum(bool(_missing_line_fields(document["type_document"], line)) for line in document["lines"]),
                })
                document["line_issues"] = [
                    {"line": line, "missing": _missing_line_fields(document["type_document"], line)}
                    for line in document["lines"] if _missing_line_fields(document["type_document"], line)
                ]
                document["kind"] = document["type_label"]
                document["case"] = case["reference_dossier"]
                document["status"] = "review" if document["statut_traitement"] == "a_relire" or document["missing"] else "ok"

            if case["execution_id"]:
                cursor.execute("""
                    SELECT a.id::text AS id,a.code_regle,a.severite,a.message_anomalie,
                           a.ecart_valeur,a.unite_ecart,a.valeurs_comparees,a.action_recommandee,
                           COALESCE(array_agg(DISTINCT d.fichier_nom) FILTER (WHERE d.fichier_nom IS NOT NULL),ARRAY[]::text[]) AS documents,
                           COALESCE(array_agg(DISTINCT l.designation) FILTER (WHERE l.designation IS NOT NULL),ARRAY[]::text[]) AS affected_lines
                    FROM prod.alerte_controle a
                    LEFT JOIN prod.alerte_ligne al ON al.alerte_id=a.id
                    LEFT JOIN prod.document d ON d.id=al.document_id
                    LEFT JOIN prod.ligne_document l ON l.id=al.ligne_document_id
                    WHERE a.execution_id=%s::uuid
                    GROUP BY a.id
                    ORDER BY CASE a.severite WHEN 'critical' THEN 1 WHEN 'warning' THEN 2 ELSE 3 END,a.code_regle
                """, (case["execution_id"],))
                case["alerts"] = [dict(row) for row in cursor.fetchall()]
            else:
                case["alerts"] = []
    case["documents"] = documents
    return case


def _save_document_correction_legacy(document_id: str, values: dict[str, Any], comment: str) -> None:
    # Previous metadata-only saver retained for reference; the new review flow also saves line corrections and re-runs rules.
    """Save document metadata changes and retain a correction audit in JSONB."""
    allowed = {"numero_piece", "date_piece", "total_ht", "total_tva", "total_ttc", "type_document"}
    values = {key: value for key, value in values.items() if key in allowed and value is not None}
    if not values:
        raise ValueError("There are no valid corrections to save.")
    assignments = ", ".join(f"{column} = %s" for column in values)
    params = list(values.values())
    audit = {"fields": values, "comment": comment, "updated_at": datetime.now().astimezone().isoformat()}
    params.extend([Json(audit, dumps=lambda item: json.dumps(item, ensure_ascii=False, default=str)), document_id])
    with database_connection(DATABASE_URL) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                f"""UPDATE prod.document SET {assignments},
                statut_traitement=CASE
                  WHEN numero_piece IS NOT NULL AND date_piece IS NOT NULL AND type_document IS NOT NULL
                   AND (type_document='bon_reception' AND EXISTS (
                         SELECT 1 FROM prod.ligne_document l WHERE l.document_id=prod.document.id
                       ) AND NOT EXISTS (
                         SELECT 1 FROM prod.ligne_document l WHERE l.document_id=prod.document.id
                           AND l.quantite_acceptee IS NULL
                       )
                     OR type_document IN ('bon_commande','facture')
                       AND total_ht IS NOT NULL AND total_tva IS NOT NULL AND total_ttc IS NOT NULL
                       AND EXISTS (SELECT 1 FROM prod.ligne_document l WHERE l.document_id=prod.document.id)
                       AND NOT EXISTS (SELECT 1 FROM prod.ligne_document l WHERE l.document_id=prod.document.id
                         AND (l.quantite_commandee IS NULL AND type_document='bon_commande'
                           OR l.quantite_facturee IS NULL AND type_document='facture'
                           OR l.prix_unitaire_ht IS NULL OR l.montant_ligne_ht IS NULL)))
                  THEN 'extrait' ELSE 'a_relire' END,
                json_brut_extraction=COALESCE(json_brut_extraction, '{{}}'::jsonb) ||
                  jsonb_build_object('manual_corrections',
                    COALESCE(json_brut_extraction->'manual_corrections', '{{}}'::jsonb) || %s::jsonb)
                WHERE id=%s""",
                params,
            )
            if cursor.rowcount != 1:
                raise ValueError("Document not found in PostgreSQL.")


def status_badge(status: str) -> tuple[str, str]:
    labels = {
        "ok": ("status-ok", "Processed"),
        "review": ("status-review", "Needs review"),
        "error": ("status-error", "Failed"),
        "running": ("status-running", "Processing"),
    }
    return labels.get(status, ("status-running", "Pending"))


def _reconcile_case_after_correction(cursor, case_id: str) -> None:
    """Rebuild the normalized case from PostgreSQL and persist a fresh rules-only execution."""
    from achatclair.models import (
        CompanyInfo, DocumentLine, DocumentMetadata, DocumentTotals, DocumentType,
        DossierAchat, ReconciliationResult, ReconciliationStatus,
    )
    from achatclair.reconciliation.engine import ReconciliationEngine
    from scripts.run_pipeline import _has_required_values, _result_to_database

    cursor.execute("""
        SELECT c.id::text AS dossier_id, c.reference_dossier, c.devise,
               s.raison_sociale AS supplier_name, s.ice AS supplier_ice, s.if_fiscal AS supplier_if,
               s.rc AS supplier_rc, s.patente AS supplier_patente, s.cnss AS supplier_cnss,
               s.adresse AS supplier_address, s.ville AS supplier_city, s.telephone AS supplier_phone,
               s.email AS supplier_email, s.rib AS supplier_rib, s.capital AS supplier_capital,
               b.raison_sociale AS buyer_name, b.ice AS buyer_ice, b.if_fiscal AS buyer_if,
               b.rc AS buyer_rc, b.patente AS buyer_patente, b.cnss AS buyer_cnss,
               b.adresse AS buyer_address, b.ville AS buyer_city, b.telephone AS buyer_phone,
               b.email AS buyer_email, b.rib AS buyer_rib, b.capital AS buyer_capital
        FROM prod.dossier_achat c
        LEFT JOIN prod.entreprise s ON s.id=c.fournisseur_id
        LEFT JOIN prod.entreprise b ON b.id=c.acheteur_id
        WHERE c.reference_dossier=%s
        FOR UPDATE OF c
    """, (case_id,))
    case_row = cursor.fetchone()
    if not case_row:
        raise ValueError("The purchase case no longer exists in PostgreSQL.")

    def company(prefix: str) -> CompanyInfo:
        return CompanyInfo(
            name=case_row[f"{prefix}_name"] or f"Unknown {prefix}",
            ice=case_row[f"{prefix}_ice"], if_fiscal=case_row[f"{prefix}_if"],
            rc=case_row[f"{prefix}_rc"], patente=case_row[f"{prefix}_patente"],
            cnss=case_row[f"{prefix}_cnss"], address=case_row[f"{prefix}_address"],
            city=case_row[f"{prefix}_city"], phone=case_row[f"{prefix}_phone"],
            email=case_row[f"{prefix}_email"], rib=case_row[f"{prefix}_rib"],
            capital=case_row[f"{prefix}_capital"],
        )

    cursor.execute("""
        SELECT id::text, fichier_nom, type_document, numero_piece, date_piece,
               reference_commande, reference_bl, source_format, moteur_extraction,
               version_moteur_extraction, sha256, s3_chemin, total_ht, total_tva, total_ttc
        FROM prod.document WHERE dossier_id=%s ORDER BY created_at, id
    """, (case_row["dossier_id"],))
    doc_rows = cursor.fetchall()
    docs: list[DocumentMetadata] = []
    document_ids: dict[str, str] = {}
    line_ids: dict[tuple[str, str], str] = {}
    invoice_hashes: dict[str, str] = {}
    for doc in doc_rows:
        doc_id = doc["id"]
        document_ids[doc_id] = doc_id
        doc_type = DocumentType(doc["type_document"]) if doc["type_document"] else None
        cursor.execute("""
            SELECT id::text, numero_ligne, reference_produit, designation, unite,
                   quantite_commandee, quantite_facturee, quantite_recue, quantite_acceptee,
                   restant_a_livrer, prix_unitaire_ht, remise_pct, taux_tva, montant_ligne_ht,
                   page_source
            FROM prod.ligne_document WHERE document_id=%s ORDER BY numero_ligne NULLS LAST, id
        """, (doc_id,))
        line_models = []
        for line in cursor.fetchall():
            line_key = line["reference_produit"] or (line["designation"] or "").strip().casefold()
            line_ids[(doc_id, line_key)] = line["id"]
            generic_quantity = {
                DocumentType.BON_COMMANDE: line["quantite_commandee"],
                DocumentType.FACTURE: line["quantite_facturee"],
                DocumentType.BON_RECEPTION: line["quantite_recue"],
            }.get(doc_type)
            line_models.append(DocumentLine(
                numero_ligne=line["numero_ligne"], reference_produit=line["reference_produit"],
                designation=line["designation"], quantite=generic_quantity,
                quantite_commandee=line["quantite_commandee"], quantite_recue=line["quantite_recue"],
                quantite_acceptee=line["quantite_acceptee"], restant_a_livrer=line["restant_a_livrer"],
                unite=line["unite"], prix_unitaire_ht=line["prix_unitaire_ht"],
                remise_pct=line["remise_pct"], taux_tva=line["taux_tva"],
                montant_ligne_ht=line["montant_ligne_ht"], page_source=line["page_source"] or 1,
            ))
        totals = None
        if doc_type != DocumentType.BON_RECEPTION and any(
            doc[key] is not None for key in ("total_ht", "total_tva", "total_ttc")
        ):
            totals = DocumentTotals(total_ht=doc["total_ht"], total_tva=doc["total_tva"], total_ttc=doc["total_ttc"])
        docs.append(DocumentMetadata(
            document_id=doc_id, type_document=doc_type, numero=doc["numero_piece"],
            date=doc["date_piece"].isoformat() if doc["date_piece"] else None,
            reference_commande=doc["reference_commande"], reference_bl=doc["reference_bl"],
            file=doc["fichier_nom"], source_format=doc["source_format"],
            moteur_extraction=doc["moteur_extraction"],
            version_moteur_extraction=doc["version_moteur_extraction"], sha256=doc["sha256"],
            s3_chemin=doc["s3_chemin"], lignes=line_models, totaux=totals,
        ))
        if doc_type == DocumentType.FACTURE and doc["sha256"]:
            invoice_hashes[doc_id] = doc["sha256"]

    dossier = DossierAchat(
        case_id=case_row["reference_dossier"], currency=case_row["devise"] or "MAD",
        supplier=company("supplier"), buyer=company("buyer"), documents=docs,
    )
    if _has_required_values(dossier):
        cursor.execute("""
            SELECT COALESCE(e.ice, LOWER(TRIM(e.raison_sociale))) AS supplier_key,
                   d.numero_piece, d.sha256
            FROM prod.document d
            JOIN prod.dossier_achat c ON c.id=d.dossier_id
            JOIN prod.entreprise e ON e.id=c.fournisseur_id
            WHERE d.type_document='facture' AND c.reference_dossier <> %s
        """, (dossier.case_id,))
        known_rows = cursor.fetchall()
        known_numbers = {f"{row['supplier_key']}_{row['numero_piece']}" for row in known_rows if row["numero_piece"]}
        known_hashes = {row["sha256"].lower() for row in known_rows if row["sha256"]}
        result = ReconciliationEngine(
            price_tolerance_mad=Decimal(os.getenv("PRICE_TOLERANCE_MAD", "0.00")),
            total_tolerance_mad=Decimal(os.getenv("TOTAL_TOLERANCE_MAD", "0.05")),
        ).reconcile(
            dossier, known_invoices_registry=known_numbers,
            known_invoice_hashes=known_hashes, invoice_hashes=invoice_hashes,
        )
    else:
        result = ReconciliationResult(
            case_id=dossier.case_id, status=ReconciliationStatus.EXTRACTION_A_VERIFIER, alerts=[]
        )
    # English: the shared persistence helper expects tuple rows, so keep its cursor separate from Streamlit's dict cursor.
    with cursor.connection.cursor() as persistence_cursor:
        _result_to_database(persistence_cursor, dossier, result, {
            "dossier_id": case_row["dossier_id"], "document_ids": document_ids, "line_ids": line_ids,
        })


def save_review_corrections(
    document: dict[str, Any], values: dict[str, Any], line_updates: list[dict[str, Any]], comment: str
) -> None:
    """Save reviewer edits with before/after audit data, then re-run deterministic rules only."""
    metadata_columns = {"numero_piece", "date_piece", "total_ht", "total_tva", "total_ttc", "type_document"}
    line_columns = {
        "quantite_commandee", "quantite_facturee", "quantite_recue", "quantite_acceptee",
        "prix_unitaire_ht", "montant_ligne_ht",
    }
    values = {key: value for key, value in values.items() if key in metadata_columns}
    # A goods receipt cannot store financial totals under the existing PostgreSQL constraint.
    if values.get("type_document") == "bon_reception":
        values.update({"total_ht": None, "total_tva": None, "total_ttc": None})
    if not values and not line_updates:
        raise ValueError("There are no review corrections to save.")
    # English: establish the notification baseline before the correction creates a new rules execution.
    notifications_ready = False
    try:
        prepare_alert_notifications(DATABASE_URL)
        notifications_ready = True
    except Exception as exc:
        print(f"Alert email setup unavailable during manual review: {exc}")
    with database_connection(DATABASE_URL) as connection:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute("SELECT id::text, dossier_id, json_brut_extraction FROM prod.document WHERE id=%s FOR UPDATE", (document["id"],))
            current = cursor.fetchone()
            if not current:
                raise ValueError("Document not found in PostgreSQL.")
            old_metadata = {}
            if values:
                cursor.execute(
                    "SELECT " + ", ".join(values) + " FROM prod.document WHERE id=%s", (document["id"],)
                )
                old_metadata = dict(cursor.fetchone())
                assignments = ", ".join(f"{column}=%s" for column in values)
                cursor.execute(f"UPDATE prod.document SET {assignments} WHERE id=%s", (*values.values(), document["id"]))

            audited_lines = []
            for update in line_updates:
                line_id = update["id"]
                fields = {key: value for key, value in update.items() if key in line_columns}
                if not fields:
                    continue
                cursor.execute(
                    "SELECT " + ", ".join(fields) + " FROM prod.ligne_document WHERE id=%s AND document_id=%s FOR UPDATE",
                    (line_id, document["id"]),
                )
                before = cursor.fetchone()
                if not before:
                    raise ValueError("A line item no longer belongs to this document.")
                assignment = ", ".join(f"{key}=%s" for key in fields)
                cursor.execute(
                    f"UPDATE prod.ligne_document SET {assignment}, corrige_manuellement=TRUE, audit_correction_manuelle=%s WHERE id=%s AND document_id=%s",
                    (*fields.values(), Json({"before": dict(before), "after": fields, "comment": comment,
                                             "reviewed_at": datetime.now().astimezone().isoformat()},
                                            dumps=lambda item: json.dumps(item, ensure_ascii=False, default=str)),
                     line_id, document["id"]),
                )
                audited_lines.append({"line_id": line_id, "before": dict(before), "after": fields})

            audit_entry = {
                "metadata_before": old_metadata, "metadata_after": values,
                "lines": audited_lines, "comment": comment,
                "reviewed_at": datetime.now().astimezone().isoformat(),
            }
            cursor.execute("""
                UPDATE prod.document SET json_brut_extraction=COALESCE(json_brut_extraction,'{}'::jsonb) ||
                    jsonb_build_object('manual_review_history',
                      COALESCE(json_brut_extraction->'manual_review_history','[]'::jsonb) || jsonb_build_array(%s::jsonb)),
                    statut_traitement=CASE
                      WHEN numero_piece IS NULL OR date_piece IS NULL OR type_document IS NULL THEN 'a_relire'
                      WHEN type_document IN ('bon_commande','facture') AND
                        (total_ht IS NULL OR total_tva IS NULL OR total_ttc IS NULL OR NOT EXISTS (
                          SELECT 1 FROM prod.ligne_document l WHERE l.document_id=prod.document.id
                        ) OR EXISTS (SELECT 1 FROM prod.ligne_document l WHERE l.document_id=prod.document.id AND
                          ((type_document='bon_commande' AND (quantite_commandee IS NULL OR prix_unitaire_ht IS NULL OR montant_ligne_ht IS NULL)) OR
                           (type_document='facture' AND (quantite_facturee IS NULL OR prix_unitaire_ht IS NULL OR montant_ligne_ht IS NULL)))))
                        THEN 'a_relire'
                      WHEN type_document='bon_reception' AND (NOT EXISTS (
                          SELECT 1 FROM prod.ligne_document l WHERE l.document_id=prod.document.id
                        ) OR EXISTS (SELECT 1 FROM prod.ligne_document l WHERE l.document_id=prod.document.id AND quantite_acceptee IS NULL))
                        THEN 'a_relire' ELSE 'extrait' END
                WHERE id=%s
            """, (Json(audit_entry, dumps=lambda item: json.dumps(item, ensure_ascii=False, default=str)), document["id"]))
            cursor.execute("SELECT reference_dossier FROM prod.dossier_achat WHERE id=%s", (current["dossier_id"],))
            _reconcile_case_after_correction(cursor, cursor.fetchone()["reference_dossier"])
    # English: email any newly raised critical/warning rule after the correction transaction is committed.
    if notifications_ready:
        try:
            send_pending_alert_notifications(DATABASE_URL)
        except Exception as exc:
            print(f"Alert email dispatch failed; the saved correction and rules result remain in PostgreSQL: {exc}")


def save_human_decision(execution_id: str, decision: str, reviewer_name: str, comment: str) -> None:
    """Record the accountant's decision in the existing validation_humaine table."""
    if decision not in {"approuve_pour_paiement", "bloque_pour_avoir", "rejet"}:
        raise ValueError("Unsupported decision.")
    if not reviewer_name.strip():
        raise ValueError("Le nom du validateur est obligatoire.")
    with database_connection(DATABASE_URL) as connection:
        with connection.cursor() as cursor:
            cursor.execute("""
                INSERT INTO prod.validation_humaine (execution_id,decision,validateur_nom,commentaire)
                VALUES (%s::uuid,%s,%s,%s)
                ON CONFLICT (execution_id) DO UPDATE SET
                  decision=EXCLUDED.decision,validateur_nom=EXCLUDED.validateur_nom,
                  date_validation=CURRENT_TIMESTAMP,commentaire=EXCLUDED.commentaire
            """, (execution_id, decision, reviewer_name.strip(), comment.strip() or None))


@st.dialog("Review document", width="large")
def open_review_dialog(document: dict[str, Any]) -> None:
    """Edit only uncertain values, preserve an audit trail, and refresh matching alerts."""
    # Previous plain heading kept for reference:
    # st.markdown(f"**{escape(str(document.get('name', 'Document')))}**")
    # st.caption(f"{escape(str(document.get('case', 'Case')))} · {escape(str(document.get('kind', 'Document')))}")
    st.markdown(
        f'<div class="review-file-card"><span class="review-file-icon">{svg_icon("file", "#426b69", 20)}</span>'
        f'<span><span class="review-file-name">{escape(str(document.get("name", "Document")))}</span>'
        f'<span class="review-file-meta">{escape(str(document.get("case", "Case")))} · '
        f'{escape(str(document.get("kind", "Document")))}</span></span></div>',
        unsafe_allow_html=True,
    )
    missing = document.get("missing", [])
    line_issues = document.get("line_issues", [])
    if not missing and not line_issues:
        st.info("No missing extraction fields were detected for this document.")
        return
    st.markdown(
        '<div class="review-hint">Only fields missing or incomplete in PostgreSQL are shown. Verify each value against the source document.</div>',
        unsafe_allow_html=True,
    )
    field_map = {
        "Document number": ("numero_piece", "text"), "Document date": ("date_piece", "date"),
        "Subtotal (excl. tax)": ("total_ht", "number"), "Tax total": ("total_tva", "number"),
        "Total (incl. tax)": ("total_ttc", "number"), "Document type": ("type_document", "type"),
    }
    editable = [field for field in missing if field in field_map]
    if "No line items were extracted" in missing:
        st.warning("No item rows were extracted from this file. This form can correct detected fields, but cannot recreate an unreadable table. Upload a clearer copy for processing.")
    if not editable and not line_issues:
        st.info("There are no editable extracted values here. Replace the source file with a clearer copy, then process it again.")
        return
    with st.form(f"review-dialog-{document['id']}"):
        entered: dict[str, Any] = {}
        if editable:
            st.markdown('<div class="review-section-title">Document details</div>', unsafe_allow_html=True)
            columns = st.columns(2)
            for index, field_name in enumerate(editable):
                db_field, kind = field_map[field_name]
                column = columns[index % 2]
                if kind == "date":
                    entered[db_field] = column.text_input(field_name, placeholder="YYYY-MM-DD", key=f"edit-{document['id']}-{db_field}")
                elif kind == "number":
                    entered[db_field] = column.text_input(field_name, key=f"edit-{document['id']}-{db_field}")
                elif kind == "type":
                    entered[db_field] = column.selectbox(field_name, ["Invoice", "Purchase order", "Goods receipt"], key=f"edit-{document['id']}-{db_field}")
                else:
                    entered[db_field] = column.text_input(field_name, key=f"edit-{document['id']}-{db_field}")
        if line_issues:
            st.markdown('<div class="review-section-title">Incomplete line items</div>', unsafe_allow_html=True)
        line_values: dict[str, dict[str, Any]] = {}
        for issue in line_issues:
            line = issue["line"]
            line_id = line["id"]
            st.markdown(
                f'<div class="review-line-label">Line {escape(str(line.get("numero_ligne") or "—"))} · '
                f'{escape(str(line.get("designation") or "Unnamed item"))}</div>',
                unsafe_allow_html=True,
            )
            cols = st.columns(min(3, len(issue["missing"])))
            line_values[line_id] = {}
            for index, (key, label) in enumerate(issue["missing"]):
                line_values[line_id][key] = cols[index % len(cols)].text_input(
                    label, key=f"edit-line-{line_id}-{key}",
                )
        comment = st.text_area("Review note", placeholder="Optional: source of the correction")
        submitted = st.form_submit_button("Save corrections and rerun checks", type="primary", use_container_width=True)
    if not submitted:
        return
    if any(not str(value).strip() for value in entered.values()) or any(
        not str(value).strip() for fields in line_values.values() for value in fields.values()
    ):
        st.error("Complete every displayed missing field before saving.")
        return
    try:
        parsed: dict[str, Any] = {}
        for key, value in entered.items():
            if key == "date_piece":
                parsed[key] = date.fromisoformat(value.strip())
            elif key in {"total_ht", "total_tva", "total_ttc"}:
                parsed[key] = Decimal(value.replace(",", ".").strip())
            elif key == "type_document":
                parsed[key] = {"Invoice": "facture", "Purchase order": "bon_commande", "Goods receipt": "bon_reception"}[value]
            else:
                parsed[key] = value.strip()
        updates: list[dict[str, Any]] = []
        for line_id, fields in line_values.items():
            update: dict[str, Any] = {"id": line_id}
            for key, value in fields.items():
                update[key] = Decimal(value.replace(",", ".").strip())
            updates.append(update)
        save_review_corrections(document, parsed, updates, comment.strip())
        get_dashboard_data.clear()
        st.success("Corrections saved. Deterministic checks were rerun and the new result was recorded in PostgreSQL.")
        st.rerun()
    except (psycopg2.Error, ValueError, InvalidOperation) as exc:
        st.error(f"Could not save the review: {exc}")


@st.dialog("Legacy review form", width="large")
def _open_review_dialog_legacy(document: dict[str, Any]) -> None:
    # Previous form retained as reference; the new form also edits missing line fields and re-runs deterministic checks.
    """Open a focused editor for one selected document instead of a page-wide form."""
    st.markdown(f"**{escape(str(document.get('name', 'Document')))}**")
    st.caption(f"{escape(str(document.get('case', 'Case')))} · {escape(str(document.get('kind', 'Document')))}")
    missing = document.get("missing", [])
    if not missing:
        st.info("No missing fields were detected for this document.")
        return

    st.markdown(
        '<div class="review-hint">The fields below could not be read with confidence. '
        'Check them against the document before confirming.</div>',
        unsafe_allow_html=True,
    )
    field_map = {
        "Document number": ("numero_piece", "text"),
        "Document date": ("date_piece", "date"),
        "Subtotal (excl. tax)": ("total_ht", "number"),
        "Tax total": ("total_tva", "number"),
        "Total (incl. tax)": ("total_ttc", "number"),
        "Document type": ("type_document", "type"),
    }
    editable = [field for field in missing if field in field_map]
    if not editable:
        st.warning("The missing data concerns line items or another processing step. This window cannot edit those fields yet.")
        return
    with st.form(f"review-dialog-{document['id']}"):
        entered: dict[str, Any] = {}
        columns = st.columns(2)
        for index, field_name in enumerate(editable):
            column = columns[index % 2]
            db_field, kind = field_map[field_name]
            if kind == "date":
                entered[db_field] = column.text_input(field_name, placeholder="YYYY-MM-DD", key=f"edit-{document['id']}-{db_field}")
            elif kind == "number":
                entered[db_field] = column.text_input(field_name, key=f"edit-{document['id']}-{db_field}")
            elif kind == "type":
                entered[db_field] = column.selectbox(field_name, ["Invoice", "Purchase order", "Goods receipt"], key=f"edit-{document['id']}-{db_field}")
            else:
                entered[db_field] = column.text_input(field_name, key=f"edit-{document['id']}-{db_field}")
        comment = st.text_area("Review note", placeholder="Optional: describe the source of this correction")
        submitted = st.form_submit_button("Save corrections", type="primary", use_container_width=True)

    if not submitted:
        return
    if not all(str(value).strip() for value in entered.values()):
        st.error("Complete all fields before saving.")
        return
    try:
        parsed = {}
        for key, value in entered.items():
            if key == "date_piece":
                parsed[key] = date.fromisoformat(value.strip())
            elif key in {"total_ht", "total_tva", "total_ttc"}:
                parsed[key] = Decimal(value.replace(",", ".").strip())
            else:
                parsed[key] = {"Invoice": "facture", "Purchase order": "bon_commande", "Goods receipt": "bon_reception"}.get(value.strip(), value.strip()) if key == "type_document" else value.strip()
        # Previous call retained for reference: save_document_correction(document["id"], parsed, comment.strip())
        _save_document_correction_legacy(document["id"], parsed, comment.strip())
        get_dashboard_data.clear()
        st.success("Correction saved to PostgreSQL.")
        st.rerun()
    except (psycopg2.Error, ValueError, InvalidOperation) as exc:
        st.error(f"Could not save the correction: {exc}")


def _navigate_to(page: str) -> None:
    """Update the selected view before Streamlit reruns the page."""
    st.session_state["active_page"] = page
    st.session_state["selected_case_id"] = None


def render_header(mode: str) -> None:
    current = st.session_state.get("active_page", "Dashboard")
    pages = ("Dashboard", "Purchase cases", "Documents")
    columns = st.columns([2.25, 1.05, 1.35, 1.05, 1.75], gap="small", vertical_alignment="center")
    columns[0].markdown(
        '<div class="brand-lockup"><div class="brand-mark">AC</div><div>'
        '<div class="brand-name">AchatClair</div><div class="brand-sub">PURCHASE CONTROL</div></div></div>',
        unsafe_allow_html=True,
    )
    for column, page in zip(columns[1:4], pages):
        column.button(
            page,
            key=f"top-nav-{page}",
            type="primary" if current == page else "secondary",
            use_container_width=True,
            on_click=_navigate_to,
            args=(page,),
        )
    connection_label = "PostgreSQL connected" if mode == "postgres" else "PostgreSQL unavailable"
    columns[4].markdown(
        f'<div class="connection-pill"><span class="connection-dot"></span>{connection_label}</div>',
        unsafe_allow_html=True,
    )
    st.markdown("<div style='height:10px'></div>", unsafe_allow_html=True)
    if mode != "postgres":
        st.error("Database unavailable. Check DATABASE_URL and PostgreSQL.")


def render_metrics(kpis: dict[str, Any]) -> None:
    cards = [
        ("total_cases", "Purchase cases", "file", "#eaf0f2", "#42606c", "Cases recorded in PostgreSQL"),
        ("clear_cases", "No discrepancy", "shield", "#e8f5f3", "#147d78", "No rule difference detected"),
        ("anomaly_cases", "With discrepancies", "alert", "#fbefee", "#ad4b48", "Control differences detected"),
        ("review_cases", "Needs review", "clock", "#fff5e4", "#b87918", "Extraction or processing needs attention"),
    ]
    columns = st.columns(4, gap="medium")
    for column, (key, label, icon, bg, color, foot) in zip(columns, cards):
        value = kpis.get(key, 0)
        column.markdown(
            f'<div class="metric-card"><div class="metric-top"><span>{label}</span>'
            f'<span class="metric-icon" style="background:{bg};color:{color}">{svg_icon(icon, color, 19)}</span></div>'
            f'<div class="metric-value">{value}</div><div class="metric-foot">{foot}</div></div>',
            unsafe_allow_html=True,
        )


def _page_title(title: str, subtitle: str) -> None:
    st.markdown(
        f'<div class="section-head"><div><div class="section-title">{escape(title)}</div>'
        f'<div class="section-caption">{escape(subtitle)}</div></div></div>',
        unsafe_allow_html=True,
    )


def _open_case(case_id: str) -> None:
    st.session_state["selected_case_id"] = case_id
    st.session_state["active_page"] = "Purchase cases"
    st.session_state["sync_navigation"] = True
    st.rerun()


def render_dashboard(cases, kpis):
    st.markdown(
        '<div class="ac-hero"><div class="hero-kicker">A clear view of every purchase</div>'
        '<strong>Your documents, under control.</strong>'
        '<span>Compare what was ordered, received, and invoiced. Review exceptions before approving a purchase for payment.</span></div>',
        unsafe_allow_html=True,
    )
    render_metrics(kpis)
    pending_count = sum(c["dashboard_group"] == "pending" for c in cases)
    st.markdown(
        f'<div class="section-head"><div><div class="section-title">Cases requiring your attention</div>'
        f'<div class="section-caption">Discrepancies and extraction issues · {pending_count} awaiting processing</div></div></div>',
        unsafe_allow_html=True,
    )
    attention = sorted(
        [case for case in cases if case["needs_action"]],
        key=lambda case: (-bool(case["critical_count"]), -bool(case["warning_count"])),
    )
    _case_table(attention, "priority", True)


def render_light_table(rows):
    """Read-only HTML table, independent of Streamlit's canvas theme."""
    if not rows:
        return
    headers = list(dict.fromkeys(k for row in rows for k in row))
    def cell(key, value):
        label = str(value) if value is not None else "—"
        safe = escape(label)
        if key in {"Status", "Control status", "Decision"}:
            low = label.casefold()
            tone = "good" if low in {"processed", "approved", "no discrepancy found"} else "bad" if any(x in low for x in ("critical", "failed", "rejected")) else "warn" if any(x in low for x in ("review", "discrepancy", "missing", "hold")) else ""
            return f'<span class="ac-tag {tone}">{safe}</span>'
        return safe
    head = "".join(f"<th>{escape(str(k))}</th>" for k in headers)
    body = "".join("<tr>" + "".join(f"<td>{cell(k, row.get(k))}</td>" for k in headers) + "</tr>" for row in rows)
    st.markdown(f'<div class="ac-table-wrap"><table class="ac-table"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>', unsafe_allow_html=True)


def _case_table(cases, key, show_issue=False):
    if not cases:
        empty_message = "No cases require attention." if key == "priority" else "No cases match these filters."
        st.markdown(f'<div class="panel empty-state">{empty_message}</div>', unsafe_allow_html=True)
        return
    if show_issue:
        widths = [1.2, 1.5, 2.4, 1.2, 1.2, .9]
        titles = ("Reference", "Supplier", "Issue", "Invoice total", "Status", "Action")
    else:
        widths = [1.3, 2, 1.4, 1.5, .9]
        titles = ("Reference", "Supplier", "Invoice total", "Status", "Action")
    header = st.columns(widths, gap="small")
    for column, title in zip(header, titles):
        column.caption(title.upper())
    for case in cases:
        with st.container():
            columns = st.columns(widths, gap="small", vertical_alignment="center")
            columns[0].markdown(f"**{escape(str(case['reference_dossier']))}**")
            columns[1].write(case["supplier_name"])
            if show_issue:
                columns[2].write(case.get("primary_alert_message") or case["status_label"])
                columns[3].write(_format_amount(case.get("invoice_total"), case.get("devise") or "MAD"))
                status_column, action_column = columns[4], columns[5]
            else:
                columns[2].write(_format_amount(case.get("invoice_total"), case.get("devise") or "MAD"))
                status_column, action_column = columns[3], columns[4]
            tone = {"anomaly": "bad", "review": "warn", "clear": "good", "pending": "neutral"}.get(case["dashboard_group"], "neutral")
            status_column.markdown(
                f'<span class="ac-tag {tone}">'
                f'{escape(str(case["status_label"]))}</span>',
                unsafe_allow_html=True,
            )
            if action_column.button("View", key=f"{key}-open-{case['id']}", type="primary", use_container_width=True):
                _open_case(case["id"])
        st.markdown('<div class="priority-row"></div>', unsafe_allow_html=True)


def render_case_worklist(cases: list[dict[str, Any]]) -> None:
    st.title("Purchase cases")
    st.caption("Search for a case and open its comparison.")
    query_col, status_col = st.columns([2, 1])
    search = query_col.text_input("Search cases", placeholder="Reference, supplier, or invoice number", key="case-search")
    options = ["All statuses", "No discrepancy", "Discrepancy", "Needs review", "Pending"]
    status_filter = status_col.selectbox("Status", options, key="case-status-filter")
    filtered = []
    normalized_query = search.casefold().strip()
    for case in cases:
        if normalized_query and normalized_query not in " ".join((
            str(case.get("reference_dossier") or ""), str(case.get("supplier_name") or ""), str(case.get("invoice_number") or "")
        )).casefold():
            continue
        if case["dashboard_group"] == "clear":
            group_label = "No discrepancy"
        elif case["dashboard_group"] == "anomaly":
            group_label = "Discrepancy"
        elif case["dashboard_group"] == "pending":
            group_label = "Pending"
        else:
            group_label = "Needs review"
        if status_filter != "All statuses" and group_label != status_filter:
            continue
        filtered.append(case)

    _case_table(filtered, "worklist")


@st.cache_data(ttl=10, show_spinner=False)
def get_documents_data(database_url: str) -> list[dict[str, Any]]:
    """Load real document status from PostgreSQL for the document-tracking view."""
    with database_connection(database_url) as connection:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute("""
                SELECT d.id::text AS id,d.dossier_id::text AS dossier_id,c.reference_dossier,
                       COALESCE(e.raison_sociale,'Unknown supplier') AS supplier_name,
                       d.fichier_nom AS file_name,d.type_document,d.numero_piece,d.date_piece,
                       d.statut_traitement,d.created_at,d.total_ttc,
                       COALESCE(lines.line_count,0) AS line_count,
                       COALESCE(lines.incomplete_line_count,0) AS incomplete_line_count
                FROM prod.document d
                JOIN prod.dossier_achat c ON c.id=d.dossier_id
                LEFT JOIN prod.entreprise e ON e.id=c.fournisseur_id
                LEFT JOIN LATERAL (
                    SELECT COUNT(*) AS line_count,
                           COUNT(*) FILTER (WHERE
                             (d.type_document='bon_commande' AND (l.quantite_commandee IS NULL OR l.prix_unitaire_ht IS NULL OR l.montant_ligne_ht IS NULL)) OR
                             (d.type_document='facture' AND (l.quantite_facturee IS NULL OR l.prix_unitaire_ht IS NULL OR l.montant_ligne_ht IS NULL)) OR
                             (d.type_document='bon_reception' AND l.quantite_acceptee IS NULL)
                           ) AS incomplete_line_count
                    FROM prod.ligne_document l WHERE l.document_id=d.id
                ) lines ON TRUE
                ORDER BY d.created_at DESC,d.id
            """)
            documents = [dict(row) for row in cursor.fetchall()]
    for document in documents:
        document["missing"] = _missing_fields(document)
        status = document.get("statut_traitement")
        if status == "echec_extraction":
            document["status_label"] = "Failed"
        elif status == "a_relire" or document["missing"]:
            document["status_label"] = "Needs review"
        elif status == "extrait":
            document["status_label"] = "Processed"
        elif status == "en_cours":
            document["status_label"] = "Processing"
        else:
            document["status_label"] = "Pending"
    return documents


def render_documents_page(documents: list[dict[str, Any]]) -> None:
    _page_title("Documents", "Track extraction status and correct missing information")
    if not documents:
        st.markdown('<div class="panel empty-state">No documents are recorded in PostgreSQL.</div>', unsafe_allow_html=True)
        return
    search_col, filter_col = st.columns([2, 1])
    query = search_col.text_input("Search documents", placeholder="File, case, or supplier", key="document-search").casefold().strip()
    status_filter = filter_col.selectbox("Document status", ["All statuses", "Processed", "Needs review", "Failed", "Processing", "Pending"], key="document-status-filter")
    filtered_documents = [doc for doc in documents if
        (not query or query in " ".join((str(doc["file_name"]), str(doc["reference_dossier"]), str(doc["supplier_name"]))).casefold())
        and (status_filter == "All statuses" or doc["status_label"] == status_filter)
    ]
    if not filtered_documents:
        st.markdown('<div class="panel empty-state">No documents match these filters.</div>', unsafe_allow_html=True)
        return
    kinds = {"bon_commande":"Purchase order", "bon_reception":"Goods receipt", "facture":"Invoice"}
    heading = st.columns([2.2, 1.15, 1.35, 1.25, 1])
    for column, label in zip(heading, ("Document / case", "Type", "Received", "Status", "Action")):
        column.caption(label.upper())
    for document in filtered_documents:
        columns = st.columns([2.2, 1.15, 1.35, 1.25, 1], vertical_alignment="center")
        missing_summary = ", ".join(document["missing"][:2])
        name_html = f'<strong>{escape(str(document["file_name"]))}</strong><br><span class="section-caption">{escape(str(document["reference_dossier"]))} · {escape(str(document["supplier_name"]))}</span>'
        if missing_summary:
            name_html += f'<br><span class="document-missing">Missing: {escape(missing_summary)}</span>'
        columns[0].markdown(name_html, unsafe_allow_html=True)
        columns[1].write(kinds.get(document.get("type_document"), "Uncertain type"))
        received = document.get("created_at")
        columns[2].write(received.strftime("%d %b %Y · %H:%M") if received else "—")
        state = document["status_label"]
        tone = "good" if state == "Processed" else "bad" if state == "Failed" else "warn" if state == "Needs review" else ""
        columns[3].markdown(f'<span class="ac-tag {tone}">{escape(state)}</span>', unsafe_allow_html=True)
        if state == "Needs review":
            if columns[4].button("Correct", key=f"document-correct-{document['id']}", type="primary", use_container_width=True):
                detail = get_case_detail(DATABASE_URL, document["dossier_id"])
                selected = next((item for item in detail.get("documents", []) if item["id"] == document["id"]), None)
                if selected:
                    open_review_dialog(selected)
                else:
                    st.error("Document not found in its purchase case.")
        elif columns[4].button("View case", key=f"document-case-{document['id']}", use_container_width=True):
            _open_case(document["dossier_id"])
        st.markdown('<div class="priority-row"></div>', unsafe_allow_html=True)


def _format_amount(value: Any, currency: str = "MAD") -> str:
    if value is None:
        return "—"
    try:
        return f"{Decimal(str(value)):,.2f} {currency}"
    except (InvalidOperation, ValueError):
        return f"{value} {currency}"


def _format_quantity(value: Any) -> str:
    if value is None:
        return "—"
    try:
        return format(Decimal(str(value)).normalize(), "f")
    except (InvalidOperation, ValueError):
        return str(value)


def _comparison_decimal(value: Any) -> Decimal | None:
    """Parse database numbers defensively so one malformed extracted value cannot crash the dashboard."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    text = str(value).strip().replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    if not text:
        return None
    # Extraction payloads can contain localized amounts even though PostgreSQL numeric columns are preferred.
    text = "".join(char for char in text if char.isdigit() or char in "+-.,")
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        tail = text.rsplit(",", 1)[-1]
        text = text.replace(",", ".") if len(tail) in (1, 2) else text.replace(",", "")
    try:
        parsed = Decimal(text)
        return parsed if parsed.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def _render_case_worklist_legacy(cases: list[dict[str, Any]]) -> None:
    # Previous dashboard worklist retained for reference; the three-view page above replaces it with search and status filters.
    st.markdown(
        '<div class="section-head"><div><div class="section-title">Purchase cases</div>'
        '<div class="section-caption">One row per purchase, with the next action made clear</div></div></div>',
        unsafe_allow_html=True,
    )
    if not cases:
        st.markdown('<div class="panel empty-state">No purchase cases have been recorded yet.</div>', unsafe_allow_html=True)
        return

    view = st.session_state.get("case-worklist-filter", "Needs action")
    action_count = sum(bool(case["needs_action"]) for case in cases)
    filter_columns = st.columns([1.25, 1, 5])
    if filter_columns[0].button(
        f"Needs action · {action_count}", key="filter-cases-action",
        type="primary" if view == "Needs action" else "secondary",
    ):
        st.session_state["case-worklist-filter"] = "Needs action"
        st.rerun()
    if filter_columns[1].button(
        "All cases", key="filter-cases-all",
        type="primary" if view == "All cases" else "secondary",
    ):
        st.session_state["case-worklist-filter"] = "All cases"
        st.rerun()
    visible = [case for case in cases if view == "All cases" or case["needs_action"]]
    if not visible:
        st.markdown('<div class="panel empty-state">There are no purchase cases waiting for action.</div>', unsafe_allow_html=True)
        return

    for case in visible:
        with st.container(border=True):
            columns = st.columns([2.2, 1.25, 1.25, 0.8], vertical_alignment="center")
            columns[0].markdown(
                f'<div class="case-ref">{escape(str(case["reference_dossier"]))}</div>'
                f'<div class="case-supplier">{escape(str(case["supplier_name"]))}</div>',
                unsafe_allow_html=True,
            )
            columns[1].markdown(
                f'<span class="case-status {case["status_class"]}">{escape(case["status_label"])}</span>',
                unsafe_allow_html=True,
            )
            with columns[2]:
                total = _format_amount(case.get("invoice_total"), case.get("devise") or "MAD")
                columns[2].markdown(
                    f'<div class="case-amount-label">Invoice total</div><div class="case-amount">{escape(total)}</div>'
                    f'<div class="case-file-count">{int(case.get("document_count") or 0)} source file(s) · '
                    f'{int(case.get("critical_count") or 0) + int(case.get("warning_count") or 0)} control alert(s)</div>',
                    unsafe_allow_html=True,
                )
            is_selected = st.session_state.get("selected_case_id") == case["id"]
            if columns[3].button(
                "Viewing case" if is_selected else "Open case",
                key=f"open-case-{case['id']}", type="primary" if is_selected else "secondary",
                use_container_width=True, disabled=is_selected,
            ):
                st.session_state["selected_case_id"] = case["id"]
                st.rerun()


def _build_line_comparison(documents: list[dict[str, Any]], currency: str = "MAD") -> list[dict[str, Any]]:
    """Use the same product-reference/description key as the deterministic matching engine."""
    grouped: dict[str, dict[str, Any]] = {}
    quantities = {
        "bon_commande": (("ordered", "quantite_commandee"),),
        "bon_reception": (("received", "quantite_recue"), ("accepted", "quantite_acceptee")),
        "facture": (("invoiced", "quantite_facturee"),),
    }
    for document in documents:
        doc_type = document.get("type_document")
        if doc_type not in quantities:
            continue
        for line in document.get("lines", []):
            designation = str(line.get("designation") or "Unlabelled item").strip()
            match_key = str(line.get("reference_produit") or designation).strip().lower()
            row = grouped.setdefault(match_key, {
                "Item": designation,
                "Product reference": line.get("reference_produit") or "—",
                "Unit": line.get("unite") or "piece",
                "Ordered qty (PO)": None,
                "Received qty (GR)": None,
                "Accepted qty (GR)": None,
                "Invoiced qty": None,
                "PO unit price": None,
                "Invoice unit price": None,
                "_unreadable_quantity": False,
            })
            for quantity_key, field in quantities[doc_type]:
                raw_quantity = line.get(field)
                if raw_quantity is not None:
                    current = _comparison_decimal(row.get(quantity_key)) or Decimal("0")
                    parsed_quantity = _comparison_decimal(raw_quantity)
                    if parsed_quantity is not None:
                        row[quantity_key] = current + parsed_quantity
                    else:
                        row["_unreadable_quantity"] = True
            price_key = {"bon_commande": "PO unit price", "facture": "Invoice unit price"}.get(doc_type)
            if price_key and line.get("prix_unitaire_ht") is not None:
                row[price_key] = line["prix_unitaire_ht"]
            if not row.get("Product reference") or row["Product reference"] == "—":
                row["Product reference"] = line.get("reference_produit") or "—"

    output = []
    for row in grouped.values():
        ordered, received = row.get("ordered"), row.get("received")
        accepted, invoiced = row.get("accepted"), row.get("invoiced")
        effective_received = accepted if accepted is not None else received
        row["Ordered qty (PO)"] = _format_quantity(ordered)
        row["Received qty (GR)"] = _format_quantity(received)
        row["Accepted qty (GR)"] = _format_quantity(accepted)
        row["Invoiced qty"] = _format_quantity(invoiced)
        row["PO unit price"] = _format_amount(row.get("PO unit price"), currency) if row.get("PO unit price") is not None else "—"
        row["Invoice unit price"] = _format_amount(row.get("Invoice unit price"), currency) if row.get("Invoice unit price") is not None else "—"
        flags = []
        if ordered is None or effective_received is None or invoiced is None or row["_unreadable_quantity"]:
            flags.append("Quantity comparison incomplete or unreadable")
        else:
            if accepted is not None and received is not None and accepted > received:
                flags.append("Accepted quantity exceeds received quantity")
            if effective_received > ordered:
                flags.append("Received quantity exceeds ordered quantity")
            if invoiced > effective_received:
                flags.append("Invoiced quantity exceeds received/accepted quantity")
        po_price = _comparison_decimal(row.get("PO unit price"))
        invoice_price = _comparison_decimal(row.get("Invoice unit price"))
        if po_price is not None and invoice_price is not None:
            if po_price != invoice_price:
                flags.append("Unit price differs")
        else:
            flags.append("Price comparison incomplete or unreadable")
        row["Comparison"] = "; ".join(flags) if flags else "No discrepancy in available values"
        row["Unit"] = row.get("Unit") or "piece"
        output.append({
            "Item": row["Item"],
            "Product reference": row["Product reference"],
            "Unit": row["Unit"],
            "Ordered": row["Ordered qty (PO)"],
            "Received": row["Received qty (GR)"],
            "Accepted": row["Accepted qty (GR)"],
            "Invoiced": row["Invoiced qty"],
            "PO unit price": row["PO unit price"],
            "Invoice unit price": row["Invoice unit price"],
            "Result": row["Comparison"],
        })
    return output


def _document_summary(document: dict[str, Any], currency: str) -> str:
    details = []
    if document.get("numero_piece"):
        details.append("No. " + str(document["numero_piece"]))
    if document.get("date_piece"):
        details.append("Date " + document["date_piece"].strftime("%d %b %Y"))
    if document.get("total_ttc") is not None:
        details.append("Total " + _format_amount(document["total_ttc"], currency))
    return " · ".join(details) or "No document details extracted"


def render_case_detail(database_url: str, case_id: str) -> None:
    case = get_case_detail(database_url, case_id)
    if not case:
        st.info("This purchase case is no longer available.")
        return

    if st.button("← Back to cases", key="back-to-cases"):
        st.session_state["selected_case_id"] = None
        st.rerun()
    st.markdown(
        f'<div class="section-head"><div><div class="section-title">Case {escape(case["reference_dossier"])}</div>'
        f'<div class="section-caption">Supplier: {escape(case["supplier_name"])}</div></div></div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="comparison-note">Verify the detected document types before relying on this comparison. '
        'No detected difference does not mean the purchase is approved for payment.</div>',
        unsafe_allow_html=True,
    )
    if case.get("human_decision"):
        decision_labels = {
            "approuve_pour_paiement": "Approved for payment",
            "bloque_pour_avoir": "On hold for a credit note",
            "rejet": "Rejected",
        }
        st.info(
            f"Recorded decision: {decision_labels.get(case['human_decision'], case['human_decision'])}"
            + (f" · {case['validateur_nom']}" if case.get("validateur_nom") else "")
        )

    roles = [
        ("bon_commande", "Purchase order"),
        ("bon_reception", "Goods receipt"),
        ("facture", "Invoice"),
    ]
    columns = st.columns(3, gap="medium")
    for column, (role, label) in zip(columns, roles):
        role_documents = [doc for doc in case["documents"] if doc["type_document"] == role]
        if not role_documents:
            column.markdown(
                f'<div class="source-card missing"><div class="source-title">{label}</div>'
                '<div class="source-missing">No document identified for this role</div></div>',
                unsafe_allow_html=True,
            )
            continue
        with column:
            st.markdown(
                f'<div class="source-card"><div class="source-title">{label}</div>'
                + "".join(
                    f'<div class="source-file">{escape(str(doc["name"]))}</div>'
                    f'<div class="source-meta">{escape(_document_summary(doc, case.get("devise") or "MAD"))}</div>'
                    for doc in role_documents
                )
                + '</div>',
                unsafe_allow_html=True,
            )
            for doc in role_documents:
                if doc.get("missing"):
                    st.caption("Missing or incomplete: " + ", ".join(doc["missing"]))
                if doc.get("status") == "review":
                    if st.button("Correct extracted fields", key=f"case-review-{doc['id']}"):
                        open_review_dialog(doc)

    unexpected = [doc for doc in case["documents"] if doc["type_document"] not in {role for role, _ in roles}]
    if unexpected:
        st.markdown("**Files with uncertain document type**")
        for doc in unexpected:
            st.caption(f"{doc['name']} · {doc['statut_traitement'] or 'status unavailable'}")

    st.markdown('<div class="section-head"><div><div class="section-title">Matching results</div>'
                '<div class="section-caption">Quantities and prices from this case’s documents</div></div></div>',
                unsafe_allow_html=True)
    comparison_rows = _build_line_comparison(case["documents"], case.get("devise") or "MAD")
    if comparison_rows:
        render_light_table(comparison_rows)
    else:
        st.markdown('<div class="panel empty-state">No extracted item lines are available to compare.</div>', unsafe_allow_html=True)

    render_alerts(case.get("alerts", []))
    st.markdown("### Accountant decision")
    if not case.get("execution_id"):
        st.info("A decision can be recorded after the matching run is complete.")
    else:
        with st.form(f"human-decision-{case['execution_id']}"):
            decision_labels = {
                "approuve_pour_paiement": "Approve for payment",
                "bloque_pour_avoir": "Hold for a credit note",
                "rejet": "Reject the case",
            }
            decision_options = [None, *decision_labels]
            current_decision = case.get("human_decision")
            decision = st.selectbox(
                "Decision", decision_options,
                format_func=lambda value: "Choose a decision" if value is None else decision_labels[value],
                index=decision_options.index(current_decision) if current_decision in decision_options else 0,
            )
            reviewer = st.text_input("Accountant name", value=case.get("validateur_nom") or "")
            comment = st.text_area("Comment", value=case.get("commentaire") or "", placeholder="Reason for this decision")
            submitted = st.form_submit_button("Save decision", type="primary")
        if submitted:
            try:
                if decision is None:
                    raise ValueError("Choose a decision before saving.")
                save_human_decision(case["execution_id"], decision, reviewer, comment)
                get_dashboard_data.clear()
                get_case_detail.clear()
                st.success("Decision saved to PostgreSQL.")
                st.rerun()
            except (psycopg2.Error, ValueError) as exc:
                st.error(f"Could not save the decision: {exc}")


def render_recent_documents(documents: list[dict[str, Any]]) -> None:
    st.markdown(
        '<div class="section-head"><div><div class="section-title">Recent documents</div>'
        '<div class="section-caption">The five most recently received or processed files</div></div><span class="section-link">Recent activity</span></div>',
        unsafe_allow_html=True,
    )
    if not documents:
        st.markdown('<div class="panel empty-state">No recent documents to display.</div>', unsafe_allow_html=True)
        return
    with st.container(border=True):
        head = st.columns([3.2, 1.35, 1.3, 1.25, 1.05])
        for col, title in zip(head, ("Document", "Type", "Activity", "Status", "Action")):
            col.caption(title.upper())
        for document in documents[:5]:
            css, label = status_badge(str(document.get("status", "pending")))
            cells = st.columns([3.2, 1.35, 1.3, 1.25, 1.05], vertical_alignment="center")
            with cells[0]:
                details = []
                metadata_missing = [field for field in document.get("missing", []) if not field.startswith("Missing line-item data")]
                if metadata_missing:
                    details.append("Missing extraction: " + ", ".join(metadata_missing))
                for line_issue in document.get("line_issues", [])[:2]:
                    line = line_issue["line"]
                    labels = ", ".join(label for _, label in line_issue["missing"])
                    details.append(f"Line {line.get('numero_ligne') or '—'}: {labels}")
                for rule_issue in document.get("rule_issues", [])[:2]:
                    details.append(f"{rule_issue['code_regle']} · {rule_issue['message_anomalie']}")
                if details:
                    full_details = "\n".join(details)
                    preview = details[0]
                    count_label = f"{len(details)} item{'s' if len(details) != 1 else ''}"
                    issue_kind = "" if document.get("rule_issues") else " review-only"
                    details_html = (
                        f'<div class="doc-issue-row{issue_kind}" title="{escape(full_details, quote=True)}">'
                        f'<span class="doc-issue-mark">!</span><span class="doc-issue-copy">{escape(str(preview))}</span>'
                        f'<span class="doc-issue-count">{count_label}</span></div>'
                    )
                else:
                    details_html = ""
                st.markdown(
                    f'<div class="doc-name"><span class="doc-icon">{svg_icon("file", "#55727e", 17)}</span>'
                    f'<span style="min-width:0"><span class="doc-title">{escape(str(document.get("name", "Unnamed document")))}</span>'
                    f'<span class="doc-meta">{escape(str(document.get("case", "Unassigned case")))}</span>{details_html}</span></div>',
                    unsafe_allow_html=True,
                )
            with cells[1]:
                st.caption(str(document.get("kind", "Document")))
            with cells[2]:
                st.caption(str(document.get("updated", "—")))
            with cells[3]:
                st.markdown(f'<span class="status {css}"><span class="status-dot"></span>{label}</span>', unsafe_allow_html=True)
            with cells[4]:
                if document.get("status") == "review":
                    if st.button("Review", key=f"open-review-{document['id']}", type="primary"):
                        open_review_dialog(document)
                else:
                    st.caption("—")


def render_alerts(alerts: list[dict[str, Any]]) -> None:
    st.markdown(
        '<div class="section-head"><div><div class="section-title">Control alerts</div>'
        '<div class="section-caption">Discrepancies detected in this purchase case</div></div></div>',
        unsafe_allow_html=True,
    )
    if not alerts:
        st.markdown('<div class="panel empty-state">No open alerts.</div>', unsafe_allow_html=True)
        return
    # Previous test-email button removed here; English: email delivery belongs to automated backend processing,
    # while the dashboard should help company staff prioritize existing control alerts.
    visible_alerts = alerts
    for alert in visible_alerts:
        severity_label = {"critical": "Critical", "warning": "Review", "info": "Information"}.get(alert.get("severite"), "Review")
        title = alert.get("title") or f"{alert.get('code_regle', 'Control')} · {alert.get('message_anomalie', 'Discrepancy to review')}"
        detail_parts = []
        if alert.get("documents"):
            detail_parts.append("Documents: " + ", ".join(str(value) for value in alert["documents"]))
        if alert.get("affected_lines"):
            detail_parts.append("Item: " + ", ".join(str(value) for value in alert["affected_lines"]))
        if alert.get("ecart_valeur") is not None:
            detail_parts.append(f"Difference: {alert['ecart_valeur']} {alert.get('unite_ecart') or ''}".strip())
        compared = alert.get("valeurs_comparees") or {}
        if isinstance(compared, dict) and compared:
            detail_parts.append("Compared values: " + " · ".join(f"{key} = {value}" for key, value in compared.items()))
        elif compared:
            detail_parts.append("Compared values: " + str(compared))
        if alert.get("action_recommandee"):
            detail_parts.append("Recommended action: " + str(alert["action_recommandee"]))
        detail = "<br>".join(escape(str(part)) for part in detail_parts) or escape(str(alert.get("detail", "Open the source documents and verify the values.")))
        st.markdown(
            f'<div class="alert-card"><span class="alert-icon">{svg_icon("alert", "#a54d45", 18)}</span>'
            f'<div><div class="alert-title">{escape(str(title))}</div>'
            f'<div class="alert-detail">{detail}</div></div>'
            f'<span class="alert-severity">{escape(str(severity_label))}</span></div>',
            unsafe_allow_html=True,
        )


def render_pipeline(stages: list[dict[str, Any]]) -> None:
    """Show the document journey through storage, extraction, matching, and review."""
    st.markdown(
        '<div class="section-head"><div><div class="section-title">Processing journey</div>'
        '<div class="section-caption">Track each step, from file upload through review</div></div></div>',
        unsafe_allow_html=True,
    )
    colors = {
        "done": ("#e7f2ed", "#16776d", "Completed"),
        "active": ("#eaf1f3", "#527b91", "Processing"),
        "waiting": ("#f0efe9", "#8c8d7d", "Pending"),
        "review": ("#fff2dc", "#b77927", "Needs review"),
    }
    if not stages:
        st.markdown('<div class="panel empty-state">No processing data is available.</div>', unsafe_allow_html=True)
        return
    # Previous wrapper kept for reference: with st.container(border=True):
    # English: the native border created the long dark outline visible around the processing cards.
    with st.container():
        columns = st.columns(len(stages), gap="small")
        for index, (column, stage) in enumerate(zip(columns, stages)):
            kind = stage.get("kind", "waiting")
            bg, color, fallback = colors.get(kind, colors["waiting"])
            with column:
                st.markdown(
                    f'<div class="pipeline-card"><div class="pipeline-top"><span class="pipeline-number">0{index + 1}</span>'
                    f'<span class="pipeline-state" style="background:{bg};color:{color}">{escape(str(stage.get("state", fallback)))}</span></div>'
                    f'<div class="pipeline-name">{escape(str(stage.get("name", "Stage")))}</div>'
                    f'<div class="pipeline-count">{escape(str(stage.get("count", "—")))}</div>'
                    f'<div class="pipeline-track"><span style="width:{"100%" if kind == "done" else "58%" if kind == "active" else "12%"};background:{color}"></span></div></div>',
                    unsafe_allow_html=True,
                )


def main() -> None:
    apply_styles()
    # Previous UI-side poller call retained for reference: start_alert_email_worker(DATABASE_URL)
    # English: Airflow's existing pipeline sends mail only after it commits a newly detected alert.
    try:
        payload = get_dashboard_data(DATABASE_URL)
        mode = "postgres"
    except (psycopg2.Error, RuntimeError) as exc:
        payload = {"kpis": {"total_cases": 0, "action_cases": 0, "critical_alerts": 0, "clear_cases": 0}, "cases": []}
        mode = "offline"
    render_header(mode)
    if mode != "postgres":
        return
    cases = payload.get("cases", [])
    page = st.session_state.get("active_page", "Dashboard")
    if page == "Dashboard":
        render_dashboard(cases, payload.get("kpis", {}))
    elif page == "Purchase cases":
        selected_case_id = st.session_state.get("selected_case_id")
        valid_ids = {case["id"] for case in cases}
        if selected_case_id in valid_ids:
            render_case_detail(DATABASE_URL, selected_case_id)
        else:
            st.session_state["selected_case_id"] = None
            render_case_worklist(cases)
    elif page == "Documents":
        try:
            documents = get_documents_data(DATABASE_URL) if mode == "postgres" else []
            render_documents_page(documents)
        except psycopg2.Error as exc:
            st.error(f"Could not load documents from PostgreSQL: {exc}")

    st.markdown(
        '<div class="footer-note"><span>AchatClair · Purchase control</span>'
        f'<span>Source: {"PostgreSQL" if mode == "postgres" else "Unavailable"}</span></div>',
        unsafe_allow_html=True,
    )


if __name__ == "__main__":
    main()
