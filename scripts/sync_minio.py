"""
scripts/sync_minio.py - MinIO S3 Object Storage Synchronization Utility.

Allows:
- Pushing local purchase dossiers to MinIO ('achats-raw' bucket).
- Listing all dossiers present in MinIO.
- Downloading dossiers from MinIO for local offline processing.

Operates via the official MinIO Client (mc) in a Docker container,
ensuring 100% offline compatibility without fragile external dependencies.
"""

import os
import sys
import subprocess
import argparse
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

def run_mc_command(mc_args: list[str]) -> subprocess.CompletedProcess:
    """Execute an mc command inside the minio-client container on the Docker network."""
    cases_dir = str(PROJECT_ROOT / "corpus_final" / "cases")
    cmd = [
        "docker", "run", "--rm",
        "--user", "0",
        "--network", "achatclair_network",
        "-v", "minio_client_cfg:/root/.mc",
        "-v", f"{cases_dir}:/cases:ro",
        "-v", f"{PROJECT_ROOT}:/workspace",
        "cgr.dev/chainguard/minio-client",
        "-C", "/root/.mc"
    ] + mc_args
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")


def ensure_alias():
    """Ensure the local MinIO alias is configured."""
    res = run_mc_command(["alias", "set", "myminio", "http://minio:9000", "minioadmin", "minioadmin"])
    if res.returncode != 0:
        print(f"Failed to set MinIO alias: {res.stderr}")
        return False
    return True


def list_raw_dossiers():
    """List all dossiers present in the 'achats-raw' bucket."""
    ensure_alias()
    res = run_mc_command(["ls", "myminio/achats-raw/"])
    if res.returncode != 0:
        print(f"Error reading 'achats-raw': {res.stderr}")
        return []
    
    dossiers = []
    for line in res.stdout.strip().splitlines():
        parts = line.split()
        if parts:
            name = parts[-1].rstrip("/")
            if name.startswith("dossier-"):
                dossiers.append(name)
    return dossiers


def push_dossiers(source_dir: Path = None, dossier_id: str = None):
    """Upload purchase dossiers from the corpus into the 'achats-raw' bucket."""
    ensure_alias()
    if dossier_id:
        src = f"/cases/{dossier_id}"
        dst = f"myminio/achats-raw/{dossier_id}/"
        print(f"⬆️  Uploading {dossier_id} to MinIO ({dst})...")
        res = run_mc_command(["cp", "-r", src, dst])
    else:
        src = "/cases/"
        dst = "myminio/achats-raw/"
        print(f"⬆️  Uploading all dossiers to MinIO ({dst})...")
        res = run_mc_command(["cp", "-r", src, dst])
        
    if res.returncode == 0:
        print("✅ MinIO upload completed successfully!")
    else:
        print(f"❌ Error: {res.stderr}")


def download_dossier_from_minio(dossier_id: str, dest_dir: Path):
    """Download a dossier from MinIO 'achats-raw' to a local destination directory."""
    ensure_alias()
    dest_dir.mkdir(parents=True, exist_ok=True)
    # Mount destination directory into /workspace
    rel_dest = dest_dir.resolve().relative_to(PROJECT_ROOT)
    container_dest = f"/workspace/{rel_dest.as_posix()}"
    
    src = f"myminio/achats-raw/{dossier_id}/"
    res = run_mc_command(["cp", "-r", src, container_dest])
    if res.returncode == 0:
        print(f"✅ Dossier {dossier_id} downloaded from MinIO to {dest_dir}")
        return True
    else:
        print(f"❌ Download error: {res.stderr}")
        return False


def main():
    parser = argparse.ArgumentParser(description="MinIO Management and Sync Utility for AchatClair")
    parser.add_argument("action", choices=["list", "push", "download"], help="Action to execute")
    parser.add_argument("--dossier", type=str, default=None, help="Specific dossier ID (e.g., dossier-001)")
    parser.add_argument("--dest", type=Path, default=PROJECT_ROOT / "data" / "from_minio", help="Local destination directory for download")
    args = parser.parse_args()

    if args.action == "list":
        print("📁 Dossiers available in MinIO bucket 'achats-raw':")
        dossiers = list_raw_dossiers()
        for d in dossiers:
            print(f"  - {d}")
        print(f"\nTotal: {len(dossiers)} dossiers found.")

    elif args.action == "push":
        push_dossiers(dossier_id=args.dossier)

    elif args.action == "download":
        if not args.dossier:
            print("❌ Please specify a dossier with --dossier dossier-XXX")
            sys.exit(1)
        dest = args.dest / args.dossier
        download_dossier_from_minio(args.dossier, dest)


if __name__ == "__main__":
    main()
