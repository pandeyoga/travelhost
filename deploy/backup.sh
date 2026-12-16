#!/usr/bin/env bash
# Backup / restore MongoDB + folder unggahan.
#   bash deploy/backup.sh                                   -> arsip baru (disimpan 14 hari)
#   bash deploy/backup.sh restore deploy/backups/travel-XXX.archive.gz
set -euo pipefail
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEPLOY_DIR="$REPO_DIR/deploy"
ENV_FILE="$DEPLOY_DIR/.env"
BACKUP_DIR="$DEPLOY_DIR/backups"
KEEP_DAYS=14

[ -f "$ENV_FILE" ] || { echo "GAGAL: $ENV_FILE tidak ada"; exit 1; }
DB_NAME="$(grep '^DB_NAME=' "$ENV_FILE" | cut -d= -f2-)"; DB_NAME="${DB_NAME:-travel}"
# S-09: Mongo beratutentikasi (opsional) → mongodump/mongorestore memakai user root dari deploy/.env.
MONGO_ROOT_USER="$(grep '^MONGO_ROOT_USER=' "$ENV_FILE" | tail -1 | cut -d= -f2-)"
MONGO_ROOT_PASSWORD="$(grep '^MONGO_ROOT_PASSWORD=' "$ENV_FILE" | tail -1 | cut -d= -f2-)"
AUTH_ARGS=()
if [ -n "$MONGO_ROOT_USER" ] && [ -n "$MONGO_ROOT_PASSWORD" ]; then
  AUTH_ARGS=(--username "$MONGO_ROOT_USER" --password "$MONGO_ROOT_PASSWORD" --authenticationDatabase admin)
fi
mkdir -p "$BACKUP_DIR"
cd "$DEPLOY_DIR"
MONGO_CID="$(docker compose ps -q mongo)"
[ -n "$MONGO_CID" ] || { echo "GAGAL: container mongo tidak jalan"; exit 1; }

if [ "${1:-}" = "restore" ]; then
  ARCHIVE="${2:-}"
  [ -f "$REPO_DIR/$ARCHIVE" ] && ARCHIVE="$REPO_DIR/$ARCHIVE"
  [ -f "$ARCHIVE" ] || { echo "GAGAL: arsip '$2' tidak ditemukan"; exit 1; }
  echo "Memulihkan $ARCHIVE ke DB '$DB_NAME' (data saat ini ditimpa)..."
  docker exec -i "$MONGO_CID" mongorestore "${AUTH_ARGS[@]}" --archive --gzip --drop --nsInclude="${DB_NAME}.*" < "$ARCHIVE"
  UP="${ARCHIVE%.archive.gz}.uploads.tar.gz"
  if [ -f "$UP" ]; then
    docker compose exec -T backend sh -c 'rm -rf /app/backend/uploads/* && tar xzf - -C /app/backend/uploads' < "$UP"
    echo "Unggahan dipulihkan dari $UP"
  fi
  docker compose restart backend
  exit 0
fi

STAMP="$(date +%Y-%m-%d_%H%M)"
OUT="$BACKUP_DIR/travel-${STAMP}.archive.gz"
docker exec "$MONGO_CID" mongodump "${AUTH_ARGS[@]}" --db "$DB_NAME" --archive --gzip > "$OUT"
[ -s "$OUT" ] || { echo "GAGAL: arsip database kosong ($OUT)"; rm -f "$OUT"; exit 1; }
# Unggahan (bukti bayar, foto) — dulu kegagalan disenyapkan; kini terlihat (backup DB tetap sah).
docker compose exec -T backend tar czf - -C /app/backend/uploads . > "$BACKUP_DIR/travel-${STAMP}.uploads.tar.gz" \
  || echo "PERINGATAN: arsip unggahan gagal dibuat — periksa container backend" >&2
find "$BACKUP_DIR" -name 'travel-*' -mtime "+$KEEP_DAYS" -delete
echo "Backup: $OUT ($(du -h "$OUT" | cut -f1))"
