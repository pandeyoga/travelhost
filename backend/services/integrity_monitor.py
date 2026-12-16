"""services/integrity_monitor.py — pemantauan integritas UANG di produksi (audit 2026-12-16, L-80 / R1-13).

Dulu invarian uang hanya diperiksa `scripts/verify_data_integrity.py` pada DB seed; data produksi tak
pernah diukur, jadi selisih (paid_amount ≠ Σ pembayaran, nomor kembar, invoice terbuka pada booking
batal) baru ketahuan saat pelanggan protes. Modul ini dijalankan scheduler (ringan, default tiap 60
menit — `INTEGRITY_CHECK_INTERVAL_MIN`), menyimpan hasil di `integrity_runs`, dan membuat SATU
notifikasi ops (owner + ops_admin) per hari per pola temuan. TIDAK memperbaiki apa pun otomatis —
koreksi uang adalah keputusan manusia (jejak audit).

Invarian (sinkron `memory/INVARIANTS.md` §Invarian domain):
  * INV-2a  `bookings.paid_amount == Σ payments.amount` (refund = pembayaran negatif)
  * INV-2b  `paid_amount ≤ total_amount` kecuali booking `cancelled` (uang tertahan/denda)
  * INV-27  tak ada invoice terbuka (draft/sent/partial, bukan denda, tidak diarsip) untuk booking batal
  * INV-8   nomor bisnis unik: bookings.code, invoices.number, payments.receipt_no, quotations.number,
            subcharters.code; + L-29: indeks unik WAJIB terpasang (`missing_indexes`, REQUIRED_UNIQUE)
  * INV-G1..G16 (multi-unit, H-20) — services/group_integrity.compute: anak = unit_count, indeks unik,
    Σ baris + titipan = nominal, realokasi Σ=0, hold seragam, gerbang DP serentak, kas grup, paket,
    operasi macet/perlu ditinjau, + kepatuhan validator `$jsonSchema`. Disimpan terpisah (`group_counts`)
    agar `counts` invarian uang inti tetap stabil.

Semua fungsi `compute*` BACA-SAJA (find/aggregate tanpa $out/$merge) sehingga juga dipakai skrip
pemeriksa yang dijalankan ke DB mana pun.
"""
import hashlib
import json
import logging
import os
from datetime import datetime, timedelta, timezone

from core_utils import money, new_id, now_iso

logger = logging.getLogger("travel_fleet.integrity")

RUNS = "integrity_runs"
STATE_KEY = "integrity_monitor_state"
TOLERANCE = 1  # rupiah — sisa pembulatan data lama (float) tidak dianggap selisih
SAMPLE = 10
KEEP_RUNS = 500
OPEN_INVOICE = ("draft", "sent", "partial")  # sinkron services.documents.OPEN_STATUS
NUMBER_FIELDS = (("bookings", "code"), ("invoices", "number"), ("payments", "receipt_no"),
                 ("quotations", "number"), ("subcharters", "code"))
# L-29: indeks unik WAJIB (satu field) — pagar DB yang dipercaya kode (CAS/upsert/idempotensi/penomoran).
# Pembuatan indeks yang gagal saat start hanya tercatat di log ("INDEKS GAGAL"); pemantau ini membuatnya
# TERLIHAT di ringkasan integritas & notifikasi ops. Bentuk {koleksi: field}.
REQUIRED_UNIQUE = (
    ("users", "email"), ("counters", "id"), ("settings", "key"), ("sessions", "token_hash"),
    ("bookings", "code"), ("invoices", "number"), ("quotations", "number"), ("subcharters", "code"),
    ("payments", "receipt_no"), ("payments", "idempotency_key"), ("payments", "reverses"),
    ("booking_groups", "code"), ("group_payments", "idempotency_key"), ("group_payments", "receipt_no"),
    ("customer_credits", "idempotency_key"), ("expenses", "payout_id"), ("trips", "booking_id"),
    ("driver_fee_entries", "trip_id"), ("drivers", "user_id"),
    ("geocode_cache", "q"), ("numbering_rules", "key"), ("user_onboarding", "user_id"),
)
LABELS = {
    "paid_mismatch": "paid_amount ≠ Σ pembayaran",
    "overpaid": "terbayar > total (bukan batal)",
    "open_invoice_cancelled": "invoice terbuka pada booking batal",
    "duplicate_numbers": "nomor dokumen kembar",
}


def interval_minutes() -> int:
    try:
        return max(5, int(os.environ.get("INTEGRITY_CHECK_INTERVAL_MIN", "60")))
    except ValueError:
        return 60


async def compute(db, sample: int = SAMPLE) -> dict:
    """Hitung invarian uang utama. Return {"counts": {...}, "samples": {...}, "ok": bool}."""
    pay_sum = {}
    # Σ baris yang SUDAH berlaku (= definisi `finance.sum_payments`; baris `pending` L-72 belum uang).
    async for r in db.payments.aggregate([{"$match": {"apply_state": {"$ne": "pending"}}},
                                          {"$group": {"_id": "$booking_id", "t": {"$sum": "$amount"}}}]):
        pay_sum[r["_id"]] = r["t"]
    mismatch, overpaid, cancelled_ids = [], [], []
    checked = 0
    async for b in db.bookings.find({}, {"_id": 0, "id": 1, "code": 1, "paid_amount": 1,
                                        "total_amount": 1, "status": 1}):
        checked += 1
        paid, total = money(b.get("paid_amount")), money(b.get("total_amount"))
        ref = b.get("code") or b.get("id")
        s = money(pay_sum.get(b.get("id"), 0))
        if abs(paid - s) > TOLERANCE:
            mismatch.append(f"{ref}: paid={paid} Σpay={s}")
        if b.get("status") == "cancelled":
            cancelled_ids.append(b.get("id"))
        elif paid > total + TOLERANCE:
            overpaid.append(f"{ref}: paid={paid} total={total}")

    open_inv = []
    for i in range(0, len(cancelled_ids), 500):
        chunk = cancelled_ids[i:i + 500]
        async for inv in db.invoices.find(
                {"booking_id": {"$in": chunk}, "status": {"$in": list(OPEN_INVOICE)},
                 "type": {"$ne": "cancellation_fee"}, "archived": {"$ne": True}},
                {"_id": 0, "number": 1, "id": 1, "status": 1}):
            open_inv.append(f"{inv.get('number') or inv.get('id')}({inv.get('status')})")

    dups = []
    for coll, fld in NUMBER_FIELDS:
        pipe = [{"$match": {fld: {"$type": "string"}}},
                {"$group": {"_id": f"${fld}", "n": {"$sum": 1}}},
                {"$match": {"n": {"$gt": 1}}}, {"$limit": 100}]
        async for r in db[coll].aggregate(pipe):
            dups.append(f"{coll}.{fld}={r['_id']}×{r['n']}")

    found = {"paid_mismatch": mismatch, "overpaid": overpaid,
             "open_invoice_cancelled": open_inv, "duplicate_numbers": dups}
    counts = {k: len(v) for k, v in found.items()}
    return {"counts": counts, "samples": {k: v[:sample] for k, v in found.items()},
            "bookings_checked": checked, "ok": not any(counts.values())}


async def missing_unique_indexes(db) -> list:
    """L-29: daftar `koleksi.field` dari REQUIRED_UNIQUE yang TIDAK punya indeks unik (gagal dibuat saat start,
    mis. karena data kembar, atau terhapus manual). BACA-SAJA."""
    missing = []
    for coll, field in REQUIRED_UNIQUE:
        try:
            info = await db[coll].index_information()
        except Exception:  # noqa: BLE001 — koleksi tak terbaca = anggap hilang
            info = {}
        if not any(ix.get("unique") and [k for k, _ in ix.get("key", [])] == [field] for ix in info.values()):
            missing.append(f"{coll}.{field}")
    return missing


def _signature(counts: dict) -> str:
    return hashlib.sha1(json.dumps(counts, sort_keys=True).encode()).hexdigest()[:12]


async def run(db, *, source: str = "scheduler") -> dict:
    """Jalankan pemeriksaan, simpan hasil, buat notifikasi ops bila menyimpang. Tanpa perbaikan otomatis."""
    from services import group_integrity
    started = now_iso()
    res = await compute(db)
    grp = await group_integrity.compute(db, sample=SAMPLE)
    idx = await missing_unique_indexes(db)
    res = {**res, "group_counts": grp["counts"], "group_samples": grp["samples"],
           "groups_checked": grp["groups_checked"], "missing_indexes": idx,
           "ok": res["ok"] and grp["ok"] and not idx}
    doc = {"id": new_id("irn"), "created_at": started, "finished_at": now_iso(), "source": source, **res}
    await db[RUNS].insert_one(dict(doc))
    await db.settings.update_one({"key": STATE_KEY},
                                 {"$set": {"key": STATE_KEY, "value": {"last_run_at": started,
                                                                       "last_run_id": doc["id"],
                                                                       "ok": res["ok"]}}}, upsert=True)
    if not res["ok"]:
        from services.notifications import create_task
        day = datetime.now(timezone.utc).strftime("%Y%m%d")
        parts = [f"{LABELS[k]}: {n}" for k, n in res["counts"].items() if n]
        parts += [f"grup {'skema' if k == 'schema' else 'INV-' + k} ({group_integrity.LABELS[k]}): {n}"
                  for k, n in res["group_counts"].items() if n]
        if idx:
            parts.append(f"indeks unik wajib hilang ({len(idx)}): {', '.join(idx[:6])} — lihat log 'INDEKS GAGAL', "
                         "rapikan data kembar lalu restart backend")
        sig = _signature({**res["counts"], **{f"grp_{k}": n for k, n in res["group_counts"].items()},
                          "missing_indexes": len(idx)})
        await create_task(db, f"integrity:{day}:{sig}", {
            "type": "integrity_alert", "title": "Pemeriksaan integritas data: ada selisih",
            "body": "; ".join(parts) + ". Tidak diperbaiki otomatis — tinjau di ringkasan integritas "
                    "(GET /api/integrity/summary) lalu koreksi lewat modul terkait.",
            "target_role": "manager", "ref_type": "integrity_run", "ref_id": doc["id"],
            "scheduled_at": started})
        logger.error("INTEGRITAS: selisih data uang terdeteksi %s grup %s indeks hilang %s", res["counts"],
                     {k: n for k, n in res["group_counts"].items() if n}, idx)
    old = await db[RUNS].find({}, {"_id": 0, "id": 1}).sort("created_at", -1).skip(KEEP_RUNS).to_list(1000)
    if old:
        await db[RUNS].delete_many({"id": {"$in": [o["id"] for o in old]}})
    doc.pop("_id", None)
    return doc


async def run_if_due(db) -> dict | None:
    """Dipanggil tiap putaran scheduler; jalan bila interval sudah lewat sejak run terakhir."""
    st = await db.settings.find_one({"key": STATE_KEY}, {"_id": 0}) or {}
    last = (st.get("value") or {}).get("last_run_at")
    if last:
        try:
            last_dt = datetime.fromisoformat(str(last).replace("Z", "+00:00"))
            if datetime.now(timezone.utc) - last_dt < timedelta(minutes=interval_minutes()):
                return None
        except ValueError:
            pass
    return await run(db)


async def summary(db, history: int = 10) -> dict:
    """Ringkasan untuk owner: run terakhir + riwayat singkat."""
    from services import group_integrity
    runs = await db[RUNS].find({}, {"_id": 0}).sort("created_at", -1).to_list(max(1, history))
    last = runs[0] if runs else None
    return {"last_run": last, "ok": (last or {}).get("ok"), "interval_minutes": interval_minutes(),
            "labels": LABELS, "group_labels": group_integrity.LABELS,
            "history": [{"id": r["id"], "created_at": r["created_at"], "ok": r.get("ok"),
                         "counts": r.get("counts"), "group_counts": r.get("group_counts"),
                         "missing_indexes": r.get("missing_indexes") or [],
                         "source": r.get("source")} for r in runs]}


async def ensure_indexes(db):
    await db[RUNS].create_index([("created_at", -1)])
