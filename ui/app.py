"""AchatClair single-page review dashboard backed directly by PostgreSQL."""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from html import escape
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import psycopg2
from psycopg2.extras import RealDictCursor, Json
import streamlit as st


DATABASE_URL = os.getenv("DATABASE_URL", "")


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
        .doc-meta { color:#99a3a8; font-size:10px; margin-top:3px; }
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
        @keyframes rise { from { opacity:0; transform:translateY(7px); } to { opacity:1; transform:translateY(0); } }
        @media (max-width:750px) { .doc-row { grid-template-columns:1fr 1fr; } .page-title {font-size:24px;} .top-actions {display:none;} }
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
    return missing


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
                recent.append(item)
            cursor.execute("""SELECT a.id::text AS id, a.code_regle, a.severite,
                a.message_anomalie, a.ecart_valeur, a.unite_ecart, a.action_recommandee,
                c.reference_dossier, d.fichier_nom
                FROM prod.alerte_controle a
                JOIN prod.rapprochement_execution e ON e.id=a.execution_id
                JOIN prod.dossier_achat c ON c.id=e.dossier_id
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


def save_document_correction(document_id: str, values: dict[str, Any], comment: str) -> None:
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


@st.dialog("Review document", width="large")
def open_review_dialog(document: dict[str, Any]) -> None:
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
        save_document_correction(document["id"], parsed, comment.strip())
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
                st.markdown(
                    f'<div class="doc-name"><span class="doc-icon">{svg_icon("file", "#55727e", 17)}</span>'
                    f'<span style="min-width:0"><span class="doc-title">{escape(str(document.get("name", "Unnamed document")))}</span>'
                    f'<span class="doc-meta">{escape(str(document.get("case", "Unassigned case")))}</span></span></div>',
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
    if st.button("Preview alert email", key="email-preview"):
        open_email_preview()
    if not alerts:
        st.markdown('<div class="panel empty-state">No open alerts.</div>', unsafe_allow_html=True)
        return
    for alert in alerts[:4]:
        st.markdown(
            f'<div class="alert-card"><span class="alert-icon">{svg_icon("alert", "#a54d45", 18)}</span>'
            f'<div><div class="alert-title">{escape(str(alert.get("title", "Discrepancy to review")))}</div>'
            f'<div class="alert-detail">{escape(str(alert.get("detail", "Open the related case for more details.")))}</div></div>'
            f'<span class="alert-severity">{escape(str(alert.get("severity", "Review")))}</span></div>',
            unsafe_allow_html=True,
        )


@st.dialog("Automated email preview", width="large")
def open_email_preview() -> None:
    """Show the actual email layout template; this preview does not send mail."""
    st.markdown(
        """
        <div style="max-width:680px;margin:8px auto;background:#f4f6f5;padding:24px;border-radius:18px;color:#243b3a;font-family:Arial,sans-serif">
          <div style="background:#174b45;color:white;padding:19px 22px;border-radius:13px 13px 0 0">
            <div style="font-size:11px;letter-spacing:2px;color:#cfe2d6">ACHATCLAIR · PURCHASE CONTROL</div>
            <div style="font-size:22px;font-weight:700;margin-top:9px">A discrepancy needs your attention</div>
          </div>
          <div style="background:white;padding:24px;border:1px solid #e1e8e4;border-radius:0 0 13px 13px">
            <p style="font-size:14px;line-height:1.6">Hello,</p>
            <p style="font-size:14px;line-height:1.6">AchatClair's automated checks detected a discrepancy in a purchase case.</p>
            <div style="background:#fff7e8;border-left:4px solid #c58a32;padding:13px 15px;margin:18px 0;border-radius:5px">
              <strong>R01 · Unit price discrepancy</strong><br>
              <span style="color:#64736d;font-size:13px">The invoiced unit price differs from the price agreed in the purchase order.</span>
            </div>
            <table style="width:100%;border-collapse:collapse;font-size:13px">
              <tr><td style="padding:9px;border-bottom:1px solid #edf0ee;color:#6b7973">Case</td><td style="padding:9px;border-bottom:1px solid #edf0ee;text-align:right">[Case reference]</td></tr>
              <tr><td style="padding:9px;border-bottom:1px solid #edf0ee;color:#6b7973">Document</td><td style="padding:9px;border-bottom:1px solid #edf0ee;text-align:right">[File name]</td></tr>
              <tr><td style="padding:9px;border-bottom:1px solid #edf0ee;color:#6b7973">Detected difference</td><td style="padding:9px;border-bottom:1px solid #edf0ee;text-align:right">[Compared value]</td></tr>
            </table>
            <div style="text-align:center;margin:23px 0 10px"><span style="display:inline-block;background:#176c61;color:white;padding:12px 20px;border-radius:8px;font-weight:700">Open AchatClair</span></div>
            <p style="font-size:11px;color:#85918b;line-height:1.5;margin-top:22px">This is an automated message from AchatClair. No reply is needed.</p>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.caption("Template preview. Bracketed fields will be replaced with actual PostgreSQL data. This preview does not send an email.")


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
    with st.container(border=True):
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
            f'<strong>{failed_count}</strong></div><div class="watch-note">Automated notifications still require SMTP configuration.</div></div>',
            unsafe_allow_html=True,
        )

    st.markdown(
        '<div class="footer-note"><span>AchatClair · Purchase document control</span>'
        f'<span>Source: {"PostgreSQL" if mode == "postgres" else "Unavailable"}</span></div>',
        unsafe_allow_html=True,
    )


if __name__ == "__main__":
    main()
