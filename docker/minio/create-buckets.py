"""
Script d'initialisation des buckets MinIO pour AchatClair.
Utilise le SDK Python minio (pas de dépendance externe shell/curl/wget).
"""
import os
import sys
import time

def main():
    # Installation du SDK minio si absent
    import subprocess
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "minio==7.2.10"])

    from minio import Minio
    from minio.error import S3Error

    endpoint   = "minio:9000"
    access_key = os.environ.get("MINIO_ROOT_USER", "minioadmin")
    secret_key = os.environ.get("MINIO_ROOT_PASSWORD", "minioadmin")
    buckets    = [
        os.environ.get("MINIO_BUCKET_RAW",       "achats-raw"),
        os.environ.get("MINIO_BUCKET_PROCESSED",  "achats-processed"),
        os.environ.get("MINIO_BUCKET_REPORTS",    "achats-reports"),
    ]

    print(f"Connexion à MinIO ({endpoint})...")
    client = Minio(endpoint, access_key=access_key, secret_key=secret_key, secure=False)

    # Attente active (au cas où MinIO démarre lentement)
    for attempt in range(10):
        try:
            client.list_buckets()
            print("MinIO disponible ✓")
            break
        except Exception as e:
            print(f"  Tentative {attempt+1}/10 — {e}")
            time.sleep(2)
    else:
        print("ERREUR : MinIO non disponible après 20s")
        sys.exit(1)

    # Création des buckets
    print("\nCréation des buckets AchatClair...")
    for bucket in buckets:
        try:
            if not client.bucket_exists(bucket):
                client.make_bucket(bucket)
                print(f"  ✔ Bucket créé  : {bucket}")
            else:
                print(f"  ✓ Déjà existant: {bucket}")
        except S3Error as e:
            print(f"  ✘ Erreur sur {bucket}: {e}")
            sys.exit(1)

    print("\nBuckets disponibles :")
    for b in client.list_buckets():
        print(f"  - {b.name}")

    print("\nInitialisation MinIO terminée avec succès !")

if __name__ == "__main__":
    main()
