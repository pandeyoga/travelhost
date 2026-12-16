#!/usr/bin/env bash
# UJI PULIH berkala (audit 2026-12-16 L-73 / G-18): backup yang tak pernah dicoba dipulihkan bukan backup.
# Memulihkan arsip TERBARU ke container MongoDB SEMENTARA (DB produksi TIDAK disentuh), membandingkan
# jumlah dokumen per koleksi dengan manifest saat backup, memeriksa arsip unggahan, lalu menjalankan
# pemeriksa integritas BACA-SAJA (scripts/verify_data_integrity.py --production) pada salinan pulih.
#   bash deploy/restore_test.sh                    # arsip lokal terbaru di deploy/backups
#   bash deploy/restore_test.sh --offsite          # unduh bundel offsite terbaru dulu (uji jalur DR penuh)
#   bash deploy/restore_test.sh <arsip>            # .archive.gz atau bundel .tar.age/.tar.gpg tertentu
#   RESTORE_TEST_STRICT=1 → pelanggaran integritas pada salinan juga membuat uji GAGAL (default: dilaporkan).
# Cron bulanan dipasang install_vps.sh/update.sh. Hasil ditambahkan ke deploy/backups/restore_test.log.
set -euo pipefail
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEPLOY_DIR="$REPO_DIR/deploy"
ENV_FILE="${BACKUP_ENV_FILE:-$DEPLOY_DIR/.env}"
BACKUP_DIR="${BACKUP_DIR:-$DEPLOY_DIR/backups}"
LOG="$BACKUP_DIR/restore_test.log"
TMP_NAME="travel-restore-test-$$"
WORK="$(mktemp -d)"

say() { printf '==> %s\n' "$*"; }
die() { printf 'GAGAL: %s\n' "$*" >&2; echo "$(date -u +%FT%TZ) GAGAL $*" >> "$LOG" 2>/dev/null || true; exit 1; }
cleanup() { docker rm -f "$TMP_NAME" >/dev/null 2>&1 || true; rm -rf "$WORK"; }
trap cleanup EXIT

[ -f "$ENV_FILE" ] || die "$ENV_FILE tidak ada"
DB_NAME="$(grep -E '^DB_NAME=' "$ENV_FILE" | tail -1 | cut -d= -f2- || true)"; DB_NAME="${DB_NAME:-travel}"
mkdir -p "$BACKUP_DIR"

SRC="${1:-}"
if [ "$SRC" = "--offsite" ]; then
  say "Unduh bundel offsite terbaru"
  SRC="$(bash "$DEPLOY_DIR/backup.sh" fetch latest | tail -1)"
fi
if [ -z "$SRC" ]; then
  SRC="$(ls -1t "$BACKUP_DIR"/travel-*.archive.gz 2>/dev/null | head -1 || true)"
  [ -n "$SRC" ] || die "tidak ada arsip di $BACKUP_DIR — jalankan deploy/backup.sh dulu"
fi
[ -f "$SRC" ] || { [ -f "$REPO_DIR/$SRC" ] && SRC="$REPO_DIR/$SRC"; }
[ -f "$SRC" ] || die "arsip '$SRC' tidak ditemukan"

case "$SRC" in
  *.tar.age|*.tar.gpg|*.bundle.tar)
    say "Dekripsi & ekstrak bundel $(basename "$SRC")"
    # memakai fungsi dekripsi yang sama dengan backup.sh (kunci dari env / deploy/.env)
    case "$SRC" in
      *.age) ID="${BACKUP_AGE_IDENTITY:-$(grep -E '^BACKUP_AGE_IDENTITY=' "$ENV_FILE" | tail -1 | cut -d= -f2- || true)}"
             [ -n "$ID" ] && [ -f "$ID" ] || die "bundel .age butuh BACKUP_AGE_IDENTITY=<berkas kunci privat>"
             age -d -i "$ID" -o "$WORK/bundle.tar" "$SRC" ;;
      *.gpg) PASS="${BACKUP_GPG_PASSPHRASE:-$(grep -E '^BACKUP_GPG_PASSPHRASE=' "$ENV_FILE" | tail -1 | cut -d= -f2- || true)}"
             [ -n "$PASS" ] || die "bundel .gpg butuh BACKUP_GPG_PASSPHRASE"
             gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-fd 3 -d -o "$WORK/bundle.tar" "$SRC" 3<<<"$PASS" ;;
      *) cp "$SRC" "$WORK/bundle.tar" ;;
    esac
    tar xf "$WORK/bundle.tar" -C "$WORK"
    ARCHIVE="$(ls "$WORK"/travel-*.archive.gz | head -1)" ;;
  *) ARCHIVE="$SRC" ;;
esac
MANIFEST="${ARCHIVE%.archive.gz}.manifest.json"
UPLOADS="${ARCHIVE%.archive.gz}.uploads.tar.gz"
OPLOG=""; grep -q '"mode": *"oplog"' "$MANIFEST" 2>/dev/null && OPLOG="--oplogReplay"

cd "$DEPLOY_DIR"
MONGO_CID="$(docker compose ps -q mongo)"
[ -n "$MONGO_CID" ] || die "container mongo produksi tidak jalan (dipakai untuk image & jaringan)"
IMAGE="$(docker inspect -f '{{.Config.Image}}' "$MONGO_CID")"
NET="$(docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$MONGO_CID" | awk '{print $1}')"

say "Mongo SEMENTARA ($IMAGE) di jaringan $NET — produksi tidak disentuh"
docker run -d --rm --name "$TMP_NAME" --network "$NET" "$IMAGE" mongod --quiet >/dev/null
for _ in $(seq 1 30); do
  docker exec "$TMP_NAME" mongosh --quiet --eval 'db.adminCommand("ping").ok' >/dev/null 2>&1 && break
  sleep 2
done
docker exec "$TMP_NAME" mongosh --quiet --eval 'db.adminCommand("ping").ok' >/dev/null 2>&1 || die "mongo sementara tidak siap"

say "Pulihkan $(basename "$ARCHIVE")${OPLOG:+ (replay oplog)}"
docker exec -i "$TMP_NAME" mongorestore --quiet --archive --gzip $OPLOG --nsInclude="${DB_NAME}.*" < "$ARCHIVE" \
  || die "mongorestore gagal untuk $(basename "$ARCHIVE")"

COUNTS="$(docker exec "$TMP_NAME" mongosh --quiet --eval "
  const d = db.getSiblingDB('$DB_NAME'); const c = {};
  d.getCollectionNames().forEach(n => { c[n] = d.getCollection(n).countDocuments({}); });
  print(JSON.stringify(c));")"

say "Bandingkan jumlah dokumen dengan manifest"
# Python dari container backend (selalu ada) — host VPS tak wajib punya python3.
CMP_RC=0
MANIFEST_JSON="$(cat "$MANIFEST" 2>/dev/null || echo '{}')"
docker compose exec -T backend python -c '
import json, sys
restored = json.loads(sys.argv[1] or "{}")
man = json.loads(sys.argv[2] or "{}").get("counts") or {}
MONEY = {"bookings", "payments", "invoices", "expenses", "users", "customers", "partner_settlements",
         "driver_fee_entries", "driver_withdrawals", "group_payments"}
bad = []
print("%-34s %9s %9s" % ("koleksi", "manifest", "pulih"))
for name in sorted(set(man) | set(restored)):
    m, r = int(man.get(name, 0)), int(restored.get(name, 0))
    flag = ""
    if m > 0 and r == 0:
        flag = "  <-- KOSONG setelah pulih"; bad.append(name)
    elif name in MONEY and r < m - 2:
        flag = "  <-- KURANG (koleksi uang)"; bad.append(name)
    elif r != m:
        flag = "  (selisih kecil: tulisan selama backup)"
    print("%-34s %9d %9d%s" % (name, m, r, flag))
tm, tr = sum(map(int, man.values())), sum(map(int, restored.values()))
if not man:
    print("PERINGATAN: manifest tidak ada (arsip lama) — hanya memeriksa DB pulih tidak kosong")
    if tr == 0: bad.append("(DB kosong)")
elif tr < 0.95 * tm:
    bad.append(f"total {tr} < 95% manifest {tm}")
print(f"TOTAL {tm} -> {tr}")
sys.exit(1 if bad else 0)
' "$COUNTS" "$MANIFEST_JSON" || CMP_RC=$?

UP_RC=0
if [ -f "$UPLOADS" ]; then
  N="$(tar tzf "$UPLOADS" 2>/dev/null | grep -vc '/$' || true)"
  if tar tzf "$UPLOADS" >/dev/null 2>&1; then say "Arsip unggahan utuh: $N berkas"; else UP_RC=1; echo "Arsip unggahan RUSAK: $UPLOADS"; fi
else
  echo "PERINGATAN: arsip unggahan tidak ada untuk backup ini"
fi

say "Pemeriksa integritas BACA-SAJA pada salinan pulih"
INT_RC=0
docker compose exec -T backend python /app/scripts/verify_data_integrity.py \
  --mongo-url "mongodb://$TMP_NAME:27017" --db "$DB_NAME" --production || INT_RC=$?

RESULT="LULUS"
[ "$CMP_RC" = 0 ] && [ "$UP_RC" = 0 ] || RESULT="GAGAL"
[ "${RESTORE_TEST_STRICT:-0}" = "1" ] && [ "$INT_RC" != 0 ] && RESULT="GAGAL"
echo "$(date -u +%FT%TZ) $RESULT arsip=$(basename "$ARCHIVE") jumlah=$CMP_RC unggahan=$UP_RC integritas=$INT_RC" >> "$LOG"
echo
echo "UJI PULIH: $RESULT  (jumlah dokumen rc=$CMP_RC, unggahan rc=$UP_RC, integritas rc=$INT_RC)"
[ "$INT_RC" != 0 ] && echo "Catatan: pelanggaran integritas pada salinan = pelanggaran di data produksi saat backup (lihat di atas)."
[ "$RESULT" = "LULUS" ]
