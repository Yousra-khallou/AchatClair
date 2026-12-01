"""Upload every corpus dossier to MinIO as a separate Airflow work item."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from minio import Minio


ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "corpus_final" / "cases"


def load_local_env() -> None:
    """Load simple KEY=VALUE entries without printing secrets or requiring another package."""
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def main() -> None:
    load_local_env()
    endpoint = os.getenv("MINIO_EXTERNAL_ENDPOINT", "localhost:9000").replace("http://", "").replace("https://", "")
    secure = os.getenv("MINIO_SECURE", "false").lower() in {"1", "true", "yes"}
    client = Minio(
        endpoint,
        access_key=os.getenv("MINIO_ROOT_USER", "minioadmin"),
        secret_key=os.getenv("MINIO_ROOT_PASSWORD", "minioadmin"),
        secure=secure,
    )
    bucket = os.getenv("MINIO_BUCKET_RAW", "achats-raw")
    if not client.bucket_exists(bucket):
        raise RuntimeError(f"MinIO bucket {bucket!r} does not exist; start the Compose stack first.")
    if not CORPUS.is_dir():
        raise FileNotFoundError(f"Corpus folder not found: {CORPUS}")

    batch = datetime.now().strftime("batch-%Y%m%d-%H%M%S")
    dossiers = sorted(path for path in CORPUS.iterdir() if path.is_dir())
    uploaded_groups = 0
    for dossier in dossiers:
        files = sorted(
            path for path in dossier.iterdir()
            if path.is_file() and path.name.lower() != "truth.json"
            and path.suffix.lower() in {".pdf", ".docx", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"}
        )
        if not files:
            continue
        # Each source dossier receives its own first-level MinIO prefix so Airflow treats it as one job.
        target_dossier = f"{batch}-{dossier.name}"
        for file_path in files:
            object_name = f"{target_dossier}/{file_path.name}"
            client.fput_object(bucket, object_name, str(file_path))
            print(f"Uploaded {dossier.name}/{file_path.name} -> {bucket}/{object_name}")
        uploaded_groups += 1
        print(f"Queued dossier group {uploaded_groups}: {target_dossier} ({len(files)} files)")

    if not uploaded_groups:
        raise RuntimeError("No supported documents were found in the corpus dossiers.")
    print(f"Uploaded {uploaded_groups} dossier groups. Airflow will process them serially after the quiet period.")


if __name__ == "__main__":
    main()
