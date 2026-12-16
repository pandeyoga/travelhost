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
