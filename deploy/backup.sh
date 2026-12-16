#!/usr/bin/env bash
# Backup / restore MongoDB + folder unggahan, dengan salinan OFFSITE terenkripsi (opsional).
#   bash deploy/backup.sh                         -> arsip lokal baru (disimpan 14 hari) + offsite bila diatur
#   bash deploy/backup.sh restore <arsip>         -> pulihkan .archive.gz ATAU bundel offsite .tar.age/.tar.gpg
#   bash deploy/backup.sh fetch [nama|latest]     -> unduh bundel offsite ke deploy/backups (pemulihan bencana)
#   bash deploy/backup.sh offsite-status          -> tampilkan konfigurasi offsite (tanpa rahasia)
#
# Offsite (audit 2026-12-16 L-73 / KP-14) — diatur di deploy/.env, lihat deploy/README.md §4:
#   BACKUP_OFFSITE_TARGET   rclone remote "nama:bucket/folder" (S3-compatible, B2, R2, GDrive, dst.)
#                           atau "s3://bucket/folder" (aws cli; BACKUP_S3_ENDPOINT utk S3-compatible)
#   BACKUP_AGE_RECIPIENT    kunci PUBLIK age (disarankan; kunci privat disimpan owner DI LUAR VPS)
#   BACKUP_GPG_PASSPHRASE   alternatif: enkripsi simetris AES256 dengan frasa sandi
#   BACKUP_OFFSITE_REQUIRED=1  gagal offsite → exit≠0 (default: hanya PERINGATAN; backup lokal tetap sah)
#   Retensi offsite (hari): BACKUP_KEEP_DAILY=35, BACKUP_KEEP_MONTHLY=400, BACKUP_KEEP_YEARLY=3660 (rclone)
# Tanpa BACKUP_OFFSITE_TARGET: backup lokal tetap jalan + PERINGATAN jelas (tidak gagal).
# Replica set (deploy/enable_replset.sh) terdeteksi otomatis → `mongodump --oplog` (snapshot satu titik waktu).
set -euo pipefail
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEPLOY_DIR="$REPO_DIR/deploy"
ENV_FILE="${BACKUP_ENV_FILE:-$DEPLOY_DIR/.env}"
BACKUP_DIR="${BACKUP_DIR:-$DEPLOY_DIR/backups}"
KEEP_DAYS=14

warn() { printf 'PERINGATAN: %s\n' "$*" >&2; }
die() { printf 'GAGAL: %s\n' "$*" >&2; exit 1; }
# Nilai dari environment menang; kalau kosong ambil dari deploy/.env (tanpa `source` — .env bukan skrip).
cfg() {
  local key="$1" val="${!1:-}"
  if [ -z "$val" ] && [ -f "$ENV_FILE" ]; then
    val="$(grep -E "^${key}=" "$ENV_FILE" | tail -1 | cut -d= -f2- || true)"
    val="${val%\"}"; val="${val#\"}"; val="${val%\'}"; val="${val#\'}"
  fi
  printf '%s' "$val"
}

[ -f "$ENV_FILE" ] || die "$ENV_FILE tidak ada"
# DB_NAME HANYA dari deploy/.env (seperti dulu) — variabel shell DB_NAME milik hal lain tak boleh membelokkan backup.
DB_NAME="$(grep -E '^DB_NAME=' "$ENV_FILE" | tail -1 | cut -d= -f2- || true)"; DB_NAME="${DB_NAME:-travel}"
OFFSITE="$(cfg BACKUP_OFFSITE_TARGET)"
AGE_RCPT="$(cfg BACKUP_AGE_RECIPIENT)"
GPG_PASS="$(cfg BACKUP_GPG_PASSPHRASE)"
S3_EP="$(cfg BACKUP_S3_ENDPOINT)"
# S-09: Mongo berautentikasi (opsional) → mongosh/mongodump/mongorestore memakai user root dari deploy/.env.
MONGO_ROOT_USER="$(cfg MONGO_ROOT_USER)"
MONGO_ROOT_PASSWORD="$(cfg MONGO_ROOT_PASSWORD)"
AUTH_ARGS=()
if [ -n "$MONGO_ROOT_USER" ] && [ -n "$MONGO_ROOT_PASSWORD" ]; then
  AUTH_ARGS=(--username "$MONGO_ROOT_USER" --password "$MONGO_ROOT_PASSWORD" --authenticationDatabase admin)
fi
mkdir -p "$BACKUP_DIR"

# ------------------------------------------------------------------ enkripsi / offsite
encrypt() {  # $1=berkas → mencetak nama berkas terenkripsi
  local in="$1"
  if [ -n "$AGE_RCPT" ]; then
    command -v age >/dev/null || { warn "BACKUP_AGE_RECIPIENT diisi tapi 'age' tidak terpasang (apt-get install age)"; return 1; }
    local args=() r
    for r in ${AGE_RCPT//,/ }; do args+=(-r "$r"); done
    age "${args[@]}" -o "$in.age" "$in" && printf '%s' "$in.age"
  elif [ -n "$GPG_PASS" ]; then
    command -v gpg >/dev/null || { warn "BACKUP_GPG_PASSPHRASE diisi tapi 'gpg' tidak terpasang"; return 1; }
    gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-fd 3 --symmetric --cipher-algo AES256 \
      -o "$in.gpg" "$in" 3<<<"$GPG_PASS" && printf '%s' "$in.gpg"
  else
    return 2
  fi
}

decrypt() {  # $1=berkas.age|.gpg  $2=keluaran
  case "$1" in
    *.age)
      local id; id="$(cfg BACKUP_AGE_IDENTITY)"
      [ -n "$id" ] && [ -f "$id" ] || die "dekripsi .age butuh BACKUP_AGE_IDENTITY=<berkas kunci privat age>"
      age -d -i "$id" -o "$2" "$1" ;;
    *.gpg)
      [ -n "$GPG_PASS" ] || die "dekripsi .gpg butuh BACKUP_GPG_PASSPHRASE"
      gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-fd 3 -d -o "$2" "$1" 3<<<"$GPG_PASS" ;;
    *) cp "$1" "$2" ;;
  esac
}

remote_copy() {  # $1=berkas lokal  $2=subfolder (daily/monthly/yearly)
  case "$OFFSITE" in
    s3://*)
      command -v aws >/dev/null || { warn "target s3:// butuh aws cli (apt-get install awscli) atau pakai rclone"; return 1; }
      aws s3 cp --only-show-errors ${S3_EP:+--endpoint-url "$S3_EP"} "$1" "${OFFSITE%/}/$2/$(basename "$1")" ;;
    *)
      command -v rclone >/dev/null || { warn "target rclone butuh 'rclone' (apt-get install rclone; rclone config)"; return 1; }
      rclone copyto "$1" "${OFFSITE%/}/$2/$(basename "$1")" ;;
  esac
}

remote_prune() {  # retensi offsite (rclone); untuk s3:// pakai lifecycle rule bucket (README §4)
  case "$OFFSITE" in s3://*) return 0 ;; esac
  command -v rclone >/dev/null || return 0
  rclone delete --min-age "$(cfg BACKUP_KEEP_DAILY | grep . || echo 35)d" "${OFFSITE%/}/daily" 2>/dev/null || true
  rclone delete --min-age "$(cfg BACKUP_KEEP_MONTHLY | grep . || echo 400)d" "${OFFSITE%/}/monthly" 2>/dev/null || true
  rclone delete --min-age "$(cfg BACKUP_KEEP_YEARLY | grep . || echo 3660)d" "${OFFSITE%/}/yearly" 2>/dev/null || true
}

offsite_upload() {  # $1=stempel; bundel db+unggahan+manifest → enkripsi → unggah. Return≠0 bila gagal.
  local stamp="$1" bundle="$BACKUP_DIR/travel-$1.bundle.tar" enc rc=0
  if [ -z "$OFFSITE" ]; then
    warn "backup OFFSITE belum diatur (BACKUP_OFFSITE_TARGET kosong) — arsip hanya ada di disk VPS ini;"
    warn "kerusakan disk/VPS = seluruh catatan keuangan & bukti bayar hilang. Atur di deploy/.env (README §4)."
    return 0
  fi
  local parts=("travel-$stamp.archive.gz" "travel-$stamp.manifest.json")
  [ -f "$BACKUP_DIR/travel-$stamp.uploads.tar.gz" ] && parts+=("travel-$stamp.uploads.tar.gz")
  tar cf "$bundle" -C "$BACKUP_DIR" "${parts[@]}"
  enc="$(encrypt "$bundle")" || rc=$?
  rm -f "$bundle"
  if [ "$rc" = 2 ]; then
    warn "BACKUP_OFFSITE_TARGET diisi tetapi kunci enkripsi belum (BACKUP_AGE_RECIPIENT / BACKUP_GPG_PASSPHRASE)"
    warn "— data keuangan TIDAK dikirim keluar tanpa enkripsi. Unggah offsite dilewati."
    return 1
  fi
  [ "$rc" = 0 ] && [ -s "$enc" ] || { warn "enkripsi bundel gagal"; rm -f "$enc"; return 1; }
  rc=0
  remote_copy "$enc" daily || rc=1
  [ "$rc" = 0 ] && [ "$(date +%d)" = "01" ] && { remote_copy "$enc" monthly || rc=1; }
  [ "$rc" = 0 ] && [ "$(date +%m%d)" = "0101" ] && { remote_copy "$enc" yearly || rc=1; }
  rm -f "$enc"
  if [ "$rc" = 0 ]; then
    remote_prune
    date -u +%Y-%m-%dT%H:%M:%SZ > "$BACKUP_DIR/.offsite_last_ok"
    echo "Offsite: $(basename "$enc") → ${OFFSITE%/}/daily/"
  else
    warn "unggah offsite GAGAL — backup lokal tetap ada; periksa koneksi/kredensial target"
  fi
  return $rc
}

case "${1:-}" in
  offsite-status)
    echo "Target offsite : ${OFFSITE:-(BELUM DIATUR)}"
    if [ -n "$AGE_RCPT" ]; then echo "Enkripsi       : age (kunci publik)";
    elif [ -n "$GPG_PASS" ]; then echo "Enkripsi       : gpg simetris AES256";
    else echo "Enkripsi       : (BELUM DIATUR)"; fi
    echo "Terakhir sukses: $(cat "$BACKUP_DIR/.offsite_last_ok" 2>/dev/null || echo '-')"
    exit 0 ;;
  fetch)
    [ -n "$OFFSITE" ] || die "BACKUP_OFFSITE_TARGET belum diatur"
    NAME="${2:-latest}"
    if [ "$NAME" = "latest" ]; then
      case "$OFFSITE" in
        s3://*) NAME="$(aws s3 ls ${S3_EP:+--endpoint-url "$S3_EP"} "${OFFSITE%/}/daily/" | awk '{print $4}' | grep '^travel-' | sort | tail -1)" ;;
        *) NAME="$(rclone lsf "${OFFSITE%/}/daily/" | grep '^travel-' | sort | tail -1)" ;;
      esac
      [ -n "$NAME" ] || die "tidak ada bundel di ${OFFSITE%/}/daily/"
    fi
    case "$OFFSITE" in
      s3://*) aws s3 cp --only-show-errors ${S3_EP:+--endpoint-url "$S3_EP"} "${OFFSITE%/}/daily/$NAME" "$BACKUP_DIR/$NAME" ;;
      *) rclone copyto "${OFFSITE%/}/daily/$NAME" "$BACKUP_DIR/$NAME" ;;
    esac
    echo "$BACKUP_DIR/$NAME"
    exit 0 ;;
esac

cd "$DEPLOY_DIR"
MONGO_CID="$(docker compose ps -q mongo)"
[ -n "$MONGO_CID" ] || die "container mongo tidak jalan"

if [ "${1:-}" = "restore" ]; then
  ARCHIVE="${2:-}"
  [ -f "$REPO_DIR/$ARCHIVE" ] && ARCHIVE="$REPO_DIR/$ARCHIVE"
  [ -f "$ARCHIVE" ] || die "arsip '${2:-}' tidak ditemukan"
  case "$ARCHIVE" in
    *.tar.age|*.tar.gpg|*.bundle.tar)  # bundel offsite → dekripsi & ekstrak dulu
      WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
      decrypt "$ARCHIVE" "$WORK/bundle.tar"
      tar xf "$WORK/bundle.tar" -C "$WORK"
      ARCHIVE="$(ls "$WORK"/travel-*.archive.gz | head -1)" ;;
  esac
  MANIFEST="${ARCHIVE%.archive.gz}.manifest.json"
  OPLOG=""; grep -q '"mode": *"oplog"' "$MANIFEST" 2>/dev/null && OPLOG="--oplogReplay"
  echo "Memulihkan $(basename "$ARCHIVE") ke DB '$DB_NAME' (data saat ini ditimpa)${OPLOG:+, dengan replay oplog}..."
  docker exec -i "$MONGO_CID" mongorestore "${AUTH_ARGS[@]}" --archive --gzip --drop $OPLOG --nsInclude="${DB_NAME}.*" < "$ARCHIVE"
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
MANIFEST="$BACKUP_DIR/travel-${STAMP}.manifest.json"
# Replica set → --oplog: dump konsisten SATU titik waktu walau ada tulisan selama dump (seluruh instance).
SETNAME="$(docker exec "$MONGO_CID" mongosh "${AUTH_ARGS[@]}" --quiet --eval 'try { db.hello().setName || "" } catch (e) { "" }' 2>/dev/null || true)"
MODE="standalone"; [ -n "$SETNAME" ] && MODE="oplog"
# Manifest: jumlah dokumen per koleksi saat backup → dipakai deploy/restore_test.sh untuk membandingkan.
docker exec "$MONGO_CID" mongosh "${AUTH_ARGS[@]}" --quiet --eval "
  const d = db.getSiblingDB('$DB_NAME'); const c = {};
  d.getCollectionNames().forEach(n => { c[n] = d.getCollection(n).countDocuments({}); });
  print(JSON.stringify({db: '$DB_NAME', mode: '$MODE', created_at: new Date().toISOString(), counts: c}));
" > "$MANIFEST" || { warn "manifest jumlah dokumen gagal dibuat"; echo '{}' > "$MANIFEST"; }
if [ "$MODE" = "oplog" ]; then
  docker exec "$MONGO_CID" mongodump "${AUTH_ARGS[@]}" --oplog --archive --gzip > "$OUT"
else
  docker exec "$MONGO_CID" mongodump "${AUTH_ARGS[@]}" --db "$DB_NAME" --archive --gzip > "$OUT"
fi
[ -s "$OUT" ] || { rm -f "$OUT" "$MANIFEST"; die "arsip database kosong ($OUT)"; }
# Unggahan (bukti bayar, foto) — dulu kegagalan disenyapkan; kini terlihat (backup DB tetap sah).
docker compose exec -T backend tar czf - -C /app/backend/uploads . > "$BACKUP_DIR/travel-${STAMP}.uploads.tar.gz" \
  || { warn "arsip unggahan gagal dibuat — periksa container backend"; rm -f "$BACKUP_DIR/travel-${STAMP}.uploads.tar.gz"; }
find "$BACKUP_DIR" -name 'travel-*' -mtime "+$KEEP_DAYS" -delete
echo "Backup: $OUT ($(du -h "$OUT" | cut -f1), mode $MODE)"

if ! offsite_upload "$STAMP"; then
  [ "$(cfg BACKUP_OFFSITE_REQUIRED)" = "1" ] && die "salinan offsite wajib (BACKUP_OFFSITE_REQUIRED=1) tetapi gagal"
fi
exit 0
