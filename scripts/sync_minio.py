"""
scripts/sync_minio.py - Utilitaire de synchronisation avec le stockage objet S3 MinIO.

Permet de :
- Pousser des dossiers locaux vers MinIO (bucket achats-raw)
- Lister les dossiers présents dans MinIO
- Télécharger des dossiers depuis MinIO pour traitement local

Utilise le conteneur officiel minio-client via Docker, garantissant une compatibilité
100% offline, sans dépendance externe fragile.
"""

import os
import sys
import subprocess
import argparse
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

def run_mc_command(mc_args: list[str]) -> subprocess.CompletedProcess:
    """Exécute une commande mc dans le conteneur minio-client sur le réseau Docker."""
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
    return subprocess.run(cmd, capture_output=True, text=True)


def ensure_alias():
    """Initialise l'alias MinIO si nécessaire."""
    res = run_mc_command(["alias", "set", "myminio", "http://minio:9000", "minioadmin", "minioadmin"])
    if res.returncode != 0:
        print(f"Erreur d'initialisation de l'alias MinIO : {res.stderr}")
        return False
    return True


def list_raw_dossiers():
    """Liste tous les dossiers présents dans achats-raw."""
    ensure_alias()
    res = run_mc_command(["ls", "myminio/achats-raw/"])
    if res.returncode != 0:
        print(f"Erreur lors de la lecture de achats-raw : {res.stderr}")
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
    """Pousse les dossiers du corpus vers le bucket achats-raw."""
    ensure_alias()
    if dossier_id:
        src = f"/cases/{dossier_id}"
        dst = f"myminio/achats-raw/{dossier_id}/"
        print(f"⬆️  Téléversement du {dossier_id} vers MinIO ({dst})...")
        res = run_mc_command(["cp", "-r", src, dst])
    else:
        src = "/cases/"
        dst = "myminio/achats-raw/"
        print(f"⬆️  Téléversement de tous les dossiers vers MinIO ({dst})...")
        res = run_mc_command(["cp", "-r", src, dst])
        
    if res.returncode == 0:
        print("✅ Téléversement réussi dans MinIO !")
    else:
        print(f"❌ Erreur : {res.stderr}")


def download_dossier_from_minio(dossier_id: str, dest_dir: Path):
    """Télécharge un dossier depuis MinIO achats-raw vers un répertoire local."""
    ensure_alias()
    dest_dir.mkdir(parents=True, exist_ok=True)
    # Montage du dossier de destination dans /workspace
    rel_dest = dest_dir.resolve().relative_to(PROJECT_ROOT)
    container_dest = f"/workspace/{rel_dest.as_posix()}"
    
    src = f"myminio/achats-raw/{dossier_id}/"
    res = run_mc_command(["cp", "-r", src, container_dest])
    if res.returncode == 0:
        print(f"✅ Dossier {dossier_id} téléchargé depuis MinIO vers {dest_dir}")
        return True
    else:
        print(f"❌ Erreur de téléchargement : {res.stderr}")
        return False


def main():
    parser = argparse.ArgumentParser(description="Gestion et synchronisation MinIO pour AchatClair")
    parser.add_argument("action", choices=["list", "push", "download"], help="Action à exécuter")
    parser.add_argument("--dossier", type=str, default=None, help="ID du dossier spécifique (ex: dossier-001)")
    parser.add_argument("--dest", type=Path, default=PROJECT_ROOT / "data" / "from_minio", help="Dossier destination pour download")
    args = parser.parse_args()

    if args.action == "list":
        print("📁 Dossiers disponibles dans MinIO bucket 'achats-raw' :")
        dossiers = list_raw_dossiers()
        for d in dossiers:
            print(f"  - {d}")
        print(f"\nTotal : {len(dossiers)} dossiers trouvés.")

    elif args.action == "push":
        push_dossiers(dossier_id=args.dossier)

    elif args.action == "download":
        if not args.dossier:
            print("❌ Veuillez spécifier un dossier avec --dossier dossier-XXX")
            sys.exit(1)
        dest = args.dest / args.dossier
        download_dossier_from_minio(args.dossier, dest)


if __name__ == "__main__":
    main()
