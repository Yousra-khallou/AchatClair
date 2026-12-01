"""Collect the [metrics] lines printed by the pipeline, compute the cost / energy estimates and save everything
in PostgreSQL (schema "metrics"). Saving metrics must NEVER make a pipeline run fail."""
from __future__ import annotations

import json
import re
from typing import Dict, List, Optional

DDL = """
CREATE SCHEMA IF NOT EXISTS metrics;
CREATE TABLE IF NOT EXISTS metrics.pipeline_run (
    id                    BIGSERIAL PRIMARY KEY,
    dossier               TEXT        NOT NULL,
    started_at            TIMESTAMPTZ NOT NULL,
    finished_at           TIMESTAMPTZ NOT NULL,
    dry_run               BOOLEAN     NOT NULL,
    success               BOOLEAN     NOT NULL,
    attempt               INT,
    upload_to_start_s     NUMERIC,     -- delay between the last upload and the start of processing
    duration_s            NUMERIC,     -- processing time (wall clock)
    upload_to_done_s      NUMERIC,     -- delay between the last upload and the end of processing
    n_files               INT,
    n_docs                INT,
    n_local               INT,         -- documents read by the local model (Ollama)
    n_vlm                 INT,         -- documents read by the vision model (Gemini)
    reconciliation_status TEXT,
    n_alerts              INT,
    alert_codes           TEXT,
    local_prompt_tokens   BIGINT,
    local_output_tokens   BIGINT,
    local_compute_s       NUMERIC,     -- time spent inside Ollama
    vlm_input_tokens      BIGINT,
    vlm_output_tokens     BIGINT,
    api_cost_usd          NUMERIC,     -- NULL when no price is configured
    energy_wh             NUMERIC,     -- NULL when MACHINE_WATTS is not configured
    error                 TEXT
);
CREATE TABLE IF NOT EXISTS metrics.document_run (
    id            BIGSERIAL PRIMARY KEY,
    run_id        BIGINT REFERENCES metrics.pipeline_run(id) ON DELETE CASCADE,
    dossier       TEXT,
    file          TEXT,
    engine        TEXT,
    nature        TEXT,
    seconds       NUMERIC,
    n_lines       INT,
    input_tokens  BIGINT,
    output_tokens BIGINT,
    model_load_s  NUMERIC
);
CREATE OR REPLACE VIEW metrics.summary AS
SELECT dry_run,
       count(*)                                                        AS runs,
       count(*) FILTER (WHERE success)                                 AS ok,
       round(avg(duration_s) FILTER (WHERE success), 1)                AS avg_s,
       round((percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_s)
              FILTER (WHERE success))::numeric, 1)                     AS median_s,
       sum(n_docs) AS docs, sum(n_local) AS local_docs, sum(n_vlm) AS vlm_docs,
       sum(api_cost_usd) AS api_usd, round(sum(energy_wh), 2) AS energy_wh
FROM metrics.pipeline_run GROUP BY dry_run;
"""

RUN_COLUMNS = ["dossier", "started_at", "finished_at", "dry_run", "success", "attempt", "upload_to_start_s",
               "duration_s", "upload_to_done_s", "n_files", "n_docs", "n_local", "n_vlm", "reconciliation_status",
               "n_alerts", "alert_codes", "local_prompt_tokens", "local_output_tokens", "local_compute_s",
               "vlm_input_tokens", "vlm_output_tokens", "api_cost_usd", "energy_wh", "error"]
DOC_COLUMNS = ["dossier", "file", "engine", "nature", "seconds", "n_lines", "input_tokens", "output_tokens",
               "model_load_s"]


def parse_events(stdout: str) -> List[dict]:
    out = []
    for m in re.finditer(r"^\[metrics\] (\{.*\})\s*$", stdout or "", re.M):
        try:
            out.append(json.loads(m.group(1)))
        except json.JSONDecodeError:
            pass
    return out


def _is_local(engine: Optional[str]) -> bool:
    return bool(engine) and engine.startswith("native_md_llm")


def _num(x) -> float:
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def estimate_cost(vlm_in: float, vlm_out: float, n_vlm: int, env: Dict[str, str]) -> Optional[float]:
    """Only uses prices YOU configured (GEMINI_USD_PER_1M_INPUT / _OUTPUT / GEMINI_USD_PER_CALL). None if none."""
    p_in, p_out, p_call = (_num(env.get(k)) for k in ("GEMINI_USD_PER_1M_INPUT", "GEMINI_USD_PER_1M_OUTPUT",
                                                    "GEMINI_USD_PER_CALL"))
    if not (p_in or p_out or p_call):
        return None
    return vlm_in / 1e6 * p_in + vlm_out / 1e6 * p_out + n_vlm * p_call


def build_run(dossier, stdout, started_at, finished_at, last_upload, n_files, success, attempt, dry_run, env,
              error=None):
    events = parse_events(stdout)
    docs = [e for e in events if e.get("event") == "document"]
    local = [d for d in docs if _is_local(d.get("engine"))]
    vlm = [d for d in docs if not _is_local(d.get("engine"))]
    status = (re.findall(r"Reconciliation Status:\s*(\w+)", stdout or "") or [None])[-1]
    alerts = re.findall(r"\[([A-Z]\d{2})\]\s*\((?:info|warning|critical)\)", stdout or "")
    vin, vout = sum(_num(d.get("input_tokens")) for d in vlm), sum(_num(d.get("output_tokens")) for d in vlm)
    local_s = sum(_num(d.get("ollama_total_s")) for d in local)
    watts = _num(env.get("MACHINE_WATTS"))
    cost = estimate_cost(vin, vout, len(vlm), env)
    dur = (finished_at - started_at).total_seconds()
    run = {
        "dossier": dossier, "started_at": started_at, "finished_at": finished_at, "dry_run": dry_run,
        "success": success, "attempt": attempt,
        "upload_to_start_s": round((started_at - last_upload).total_seconds(), 1) if last_upload else None,
        "duration_s": round(dur, 1),
        "upload_to_done_s": round((finished_at - last_upload).total_seconds(), 1) if last_upload else None,
        "n_files": n_files, "n_docs": len(docs), "n_local": len(local), "n_vlm": len(vlm),
        "reconciliation_status": status.lower() if status else None, "n_alerts": len(alerts),
        "alert_codes": " ".join(sorted(set(alerts))) or None,
        "local_prompt_tokens": int(sum(_num(d.get("prompt_tokens")) for d in local)),
        "local_output_tokens": int(sum(_num(d.get("output_tokens")) for d in local)),
        "local_compute_s": round(local_s, 1), "vlm_input_tokens": int(vin), "vlm_output_tokens": int(vout),
        "api_cost_usd": round(cost, 6) if cost is not None else None,
        "energy_wh": round(local_s * watts / 3600, 3) if watts else None,
        "error": (error or "")[-1500:] or None,
    }
    doc_rows = [{"dossier": dossier, "file": d.get("file"), "engine": d.get("engine"), "nature": d.get("nature"),
                 "seconds": d.get("seconds"), "n_lines": d.get("lines"),
                 "input_tokens": d.get("input_tokens", d.get("prompt_tokens")),
                 "output_tokens": d.get("output_tokens"), "model_load_s": d.get("ollama_load_s")} for d in docs]
    return run, doc_rows


def save(conn_params: dict, run: dict, docs: List[dict]) -> Optional[int]:
    """Insert one pipeline_run + its document_run rows. Never raises: a metrics problem must not fail the run."""
    try:
        import psycopg2
        with psycopg2.connect(**conn_params) as conn, conn.cursor() as cur:
            cur.execute(DDL)
            cur.execute(f"INSERT INTO metrics.pipeline_run ({', '.join(RUN_COLUMNS)}) "
                        f"VALUES ({', '.join(['%s'] * len(RUN_COLUMNS))}) RETURNING id",
                        [run.get(c) for c in RUN_COLUMNS])
            run_id = cur.fetchone()[0]
            for d in docs:
                cur.execute(f"INSERT INTO metrics.document_run (run_id, {', '.join(DOC_COLUMNS)}) "
                            f"VALUES (%s, {', '.join(['%s'] * len(DOC_COLUMNS))})",
                            [run_id] + [d.get(c) for c in DOC_COLUMNS])
            return run_id
    except Exception as e:  # noqa
        print(f"[metrics] WARNING: metrics not saved ({type(e).__name__}: {e})")
        return None