#!/usr/bin/env bash
# Update di VPS: tarik kode terbaru -> rebuild -> ganti container.
# Data (mongo_data, uploads), sertifikat (caddy_data) dan deploy/.env TIDAK disentuh.
#   bash deploy/update.sh            # update penuh
#   bash deploy/update.sh --no-pull  # rebuild tanpa git pull
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEPLOY_DIR="$REPO_DIR/deploy"
ENV_FILE="$DEPLOY_DIR/.env"

say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
die() { printf '\n\033[1;31mGAGAL: %s\033[0m\n' "$*" >&2; exit 1; }

[ -f "$ENV_FILE" ] || die "$ENV_FILE tidak ada. Jalankan deploy/install_vps.sh dulu."
grep -q '^COMPOSE_PROJECT_NAME=' "$ENV_FILE" || printf '\nCOMPOSE_PROJECT_NAME=travel\n' >> "$ENV_FILE"
grep -q '^OPENWA_API_KEY=.\+' "$ENV_FILE" || { echo "OPENWA_API_KEY=$(openssl rand -hex 24)" >> "$ENV_FILE"; }
# R3-04: webhook Lead Ads publik wajib shared secret (tanpa secret → endpoint menolak 401).
grep -q '^LEAD_ADS_WEBHOOK_SECRET=.\+' "$ENV_FILE" || { echo "LEAD_ADS_WEBHOOK_SECRET=$(openssl rand -hex 24)" >> "$ENV_FILE"; }
# S-09: kunci vault kredensial integrasi. Hanya DITAMBAHKAN bila belum ada — kunci yang sudah ada TIDAK
# pernah diganti (mengganti kunci = semua kredensial terenkripsi lama tak terbaca lagi).
if ! grep -q '^SETTINGS_ENCRYPTION_KEY_B64=.\+' "$ENV_FILE"; then
  echo "SETTINGS_ENCRYPTION_KEY_B64=$(openssl rand -base64 32)" >> "$ENV_FILE"
  echo "Kunci vault SETTINGS_ENCRYPTION_KEY_B64 dibuat di deploy/.env — SIMPAN salinannya di tempat aman (tanpa kunci ini kredensial terenkripsi tidak bisa dipulihkan dari backup)."
fi

if [ "${1:-}" != "--no-pull" ]; then
  say "Backup cepat sebelum update"
  # L-73 (audit 2026-12-16): update TIDAK lanjut tanpa backup yang berhasil — versi baru bisa memigrasi
  # data/indeks. Paksa lanjut hanya bila sadar risikonya: ALLOW_NO_BACKUP=1 bash deploy/update.sh
  if ! bash "$DEPLOY_DIR/backup.sh"; then
    [ "${ALLOW_NO_BACKUP:-0}" = "1" ] || die "backup gagal — update dibatalkan (ulang, atau ALLOW_NO_BACKUP=1 bila yakin)"
    echo "PERINGATAN: backup gagal — lanjut karena ALLOW_NO_BACKUP=1"
  fi

  say "Tarik kode terbaru dari GitHub"
  cd "$REPO_DIR"
  git fetch --all --prune
  BRANCH="$(git rev-parse --abbrev-ref HEAD)"
  git reset --hard "origin/$BRANCH"
  git log --oneline -1
fi

# L-73: instalasi lama belum punya cron uji pulih bulanan → pasang (idempoten).
if command -v crontab >/dev/null 2>&1 && ! crontab -l 2>/dev/null | grep -q 'deploy/restore_test.sh'; then
  ( crontab -l 2>/dev/null; echo "30 3 1 * * bash $DEPLOY_DIR/restore_test.sh >> /var/log/travel-restore-test.log 2>&1" ) | crontab - \
    && echo "Cron uji pulih bulanan dipasang (tgl 1, 03:30)"
fi

say "Susun Caddyfile"
bash "$DEPLOY_DIR/render_caddyfile.sh"

say "Build image (backend & frontend)"
cd "$DEPLOY_DIR"
docker compose build --pull

say "Ganti container"
docker compose up -d --remove-orphans

say "Tunggu backend sehat"
for i in $(seq 1 60); do
  status="$(docker compose ps --format '{{.Service}} {{.Health}}' 2>/dev/null | awk '$1=="backend"{print $2}')"
  [ "$status" = "healthy" ] && break
  sleep 5
  [ "$i" = "60" ] && { docker compose logs --tail=60 backend; die "backend tidak sehat setelah 5 menit"; }
done

say "Status akhir"
docker compose ps
docker image prune -f >/dev/null 2>&1 || true
say "Selesai."
