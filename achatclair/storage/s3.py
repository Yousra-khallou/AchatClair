"""
achatclair/storage/s3.py - MinIO / S3 Object Storage Interface.
"""

import os
import json
from pathlib import Path
from typing import List, Dict, Any, Optional

from minio import Minio
from minio.error import S3Error

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


class MinIOClient:
    """MinIO Client using the official Python SDK."""

    def __init__(self, endpoint: str = None, alias: str = "myminio"):
        # Récupère l'endpoint depuis l'environnement (minio:9000 dans Docker)
        endpoint = endpoint or os.getenv("MINIO_ENDPOINT", "minio:9000")
        secure = os.getenv("MINIO_SECURE", "false").lower() == "true"
        access_key = os.getenv("MINIO_ROOT_USER", "minioadmin")
        secret_key = os.getenv("MINIO_ROOT_PASSWORD", "minioadmin")

        self.client = Minio(
            endpoint,
            access_key=access_key,
            secret_key=secret_key,
            secure=secure,
        )
        self.alias = alias

    def list_dossiers(self, bucket: str = "achats-raw") -> List[str]:
        """Return the list of purchase dossiers available in the bucket."""
        try:
            objects = self.client.list_objects(bucket, prefix="", recursive=False)
            dossiers = set()
            for obj in objects:
                # Les dossiers sont des préfixes qui finissent par "/"
                name = obj.object_name.rstrip("/")
                if name.startswith("dossier-") and "/" not in name:
                    dossiers.add(name)
            return sorted(dossiers)
        except S3Error:
            return []

    def list_files_in_dossier(self, dossier_id: str, bucket: str = "achats-raw") -> List[str]:
        """List files inside a given dossier in the MinIO bucket."""
        try:
            prefix = f"{dossier_id}/"
            objects = self.client.list_objects(bucket, prefix=prefix, recursive=True)
            files = []
            for obj in objects:
                # obj.object_name = "dossier-test-001/bc.pdf"
                filename = obj.object_name.replace(prefix, "", 1)
                if filename and not obj.is_dir:
                    files.append(filename)
            return files
        except S3Error:
            return []

    def download_file(self, dossier_id: str, filename: str, dest_local_path: Path, bucket: str = "achats-raw") -> bool:
        """Download a file from MinIO to a local path."""
        try:
            dest_local_path.parent.mkdir(parents=True, exist_ok=True)
            object_name = f"{dossier_id}/{filename}"
            self.client.fget_object(bucket, object_name, str(dest_local_path))
            return True
        except S3Error:
            return False

    def upload_processed_json(self, dossier_id: str, filename: str, data: Dict[str, Any], bucket: str = "achats-processed") -> bool:
        """Save an extracted JSON result into the 'achats-processed' bucket."""
        try:
            object_name = f"{dossier_id}/{filename}"
            json_bytes = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
            from io import BytesIO
            self.client.put_object(
                bucket,
                object_name,
                BytesIO(json_bytes),
                length=len(json_bytes),
                content_type="application/json",
            )
            return True
        except S3Error:
            return False