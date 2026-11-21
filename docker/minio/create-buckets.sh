#!/bin/sh
# =============================================================================
# Initialisation automatique des buckets MinIO pour AchatClair (§ 4.1)
# =============================================================================

echo "Attente de la disponibilité de MinIO..."
sleep 2

# Configuration de l'alias local MinIO
mc alias set myminio http://minio:9000 ${MINIO_ROOT_USER} ${MINIO_ROOT_PASSWORD}

echo "Création des buckets AchatClair..."
mc mb myminio/${MINIO_BUCKET_RAW:-achats-raw} --ignore-existing
mc mb myminio/${MINIO_BUCKET_PROCESSED:-achats-processed} --ignore-existing
mc mb myminio/${MINIO_BUCKET_REPORTS:-achats-reports} --ignore-existing

echo "Liste des buckets créés :"
mc ls myminio

echo "Initialisation MinIO terminée avec succès !"
exit 0

