"""Airflow DAG - run the AchatClair pipeline when new documents arrive in MinIO.

Every minute:
  find_ready_dossiers  -> lists achats-raw, groups the objects by dossier, keeps the dossiers that are
                          (a) not being uploaded any more, (b) new or modified since the last successful run
  process_dossier      -> one mapped task per ready dossier: runs scripts/pipeline_orchestrator.py
                          (routing -> extraction -> 3-way matching -> PostgreSQL) in the project's own virtualenv
State (which dossier version was processed) is kept in MinIO: achats-processed/_airflow_state/<dossier>.json
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

from airflow.sdk import dag, task

from minio_logic import dumps, group_by_dossier, next_state, should_process
import metrics_store
# ------------------------------------------------------------------ configuration (environment variables)
# Inside the Docker network the services are reached by their compose names: "minio:9000", "postgres".
def _minio_url() -> str:
    ep = os.getenv("MINIO_ENDPOINT", "minio:9000")
    if ep.startswith(("http://", "https://")):
        return ep
    secure = os.getenv("MINIO_SECURE", "false").lower() in ("1", "true", "yes")
    return f"{'https' if secure else 'http'}://{ep}"


ENDPOINT = _minio_url()
ACCESS_KEY = os.getenv("MINIO_ACCESS_KEY") or os.getenv("MINIO_ROOT_USER", "minioadmin")
SECRET_KEY = os.getenv("MINIO_SECRET_KEY") or os.getenv("MINIO_ROOT_PASSWORD", "minioadmin")
RAW_BUCKET = os.getenv("MINIO_BUCKET_RAW", "achats-raw")
PROCESSED_BUCKET = os.getenv("MINIO_BUCKET_PROCESSED", "achats-processed")
QUIET_SECONDS = int(os.getenv("QUIET_SECONDS", "120"))
MAX_ATTEMPTS = int(os.getenv("MAX_ATTEMPTS", "3"))
DRY_RUN = os.getenv("PIPELINE_DRY_RUN", "true").lower() in ("1", "true", "yes")
PROJECT_DIR = Path(os.getenv("PROJECT_DIR", "/opt/airflow/project"))
PIPELINE_PYTHON = os.getenv("PIPELINE_PYTHON", "/home/airflow/pipeline-venv/bin/python")
POSTGRES_HOST = os.getenv("PIPELINE_POSTGRES_HOST", "postgres")
PG_PARAMS = dict(host=POSTGRES_HOST, port=int(os.getenv("PIPELINE_POSTGRES_PORT", "5432")),
                 user=os.getenv("POSTGRES_USER", "achatclair_user"),
                 password=os.getenv("POSTGRES_PASSWORD", "achatclair_secret_pass"),
                 dbname=os.getenv("POSTGRES_DB", "achatclair"))
STATE_PREFIX = "_airflow_state_dryrun" if DRY_RUN else "_airflow_state"   # a dry run never marks a dossier as done


def s3():
    return boto3.client("s3", endpoint_url=ENDPOINT, aws_access_key_id=ACCESS_KEY,
                        aws_secret_access_key=SECRET_KEY, region_name="us-east-1",
                        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}))


def list_objects(client, prefix: str = "") -> list[dict]:
    out = []
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=RAW_BUCKET, Prefix=prefix):
        out += page.get("Contents", [])
    return out


def read_state(client, dossier: str):
    try:
        body = client.get_object(Bucket=PROCESSED_BUCKET, Key=f"{STATE_PREFIX}/{dossier}.json")["Body"].read()
        return json.loads(body)
    except ClientError as e:
        if e.response["Error"]["Code"] in ("NoSuchKey", "404"):
            return None
        raise


def write_state(client, dossier: str, state: dict) -> None:
    client.put_object(Bucket=PROCESSED_BUCKET, Key=f"{STATE_PREFIX}/{dossier}.json", Body=dumps(state))


# ------------------------------------------------------------------ DAG
@dag(
    dag_id="achatclair_minio_trigger",
    description="New document in MinIO (achats-raw) -> extraction -> 3-way matching -> PostgreSQL",
    schedule="* * * * *",                     # check MinIO every minute
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    catchup=False,
    max_active_runs=1,                        # never two overlapping checks
    max_active_tasks=1,                       # process one mapped dossier at a time
    default_args={"owner": "achatclair"},
    tags=["achatclair", "minio"],
)
def achatclair_minio_trigger():

    @task
    def find_ready_dossiers() -> list[str]:
        client = s3()
        now = datetime.now(timezone.utc)
        ready = []
        for dossier, objs in sorted(group_by_dossier(list_objects(client)).items()):
            go, reason = should_process(objs, read_state(client, dossier), now, QUIET_SECONDS, MAX_ATTEMPTS)
            print(f"{dossier:20s} files={len(objs)}  -> {'PROCESS' if go else 'skip'}: {reason}")
            if go:
                ready.append(dossier)
        print(f"Ready dossiers: {ready}")
        return ready

    # Previous task setting kept for reference: @task(pool="llm_extraction", retries=0, ...)
    # English: that custom pool was never created, so tasks could remain unscheduled.
    # The DAG-level max_active_tasks=1 serializes dossier processing without a custom pool.
    @task(retries=0, execution_timeout=timedelta(hours=2))
    def process_dossier(dossier_id: str) -> dict:
        client = s3()
        objs = group_by_dossier(list_objects(client, prefix=f"{dossier_id}/")).get(dossier_id, [])
        previous = read_state(client, dossier_id)
        last_upload = max((o["LastModified"] for o in objs), default=None)   # for the latency metrics

        # the orchestrator caches downloads and never refreshes them: clear the cache for this dossier
        shutil.rmtree(PROJECT_DIR / "data" / "from_minio" / dossier_id, ignore_errors=True)

        cmd = [PIPELINE_PYTHON, "scripts/pipeline_orchestrator.py", "--dossier", dossier_id,
               "--source", "minio", "--host", POSTGRES_HOST]
        if DRY_RUN:
            cmd.append("--dry-run")
        print("Running:", " ".join(cmd))
        started_at = datetime.now(timezone.utc)
        res = subprocess.run(cmd, cwd=PROJECT_DIR, capture_output=True, text=True)
        finished_at = datetime.now(timezone.utc)
        print(res.stdout[-8000:])
        ok = res.returncode == 0 and "❌" not in res.stdout

        state = next_state(objs, previous, ok, finished_at)
        run, doc_rows = metrics_store.build_run(
            dossier_id, res.stdout, started_at, finished_at, last_upload, len(objs), ok, state["attempts"],
            DRY_RUN, os.environ, error=None if ok else (res.stderr or res.stdout))
        run_id = metrics_store.save(PG_PARAMS, run, doc_rows)      # never raises
        print(f"[metrics] saved run {run_id}: {run['duration_s']}s, {run['n_docs']} docs "
              f"({run['n_local']} local, {run['n_vlm']} vlm), status={run['reconciliation_status']}")

        write_state(client, dossier_id, state)
        if not ok:
            raise RuntimeError(f"pipeline failed for {dossier_id} (exit {res.returncode}):\n{res.stderr[-3000:]}")
        return {"dossier": dossier_id, "files": len(objs), "dry_run": DRY_RUN, "metrics_run_id": run_id}

    process_dossier.expand(dossier_id=find_ready_dossiers())


achatclair_minio_trigger()
