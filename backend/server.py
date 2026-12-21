"""server.py — app factory + registrasi router (thin).
Semua endpoint berprefiks /api. CORS dari env. Bind 0.0.0.0:8001 (supervisor).
"""
import asyncio
import logging
import math
import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import APIRouter, FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.middleware.cors import CORSMiddleware

load_dotenv(Path(__file__).parent / ".env")

from db import close, get_db  # noqa: E402
from services.trips import TripStateError  # noqa: E402
from routers import (  # noqa: E402
    addons,
    driver_fees,
    ads,
    ads_manage,
    analytics,
    marketing,
    audit_logs,
    auth,
    automation,
    bookings,
    booking_admin,
    booking_groups,
    booking_lifecycle,
    booking_public,
    pickup_points,
    transfer_routes,
    broadcasts,
    campaigns,
    content,
    customers,
    dashboard,
    departures,
    dispatch,
    documents,
    driver,
    drivers,
    expenses,
    finance,
    gps,
    growth,
    invoices,
    landing,
    leads,
    media,
    locations,
    maintenance,
    notifications,
    inbox,
    onboarding,
    payments,
    pricing,
    public,
    quotations,
    reports,
    reviews,
    seo,
    settings,
    site_pages,
    shares,
    trips,
    integrity,
    users,
    vehicles,
    whatsapp,
    workshops,
    service_types,
    payroll,
    partners,
    subcharters,
    governance,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger("travel_fleet")

app = FastAPI(title="Travel & Fleet Management Ecosystem")


@app.exception_handler(TripStateError)
async def _trip_state_400(request, exc):  # trip/booking sudah ditutup (services.trips)
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=400, content={"detail": str(exc)})


def _json_safe(value):
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


@app.exception_handler(RequestValidationError)
async def _validation_422(request, exc):
    """422 standar FastAPI, tapi aman utk input Infinity/NaN (dulu respons 422-nya sendiri gagal
    di-serialisasi → 500 "Out of range float values are not JSON compliant")."""
    from fastapi.encoders import jsonable_encoder
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=422, content={"detail": _json_safe(jsonable_encoder(exc.errors()))})


@app.exception_handler(OverflowError)
async def _overflow_400(request, exc):  # angka di luar int64 BSON / float → 400, bukan 500
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=400, content={"detail": "Angka terlalu besar"})

# Health root (infra) — dikecualikan dari cek orphan endpoint.
infra_router = APIRouter(prefix="/api", tags=["infra"])


@infra_router.get("/")
async def root():
    return {"status": "ok", "service": "travel-fleet", "phase": "2"}


app.include_router(infra_router)
app.include_router(auth.router)
app.include_router(users.router)
app.include_router(dashboard.router)
app.include_router(vehicles.router)
app.include_router(drivers.router)
app.include_router(customers.router)
# PENTING (urutan rute): booking_admin WAJIB didaftarkan SEBELUM bookings, karena bookings
# punya `/bookings/{booking_id}` yang akan menelan literal `/bookings/payment-proofs`
# (FastAPI memakai kecocokan PERTAMA) sehingga antrean bukti bayar balas 404 — ditemukan POC.
app.include_router(booking_lifecycle.router)  # setujui / tolak / selesai + pratinjau harga
app.include_router(booking_admin.router)    # verifikasi bukti DP + ACC permintaan web (ops)
app.include_router(bookings.router)
app.include_router(booking_groups.router)  # multi-unit satu transaksi (GRP-xxxx)
app.include_router(pickup_points.router)    # master titik jemput (INV-REF-02 batch 2)
app.include_router(booking_public.router)   # pemesanan online publik (cari > pesan > bayar DP)
app.include_router(transfer_routes.router)  # rute antar-jemput bandara + tarif flat
app.include_router(departures.router)  # lapisan risiko kalender keberangkatan
app.include_router(marketing.router)  # FASE F: integrasi API iklan + pelacakan + kesehatan konversi
app.include_router(ads.router)         # FASE F4: dashboard iklan + sinkron metrik platform
app.include_router(ads_manage.router)  # FASE F5-F7: Lead Ads, audiens, campaign builder
app.include_router(landing.router)      # FASE F8: Landing Page Builder (armada & destinasi)
app.include_router(media.router)        # Media Manager v2: satu library media (CMS + halaman iklan)
app.include_router(payments.router)
app.include_router(expenses.router)
app.include_router(invoices.router)
app.include_router(documents.router)  # konfigurasi dokumen (tampilan/naskah/penomoran/rekening) — gaya SIPRO
app.include_router(finance.router)
app.include_router(reports.router)
app.include_router(leads.router)
app.include_router(broadcasts.router)
app.include_router(locations.router)
app.include_router(gps.router)
app.include_router(trips.router)
app.include_router(driver.router)
app.include_router(dispatch.router)
app.include_router(analytics.router)
app.include_router(maintenance.router)
app.include_router(workshops.router)
app.include_router(service_types.router)
app.include_router(payroll.router)
app.include_router(addons.router)
app.include_router(driver_fees.router)
app.include_router(partners.router)
app.include_router(subcharters.router)
app.include_router(shares.router)
app.include_router(notifications.router)
app.include_router(inbox.router)
app.include_router(settings.router)
app.include_router(site_pages.router)  # Page builder halaman situs + Pengaturan Situs (CMS)
app.include_router(pricing.router)
app.include_router(quotations.router)
app.include_router(content.router)
app.include_router(reviews.router)  # CMS-07: funnel ulasan pelanggan → testimoni (moderasi)
app.include_router(audit_logs.router)
app.include_router(integrity.router)  # L-80: ringkasan pemantauan integritas uang (owner)
app.include_router(onboarding.router)
app.include_router(automation.router)
app.include_router(whatsapp.router)
app.include_router(growth.router)
app.include_router(campaigns.router)
app.include_router(public.router)
app.include_router(governance.router)  # S-14/S-16: hak subjek data, retensi, batas promo
app.include_router(seo.router)  # CMS-02 SEO Toolkit: /api/sitemap.xml + /api/robots.txt

# E3: berkas unggahan lama via /api/uploads (mount sebelum CORS).
# S-15 (audit 2026-12-16): dulu SELURUH folder uploads tersaji tanpa login (foto POD penumpang,
# berkas media privat, gambar dokumen lama). Kini hanya folder PUBLIK yang di-mount statis;
# foto POD lewat rute ber-login `GET /api/uploads/pod/{nama}` (routers/uploads_private.py).
from pathlib import Path as _Path  # noqa: E402
from starlette.staticfiles import StaticFiles  # noqa: E402
_UPLOAD_DIR = _Path(os.environ.get("UPLOAD_DIR", str(_Path(__file__).parent / "uploads")))
(_UPLOAD_DIR / "pod").mkdir(parents=True, exist_ok=True)
from routers import uploads_private  # noqa: E402
app.include_router(uploads_private.router)
for _pub in uploads_private.PUBLIC_UPLOAD_DIRS:  # cms (konten situs lama), spin360 (tur 360 armada)
    (_UPLOAD_DIR / _pub).mkdir(parents=True, exist_ok=True)
    app.mount(f"/api/uploads/{_pub}", StaticFiles(directory=str(_UPLOAD_DIR / _pub)), name=f"uploads-{_pub}")

# S-13/S-17/S-18: IP audit dari proxy tepercaya, batas ukuran body, header keamanan, jejak audit
# ekspor/baca massal/buat-ubah booking. Didaftarkan SEBELUM CORS → CORS tetap lapisan terluar.
from services.http_guards import GuardMiddleware  # noqa: E402
app.add_middleware(GuardMiddleware)

# RC-08: wildcard origin '*' + allow_credentials=True TIDAK sah menurut spec CORS (browser
# menolak kredensial dgn '*'). App memakai Bearer header (bukan cookie) → matikan credentials
# saat origin '*' agar konfigurasi spec-compliant & tidak menyesatkan. Set CORS_ORIGINS ke
# origin spesifik utk mengaktifkan credentials (JANGAN ubah REACT_APP_BACKEND_URL/MONGO_URL).
_cors_origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()]
# S-17: '*' tidak dipakai bila PUBLIC_SITE_URL diset — frontend produksi same-origin (`/api`), jadi
# CORS hanya relevan utk origin situs itu sendiri. Paksa wildcard (mis. integrasi pihak ketiga):
# CORS_ALLOW_ANY=1.
_site = (os.environ.get("PUBLIC_SITE_URL") or "").strip().rstrip("/")
if "*" in _cors_origins and _site.startswith(("http://", "https://")) and \
        (os.environ.get("CORS_ALLOW_ANY") or "").strip() not in ("1", "true", "yes"):
    from urllib.parse import urlsplit as _urlsplit
    _u = _urlsplit(_site)
    _cors_origins = [f"{_u.scheme}://{_u.netloc}"]
_cors_allow_credentials = "*" not in _cors_origins
app.add_middleware(
    CORSMiddleware,
    allow_credentials=_cors_allow_credentials,
    allow_origins=_cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
    # CMS-D3: expose pagination headers ke browser (default CORS menyembunyikan header kustom).
    expose_headers=["X-Total-Count", "X-Limit", "X-Offset"],
)


async def _ix(aw, label: str):
    """Satu indeks gagal TIDAK lagi melewati semua indeks sesudahnya (dulu satu try untuk ±60
    indeks — audit E-25). Kegagalan dicatat ERROR agar terlihat di log produksi."""
    try:
        await aw
    except Exception as exc:  # noqa: BLE001
        logger.error("INDEKS GAGAL dibuat (%s): %s", label, exc)


@app.on_event("startup")
async def _startup():
    db = get_db()
    # L-79: migrasi data BERVERSI (services/migrations.py, tercatat di `schema_migrations`). Fase "pre"
    # SEBELUM indeks (lepas indeks lama yang bentrok, gabungkan data kembar sebelum indeks unik dibuat).
    from services.migrations import run_pending as _migrate
    await _migrate(db, "pre")
    try:
        await _ix(db.users.create_index("email", unique=True), "users.create_index 'email'")
        from services import security_setup as _secs  # audit 2026-12-16: hash sesi, vault WA, peran aset dokumen
        await _ix(_secs.ensure_indexes(db), "security_setup.ensure_indexes")
        await _ix(db.sessions.create_index("user_id"), "sessions.create_index 'user_id'")
        # RC-09: TTL index — sesi kedaluwarsa dibersihkan otomatis Mongo (field Date `expires_dt`).
        await _ix(db.sessions.create_index("expires_dt", expireAfterSeconds=0), "sessions.create_index 'expires_dt'")
        # RC-10: TTL index utk pelacakan kegagalan login persisten (anti brute-force lintas-worker).
        await _ix(db.login_failures.create_index("expire_at", expireAfterSeconds=0), "login_failures.create_index 'expire_at'")
        await _ix(db.login_failures.create_index([("key", 1), ("ts", 1)]), "login_failures.create_index [('key', 1), ('ts', 1)]")
        await _ix(db.locations.create_index([("trip_id", 1), ("timestamp", -1)]), "locations.create_index [('trip_id', 1), ('timestamp', -1)]")
        await _ix(db.locations.create_index([("vehicle_id", 1), ("timestamp", -1)]), "locations.create_index [('vehicle_id', 1), ('timestamp', -1)]")
        await _ix(db.bookings.create_index([("vehicle_id", 1), ("status", 1)]), "bookings.create_index [('vehicle_id', 1), ('status', 1)]")
        await _ix(db.bookings.create_index("start_datetime"), "bookings.create_index 'start_datetime'")
        # RC-16: TTL jaring pengaman utk mutex booking (booking_locks) — lock yatim (holder crash)
        # dibersihkan otomatis. Lock normal dilepas dlm <1s; TTL 60s hanya fallback.
        await _ix(db.booking_locks.create_index("acquired_at", expireAfterSeconds=60), "booking_locks.create_index 'acquired_at'")
        await _ix(db.payments.create_index("booking_id"), "payments.create_index 'booking_id'")
        # Idempotency pembayaran: unik-parsial pada idempotency_key (null diabaikan) → retry/klik-ganda
        # dgn key sama tak bisa membuat catatan pembayaran ganda (anti double-charge/over-record).
        await _ix(db.payments.create_index(
            "idempotency_key", unique=True,
            partialFilterExpression={"idempotency_key": {"$type": "string"}}), "payments.create_index 'idempotency_key'")
        await _ix(db.maintenance_records.create_index([("vehicle_id", 1), ("status", 1)]), "maintenance_records.create_index [('vehicle_id', 1), ('status', 1)]")
        await _ix(db.trip_shares.create_index("token", unique=True), "trip_shares.create_index 'token'")
        await _ix(db.trip_shares.create_index("trip_id"), "trip_shares.create_index 'trip_id'")
        await _ix(db.schedule_shares.create_index("token", unique=True), "schedule_shares.create_index 'token'")  # share-link (INV-22)
        await _ix(db.schedule_shares.create_index([("created_at", -1)]), "schedule_shares.create_index [('created_at', -1)]")
        await _ix(db.notification_tasks.create_index("dedupe_key", unique=True, sparse=True), "notification_tasks.create_index 'dedupe_key'")
        await _ix(db.notification_tasks.create_index([("status", 1), ("created_at", -1)]), "notification_tasks.create_index [('status', 1), ('created_at', -1)]")
        await _ix(db.conversations.create_index("chat_token", sparse=True), "conversations.create_index 'chat_token'")
        await _ix(db.conversations.create_index([("status", 1), ("last_message_at", -1)]), "conversations.create_index [('status', 1), ('last_message_at', -1)]")
        await _ix(db.messages.create_index([("conversation_id", 1), ("created_at", 1)]), "messages.create_index [('conversation_id', 1), ('created_at', ")
        await _ix(db.settings.create_index("key", unique=True), "settings.create_index 'key'")
        # ID-RACE: unik-parsial pada nomor ter-normalisasi (non-kosong) → cegah customer GANDA
        # saat pembuatan paralel (dua request kontak sama lolos TOCTOU find-then-insert). Nilai
        # kosong/tak-ada diabaikan (tak bisa dedupe tanpa kontak). $gt "" = string non-kosong.
        await _ix(db.customers.create_index(
            "phone_normalized", unique=True,
            partialFilterExpression={"phone_normalized": {"$gt": ""}}), "customers.create_index 'phone_normalized'")
        # E1: Event Bus + Automation Engine
        await _ix(db.events.create_index("dedupe_key", unique=True, sparse=True), "events.create_index 'dedupe_key'")
        await _ix(db.events.create_index([("type", 1), ("created_at", -1)]), "events.create_index [('type', 1), ('created_at', -1)]")
        await _ix(db.automation_rules.create_index([("event_type", 1), ("enabled", 1)]), "automation_rules.create_index [('event_type', 1), ('enabled', 1)]")
        await _ix(db.automation_runs.create_index("dedupe_key", unique=True, sparse=True), "automation_runs.create_index 'dedupe_key'")
        await _ix(db.automation_runs.create_index([("rule_id", 1), ("created_at", -1)]), "automation_runs.create_index [('rule_id', 1), ('created_at', -1)]")
        await _ix(db.conversations.create_index([("channel", 1), ("contact_phone", 1)]), "conversations.create_index [('channel', 1), ('contact_phone', 1)]")
        # E2: CRM Growth
        await _ix(db.leads.create_index([("score", -1)]), "leads.create_index [('score', -1)]")
        await _ix(db.leads.create_index("sla_status"), "leads.create_index 'sla_status'")
        await _ix(db.sequence_enrollments.create_index([("status", 1), ("next_run_at", 1)]), "sequence_enrollments.create_index [('status', 1), ('next_run_at', 1)]")
        await _ix(db.sequence_enrollments.create_index([("sequence_id", 1), ("target_id", 1)]), "sequence_enrollments.create_index [('sequence_id', 1), ('target_id', 1)]")
        await _ix(db.campaigns.create_index([("status", 1), ("scheduled_at", 1)]), "campaigns.create_index [('status', 1), ('scheduled_at', 1)]")
        await _ix(db.campaign_recipients.create_index("campaign_id"), "campaign_recipients.create_index 'campaign_id'")
        # FASE F3/F4/F5/F6: outbox konversi, metrik iklan, lead platform, sinkron audiens
        from services import ads_metrics as _am
        from services import audiences as _aud
        from services import conversions as _cv
        from services import lead_ads as _la
        await _ix(_cv.ensure_indexes(db), '_cv.ensure_indexes db')
        await _ix(_am.ensure_indexes(db), '_am.ensure_indexes db')
        await _ix(_la.ensure_indexes(db), '_la.ensure_indexes db')
        await _ix(_aud.ensure_indexes(db), '_aud.ensure_indexes db')
        await _ix(db.leads.create_index([("ad_campaign_id", 1)], sparse=True), "leads.create_index [('ad_campaign_id', 1)]")
        await _ix(db.leads.create_index([("ad_id", 1)], sparse=True), "leads.create_index [('ad_id', 1)]")
        await _ix(db.landing_pages.create_index("slug", unique=True), "landing_pages.create_index 'slug'")
        await _ix(db.landing_pages.create_index([("status", 1), ("updated_at", -1)]), "landing_pages.create_index [('status', 1), ('updated_at', -1)]")
        await _ix(db.media_assets.create_index([("created_at", -1)]), "media_assets.create_index [('created_at', -1)]")
        # FASE F8 — Landing Page Builder: statistik A/B + anti-duplikat lead dari halaman iklan.
        # Unique index (bukan sekadar cek-lalu-tulis) supaya dua submit paralel dari klik ganda
        # tetap menghasilkan SATU lead — sales tidak boleh menelepon orang yang sama dua kali.
        from services import landing_stats as _lst
        await _ix(_lst.ensure_indexes(db), '_lst.ensure_indexes db')
        await _ix(db.media_assets.create_index([("kind", 1), ("deleted", 1), ("created_at", -1)]), "media_assets.create_index [('kind', 1), ('deleted', 1), ('created_")
        # Media Manager v2 — folder + impor aset lama idempoten (unik-parsial legacy_key).
        from services import media_lib as _mlib
        await _ix(_mlib.ensure_indexes(db), '_mlib.ensure_indexes db')
        await _ix(db.leads.create_index("lp_dedupe_key", unique=True, sparse=True), "leads.create_index 'lp_dedupe_key'")
        await _ix(db.leads.create_index([("landing_page_id", 1), ("created_at", -1)], sparse=True), "leads.create_index [('landing_page_id', 1), ('created_at', ")
        # Pemesanan online publik: token halaman status + idempotensi submit + antrean bukti bayar.
        from services import booking_public as _bpub
        await _ix(_bpub.ensure_indexes(db), '_bpub.ensure_indexes db')
        # Booking multi-unit (grup GRP-xxxx): kode/idempotensi unik, (group_id, group_index) unik.
        from services import booking_groups as _bgrp
        await _ix(_bgrp.ensure_indexes(db), '_bgrp.ensure_indexes db')
        # CMS-05/07/08 — siklus terbit konten, funnel ulasan, statistik konten.
        from services import content_publish as _cp
        from services import content_stats as _cst
        from services import reviews as _rv
        await _ix(_cp.ensure_indexes(db), '_cp.ensure_indexes db')
        await _ix(_rv.ensure_indexes(db), '_rv.ensure_indexes db')
        await _ix(_cst.ensure_indexes(db), '_cst.ensure_indexes db')
        # CMS-10/11/12 — riwayat versi, tempat sampah, pengalihan URL.
        from services import content_redirects as _crd
        from services import content_trash as _ctr
        from services import content_versions as _cvr
        await _ix(_cvr.ensure_indexes(db), '_cvr.ensure_indexes db')
        await _ix(_ctr.ensure_indexes(db), '_ctr.ensure_indexes db')
        await _ix(_crd.ensure_indexes(db), '_crd.ensure_indexes db')
        from services import ga4 as _ga4
        await _ix(_ga4.ensure_indexes(db), "ga4.ensure_indexes")  # E-71: dulu tak pernah dipanggil
        from services import master_data as _md  # L-54/L-59/S-10/L-57: unik pesan WA, percakapan, sopir↔akun
        await _ix(_md.ensure_indexes(db), "master_data.ensure_indexes")
        from services import finance_controls as _fctl  # audit keuangan L-16/L-18/L-30
        await _ix(_fctl.ensure_indexes(db), "_fctl.ensure_indexes db")
        from services import customer_credits as _ccr  # keuangan putaran 2: L-18 kredit, L-27, L-32, L-72, L-12
        await _ix(_ccr.ensure_indexes(db), "customer_credits.ensure_indexes")
        # P1-1 (audit 2026-12-16): nomor bisnis/legal UNIK di level database — dulu hanya dijaga kode
        # aplikasi (counter $inc). Bila data lama berisi duplikat, pembuatan indeks GAGAL dan tercatat
        # ERROR di log (indeks lain tetap dibuat) → selesaikan duplikatnya lalu restart.
        await _ix(db.counters.create_index("id", unique=True), "counters.id UNIK")
        await _ix(db.bookings.create_index("code", unique=True, partialFilterExpression={"code": {"$type": "string"}}),
                  "bookings.code UNIK")
        await _ix(db.invoices.create_index("number", unique=True, partialFilterExpression={"number": {"$type": "string"}}),
                  "invoices.number UNIK")
        await _ix(db.payments.create_index("receipt_no", unique=True,
                                           partialFilterExpression={"receipt_no": {"$type": "string"}}),
                  "payments.receipt_no UNIK")
        await _ix(db.quotations.create_index("number", unique=True, partialFilterExpression={"number": {"$type": "string"}}),
                  "quotations.number UNIK")
        # E-22: satu penawaran → paling banyak satu booking.
        await _ix(db.bookings.create_index("quotation_id", unique=True,
                                           partialFilterExpression={"quotation_id": {"$type": "string"}}),
                  "bookings.quotation_id UNIK")
        # E-10: satu sub-charter → satu COGS sewa_mitra & satu pelunasan mitra.
        await _ix(db.expenses.create_index("subcharter_id", unique=True,
                                           partialFilterExpression={"subcharter_id": {"$type": "string"},
                                                                    "category": "sewa_mitra"}),
                  "expenses.subcharter_id UNIK")
        # Pelunasan PARSIAL per sub-charter sah → keunikan hanya utk pelunasan-akhir tombol Lunasi (`settle_of`).
        # Indeks unik lama dilepas oleh migrasi `2026-12-16-partner-settlements-drop-unique-subcharter`.
        await _ix(db.partner_settlements.create_index("subcharter_id"), "partner_settlements.subcharter_id")
        await _ix(db.partner_settlements.create_index("settle_of", unique=True,
                                                      partialFilterExpression={"settle_of": {"$type": "string"}}),
                  "partner_settlements.settle_of UNIK")
        # R4-04: satu bukti transfer MENUNGGU per booking (unggah paralel → satu menang).
        await _ix(db.payment_proofs.create_index("booking_id", unique=True, name="booking_id_pending_unique",
                                                 partialFilterExpression={"status": "pending"}),
                  "payment_proofs.booking_id UNIK (pending)")
        from services import integrity_monitor as _integ
        await _ix(_integ.ensure_indexes(db), "integrity_runs.created_at")  # L-80
        from services import ops_integrity as _ops  # L-43 trip aktif unik per booking; L-71 kode rute kosong
        await _ix(_ops.ensure_indexes(db), "ops_integrity.ensure_indexes")
    except Exception as exc:  # index opsional; jangan gagalkan boot
        logger.warning("index init skip: %s", exc)
    # L-79: fase "post" — migrasi sesudah indeks + sinkronisasi tiap boot yang kini TERCATAT
    # (rule otomasi sistem, backfill akrual fee sopir; lihat services/migrations.py).
    await _migrate(db, "post")
    try:  # fee sopir SEKALI per trip (finalize paralel tak bisa mengkredit dua kali)
        await db.driver_fee_entries.create_index(
            "trip_id", unique=True, partialFilterExpression={"trip_id": {"$type": "string"}})
    except Exception as exc:  # noqa: BLE001 — data lama ganda: catat, jangan gagalkan boot
        logger.warning("index driver_fee_entries.trip_id skip: %s", exc)
    # Scheduler reminder (Phase 7): scan periodik idempotent di background.
    try:
        app.state.scheduler_task = asyncio.create_task(_scheduler_loop())
    except Exception as exc:
        logger.warning("scheduler start skip: %s", exc)
    # Sidecar OpenWA: auto-hidupkan bila provider WA aktif = openwa (sesi tahan restart backend).
    try:
        from services.openwa import autostart as _openwa_autostart
        app.state.openwa_task = asyncio.create_task(_openwa_autostart(get_db()))
    except Exception as exc:  # noqa: BLE001
        logger.warning("openwa autostart skip: %s", exc)
    # Broadcast 'sending' yatim (worker hilang saat restart) → failed agar bisa Kirim Ulang.
    try:
        from routers.broadcasts import reap_stale_sending
        await reap_stale_sending()
    except Exception as exc:  # noqa: BLE001
        logger.warning("broadcast reaper skip: %s", exc)


async def _scheduler_loop():
    from services.notifications import scan as notif_scan
    from services.growth import scan_sla, scan_rfm
    from services.sequences import process_due as seq_process
    from services.campaigns import process_scheduled as cmp_process
    from services.conversions import dispatch_pending as conv_dispatch
    from services.integrations import active_configs
    from core_utils import now_iso
    await asyncio.sleep(8)  # beri waktu boot selesai
    while True:
        db = get_db()
        try:
            created = await notif_scan(db)
            if created:
                logger.info("scheduler: %d notifikasi baru", created)
        except Exception as exc:  # jangan biarkan loop mati
            logger.warning("scheduler scan error: %s", exc)
        from services.booking_groups import sweep as group_sweep
        from services.events import sweep_pending as events_sweep  # L-57: outbox event tertunda
        from services.payments_core import sweep_pending as pay_sweep  # L-72: pembayaran `pending` terputus
        for name, fn in (("sla", scan_sla), ("rfm", scan_rfm),
                         ("sequences", seq_process), ("campaigns", cmp_process),
                         ("booking_groups", group_sweep), ("events", events_sweep), ("payments", pay_sweep)):
            try:
                await fn(db)
            except Exception as exc:  # noqa: BLE001
                logger.warning("scheduler %s error: %s", name, exc)
        # CMS-05 — terbitkan konten yang jadwalnya sudah lewat (artikel musiman/paket promo).
        # Visibilitas publik sudah menghitung jadwal secara langsung; langkah ini merapikan
        # status di database supaya admin & laporan tidak melihat "Terjadwal" abadi.
        try:
            from services.content_publish import publish_due
            published = await publish_due(db)
            if published:
                logger.info("scheduler: %d konten terbit sesuai jadwal", published)
        except Exception as exc:  # noqa: BLE001
            logger.warning("scheduler publish error: %s", exc)
        # Coba-ulang WA gagal (sesi OpenWA putus / sidecar restart) — services.whatsapp.retry_failed.
        try:
            from services.whatsapp import retry_failed as wa_retry
            resent = await wa_retry(db)
            if resent:
                logger.info("scheduler: %d pesan WA gagal terkirim ulang", resent)
        except Exception as exc:  # noqa: BLE001
            logger.warning("scheduler wa retry error: %s", exc)
        # CMS-07 — jaring pengaman funnel ulasan: pesanan selesai yang belum diminta ulasan.
        try:
            from services.reviews import scan_due as review_scan
            asked = await review_scan(db)
            if asked:
                logger.info("scheduler: %d permintaan ulasan dikirim (WA MOCK)", asked)
        except Exception as exc:  # noqa: BLE001
            logger.warning("scheduler review error: %s", exc)
        # CMS-11 — Tempat Sampah konten: buang otomatis yang melewati retensi (30 hari).
        # Tanpa langkah ini konten terhapus tersimpan selamanya (termasuk salinan gambar &
        # teks yang mungkin sengaja ingin dihilangkan pemiliknya).
        try:
            from services.content_trash import purge_expired as trash_purge
            purged = await trash_purge(db)
            if purged:
                logger.info("scheduler: %d konten di tempat sampah dibuang permanen", purged)
        except Exception as exc:  # noqa: BLE001
            logger.warning("scheduler trash purge error: %s", exc)
        # S-14 — retensi data pribadi (GPS/event/notifikasi). DEFAULT NONAKTIF: tanpa aksi owner
        # fungsi ini langsung kembali; bila aktif paling sering sekali sehari.
        try:
            from services.privacy import run_retention
            await run_retention(db)
        except Exception as exc:  # noqa: BLE001
            logger.warning("scheduler retensi error: %s", exc)
        # L-80 — pemantauan integritas uang (paid vs Σ bayar, lebih bayar, invoice terbuka booking batal,
        # nomor kembar). Ringan: hanya jalan bila interval (default 60 mnt) lewat; TIDAK memperbaiki.
        try:
            from services.integrity_monitor import run_if_due as integrity_due
            await integrity_due(db)
        except Exception as exc:  # noqa: BLE001
            logger.warning("scheduler integrity error: %s", exc)
        # FASE F3 — pekerja outbox konversi: kirim yang pending + retry yang jatuh tempo.
        # Tanpa ini konversi yang gagal sekali akan hilang selamanya (rugi diam-diam).
        try:
            out = await conv_dispatch(db, await active_configs(db), limit=50)
            if any(out.values()):
                await db.settings.update_one(
                    {"key": "conversion_worker_state"},
                    {"$set": {"key": "conversion_worker_state",
                              "value": {"last_run_at": now_iso(), "source": "scheduler", **out}}},
                    upsert=True)
        except Exception as exc:  # noqa: BLE001
            logger.warning("scheduler konversi error: %s", exc)
        await asyncio.sleep(120)


@app.on_event("shutdown")
async def _shutdown():
    close()
