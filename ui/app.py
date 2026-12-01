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


def apply_styles() -> None:
    """Apply a restrained white, ink, teal, and amber design with subtle motion."""
    st.markdown(
        """
        <style>
        :root {
            --ink: #18343a; --muted: #788883; --line: #e3e9e3;
            --paper: #fffefa; --canvas: #f1f0e9; --teal: #16776d;
            --teal-soft: #e7f2ed; --amber: #b77927; --amber-soft: #fff2dc;
            --red: #a34f48; --red-soft: #f8e9e5; --blue: #527b91; --blue-soft: #eaf1f3;
        }
        html, body, [class*="stApp"] { background: var(--canvas); color: var(--ink); }
        .block-container { max-width: 1440px; padding-top: 1.6rem; padding-bottom: 3rem; }
        #MainMenu, footer, header[data-testid="stHeader"] { visibility: hidden; height: 0; }
        [data-testid="stToolbar"] { visibility: hidden; }
        h1,h2,h3,p,span,label { font-family: Inter, "Segoe UI", sans-serif; }
        .brand-row { display:flex; align-items:center; justify-content:space-between; margin: 0 0 1.6rem; }
        .brand-left { display:flex; gap:12px; align-items:center; }
        .brand-mark { width:44px; height:44px; border-radius:14px; background:linear-gradient(145deg,#143c3a,#24665b); color:#f3e6c9;
            display:grid; place-items:center; font-size:12px; font-weight:850; letter-spacing:.08em;
            border:1px solid #ffffff20; box-shadow:0 8px 19px #17384a24; }
        .brand-name { font-size:17px; font-weight:750; letter-spacing:-.02em; color:#172b3a; }
        .brand-sub { color:#85929a; font-size:11px; margin-top:2px; letter-spacing:.09em; text-transform:uppercase; }
        .top-actions { display:flex; gap:10px; align-items:center; }
        .sync-pill { border:1px solid #dce6e7; border-radius:999px; background:#fff; padding:8px 12px;
            color:#60727c; font-size:12px; display:flex; align-items:center; gap:8px; }
        .sync-dot { width:7px; height:7px; border-radius:50%; background:#d79a36; box-shadow:0 0 0 3px #fff3de; }
        .intro { margin: 0 0 1.2rem; animation: rise .38s ease both; }
        .eyebrow { color:#71818a; text-transform:uppercase; font-size:10px; letter-spacing:.14em; font-weight:700; }
        .page-title { font-size:29px; font-weight:740; line-height:1.2; letter-spacing:-.045em; margin:7px 0 5px; color:#183242; }
        .page-description { margin:0; color:#71808c; font-size:13px; }
        .hero-panel { position:relative; overflow:hidden; min-height:188px; padding:26px 29px; margin:4px 0 18px;
            border-radius:22px; color:#f7f4eb; background:linear-gradient(112deg,#153c3a 0%,#205a51 63%,#70865e 100%);
            box-shadow:0 15px 34px #153c3a22; animation:rise .4s ease both; }
        .hero-panel:before { content:""; position:absolute; width:270px;height:270px;border:1px solid #ffffff25;border-radius:50%;right:8%;top:-120px; }
        .hero-panel:after { content:""; position:absolute; width:180px;height:180px;border:1px solid #d2dca344;border-radius:50%;right:12%;top:-74px; }
        .hero-content { position:relative; z-index:1; max-width:690px; }
        .hero-label { color:#d4dfc5; text-transform:uppercase; font-size:10px; letter-spacing:.17em; font-weight:700; }
        .hero-title { font-size:27px; line-height:1.2; letter-spacing:-.04em; font-weight:740; margin:9px 0 7px; color:#fffdf5; }
        .hero-copy { color:#d5e1d9; font-size:12px; max-width:510px; line-height:1.6; }
        .hero-stamp { position:absolute; right:30px; bottom:24px; border:1px solid #ffffff47; border-radius:13px; padding:10px 14px;
            color:#eef0dc; background:#ffffff10; font-size:10px; letter-spacing:.08em; text-transform:uppercase; }
        .hero-stamp strong { display:block;font-size:19px;letter-spacing:-.04em;color:#fff;margin-top:4px; }
        .demo-banner { display:flex; align-items:center; gap:10px; padding:11px 14px; border:1px solid #e8d6ad;
            border-radius:12px; background:#fff9ec; color:#755b2b; font-size:11px; margin:0 0 17px; }
        .demo-mark { width:20px; height:20px; flex:0 0 20px; display:grid; place-items:center; border:1px solid #e7cf9c;
            border-radius:50%; font-size:11px; font-weight:700; }
        .metric-card { background:var(--paper); border:1px solid var(--line); border-radius:17px; padding:17px 18px;
            min-height:118px; box-shadow:0 5px 15px #263e3210; transition:transform .2s ease, box-shadow .2s ease;
            animation: rise .38s ease both; }
        .metric-card:hover { transform:translateY(-3px); box-shadow:0 10px 24px #17384a0d; }
        .metric-top { display:flex; justify-content:space-between; align-items:center; color:#73828d; font-size:11px; font-weight:600; }
        .metric-icon { width:34px; height:34px; display:grid; place-items:center; border-radius:10px; }
        .metric-value { font-size:27px; font-weight:760; letter-spacing:-.04em; margin-top:11px; color:#183242; }
        .metric-foot { color:#8a969d; font-size:10px; margin-top:2px; }
        .section-head { display:flex; justify-content:space-between; align-items:end; margin:26px 0 11px; }
        .section-title { color:#1a3443; font-weight:720; font-size:16px; letter-spacing:-.02em; }
        .section-caption { color:#87939a; font-size:11px; margin-top:3px; }
        .section-link { color:#147d78; font-size:11px; font-weight:650; }
        .panel { background:var(--paper); border:1px solid var(--line); border-radius:17px; padding:15px; box-shadow:0 5px 15px #263e320d; }
        .doc-row { display:grid; grid-template-columns: minmax(165px,1.5fr) minmax(90px,.8fr) minmax(110px,1fr) minmax(115px,.9fr);
            gap:10px; align-items:center; padding:12px 10px; border-top:1px solid #f0f2f3; }
        .doc-row:first-child { border-top:0; }
        .doc-name { display:flex; gap:9px; align-items:center; min-width:0; }
        .doc-icon { width:33px; height:36px; border-radius:9px; background:#f0f4f5; display:grid; place-items:center; color:#55727e; flex:0 0 auto; }
        .doc-title { color:#304855; font-size:12px; font-weight:650; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
        .doc-meta { display:block; color:#849198; font-size:10px; margin-top:3px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
        .doc-issue-row { display:flex; align-items:flex-start; gap:7px; max-width:100%; margin-top:7px; padding:7px 9px;
            border:1px solid #eee1d6; border-radius:10px; background:#fff9f4; }
        .doc-issue-row.review-only { border-color:#eee4ce; background:#fffbf2; }
        .doc-issue-mark { width:17px; height:17px; flex:0 0 17px; display:grid; place-items:center; border-radius:6px;
            background:#f8e8e2; color:#a34f48; font-size:10px; font-weight:800; }
        .review-only .doc-issue-mark { background:#f7efd9; color:#9a6816; }
        .doc-issue-copy { min-width:0; flex:1; color:#80534c; font-size:10px; line-height:1.4; display:-webkit-box;
            -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }
        .review-only .doc-issue-copy { color:#786641; }
        .doc-issue-count { flex:0 0 auto; color:#846e68; background:#f3eae4; border-radius:999px; padding:2px 6px; font-size:9px; font-weight:700; }
        .doc-type,.doc-time { color:#71808a; font-size:11px; }
        .status { display:inline-flex; align-items:center; gap:6px; border-radius:999px; padding:6px 9px; font-size:10px; font-weight:650; white-space:nowrap; }
        .status-dot { width:6px; height:6px; border-radius:50%; background:currentColor; }
        .status-ok { color:#14756f; background:#eaf6f3; }
        .status-review { color:#9a6816; background:#fff5e3; }
        .status-error { color:#a64b47; background:#fbefee; }
        .status-running { color:#426d9a; background:#edf3f9; }
        .alert-card { display:flex; gap:12px; padding:13px; border-radius:14px; border:1px solid #edddd3; background:#fffaf6; margin:8px 0; transition:transform .16s ease; }
        .alert-card:hover { transform:translateX(3px); }
        .alert-icon { width:34px; height:34px; flex:0 0 34px; display:grid; place-items:center; border-radius:10px; color:#a54d45; background:#faeeeb; }
        .alert-title { color:#3d4e56; font-size:12px; font-weight:680; }
        .alert-detail { color:#829098; font-size:10px; margin-top:4px; line-height:1.45; }
        .alert-severity { color:#a64b47; background:#f9e9e7; border-radius:999px; padding:4px 7px; font-size:9px; font-weight:700; margin-left:auto; height:fit-content; }
        .pipeline-card { min-height:127px; border:1px solid #e7e9e0; border-radius:14px; background:#fffefa; padding:13px 12px; transition:transform .18s ease,box-shadow .18s ease; }
        .pipeline-card:hover { transform:translateY(-2px); box-shadow:0 8px 18px #263e3211; }
        .pipeline-top { display:flex; justify-content:space-between; align-items:center; gap:5px; }
        .pipeline-number { color:#a6aaa0; font-size:10px; letter-spacing:.12em; font-weight:750; }
        .pipeline-state { border-radius:999px; padding:4px 7px; font-size:9px; font-weight:700; }
        .pipeline-name { color:#344c4b; font-size:11px; line-height:1.35; font-weight:700; margin-top:14px; min-height:29px; }
        .pipeline-count { color:#8b9690; font-size:10px; margin-top:2px; }
        .pipeline-track { height:3px; border-radius:99px; background:#edf0eb; margin-top:12px; overflow:hidden; }
        .pipeline-track span { display:block; height:100%; border-radius:99px; transition:width .4s ease; }
        .watch-row { display:flex; align-items:center; justify-content:space-between; border-bottom:1px solid #edf0eb; padding:12px 2px; color:#566963; font-size:12px; }
        .watch-row span { display:flex; align-items:center; gap:9px; }
        .watch-row strong { color:#243e3c; font-size:17px; }
        .watch-note { color:#8a9690; line-height:1.55; font-size:10px; padding-top:12px; }
        .review-hint { background:#f8f4e9; border:1px solid #ece1c8; color:#746747; padding:12px 14px; border-radius:12px; font-size:11px; line-height:1.5; margin:4px 0 12px; }
        /* Force the review modal to use the dashboard's light palette even when Streamlit follows a dark OS theme. */
        [data-testid="stDialog"], [data-testid="stDialog"] > div, [data-testid="stDialog"] > div > div,
        [data-testid="stDialog"] [role="dialog"], [data-testid="stDialog"] [data-testid="stDialogContent"] {
            background:#f5f4ee !important; color:#18343a !important; border-color:#e3e9e3 !important; color-scheme:light;
        }
        [data-testid="stDialog"] h1, [data-testid="stDialog"] h2, [data-testid="stDialog"] h3,
        [data-testid="stDialog"] p, [data-testid="stDialog"] label,
        [data-testid="stDialog"] [data-testid="stWidgetLabel"] p { color:#18343a !important; }
        [data-testid="stDialog"] [data-testid="stDialogContent"] { padding:26px 30px 28px !important; }
        [data-testid="stDialog"] input, [data-testid="stDialog"] textarea,
        [data-testid="stDialog"] [data-baseweb="input"], [data-testid="stDialog"] [data-baseweb="textarea"],
        [data-testid="stDialog"] [data-baseweb="input"] > div,
        [data-testid="stDialog"] [data-baseweb="textarea"] > div,
        [data-testid="stDialog"] [data-baseweb="select"] > div {
            background:#fffefa !important; color:#18343a !important; border-color:#dce5df !important;
            border-radius:10px !important; box-shadow:none !important;
        }
        [data-testid="stDialog"] input, [data-testid="stDialog"] textarea,
        [data-testid="stDialog"] [data-baseweb="select"] *,
        [data-testid="stDialog"] [data-baseweb="input"] *,
        [data-testid="stDialog"] [data-baseweb="textarea"] * { color:#18343a !important; }
        [data-testid="stDialog"] input::placeholder, [data-testid="stDialog"] textarea::placeholder { color:#9aa5a1 !important; }
        [data-testid="stDialog"] [data-testid="stForm"] { background:#fffefa !important; border:1px solid #e3e9e3 !important;
            border-radius:16px !important; padding:21px !important; box-shadow:0 8px 22px #18343a0b; }
        [data-testid="stDialog"] [data-testid="stFormSubmitButton"] button,
        [data-testid="stDialog"] div[data-testid="stButton"] button[kind="primary"] {
            color:#fffefa !important; background:#176a60 !important; border:1px solid #176a60 !important;
            border-radius:11px !important; font-weight:700 !important; min-height:44px;
        }
        [data-testid="stDialog"] [data-testid="stFormSubmitButton"] button:hover,
        [data-testid="stDialog"] div[data-testid="stButton"] button[kind="primary"]:hover {
            background:#11564f !important; border-color:#11564f !important; box-shadow:0 5px 14px #176a6026;
        }
        .review-file-card { display:flex; align-items:center; gap:13px; padding:14px 16px; margin:3px 0 14px;
            border:1px solid #e3e9e3; border-radius:14px; background:#fffefa; }
        .review-file-icon { width:38px; height:42px; flex:0 0 38px; display:grid; place-items:center; border-radius:10px;
            background:#edf3f2; color:#426b69; }
        .review-file-name { color:#18343a; font-size:15px; font-weight:750; }
        .review-file-meta { color:#7b8985; font-size:11px; margin-top:3px; }
        .review-section-title { color:#264742; font-size:12px; font-weight:750; letter-spacing:.04em; text-transform:uppercase; margin:13px 0 8px; }
        .review-line-label { padding:8px 10px; margin:8px 0 4px; border-left:3px solid #6c9c8d; border-radius:0 8px 8px 0;
            background:#f1f6f2; color:#38564f; font-size:11px; font-weight:650; }
        [data-testid="stDialog"] button[aria-label="Close"] { color:#536862 !important; }
        .empty-state { color:#8c999f; text-align:center; padding:25px 10px; font-size:12px; }
        .footer-note { border-top:1px solid #e4e9eb; margin-top:28px; padding-top:13px; color:#9aa4aa; font-size:10px; display:flex; justify-content:space-between; }
        div[data-testid="stForm"] { border:1px solid var(--line); border-radius:14px; padding:15px; background:#fff; }
        .stButton > button, div[data-testid="stFormSubmitButton"] > button { border-radius:11px; min-height:39px; font-weight:650; border-color:#d7e0da; }
        .stButton > button[kind="primary"], div[data-testid="stFormSubmitButton"] > button[kind="primary"] { background:#17534b; border-color:#17534b; }
        div[data-testid="stSelectbox"] label, div[data-testid="stTextInput"] label { color:#52646e; font-size:11px; font-weight:650; }
        /* Keep Streamlit notices readable even when the user's theme sets light text. */
        div[data-testid="stAlert"] { background:#fff0ee !important; border:1px solid #e7b7b0 !important; border-radius:12px !important; }
        div[data-testid="stAlert"] p, div[data-testid="stAlert"] span,
        div[data-testid="stAlert"] [data-testid="stMarkdownContainer"] { color:#71372f !important; }
        div[data-testid="stAlert"] svg { fill:#a34f48 !important; color:#a34f48 !important; }
        /* Force native bordered Streamlit containers to use the dashboard's light surface. */
        div[data-testid="stVerticalBlockBorderWrapper"],
        div[data-testid="stVerticalBlockBorderWrapper"] > div {
            background:#fffefa !important; border:1px solid #e3e9e3 !important; border-radius:17px !important;
        }
        @keyframes rise { from { opacity:0; transform:translateY(7px); } to { opacity:1; transform:translateY(0); } }
        @media (max-width:750px) { .doc-row { grid-template-columns:1fr 1fr; } .page-title {font-size:24px;} .top-actions {display:none;}
            [data-testid="stDialog"] [data-testid="stDialogContent"] { padding:18px 16px 20px !important; } }
        </style>
        """,
        unsafe_allow_html=True,
    )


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
    """Read live counters, recent files, and alerts from the production schema."""
    if not database_url:
        raise RuntimeError("DATABASE_URL is not configured for Streamlit.")
    with database_connection(database_url) as connection:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute("""SELECT COUNT(*) AS total,
                COUNT(*) FILTER (WHERE statut_traitement = 'extrait') AS processed,
                COUNT(*) FILTER (WHERE statut_traitement = 'a_relire') AS review,
                COUNT(*) FILTER (WHERE statut_traitement = 'echec_extraction') AS failed
                FROM prod.document""")
            kpis = dict(cursor.fetchone())
            cursor.execute("""SELECT d.id::text AS id, d.fichier_nom AS name,
                d.type_document, d.numero_piece, d.date_piece, d.total_ht, d.total_tva, d.total_ttc,
                d.statut_traitement, d.created_at, d.date_extraction, c.reference_dossier AS case,
                (SELECT COUNT(*) FROM prod.ligne_document l WHERE l.document_id=d.id) AS line_count,
                (SELECT COUNT(*) FROM prod.ligne_document l WHERE l.document_id=d.id AND (
                  (d.type_document='bon_commande' AND (l.quantite_commandee IS NULL OR l.prix_unitaire_ht IS NULL OR l.montant_ligne_ht IS NULL)) OR
                  (d.type_document='facture' AND (l.quantite_facturee IS NULL OR l.prix_unitaire_ht IS NULL OR l.montant_ligne_ht IS NULL)) OR
                  (d.type_document='bon_reception' AND l.quantite_acceptee IS NULL)
                )) AS incomplete_line_count
                FROM prod.document d JOIN prod.dossier_achat c ON c.id=d.dossier_id
                ORDER BY COALESCE(d.date_extraction,d.created_at) DESC LIMIT 5""")
            recent = []
            for row in cursor.fetchall():
                item = dict(row)
                item["kind"] = {"bon_commande": "Purchase order", "bon_reception": "Goods receipt", "facture": "Invoice"}.get(item["type_document"], "Uncertain type")
                item["status"] = {"extrait": "ok", "a_relire": "review", "echec_extraction": "error", "en_cours": "running"}.get(item["statut_traitement"], "pending")
                moment = item["date_extraction"] or item["created_at"]
                item["updated"] = moment.strftime("%d/%m/%Y %H:%M") if moment else "—"
                item["missing"] = _missing_fields(item)
                cursor.execute("""SELECT id::text, numero_ligne, reference_produit, designation, unite,
                    quantite_commandee, quantite_facturee, quantite_recue, quantite_acceptee,
                    restant_a_livrer, prix_unitaire_ht, remise_pct, taux_tva, montant_ligne_ht
                    FROM prod.ligne_document WHERE document_id=%s ORDER BY numero_ligne NULLS LAST, id""", (item["id"],))
                item["lines"] = [dict(line) for line in cursor.fetchall()]
                item["line_issues"] = [
                    {"line": line, "missing": _missing_line_fields(item["type_document"], line)}
                    for line in item["lines"]
                    if _missing_line_fields(item["type_document"], line)
                ]
                recent.append(item)

            # English: expose the latest matching-rule findings beside each recent document.
            cursor.execute("""
                WITH latest_execution AS (
                    SELECT DISTINCT ON (dossier_id) id, dossier_id
                    FROM prod.rapprochement_execution
                    ORDER BY dossier_id, date_execution DESC, id DESC
                )
                SELECT al.document_id::text AS document_id, a.code_regle, a.severite,
                       a.message_anomalie, c.reference_dossier
                FROM latest_execution le
                JOIN prod.alerte_controle a ON a.execution_id=le.id
                JOIN prod.dossier_achat c ON c.id=le.dossier_id
                JOIN prod.alerte_ligne al ON al.alerte_id=a.id
            """)
            rule_issues: dict[str, list[dict[str, str]]] = {}
            for issue_row in cursor.fetchall():
                issue = dict(issue_row)
                rule_issues.setdefault(issue["document_id"], []).append(issue)
            for item in recent:
                item["rule_issues"] = rule_issues.get(item["id"], [])
            cursor.execute("""SELECT a.id::text AS id, a.code_regle, a.severite,
                a.message_anomalie, a.ecart_valeur, a.unite_ecart, a.action_recommandee,
                c.reference_dossier, d.fichier_nom
                FROM prod.alerte_controle a
                JOIN prod.rapprochement_execution e ON e.id=a.execution_id
                JOIN prod.dossier_achat c ON c.id=e.dossier_id
                JOIN (SELECT DISTINCT ON (dossier_id) id, dossier_id
                      FROM prod.rapprochement_execution ORDER BY dossier_id, date_execution DESC, id DESC) latest
                  ON latest.id=e.id
                LEFT JOIN prod.alerte_ligne al ON al.alerte_id=a.id
                LEFT JOIN prod.document d ON d.id=al.document_id
                ORDER BY e.date_execution DESC LIMIT 8""")
            alerts = []
            seen = set()
            for row in cursor.fetchall():
                alert = dict(row)
                if alert["id"] in seen:
                    continue
                seen.add(alert["id"])
                alert["title"] = f"{alert['code_regle']} · {alert['message_anomalie']}"
                delta = f" · Difference: {alert['ecart_valeur']} {alert['unite_ecart'] or ''}" if alert["ecart_valeur"] is not None else ""
                alert["detail"] = f"{alert['fichier_nom'] or alert['reference_dossier']} · Case {alert['reference_dossier']}{delta}"
                alert["severity"] = {"critical": "Critical", "warning": "Review", "info": "Information"}.get(alert["severite"], "Review")
                alerts.append(alert)
    kpis = {key: int(value or 0) for key, value in kpis.items()}
    stages = [
        {"name": "Documents stored", "state": "PostgreSQL", "count": f"{kpis['total']} files", "kind": "done"},
        {"name": "Extraction completed", "state": "Processed", "count": f"{kpis['processed']} files", "kind": "active"},
        {"name": "Review required", "state": "Needs review", "count": f"{kpis['review']} files", "kind": "review"},
        {"name": "Processing failures", "state": "Failed", "count": f"{kpis['failed']} files", "kind": "waiting"},
    ]
    return {"kpis": kpis, "recent_documents": recent, "alerts": alerts, "pipeline_stages": stages}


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


def render_header(mode: str) -> None:
    connection_text = "PostgreSQL connected" if mode == "postgres" else "PostgreSQL unavailable"
    st.markdown(
        f"""
        <div class="brand-row">
          <div class="brand-left"><div class="brand-mark">AC</div><div>
            <div class="brand-name">AchatClair</div><div class="brand-sub">Purchase control</div>
          </div></div>
          <div class="top-actions"><div class="sync-pill"><span class="sync-dot"></span>{connection_text}</div></div>
        </div>
        <div class="hero-panel"><div class="hero-content">
          <div class="hero-label">A clear view of every purchase</div>
          <div class="hero-title">Your documents, under control.</div>
          <div class="hero-copy">AchatClair compares purchase orders, goods receipts, and invoices to highlight discrepancies and speed up review.</div>
        </div><div class="hero-stamp">Three-way match<strong>3 documents</strong></div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if mode != "postgres":
        st.error("PostgreSQL is unavailable. No sample figures are shown. Check DATABASE_URL and make sure the PostgreSQL service is running.")


def render_metrics(kpis: dict[str, Any]) -> None:
    cards = [
        ("total", "Documents received", "file", "#eaf0f2", "#42606c", "All uploaded documents"),
        ("processed", "Processed", "check", "#e8f5f3", "#147d78", "Extraction completed"),
        ("review", "Needs review", "clock", "#fff5e4", "#b87918", "Some information is uncertain"),
        ("failed", "Failed", "alert", "#fbefee", "#ad4b48", "Action required"),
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
        '<div class="section-caption">Discrepancies detected by the matching rules</div></div></div>',
        unsafe_allow_html=True,
    )
    if not alerts:
        st.markdown('<div class="panel empty-state">No open alerts.</div>', unsafe_allow_html=True)
        return
    # Previous test-email button removed here; English: email delivery belongs to automated backend processing,
    # while the dashboard should help company staff prioritize existing control alerts.
    filter_labels = {"All alerts": None, "Critical": "Critical", "Needs review": "Review", "Information": "Information"}
    selected_filter = st.selectbox("Filter alerts", list(filter_labels), key="alert-severity-filter")
    severity = filter_labels[selected_filter]
    visible_alerts = [alert for alert in alerts if severity is None or alert.get("severity") == severity]
    if not visible_alerts:
        st.markdown('<div class="panel empty-state">No alerts match this filter.</div>', unsafe_allow_html=True)
        return
    for alert in visible_alerts[:4]:
        st.markdown(
            f'<div class="alert-card"><span class="alert-icon">{svg_icon("alert", "#a54d45", 18)}</span>'
            f'<div><div class="alert-title">{escape(str(alert.get("title", "Discrepancy to review")))}</div>'
            f'<div class="alert-detail">{escape(str(alert.get("detail", "Open the related case for more details.")))}</div></div>'
            f'<span class="alert-severity">{escape(str(alert.get("severity", "Review")))}</span></div>',
            unsafe_allow_html=True,
        )


def render_pipeline(stages: list[dict[str, Any]]) -> None:
    """Show the document journey through storage, extraction, matching, and review."""
    st.markdown(
        '<div class="section-head"><div><div class="section-title">Parcours de traitement</div>'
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
        payload = {"kpis": {"total": 0, "processed": 0, "review": 0, "failed": 0}, "recent_documents": [], "alerts": [], "pipeline_stages": []}
        mode = "offline"
    render_header(mode)
    render_metrics(payload.get("kpis", {}))

    render_recent_documents(payload.get("recent_documents", []))
    render_pipeline(payload.get("pipeline_stages", []))
    left, right = st.columns([1.05, 0.95], gap="large")
    with left:
        render_alerts(payload.get("alerts", []))
    with right:
        st.markdown(
            '<div class="section-head"><div><div class="section-title">Needs attention</div>'
            '<div class="section-caption">Items that need your attention</div></div></div>',
            unsafe_allow_html=True,
        )
        review_count = payload.get("kpis", {}).get("review", 0)
        failed_count = payload.get("kpis", {}).get("failed", 0)
        st.markdown(
            f'<div class="panel"><div class="watch-row"><span>{svg_icon("clock", "#b77927", 18)} Documents to review</span>'
            f'<strong>{review_count}</strong></div><div class="watch-row"><span>{svg_icon("alert", "#a34f48", 18)} Processing failures</span>'
            f'<strong>{failed_count}</strong></div><div class="watch-note">New critical and warning control alerts are emailed automatically when SMTP is configured.</div></div>',
            unsafe_allow_html=True,
        )

    st.markdown(
        '<div class="footer-note"><span>AchatClair · Purchase document control</span>'
        f'<span>Source: {"PostgreSQL" if mode == "postgres" else "Unavailable"}</span></div>',
        unsafe_allow_html=True,
    )


if __name__ == "__main__":
    main()
