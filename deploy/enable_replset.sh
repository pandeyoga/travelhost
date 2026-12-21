#!/usr/bin/env bash
# Replica set SATU node (rs0) untuk MongoDB — OPSIONAL, TIDAK dijalankan otomatis oleh install/update.
# Keputusan pemilik K-13 / KP-13 (audit 2026-12-16, L-74): jalankan dalam jendela perawatan ±5 menit,
# SETELAH backup terbukti bisa dipulihkan (bash deploy/restore_test.sh).
#
# Yang didapat: oplog → backup `mongodump --oplog` (snapshot satu titik waktu, dideteksi otomatis oleh
# backup.sh), retryable writes, dan transaksi multi-dokumen. Daya tahan tulis (w:majority + journal)
# sudah aktif di aplikasi baik standalone maupun replica set (backend/db.py).
#
#   bash deploy/enable_replset.sh             # aktifkan (idempoten — aman diulang)
#   bash deploy/enable_replset.sh --status    # tampilkan mode saat ini
#   bash deploy/enable_replset.sh --disable   # kembali standalone (data tetap)
#   NO_BACKUP=1 bash deploy/enable_replset.sh # lewati backup awal (tidak disarankan)
#
# Cara kerja: menulis MONGO_EXTRA_ARGS="--replSet rs0" dan MONGO_URL_INTERNAL=...?replicaSet=rs0 ke
# deploy/.env (dibaca deploy/docker-compose.yml), membuat ulang container mongo, rs.initiate() bila belum,
# menunggu PRIMARY, lalu membuat ulang backend dengan URI replica set.
set -euo pipefail
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEPLOY_DIR="$REPO_DIR/deploy"
ENV_FILE="$DEPLOY_DIR/.env"
RS_NAME="rs0"
RS_URL="mongodb://mongo:27017/?replicaSet=$RS_NAME"

say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
die() { printf '\n\033[1;31mGAGAL: %s\033[0m\n' "$*" >&2; exit 1; }

[ -f "$ENV_FILE" ] || die "$ENV_FILE tidak ada. Jalankan deploy/install_vps.sh dulu."
cd "$DEPLOY_DIR"

set_env() {  # set_env KEY VALUE — idempoten, tanpa menyentuh baris lain
  local key="$1" val="$2" tmp
  tmp="$(mktemp)"
  grep -v -E "^${key}=" "$ENV_FILE" > "$tmp" || true
  printf '%s=%s\n' "$key" "$val" >> "$tmp"
  cat "$tmp" > "$ENV_FILE"; rm -f "$tmp"
}

mongo_eval() { docker compose exec -T mongo mongosh --quiet --eval "$1"; }

wait_healthy() {  # $1=service
  for _ in $(seq 1 60); do
    st="$(docker compose ps --format '{{.Service}} {{.Health}}' 2>/dev/null | awk -v s="$1" '$1==s{print $2}')"
    [ "$st" = "healthy" ] && return 0
    sleep 3
  done
  docker compose logs --tail=40 "$1" || true
  die "$1 tidak sehat"
}

current_set() { mongo_eval 'try { db.hello().setName || "" } catch (e) { "" }' 2>/dev/null | tr -d '\r' || true; }

case "${1:-}" in
  --status)
    s="$(current_set)"
    if [ -n "$s" ]; then
      echo "Mode: replica set '$s' — $(mongo_eval 'db.hello().isWritablePrimary ? "PRIMARY" : "bukan primary"')"
    else
      echo "Mode: standalone"
    fi
    grep -E '^(MONGO_EXTRA_ARGS|MONGO_URL_INTERNAL)=' "$ENV_FILE" || echo "(MONGO_EXTRA_ARGS/MONGO_URL_INTERNAL belum diset)"
    exit 0 ;;
  --disable)
    say "Kembali ke standalone (data tetap; oplog diabaikan)"
    [ "${NO_BACKUP:-0}" = "1" ] || bash "$DEPLOY_DIR/backup.sh"
    set_env MONGO_EXTRA_ARGS ""
    set_env MONGO_URL_INTERNAL ""
    docker compose up -d mongo; wait_healthy mongo
    docker compose up -d backend; wait_healthy backend
    say "Selesai — mode standalone."
    exit 0 ;;
esac

if [ "$(current_set)" = "$RS_NAME" ] && grep -q "^MONGO_URL_INTERNAL=$RS_URL\$" "$ENV_FILE"; then
  say "Replica set '$RS_NAME' sudah aktif — tidak ada yang diubah."
  exit 0
fi

if [ "${NO_BACKUP:-0}" != "1" ]; then
  say "Backup sebelum mengubah mode database"
  bash "$DEPLOY_DIR/backup.sh" || die "backup gagal — dibatalkan (NO_BACKUP=1 untuk memaksa)"
fi

say "Aktifkan --replSet $RS_NAME pada container mongo"
set_env MONGO_EXTRA_ARGS "--replSet $RS_NAME"
docker compose up -d mongo
wait_healthy mongo

if [ -z "$(current_set)" ]; then
  say "rs.initiate() (1 anggota: mongo:27017)"
  mongo_eval "try { rs.status().ok } catch (e) { rs.initiate({_id: '$RS_NAME', members: [{_id: 0, host: 'mongo:27017'}]}).ok }"
fi
for _ in $(seq 1 40); do
  [ "$(mongo_eval 'db.hello().isWritablePrimary' 2>/dev/null | tr -d '\r')" = "true" ] && break
  sleep 3
done
[ "$(mongo_eval 'db.hello().isWritablePrimary' 2>/dev/null | tr -d '\r')" = "true" ] || die "node belum PRIMARY"

say "Backend memakai URI replica set"
set_env MONGO_URL_INTERNAL "$RS_URL"
docker compose up -d backend
wait_healthy backend

say "Selesai: replica set '$RS_NAME' aktif. Backup berikutnya otomatis memakai --oplog."
echo "Uji: bash deploy/backup.sh && bash deploy/restore_test.sh"
