#!/usr/bin/env bash
# Membuat deploy/Caddyfile.generated dari deploy/.env
#   DOMAIN kosong      -> mode IP: HTTP :80 (situs publik + ERP di /app)
#   DOMAIN terisi      -> HTTPS otomatis (Let's Encrypt)
#   ERP_DOMAIN terisi  -> ERP hanya lewat subdomain; /app di domain publik dialihkan ke sana
set -euo pipefail
DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="$DEPLOY_DIR/.env"
OUT="$DEPLOY_DIR/Caddyfile.generated"
[ -f "$ENV_FILE" ] || { echo "GAGAL: $ENV_FILE tidak ada"; exit 1; }

getv() { grep -E "^$1=" "$ENV_FILE" | tail -1 | cut -d= -f2- | tr -d '"' || true; }
DOMAIN="$(getv DOMAIN)"; ERP_DOMAIN="$(getv ERP_DOMAIN)"; ACME_EMAIL="$(getv ACME_EMAIL)"
PROXY_MODE="$(getv PROXY_MODE)"; PROXY_MODE="${PROXY_MODE:-own}"
# behind = ada reverse proxy lain (mis. Caddy project SIPRO) yang memegang 80/443 & TLS;
# Caddy kita hanya HTTP di port internal, cocokkan Host, dan redirect memakai https://.
BEHIND=0; [ "$PROXY_MODE" = "behind" ] && BEHIND=1
SCHEME="https"

# S-17/S-18 (audit 2026-12-16): header keamanan dasar + batas ukuran body.
# CSP sengaja MINIMAL (tidak membatasi sumber skrip/gambar agar Pixel/GTM/peta/YouTube tetap jalan):
# cegah clickjacking (frame-ancestors; pratinjau Page Builder memakai iframe same-origin → 'self'),
# cegah injeksi <base>, dan matikan plugin <object>/<embed>.
COMMON=$(cat <<'EOT'
	encode zstd gzip
	request_body {
		max_size 64MB
	}
	header {
		X-Content-Type-Options nosniff
		Referrer-Policy strict-origin-when-cross-origin
		X-Frame-Options SAMEORIGIN
		Content-Security-Policy "frame-ancestors 'self'; base-uri 'self'; object-src 'none'"
		-Server
	}
EOT
)
# S-17 ronde 2: log akses TIDAK boleh menyimpan kredensial di URL. Token halaman status (`?token=`),
# tanda tangan media (`sig`), kunci webhook (`key`, `hub.verify_token`), token path share/ulasan/chat
# (/track/<t>, /schedule/<t>, /review(s)/<t>, /chat/<t>) diganti REDACTED — juga di header Referer
# (halaman status memanggil API dgn Referer berisi token). LOG_REDACT=0 = format log lama (tanpa filter).
REDACT_RE='((?:[?&](?:token|t|sig|key|api_key|access_token|hub[.]verify_token)=)|(?:/(?:chat|reviews?|track|schedule)/))[^&#/?]+'
if [ "${LOG_REDACT:-1}" = "1" ]; then
  LOG_FORMAT=$(cat <<EOT
		format filter {
			wrap json
			fields {
				request>uri regexp "$REDACT_RE" "\${1}REDACTED"
				request>headers>Referer regexp "$REDACT_RE" "\${1}REDACTED"
				request>headers>X-Status-Token delete
				request>headers>X-Gps-Token delete
			}
		}
EOT
)
else
  LOG_FORMAT=""
fi

# Domain (HTTPS, sendiri atau lewat proxy depan): HSTS 1 tahun (tanpa includeSubDomains/preload agar
# subdomain lain yang belum HTTPS tidak ikut terkunci).
COMMON_TLS="$COMMON
	header Strict-Transport-Security \"max-age=31536000\""

if [ -z "$DOMAIN" ]; then
  cat > "$OUT" <<EOF
{
	auto_https off
}

:80 {
$COMMON
	handle /api/* {
		reverse_proxy backend:8001
	}
	handle {
		reverse_proxy frontend:80
	}
}
EOF
  echo "Caddyfile: mode IP (HTTP port $(getv HTTP_PORT), ERP di /app/login)"
  exit 0
fi

{
  if [ "$BEHIND" = 1 ]; then
    # S-07: proxy depan (mis. Caddy SIPRO) di jaringan privat dipercaya → X-Forwarded-For klien asli
    # dipertahankan (dulu semua pengunjung tampak ber-IP proxy → batas login/laju jadi global).
    cat <<EOF
{
	auto_https off
	servers {
		trusted_proxies static private_ranges
	}
}

http://$DOMAIN {
EOF
  else
    cat <<EOF
{
	email ${ACME_EMAIL:-admin@$DOMAIN}
}

$DOMAIN {
EOF
  fi
  cat <<EOF
$COMMON_TLS
	handle /api/* {
		reverse_proxy backend:8001
	}
EOF
  if [ -n "$ERP_DOMAIN" ]; then
    cat <<EOF
	# ERP hanya lewat subdomain: /app di situs publik dialihkan.
	redir /app https://$ERP_DOMAIN/app/login
	redir /app/* https://$ERP_DOMAIN{uri}
EOF
  fi
  cat <<EOF
	handle {
		reverse_proxy frontend:80
	}
	log {
		output file /data/access.log {
			roll_size 20mb
			roll_keep 5
		}
$LOG_FORMAT
	}
}
EOF
  if [ -n "$ERP_DOMAIN" ]; then
    ERP_ADDR="$ERP_DOMAIN"; [ "$BEHIND" = 1 ] && ERP_ADDR="http://$ERP_DOMAIN"
    cat <<EOF

$ERP_ADDR {
$COMMON_TLS
	redir / /app/login
	handle /api/* {
		reverse_proxy backend:8001
	}
	@erp path /app /app/* /static/* /favicon.ico /manifest.json /robots.txt /asset-manifest.json /*.png /*.svg /*.ico /*.webp
	handle @erp {
		reverse_proxy frontend:80
	}
	# Halaman publik tidak dilayani dari subdomain ERP.
	handle {
		redir https://$DOMAIN{uri}
	}
}
EOF
  fi
} > "$OUT"
MODE_LABEL="HTTPS otomatis"; [ "$BEHIND" = 1 ] && MODE_LABEL="di belakang proxy lain (HTTP internal port $(getv HTTP_PORT))"
echo "Caddyfile: $DOMAIN${ERP_DOMAIN:+ + ERP $ERP_DOMAIN} — $MODE_LABEL"

# S-17 ronde 2: validasi hasil dgn image caddy (bila docker tersedia). Filter log tak dikenali versi caddy
# yang terpasang → susun ulang TANPA filter (situs tetap hidup) + peringatan. CADDY_VALIDATE=0 = lewati.
if [ "${CADDY_VALIDATE:-1}" = "1" ] && [ "${LOG_REDACT:-1}" = "1" ]; then
  if ! command -v docker >/dev/null 2>&1 || ! docker info >/dev/null 2>&1 \
     || ! { docker image inspect caddy:2 >/dev/null 2>&1 || docker pull -q caddy:2 >/dev/null 2>&1; }; then
    echo "PERINGATAN: validasi Caddyfile dilewati (docker/image caddy:2 tidak tersedia)"
  else
    rc=0
    VOUT="$(docker run --rm -v "$OUT":/etc/caddy/Caddyfile:ro caddy:2 \
      caddy validate --adapter caddyfile --config /etc/caddy/Caddyfile 2>&1)" || rc=$?
    if [ "$rc" = 0 ]; then
      echo "Caddyfile tervalidasi (log akses disaring: token/sig/key → REDACTED)"
    elif [ "$rc" -ge 125 ]; then
      echo "PERINGATAN: validasi Caddyfile dilewati (docker gagal menjalankan caddy:2, rc=$rc)"
    else
      echo "PERINGATAN: Caddyfile dgn filter log ditolak caddy terpasang — disusun ulang TANPA filter log:"
      printf '%s\n' "$VOUT" | tail -3
      LOG_REDACT=0 CADDY_VALIDATE=0 bash "${BASH_SOURCE[0]}"
    fi
  fi
fi
