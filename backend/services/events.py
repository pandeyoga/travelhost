"""services/events.py — Event Bus (E1).

Jantung otomasi: aksi domain nyata memancarkan *event* (lead.created, booking.confirmed,
payment.recorded, dst). Setiap event dipersist ke koleksi `events` lalu diteruskan ke
Automation Engine (services.automation.process_event) untuk dievaluasi terhadap rules.

Desain:
- **Idempotent**: bila `dedupe_key` diberikan & sudah ada di `events`, event di-skip
  (mencegah duplikasi saat scheduler scan berulang).
- **Defensif**: emit TIDAK PERNAH menggagalkan alur bisnis (selalu di-try/except).
- **Lazy import** ke automation untuk menghindari import melingkar.
- **Outbox (L-57 / R1-02)**: dokumen `events` = kotak keluar. Event ditulis `processed=False`
  + `claimed_at` SEBELUM diproses; ditandai `processed=True` hanya bila pemrosesan selesai tanpa
  galat. Bila proses mati/galat di tengah jalan, penyapu `sweep_pending()` (scheduler) mengklaim
  ulang event itu setelah masa sewa habis lalu memprosesnya lagi. Aman diulang: run otomasi
  diklaim unik per (rule, event) SEBELUM aksi (services.automation) dan outbox konversi unik per
  (provider, event_key). Batas: event > `SWEEP_MAX_AGE_HOURS` tidak diulang (cegah WA basi saat
  deploy) dan maksimal `SWEEP_MAX_ATTEMPTS` percobaan → `dead`.

Koleksi kanonik baru: `events` (id berprefiks `evt_`).
"""
import logging
import re
from datetime import datetime, timedelta, timezone

from core_utils import new_id, now_iso

logger = logging.getLogger("travel_fleet.events")

# Katalog event domain (label utk UI rule-builder & monitoring).
EVENT_TYPES = {
    "lead.created": "Lead baru masuk",
    "quotation.sent": "Penawaran dikirim",
    "booking.confirmed": "Booking dikonfirmasi",
    "booking.cancelled": "Booking dibatalkan",
    "booking.rescheduled": "Booking dijadwalkan ulang",
    "booking.requested": "Permintaan booking (publik) masuk",
    "booking.hold_expired": "Booking hold kedaluwarsa (DP telat)",
    "booking.hold_extended": "Batas DP/hold diperpanjang",
    "payment.recorded": "Pembayaran tercatat",
    "booking.departure_due": "Keberangkatan ≤ 24 jam",
    "trip.assigned": "Trip ditugaskan (driver+unit)",
    "booking.departure_confirmed": "Keberangkatan dikonfirmasi",
    "trip.enroute": "Driver dalam perjalanan menjemput",
    "trip.started": "Trip dimulai",
    "trip.arrived": "Tiba di tujuan",
    "trip.completed": "Trip selesai",
    "invoice.overdue": "Invoice lewat tempo",
    "doc.expiring": "Dokumen armada jatuh tempo",
    "driver.sim_expiring": "SIM driver menjelang/lewat masa berlaku",
    "wa.inbound": "Pesan WhatsApp masuk",
    "lead.sla_breached": "SLA respons lead terlewati",
    "customer.at_risk": "Pelanggan berisiko churn",
    "payroll.period_due": "Periode payroll berakhir — generate payout",
    "payroll.payout_pending": "Payout driver menunggu diproses",
    "gps.alarm": "Alarm perangkat GPS (cabut/tamper/tow/SOS)",
    "subcharter.requested": "Permintaan pinjam armada ke mitra",
    "subcharter.confirmed": "Pinjam armada dikonfirmasi (ke mitra)",
    "subcharter.settled": "Pelunasan ke mitra (sub-charter)",
}


def _fmt(value):
    """Format nilai untuk render template: angka -> ribuan (1.500.000); lainnya -> str."""
    if isinstance(value, bool):
        return "ya" if value else "tidak"
    if isinstance(value, (int, float)):
        return f"{int(round(value)):,}".replace(",", ".")
    if isinstance(value, str) and _ISO_DT.match(value):  # dulu ISO UTC mentah tampil di notifikasi/WA
        from services.geo import fmt_wib
        return fmt_wib(value)
    return "" if value is None else str(value)


_ISO_DT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")


def render_template(text, variables):
    """Substitusi sederhana `{field}` dari dict `variables`. Placeholder tak dikenal dibiarkan."""
    variables = variables or {}

    def repl(m):
        key = m.group(1).strip()
        return _fmt(variables[key]) if key in variables else m.group(0)

    return re.sub(r"\{([a-zA-Z0-9_]+)\}", repl, text or "")


SWEEP_LEASE_SECONDS = 180      # klaim pemrosesan dianggap basi setelah ini (proses mati)
SWEEP_MAX_AGE_HOURS = 6        # event lebih tua tidak diulang otomatis (hindari WA basi)
SWEEP_MAX_ATTEMPTS = 5


async def _process(db, doc) -> int:
    """Jalankan otomasi + hook konversi untuk satu event. Raise bila ada langkah yang galat."""
    from services.automation import process_event
    runs = await process_event(db, doc)
    # FASE F3 — INV-CONV-01: SATU titik pemanggilan menuju outbox konversi iklan.
    # Sengaja di sini (bukan di tiap router) supaya SEMUA sumber event (bookings, payments,
    # quotations, publik, Lead Ads, WhatsApp) otomatis terlapor ke Meta/Google tanpa ada
    # jalur yang terlewat. Tidak pernah menggagalkan transaksi bisnis.
    from services.conversion_hooks import handle_event as conversion_hook
    await conversion_hook(db, doc.get("type"), doc.get("payload") or {})
    return runs


async def _finish(db, doc, runs=0, error=None):
    if error is None:
        await db.events.update_one({"id": doc["id"]}, {"$set": {
            "processed": True, "runs_created": runs, "processed_at": now_iso(), "last_error": None}})
        doc["processed"], doc["runs_created"] = True, runs
    else:  # biarkan processed=False → penyapu mengulang setelah masa sewa
        await db.events.update_one({"id": doc["id"]}, {"$set": {"last_error": str(error)[:300]}})


async def emit(db, event_type, payload=None, *, source="system", ref_type=None,
               ref_id=None, dedupe_key=None):
    """Pancarkan event domain + jalankan Automation Engine. Return event doc / None.

    Tak pernah raise — kegagalan otomasi tidak boleh menggagalkan transaksi bisnis; kegagalan
    dicatat (`last_error`) dan diulang oleh `sweep_pending` (L-57).
    """
    try:
        if dedupe_key and await db.events.find_one({"dedupe_key": dedupe_key}, {"_id": 1}):
            return None
        doc = {
            "id": new_id("evt"), "type": event_type, "payload": payload or {},
            "source": source, "ref_type": ref_type, "ref_id": ref_id,
            "processed": False, "runs_created": 0, "created_at": now_iso(),
            "claimed_at": now_iso(), "attempts": 1,
        }
        # B-02: field dedupe_key HANYA ditulis bila ada. Indeks unik `sparse` tetap mengindeks nilai
        # null, jadi dulu event tanpa kunci kedua dst. (mis. setiap wa.inbound) gagal E11000 diam-diam
        # → otomasi/notifikasi pesan WA masuk mati.
        if dedupe_key:
            doc["dedupe_key"] = dedupe_key
        await db.events.insert_one(doc)
        try:
            runs = await _process(db, doc)
        except Exception as exc:  # noqa: BLE001
            logger.warning("proses event %s gagal (akan diulang penyapu): %s", event_type, exc)
            await _finish(db, doc, error=exc)
            return doc
        await _finish(db, doc, runs)
        return doc
    except Exception as exc:  # noqa: BLE001
        logger.warning("emit event %s gagal: %s", event_type, exc)
        return None


async def sweep_pending(db, limit: int = 50) -> int:
    """Scheduler (L-57): proses ulang event yang tertinggal `processed=False` (proses mati di antara
    insert & selesai, atau galat). Klaim CAS per event (`claimed_at` basi → baru) agar dua penyapu /
    dua worker tidak memproses event yang sama bersamaan. Return jumlah event yang selesai."""
    now = datetime.now(timezone.utc)
    stale = (now - timedelta(seconds=SWEEP_LEASE_SECONDS)).isoformat()
    oldest = (now - timedelta(hours=SWEEP_MAX_AGE_HOURS)).isoformat()
    rows = await db.events.find(
        {"processed": False, "created_at": {"$gte": oldest},
         "$or": [{"claimed_at": {"$lt": stale}}, {"claimed_at": {"$exists": False}}],
         "attempts": {"$not": {"$gte": SWEEP_MAX_ATTEMPTS}}},
        {"_id": 0}).sort("created_at", 1).to_list(limit)
    done = 0
    for ev in rows:
        claim = await db.events.update_one(
            {"id": ev["id"], "processed": False, "claimed_at": ev.get("claimed_at")},
            {"$set": {"claimed_at": now_iso()}, "$inc": {"attempts": 1}})
        if not claim.modified_count:
            continue
        try:
            runs = await _process(db, ev)
        except Exception as exc:  # noqa: BLE001
            await _finish(db, ev, error=exc)
            if int(ev.get("attempts") or 0) + 1 >= SWEEP_MAX_ATTEMPTS:
                await db.events.update_one({"id": ev["id"]}, {"$set": {"dead": True}})
                logger.error("event %s (%s) gagal %s kali — ditandai dead", ev["id"], ev.get("type"),
                             SWEEP_MAX_ATTEMPTS)
            continue
        await _finish(db, ev, runs)
        done += 1
    try:
        from services.automation import reap_stuck_runs
        await reap_stuck_runs(db)
    except Exception as exc:  # noqa: BLE001
        logger.warning("reap automation runs gagal: %s", exc)
    return done
