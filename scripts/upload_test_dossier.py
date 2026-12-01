"""Upload a corpus dossier to MinIO (bucket achats-raw) under a NEW name, to test the Airflow trigger.
Examples:
  python scripts/upload_test_dossier.py --source dossier-002 --name dossier-test-001
  python scripts/upload_test_dossier.py --source dossier-002 --name dossier-test-002 --delay 20   # files arrive one by one
truth.json is never uploaded (it belongs to the benchmark, not to production)."""
import argparse
import os
import time
from pathlib import Path

import boto3
from botocore.client import Config

ap = argparse.ArgumentParser()
ap.add_argument("--source", required=True, help="folder name in corpus_final/cases, e.g. dossier-002")
ap.add_argument("--name", required=True, help="NEW dossier name in MinIO, e.g. dossier-test-001")
ap.add_argument("--delay", type=float, default=0, help="seconds between two files (simulates slow uploads)")
ap.add_argument("--url", default=os.getenv("MINIO_URL", "http://localhost:9000"))
ap.add_argument("--user", default=os.getenv("MINIO_ROOT_USER", "minioadmin"))
ap.add_argument("--password", default=os.getenv("MINIO_ROOT_PASSWORD", "minioadmin"))
ap.add_argument("--bucket", default=os.getenv("MINIO_BUCKET_RAW", "achats-raw"))
a = ap.parse_args()

src = Path(__file__).resolve().parent.parent / "corpus_final" / "cases" / a.source
files = sorted(p for p in src.iterdir() if p.is_file() and p.name != "truth.json")
if not files:
    raise SystemExit(f"No file found in {src}")
s3 = boto3.client("s3", endpoint_url=a.url, aws_access_key_id=a.user, aws_secret_access_key=a.password,
                  region_name="us-east-1", config=Config(signature_version="s3v4", s3={"addressing_style": "path"}))
for i, p in enumerate(files):
    key = f"{a.name}/{p.name}"
    s3.upload_file(str(p), a.bucket, key)
    print(f"uploaded s3://{a.bucket}/{key}")
    if a.delay and i < len(files) - 1:
        time.sleep(a.delay)
print("done")