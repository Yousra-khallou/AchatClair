"""
achatclair/storage/s3.py - Interface de stockage objet MinIO / S3.

Permet au pipeline de :
- Lister les dossiers dans `achats-raw`
- Télécharger les pièces brutes pour extraction
- Sauvegarder les fichiers d'extraction (JSON, audit) dans `achats-processed`
"""

import os
import json
import subprocess
from pathlib import Path
from typing import List, Dict, Any, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


class MinIOClient:
    """Client MinIO opérant via Docker mc (robuste et découplé)."""

    def __init__(self, endpoint: str = "http://minio:9000", alias: str = "myminio"):
        self.endpoint = endpoint
        self.alias = alias
        self._ensure_alias()

    def _run_mc(self, args: List[str]) -> subprocess.CompletedProcess:
        cmd = [
            "docker", "run", "--rm",
            "--user", "0",
            "--network", "achatclair_network",
            "-v", "minio_client_cfg:/root/.mc",
            "-v", f"{PROJECT_ROOT}:/workspace",
            "cgr.dev/chainguard/minio-client",
            "-C", "/root/.mc"
        ] + args
        return subprocess.run(cmd, capture_output=True, text=True)

    def _ensure_alias(self):
        user = os.getenv("MINIO_ROOT_USER", "minioadmin")
        pwd = os.getenv("MINIO_ROOT_PASSWORD", "minioadmin")
        self._run_mc(["alias", "set", self.alias, self.endpoint, user, pwd])

    def list_dossiers(self, bucket: str = "achats-raw") -> List[str]:
        """Retourne la liste des dossiers disponibles dans le bucket."""
        res = self._run_mc(["ls", f"{self.alias}/{bucket}/"])
        if res.returncode != 0:
            return []
        dossiers = []
        for line in res.stdout.strip().splitlines():
            parts = line.split()
            if parts:
                name = parts[-1].rstrip("/")
                if name.startswith("dossier-"):
                    dossiers.append(name)
        return sorted(dossiers)

    def list_files_in_dossier(self, dossier_id: str, bucket: str = "achats-raw") -> List[str]:
        """Liste les fichiers d'un dossier donné dans le bucket MinIO."""
        res = self._run_mc(["ls", f"{self.alias}/{bucket}/{dossier_id}/"])
        if res.returncode != 0:
            return []
        files = []
        for line in res.stdout.strip().splitlines():
            parts = line.split()
            if parts:
                filename = parts[-1]
                files.append(filename)
        return files

    def download_file(self, dossier_id: str, filename: str, dest_local_path: Path, bucket: str = "achats-raw") -> bool:
        """Télécharge un fichier depuis MinIO vers un chemin local."""
        dest_local_path.parent.mkdir(parents=True, exist_ok=True)
        rel_dest = dest_local_path.resolve().relative_to(PROJECT_ROOT).as_posix()
        src = f"{self.alias}/{bucket}/{dossier_id}/{filename}"
        dst = f"/workspace/{rel_dest}"
        res = self._run_mc(["cp", src, dst])
        return res.returncode == 0

    def upload_processed_json(self, dossier_id: str, filename: str, data: Dict[str, Any], bucket: str = "achats-processed") -> bool:
        """Sauvegarde un résultat JSON extrait dans le bucket achats-processed."""
        temp_dir = PROJECT_ROOT / "vlm_output" / dossier_id
        temp_dir.mkdir(parents=True, exist_ok=True)
        local_file = temp_dir / filename
        with open(local_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

        rel_local = local_file.resolve().relative_to(PROJECT_ROOT).as_posix()
        src = f"/workspace/{rel_local}"
        dst = f"{self.alias}/{bucket}/{dossier_id}/{filename}"
        res = self._run_mc(["cp", src, dst])
        return res.returncode == 0
