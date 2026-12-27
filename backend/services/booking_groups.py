"""services/booking_groups.py — BOOKING MULTI-UNIT "satu transaksi" (grup, kode GRP-xxxx).

Permintaan klien 16/12/2026: satu pelanggan memesan beberapa unit (≥5) sekaligus tanpa input satu per satu.
Desain mengikuti audit R5 (docs/audit, spesifikasi docs/audit/perbaikan/grup-spek.md): grup = INDUK tipis;
tiap unit tetap 1 booking anak (dispatch, trip, fee sopir, kalender tetap per unit). Di level grup:

- `booking_groups` — kode GRP, pelanggan, jumlah unit (2–30), mode DP, batas hold BERSAMA, idempotensi,
  `finance_mode` (group | per_unit_legacy = rombongan lama E20 hasil migrasi, tetap dibayar per unit),
  `pricing_mode` (per_unit | package). Grup TIDAK menyimpan total/terbayar/status tampilan: semuanya
  DITURUNKAN dari anak (`derive_group`) — satu sumber angka (INV-G5).
- Operasi grup memegang `active_op` (lease + pemilik + heartbeat, H-08): dua operasi bersamaan → 409;
  proses mati → lease habis, penyapu melanjutkan rencana tersimpan.
- Pembuatan = saga tanpa transaksi: grup `creating` → anak di-insert di bawah kunci armada+sopir → `active`.
- Pembayaran grup (`group_payments`): RENCANA alokasi disimpan DULU (R5-01), diterapkan per unit lewat
  services.payments_core (kunci `gp:{id}:{baris}`). Uang yang tidak muat (lebih bayar, transfer terlambat
  ke grup tanpa unit aktif) dicatat sebagai TITIPAN (`unapplied_amount`, H-04) — bisa dialokasikan kemudian
  atau dikembalikan. Potongan PPh 23 disimpan sebagai data (`withholding`, H-05; perlu dikonfirmasi ke
  konsultan).
- Gerbang DP PER GRUP (R5-02): unit `hold` dikonfirmasi SERENTAK saat semua DP unit terpenuhi.
- Satu WhatsApp per grup (K-21/H-12); event grup punya penanda terkirim (`created_event_at`,
  `confirmed_event_at`, `group_payments.event_at`) — penyapu mengirim ulang yang hilang karena crash.
Batal sebagian/jadwal ulang/harga paket: services/group_ops.py · kwitansi & invoice grup: services/group_docs.py ·
halaman publik & bukti transfer grup: services/group_public.py.
"""
import asyncio
import hashlib
import json
import logging
import re
import uuid
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from core_utils import money, new_id, now_iso, safe_doc
from services.audit import record
from services.availability import (assert_vehicle_bookable, driver_lock, find_conflicts,
                                   find_driver_conflicts, find_maintenance_conflicts, vehicle_lock)
from services.counters import next_booking_code, next_free_code
from services.events import emit
from services.finance import derive_payment_status
from services.geo import BUSINESS_TZ, parse_iso
from services.pricing import compute_quote, get_dp_percent, get_pricing_rules, span_days

GROUP_MIN_UNITS, GROUP_MAX_UNITS = 2, 30
MAX_HOLD_UNITS_PER_CUSTOMER = 30  # R5 §5.4: armada tak bisa dikunci hold berulang oleh satu pelanggan
RECEIVING = ("hold", "confirmed", "ongoing", "completed")  # anak yang menerima alokasi pembayaran
STUCK_MINUTES = 10
EVENT_GRACE_MINUTES = 2
OP_LEASE_SECONDS = 30
OP_WAIT_SECONDS = 8.0
DUP_RECENT_MINUTES = 30  # NH-03/NH-16: penerimaan bernominal sama yang dicatat ≤ 30 mnt lalu = calon ganda
MAX_HOLD_EXTEND_HOURS = 168  # perpanjangan hold grup: maksimal 7 hari dari sekarang per perpanjangan
FINANCE_GROUP, FINANCE_LEGACY = "group", "per_unit_legacy"
_TZ_SUFFIX = re.compile(r"(Z|[+-]\d{2}:?\d{2})$")
logger = logging.getLogger("travel_fleet.booking_groups")


class GroupError(HTTPException):
    def __init__(self, detail: str, status_code: int = 400):
        super().__init__(status_code=status_code, detail=detail)


def rp(v) -> str:
    return f"Rp {money(v):,}".replace(",", ".")


def request_hash(payload: dict) -> str:
    """Sidik permintaan (sha256 JSON kanonik) — kunci idempoten sama + isi berbeda = 409."""
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def is_group_finance(booking: dict) -> bool:
    """Anak grup yang uang/status/invoicenya dikelola di LEVEL GRUP (bukan rombongan lama per unit)."""
    b = booking or {}
    return bool(b.get("group_code")) and (b.get("group_finance_mode") or FINANCE_GROUP) == FINANCE_GROUP


def aware_iso(value, label: str) -> str:
    """H-16/INV-G15: waktu dari klien WAJIB ber-zona (…Z / +07:00). Waktu naif dulu dibaca sebagai UTC →
    jadwal bergeser 7 jam bila browser mengirim jam lokal."""
    s = str(value or "").strip()
    dt = parse_iso(s)
    if not dt or not _TZ_SUFFIX.search(s):
        raise GroupError(f"{label}: format waktu wajib ISO ber-zona (mis. 2027-01-05T08:00:00+07:00)")
    return dt.isoformat()


def wib_date(value) -> str:
    dt = parse_iso(value)
    return dt.astimezone(BUSINESS_TZ).date().isoformat() if dt else ""


# ---------------------------------------------------------------- kunci operasi grup (H-08)

@asynccontextmanager
async def group_op(db, gid: str, kind: str, *, wait: float = OP_WAIT_SECONDS):
    """`active_op` pada dokumen grup: {id, kind, owner, lease_until}. Ambil = CAS (kosong ATAU lease habis),
    heartbeat memperpanjang lease selama operasi berjalan (operasi 30 unit bisa > 20 dtk — mutex lama
    diambil alih di tengah jalan), lepas = CAS pada id milik sendiri. Gagal ambil dalam `wait` → 409."""
    op_id, owner = new_id("gop"), uuid.uuid4().hex
    deadline = asyncio.get_running_loop().time() + max(wait, 0)
    while True:
        now = datetime.now(timezone.utc)
        got = await db.booking_groups.find_one_and_update(
            {"id": gid, "$or": [{"active_op": None}, {"active_op.lease_until": {"$lt": now.isoformat()}}]},
            {"$set": {"active_op": {"id": op_id, "kind": kind, "owner": owner, "started_at": now.isoformat(),
                                    "lease_until": (now + timedelta(seconds=OP_LEASE_SECONDS)).isoformat()}}},
            projection={"_id": 1})
        if got:
            break
        cur = await db.booking_groups.find_one({"id": gid}, {"_id": 0, "active_op": 1})
        if not cur:
            raise GroupError("Grup booking tidak ditemukan", status_code=404)
        if asyncio.get_running_loop().time() >= deadline:
            busy = (cur.get("active_op") or {}).get("kind") or "operasi lain"
            raise GroupError(f"Grup sedang diproses ({busy}) — coba lagi sebentar", status_code=409)
        await asyncio.sleep(0.05)

    async def _beat():
        while True:
            await asyncio.sleep(OP_LEASE_SECONDS / 3)
            lease = (datetime.now(timezone.utc) + timedelta(seconds=OP_LEASE_SECONDS)).isoformat()
            await db.booking_groups.update_one({"id": gid, "active_op.id": op_id},
                                               {"$set": {"active_op.lease_until": lease}})
    beat = asyncio.create_task(_beat())
    try:
        yield SimpleNamespace(id=op_id, kind=kind, owner=owner)
    finally:
        beat.cancel()
        await db.booking_groups.update_one({"id": gid, "active_op.id": op_id},
                                           {"$set": {"active_op": None, "updated_at": now_iso()}})


# ---------------------------------------------------------------- pembuatan

async def _auto_base(db, vehicle: dict, s_iso: str, e_iso: str) -> int:
    rules = await get_pricing_rules(db)
    op = await db.settings.find_one({"key": "operational"}, {"_id": 0})
    holidays = (op.get("value") or {}).get("holidays", []) if op else []
    quote = compute_quote(rules, vehicle_type=vehicle.get("type"), days=span_days(s_iso, e_iso),
                          when=s_iso, holidays=holidays, include_travel=True, day_rate=vehicle.get("day_rate"))
    return money(quote["total"])


def _overlap(a_s, a_e, b_s, b_e) -> bool:
    return a_s < b_e and b_s < a_e


async def _prepare_units(db, units, customer_id: str = None) -> list:
    """Validasi SEMUA unit sebelum menulis apa pun (armada, sopir, tanggal ber-zona, master rute, bentrok)."""
    from services.refs import destination_or_400, origin_or_400
    prepared = []
    for idx, u in enumerate(units):
        label = f"Unit #{idx + 1}"
        if customer_id and getattr(u, "customer_id", None) and u.customer_id != customer_id:
            raise GroupError(f"{label}: semua unit dalam satu transaksi harus milik pelanggan yang sama")
        vehicle = await db.vehicles.find_one({"id": u.vehicle_id}, {"_id": 0})
        if not vehicle:
            raise GroupError(f"{label}: armada tidak ditemukan")
        assert_vehicle_bookable(vehicle)
        driver = None
        if u.driver_id:
            driver = await db.drivers.find_one({"id": u.driver_id}, {"_id": 0})
            if not driver:
                raise GroupError(f"{label}: driver tidak ditemukan")
        s_iso = aware_iso(u.start_datetime, f"{label} mulai")
        e_iso = aware_iso(u.end_datetime, f"{label} selesai")
        s_dt, e_dt = parse_iso(s_iso), parse_iso(e_iso)
        if e_dt <= s_dt:
            raise GroupError(f"{label}: tanggal selesai harus setelah mulai")
        destination = await destination_or_400(db, u.destination, field_label=f"{label}: destinasi")
        origin = await origin_or_400(db, u.origin, field_label=f"{label}: titik jemput")
        add_ons = [a.model_dump() if hasattr(a, "model_dump") else dict(a) for a in (u.add_ons or [])]
        manual = money(u.base_price)
        tariff = manual if manual > 0 else await _auto_base(db, vehicle, s_iso, e_iso)
        prepared.append({"u": u, "vehicle": vehicle, "driver": driver, "s_iso": s_iso, "e_iso": e_iso,
                         "s_dt": s_dt, "e_dt": e_dt, "add_ons": add_ons, "tariff": tariff,
                         "addons_total": money(sum(float(a.get("amount", 0) or 0) for a in add_ons)),
                         "destination": destination, "origin": origin, "index": idx + 1})
    # Bentrok ANTAR-unit dalam grup — armada sama ATAU sopir sama dengan waktu beririsan (INV-G13).
    for i in range(len(prepared)):
        for j in range(i + 1, len(prepared)):
            a, b = prepared[i], prepared[j]
            if not _overlap(a["s_dt"], a["e_dt"], b["s_dt"], b["e_dt"]):
                continue
            if a["u"].vehicle_id == b["u"].vehicle_id:
                raise GroupError(f"Unit #{i + 1} & #{j + 1} memakai armada sama dengan waktu tumpang tindih")
            if a["u"].driver_id and a["u"].driver_id == b["u"].driver_id:
                raise GroupError(f"Unit #{i + 1} & #{j + 1} memakai sopir sama dengan waktu tumpang tindih")
    return prepared


def _price_units(prepared: list, pricing_mode: str, package_total) -> None:
    """Harga per unit (`base`, `total`) — mode per unit: tarif/manual; mode paket: `split_package`
    berbobot tarif (INV-G16: Σ package_share = package_total)."""
    from services.group_ops import split_package
    if pricing_mode == "package":
        pkg = money(package_total)
        if pkg <= 0:
            raise GroupError("Harga paket wajib diisi (lebih dari 0)")
        weights = [p["tariff"] for p in prepared]
        if any(w <= 0 for w in weights) and any(w > 0 for w in weights):
            bad = next(p for p in prepared if p["tariff"] <= 0)
            raise GroupError(f"Unit #{bad['index']} ({bad['vehicle'].get('name')}): tarif acuan tidak tersedia — "
                             "isi harga acuan unit agar paket bisa dibagi berbobot")
        order = sorted(range(len(prepared)), key=lambda i: (prepared[i]["s_iso"], prepared[i]["index"]))
        shares = split_package(pkg, weights, order)
        for p, share in zip(prepared, shares):
            p["base"], p["package_share"], p["package_weight"] = share, share, p["tariff"]
            p["total"] = share + p["addons_total"]
        return
    for p in prepared:
        if p["tariff"] <= 0:
            raise GroupError(f"Unit #{p['index']} ({p['vehicle'].get('name')}): tarif otomatis tidak tersedia — "
                             "isi harga manual")
        p["base"] = p["tariff"]
        p["total"] = money(p["base"] + p["addons_total"])


async def _check_availability(db, prepared) -> None:
    """Cek otoritatif (dipanggil DI DALAM kunci armada & sopir)."""
    for p in prepared:
        name = p["vehicle"].get("name")
        conf = await find_conflicts(db, p["u"].vehicle_id, p["s_iso"], p["e_iso"])
        if conf:
            raise GroupError(f"Unit #{p['index']} ({name}): bentrok booking aktif "
                             + ", ".join(c.get("code", c.get("id")) for c in conf))
        maint = await find_maintenance_conflicts(db, p["u"].vehicle_id, p["s_iso"], p["e_iso"])
        if maint:
            raise GroupError(f"Unit #{p['index']} ({name}): masa perawatan "
                             + ", ".join((m.get("title") or m.get("type") or "perawatan") for m in maint))
        if p["u"].driver_id:
            dconf = await find_driver_conflicts(db, p["u"].driver_id, p["s_iso"], p["e_iso"])
            if dconf:
                raise GroupError(f"Unit #{p['index']}: driver bentrok {dconf[0].get('code')}")


def _pricing_of(body) -> tuple:
    mode = (getattr(body, "pricing_mode", None) or "per_unit").strip().lower()
    if mode not in ("per_unit", "package"):
        raise GroupError("Mode harga tidak dikenal (per_unit / package)")
    return mode, (money(getattr(body, "package_total", 0)) if mode == "package" else None)


def _hash_body(body) -> str:
    payload = {"customer_id": body.customer_id, "require_dp": bool(body.require_dp), "note": body.note or "",
               "units": [u.model_dump() if hasattr(u, "model_dump") else dict(u) for u in body.units]}
    mode, pkg = _pricing_of(body)
    if mode == "package":  # kunci lama (tanpa paket) tetap menghasilkan sidik yang sama
        payload.update({"pricing_mode": mode, "package_total": pkg})
    return request_hash(payload)


async def quote_group(db, body) -> dict:
    """Pratinjau harga per unit + pembagian paket + Σ DP (tanpa menulis apa pun)."""
    from services.pricing import dp_amount_for
    n = len(body.units or [])
    if n < GROUP_MIN_UNITS or n > GROUP_MAX_UNITS:
        raise GroupError(f"Booking multi-unit berisi {GROUP_MIN_UNITS}–{GROUP_MAX_UNITS} unit (diterima {n})")
    prepared = await _prepare_units(db, body.units, body.customer_id)
    mode, pkg = _pricing_of(body)
    _price_units(prepared, mode, pkg)
    pct = await get_dp_percent(db) if body.require_dp else 0
    rounding = (await get_pricing_rules(db)).get("rounding")
    rows = [{"index": p["index"], "vehicle_id": p["u"].vehicle_id, "vehicle_name": p["vehicle"].get("name"),
             "tariff": p["tariff"], "base": p["base"], "add_ons": p["addons_total"], "total": p["total"],
             "package_share": p.get("package_share"), "dp": dp_amount_for(p["total"], pct, rounding) if pct else 0}
            for p in prepared]
    return {"pricing_mode": mode, "package_total": pkg, "dp_percent": pct, "units": rows,
            "total": sum(r["total"] for r in rows), "dp_total": sum(r["dp"] for r in rows)}


async def create_group(db, body, user) -> dict:
    """Buat grup + N booking anak (2–30), semua-atau-tidak, idempoten per `idempotency_key`."""
    from services import booking_flow as bf
    n = len(body.units or [])
    if n < GROUP_MIN_UNITS or n > GROUP_MAX_UNITS:
        raise GroupError(f"Booking multi-unit berisi {GROUP_MIN_UNITS}–{GROUP_MAX_UNITS} unit (diterima {n})")
    idem = (getattr(body, "idempotency_key", None) or "").strip() or None
    rhash = _hash_body(body)
    if idem:
        prior = await db.booking_groups.find_one({"idempotency_key": idem}, {"_id": 0})
        if prior:
            return await _replay(db, prior, rhash)
    customer = await db.customers.find_one({"id": body.customer_id}, {"_id": 0})
    if not customer:
        raise GroupError("Customer tidak ditemukan")
    mode, pkg = _pricing_of(body)
    prepared = await _prepare_units(db, body.units, body.customer_id)
    _price_units(prepared, mode, pkg)
    ts = now_iso()
    hold = {}
    require_dp = bool(body.require_dp) and (await get_dp_percent(db)) > 0  # E-35: DP 0% → langsung confirmed
    if require_dp:
        holding = await db.bookings.count_documents({"customer_id": body.customer_id, "status": "hold"})
        if holding + n > MAX_HOLD_UNITS_PER_CUSTOMER:
            raise GroupError(f"Pelanggan ini sudah menahan {holding} unit (hold). Maksimal "
                             f"{MAX_HOLD_UNITS_PER_CUSTOMER} unit hold per pelanggan — selesaikan DP grup lain dulu")
        flow = await bf.get_flow(db)
        pct = await get_dp_percent(db)
        rounding = (await get_pricing_rules(db)).get("rounding")
        base_now = datetime.now(timezone.utc)  # SATU batas hold untuk semua unit (INV-G6)
        for p in prepared:
            p["hold"] = bf.hold_fields(total=p["total"], dp_percent=pct, now=base_now,
                                       hold_hours=flow.get("approval_hold_hours") or 24, rounding=rounding)
        hold = {"dp_percent": pct, "hold_expires_at": prepared[0]["hold"]["hold_expires_at"]}
    gid = new_id("grp")
    group = {
        "id": gid, "code": await next_free_code(db, "booking_group", lambda k: f"GRP-{k:04d}", "booking_groups"),
        "customer_id": body.customer_id, "customer_name": customer.get("name"),
        "state": "creating", "finance_mode": FINANCE_GROUP, "unit_count": n,
        "kind": "multi_unit" if len({p["u"].vehicle_id for p in prepared}) == n else "multi_leg",
        "pricing_mode": mode, "package_total": pkg,
        "require_dp": require_dp, "dp_percent": hold.get("dp_percent"),
        "hold_expires_at": hold.get("hold_expires_at"), "note": body.note or "",
        "idempotency_key": idem, "request_hash": rhash, "confirmed_at": None,
        "created_event_at": None, "confirmed_event_at": None, "public_token_version": 1,
        "active_op": {"id": f"create:{gid}", "kind": "create", "owner": "create",
                      "lease_until": (datetime.now(timezone.utc) + timedelta(minutes=STUCK_MINUTES)).isoformat()},
        "created_by": (user or {}).get("id"), "created_at": ts, "updated_at": ts,
    }
    try:
        await db.booking_groups.insert_one(dict(group))
    except DuplicateKeyError:  # klik ganda paralel dgn kunci sama — yang menang sudah/akan membuat
        prior = await db.booking_groups.find_one({"idempotency_key": idem}, {"_id": 0})
        return await _replay(db, prior or {}, rhash)
    children = []
    try:
        async with AsyncExitStack() as locks:
            # Urutan kunci tetap: armada (urut id) lalu sopir (urut id) — hindari deadlock antar grup.
            for vid in sorted({p["u"].vehicle_id for p in prepared}):
                await locks.enter_async_context(vehicle_lock(db, vid))
            for did in sorted({p["u"].driver_id for p in prepared if p["u"].driver_id}):
                await locks.enter_async_context(driver_lock(db, did))
            await _check_availability(db, prepared)
            for p in prepared:
                doc = {
                    "id": new_id("bk"), "code": await next_booking_code(db),
                    "customer_id": body.customer_id, "customer_name": customer.get("name"),
                    "vehicle_id": p["u"].vehicle_id, "vehicle_name": p["vehicle"].get("name"),
                    "requested_vehicle_type": p["vehicle"].get("type"),
                    "driver_id": p["u"].driver_id, "driver_name": (p["driver"] or {}).get("name"),
                    "origin": p["origin"], "destination": p["destination"],
                    "start_datetime": p["s_iso"], "end_datetime": p["e_iso"],
                    "base_price": p["base"], "add_ons": p["add_ons"], "total_amount": p["total"],
                    "paid_amount": 0, "payment_status": "belum_bayar",
                    "status": "hold" if require_dp else "confirmed",
                    # C-17/H-16: catatan grup TIDAK disalin ke anak (satu sumber di dokumen grup).
                    "notes": "", "created_at": ts, "source": "erp_group",
                    "group_id": gid, "group_code": group["code"], "group_size": n, "group_index": p["index"],
                    "group_finance_mode": FINANCE_GROUP,
                    **({"package_share": p["package_share"], "package_weight": p["package_weight"]}
                       if mode == "package" else {}),
                    **(p.get("hold") or {}),
                }
                await db.bookings.insert_one(dict(doc))
                children.append(doc)
    except BaseException:
        # Saga: tanpa transaksi → kompensasi. Anak baru belum punya pembayaran/trip → aman dihapus.
        await db.bookings.delete_many({"group_id": gid, "paid_amount": {"$in": [0, 0.0, None]}})
        await db.booking_groups.delete_one({"id": gid, "state": "creating"})
        raise
    await db.booking_groups.update_one({"id": gid, "state": "creating"},
                                       {"$set": {"state": "active", "active_op": None, "updated_at": now_iso()}})
    group.update({"state": "active", "active_op": None})
    summary = derive_group(group, children)
    await record(db, actor=user, action="create", entity_type="booking_group", entity_id=gid,
                 summary=(f"Buat booking multi-unit {group['code']}: {n} unit ({customer.get('name')}) — "
                          f"total {rp(summary['total_amount'])}" + (f" (paket {rp(pkg)})" if pkg else "")))
    await deliver_created_event(db, group)
    return await group_detail(db, gid)


async def _replay(db, prior: dict, rhash: str) -> dict:
    if prior.get("state") == "creating" and prior.get("request_hash") != rhash:
        raise GroupError("Grup dengan kunci ini sedang dibuat — tunggu sebentar lalu muat ulang", status_code=409)
    if prior.get("request_hash") and prior["request_hash"] != rhash:
        raise GroupError("Kunci idempoten sudah dipakai untuk permintaan berbeda", status_code=409)
    if prior.get("state") == "active":
        return await group_detail(db, prior["id"])
    if prior.get("state") == "creating":
        raise GroupError("Grup ini sedang dibuat — tunggu sebentar lalu muat ulang", status_code=409)
    raise GroupError("Percobaan sebelumnya dengan kunci ini gagal — ulangi dari formulir baru", status_code=409)


async def _customer_phone(db, g: dict) -> str:
    cust = await db.customers.find_one({"id": g.get("customer_id")}, {"_id": 0, "phone": 1}) or {}
    return cust.get("phone") or ""


async def deliver_created_event(db, group: dict) -> None:
    """Satu WA per grup (K-21). Mode DP → instruksi DP Σ per unit + tautan halaman status grup (H-11);
    tanpa DP → konfirmasi. Penanda `created_event_at` (H-08): crash sesudah aktivasi → penyapu mengirim
    ulang (event ber-dedupe, jadi tak pernah ganda)."""
    from services import booking_flow as bf
    from services.group_public import status_link
    children = await _children(db, group["id"])
    if not children:
        return
    summary = derive_group(group, children)
    lead = children[0]
    phone = await _customer_phone(db, group)
    unit_label = f"{group['unit_count']} unit ({group['code']})"
    if group.get("require_dp"):
        url = await status_link(db, group)
        await emit(db, "booking.hold_created", {
            "booking_id": lead["id"], "group_id": group["id"], "code": group["code"],
            "customer_name": group.get("customer_name"), "phone": phone,
            "vehicle_name": unit_label, "total_amount": float(summary["total_amount"]),
            "dp_amount": float(summary["dp_required"]), "hold_expires_at": group.get("hold_expires_at") or "",
            "start_datetime": summary.get("start_datetime") or "", "status_url": url,
            "status_hint": (f"Unggah bukti transfer di halaman status grup: {url}" if url
                            else "Kirim bukti transfer DP dengan membalas pesan ini."),
        }, source="booking_groups", ref_type="booking_group", ref_id=group["id"],
            dedupe_key=f"booking.hold_created:group:{group['id']}")
    else:
        await bf.emit_booking_confirmed(db, lead, overrides={
            "group_id": group["id"], "code": group["code"], "customer_name": group.get("customer_name"),
            "phone": phone, "total_amount": float(summary["total_amount"]), "vehicle_name": unit_label,
            "start_datetime": summary.get("start_datetime")}, source="booking_groups",
            dedupe_key=f"booking.confirmed:group:{group['id']}")
    await db.booking_groups.update_one({"id": group["id"], "created_event_at": None},
                                       {"$set": {"created_event_at": now_iso()}})


# ---------------------------------------------------------------- turunan (satu sumber angka)

def _dp_of(b: dict) -> int:
    dp = money(b.get("dp_amount"))
    if dp <= 0 and b.get("dp_percent") is not None:
        dp = money(money(b.get("total_amount")) * float(b.get("dp_percent") or 0) / 100.0)
    return dp


def _order(children):
    return sorted(children, key=lambda b: (str(b.get("start_datetime") or ""), int(b.get("group_index") or 0)))


def derive_group(group: dict, children: list, payments: list = None) -> dict:
    """Ringkasan grup DITURUNKAN dari anak (+ titipan/PPh dari group_payments; tidak pernah disimpan, INV-G5)."""
    active = [c for c in children if c.get("status") != "cancelled"]
    counts = {}
    for c in children:
        counts[c.get("status")] = counts.get(c.get("status"), 0) + 1
    total = sum(money(c.get("total_amount")) for c in active)
    paid_active = sum(money(c.get("paid_amount")) for c in active)
    retained = sum(money(c.get("paid_amount")) for c in children if c.get("status") == "cancelled")
    holds = [c for c in active if c.get("status") == "hold"]
    dp_required = sum(_dp_of(c) for c in holds)
    dp_paid = sum(min(money(c.get("paid_amount")), _dp_of(c)) for c in holds)
    if not active:
        status = "cancelled"
    elif holds:
        status = "hold"
    elif any(c.get("status") == "ongoing" for c in active):
        status = "ongoing"
    elif all(c.get("status") == "completed" for c in active):
        status = "completed"
    else:
        status = "confirmed"
    starts = [c.get("start_datetime") for c in active if c.get("start_datetime")]
    ends = [c.get("end_datetime") for c in active if c.get("end_datetime")]
    receipts = [p for p in payments or [] if p.get("kind", "receipt") == "receipt"]
    wh = [p.get("withholding") or {} for p in receipts if not p.get("reversed_by_id")]  # L-18: dibalik = tak ada
    return {
        "status": status, "status_counts": counts, "unit_count": len(children), "active_units": len(active),
        "total_amount": total, "paid_amount": paid_active, "retained_cancelled": retained,
        "outstanding": max(total - paid_active, 0),
        "payment_status": derive_payment_status(paid_active, total),
        "dp_required": dp_required, "dp_paid": dp_paid, "dp_outstanding": max(dp_required - dp_paid, 0),
        "start_datetime": min(starts) if starts else None, "end_datetime": max(ends) if ends else None,
        "unapplied_amount": sum(money(p.get("unapplied_amount")) for p in receipts),
        "withholding_total": sum(money(w.get("amount")) for w in wh),
        "withholding_pending": sum(money(w.get("amount")) for w in wh if w.get("status") != "received"),
    }


async def _children(db, gid: str) -> list:
    return await db.bookings.find({"group_id": gid}, {"_id": 0}).sort("group_index", 1).to_list(GROUP_MAX_UNITS + 5)


async def group_or_404(db, gid: str) -> dict:
    g = await db.booking_groups.find_one({"id": gid}, {"_id": 0})
    if not g:
        raise GroupError("Grup booking tidak ditemukan", status_code=404)
    return g


def require_finance_group(g: dict) -> None:
    if g.get("finance_mode") == FINANCE_LEGACY:
        raise GroupError(f"{g.get('code')} adalah rombongan lama (per unit) — catat pembayaran, invoice, dan "
                         "pembatalan per unit dari daftar Booking", status_code=409)
    if g.get("state") != "active":
        raise GroupError("Grup belum/tidak aktif")


async def group_detail(db, gid: str) -> dict:
    g = await group_or_404(db, gid)
    kids = await _children(db, gid)
    pays = await db.group_payments.find({"group_id": gid}, {"_id": 0}).sort("created_at", -1).to_list(500)
    invs = await db.invoices.find({"group_id": gid, "scope": "group", "archived": {"$ne": True}},
                                  {"_id": 0}).sort("created_at", -1).to_list(50)
    proofs = await db.payment_proofs.find({"group_id": gid}, {"_id": 0}).sort("created_at", -1).to_list(50)
    ops = await db.group_ops.find({"group_id": gid}, {"_id": 0}).sort("created_at", -1).to_list(50)
    from services.media_lib import signed_url  # S-04: bukti transfer = URL bertanda tangan
    for p in proofs:
        p["media_url"] = await signed_url(db, p.get("media_url") or "")
    g.pop("request_hash", None)
    return safe_doc({**g, "summary": derive_group(g, kids, pays), "bookings": kids, "payments": pays,
                     "invoices": invs, "proofs": proofs, "ops": ops})


async def list_groups(db, *, q: str = "", status: str = "", limit: int = 100, skip: int = 0) -> list:
    query = {"state": "active"}
    if q:
        rx = {"$regex": re.escape(q.strip()), "$options": "i"}
        query["$or"] = [{"code": rx}, {"customer_name": rx}]
    groups = await db.booking_groups.find(query, {"_id": 0, "request_hash": 0}).sort("created_at", -1).skip(skip).to_list(limit)
    if not groups:
        return []
    ids = [g["id"] for g in groups]
    kids = await db.bookings.find({"group_id": {"$in": ids}}, {"_id": 0}).to_list(5000)
    pays = await db.group_payments.find({"group_id": {"$in": ids}, "kind": "receipt"},
                                        {"_id": 0, "group_id": 1, "kind": 1, "unapplied_amount": 1,
                                         "withholding": 1, "reversed_by_id": 1}).to_list(5000)
    by, pby = {}, {}
    for k in kids:
        by.setdefault(k["group_id"], []).append(k)
    for p in pays:
        pby.setdefault(p["group_id"], []).append(p)
    out = []
    for g in groups:
        s = derive_group(g, by.get(g["id"], []), pby.get(g["id"], []))
        if status and s["status"] != status:
            continue
        out.append({**g, "summary": s})
    return safe_doc(out)


# ---------------------------------------------------------------- pembayaran grup

def plan_allocation(amount: int, children: list, start_line: int = 1) -> tuple:
    """Alokasi deterministik (R5 §7.4): DP unit `hold` dulu, lalu sisa ke unit yang berangkat paling awal.
    Tanpa pembulatan: Σ baris + sisa == amount. Return (lines, unplaced) — sisa = calon titipan (H-04)."""
    order = [c for c in _order(children) if c.get("status") in RECEIVING]
    left = money(amount)
    dp_part = {c["id"]: 0 for c in order}  # bagian yang benar-benar menutup DP
    rest = {c["id"]: 0 for c in order}     # sisa → pelunasan (dulu ikut berlabel "DP" bila unit masih hold)
    for c in order:  # 1) DP dulu
        if c.get("status") != "hold" or left <= 0:
            continue
        cap = max(money(c.get("total_amount")) - money(c.get("paid_amount")), 0)
        need = max(_dp_of(c) - money(c.get("paid_amount")), 0)
        a = min(need, left, cap)
        dp_part[c["id"]] += a
        left -= a
    for c in order:  # 2) sisa: jatuh tempo terdekat dulu
        if left <= 0:
            break
        cap = max(money(c.get("total_amount")) - money(c.get("paid_amount")) - dp_part[c["id"]] - rest[c["id"]], 0)
        a = min(cap, left)
        rest[c["id"]] += a
        left -= a
    lines, no = [], start_line - 1
    for c in order:  # satu baris per bagian: kwitansi menulis "DP" hanya utk nominal DP, sisanya "Pelunasan"
        for amt, typ in ((dp_part[c["id"]], "dp"), (rest[c["id"]], "settlement")):
            if amt > 0:
                no += 1
                lines.append({"line_no": no, "booking_id": c["id"], "code": c.get("code"),
                              "vehicle_name": c.get("vehicle_name"), "amount": amt, "type": typ})
    return lines, left


async def preview_payment(db, gid: str, amount, paid_at=None) -> dict:
    g = await group_or_404(db, gid)
    kids = await _children(db, gid)
    lines, left = plan_allocation(money(amount), kids)
    s = derive_group(g, kids)
    return {"lines": lines, "unplaced": left, "unapplied_if_accepted": left,
            "outstanding": s["outstanding"], "dp_outstanding": s["dp_outstanding"],
            "possible_duplicates": await possible_duplicates(db, gid, money(amount), _bank_time(paid_at))}


async def possible_duplicates(db, gid: str, amount: int, paid_at: str) -> list:
    """Detektor duplikat LUNAK (NH-03/NH-16): penerimaan grup ini dengan nominal SAMA dan tanggal transfer
    (WIB) sama ATAU dicatat ≤ DUP_RECENT_MINUTES lalu — mis. dua staf mencatat transfer yang sama dengan kunci
    idempoten berbeda, atau bukti transfer diverifikasi padahal sudah dicatat manual. Hanya PERINGATAN:
    dua transfer bernominal sama di hari yang sama bisa sah (cicilan tetap), jadi tidak pernah memblokir."""
    if amount <= 0:
        return []
    recent = (datetime.now(timezone.utc) - timedelta(minutes=DUP_RECENT_MINUTES)).isoformat()
    q = {"group_id": gid, "kind": "receipt", "amount": amount,
         "$or": [{"business_date": wib_date(paid_at)}, {"recorded_at": {"$gte": recent}}]}
    rows = await db.group_payments.find(q, {"_id": 0, "id": 1, "amount": 1, "method": 1, "paid_at": 1,
                                             "business_date": 1, "recorded_at": 1, "bank_ref": 1, "proof_id": 1,
                                             "receipt_no": 1, "state": 1}).sort("created_at", -1).to_list(10)
    return safe_doc(rows)


def _withholding(body, amount: int):
    """H-05: potongan PPh 23 oleh pelanggan korporat = DATA (tidak dialokasikan ke unit, tidak masuk kas).
    Tarif tidak dihitung sistem (perlu dikonfirmasi ke konsultan); nominal diisi sesuai bukti potong."""
    w = getattr(body, "withholding", None)
    if not w:
        return None
    wd = w.model_dump() if hasattr(w, "model_dump") else dict(w)
    amt = money(wd.get("amount"))
    if amt <= 0:
        return None
    if amt > amount:
        raise GroupError("Potongan PPh 23 tidak boleh melebihi uang yang diterima")
    status = (wd.get("status") or "pending").strip().lower()
    if status not in ("pending", "received"):
        raise GroupError("Status bukti potong: pending / received")
    return {"type": "pph23", "amount": amt, "bukti_potong_no": (wd.get("bukti_potong_no") or "").strip()[:64],
            "status": status, "note": "Data saja — perlu dikonfirmasi ke konsultan pajak"}


def _bank_time(value) -> str:
    if not value:
        return now_iso()
    iso = aware_iso(value, "Tanggal transfer")
    if parse_iso(iso) > datetime.now(timezone.utc) + timedelta(minutes=5):
        raise GroupError("Tanggal transfer tidak boleh di masa depan")
    return iso


async def record_group_payment(db, gid: str, body, user, *, proof_id: str = None) -> dict:
    """Satu transfer pelanggan → baris per unit (+ titipan bila tak muat). Rencana disimpan sebelum diterapkan."""
    from services.refs import PAYMENT_METHODS, must_be_choice
    amount = money(body.amount)
    if amount <= 0:
        raise GroupError("Nominal pembayaran harus lebih dari 0")
    method = must_be_choice(body.method, PAYMENT_METHODS, field_label="Metode pembayaran", default="transfer")
    idem = (getattr(body, "idempotency_key", None) or "").strip() or None
    withholding = _withholding(body, amount)
    paid_at = _bank_time(getattr(body, "paid_at", None))
    from services.finance_controls import assert_open
    await assert_open(db, paid_at, "Tanggal transfer")
    async with group_op(db, gid, "payment"):
        g = await group_or_404(db, gid)
        require_finance_group(g)
        if idem:
            prior = await db.group_payments.find_one({"idempotency_key": idem}, {"_id": 0})
            if prior:
                if prior.get("group_id") != gid or money(prior.get("amount")) != amount:
                    raise GroupError("Kunci idempoten sudah dipakai untuk pembayaran lain", status_code=409)
                if prior.get("state") == "planned":
                    return await _apply(db, g, prior, user)
                return safe_doc(prior)
        kids = await _children(db, gid)
        lines, left = plan_allocation(amount, kids)
        dups = await possible_duplicates(db, gid, amount, paid_at)
        if left > 0 and not getattr(body, "accept_unapplied", False):
            s = derive_group(g, kids)
            raise GroupError(
                f"Pembayaran melebihi sisa tagihan grup (sisa {rp(s['outstanding'])}). Bila memang lebih bayar "
                f"atau transfer terlambat, catat kelebihan {rp(left)} sebagai titipan (accept_unapplied).")
        gp = {"id": new_id("gpy"), "group_id": gid, "group_code": g.get("code"), "kind": "receipt",
              "amount": amount, "method": method, "note": (body.note or "")[:400], "state": "planned",
              "plan": lines, "unapplied_amount": left, "titipan_refunded": 0, "titipan_refunds": [],
              "applications": [], "withholding": withholding,
              "bank_ref": (getattr(body, "bank_ref", "") or "")[:64], "proof_id": proof_id,
              "idempotency_key": idem, "recorded_by": (user or {}).get("id"),
              "paid_at": paid_at, "business_date": wib_date(paid_at), "recorded_at": now_iso(),
              "receipt_no": None, "event_at": None, "created_at": now_iso(),
              "possible_duplicate": ({"of": [d["id"] for d in dups], "at": now_iso(),
                                      "reason": f"nominal {rp(amount)} sama dengan penerimaan tanggal transfer "
                                                f"sama / dicatat ≤ {DUP_RECENT_MINUTES} menit lalu"}
                                     if dups else None)}
        try:
            await db.group_payments.insert_one(dict(gp))
        except DuplicateKeyError:
            raise GroupError("Pembayaran dengan kunci ini sedang diproses — muat ulang", status_code=409) from None
        return await _apply(db, g, gp, user)


async def _apply(db, g: dict, gp: dict, user, *, notify: bool = True) -> dict:
    """Terapkan rencana (idempoten per baris), lalu gerbang DP grup, sinkron invoice grup, satu WA."""
    from services.group_docs import sync_group_invoices
    from services.payments_core import post_group_line
    try:
        for ln in gp["plan"]:
            await post_group_line(
                db, booking_id=ln["booking_id"], amount=ln["amount"], ptype=ln["type"], method=gp["method"],
                cash_effect="in", key=f"gp:{gp['id']}:{ln['line_no']}", user=user,
                note=f"Pembayaran grup {g.get('code')} (baris {ln['line_no']})" + (f" — {gp['note']}" if gp.get("note") else ""),
                extra={"group_id": g["id"], "group_payment_id": gp["id"], "line_no": ln["line_no"],
                       "paid_at": gp.get("paid_at") or now_iso(),
                       # titipan yang baru dialokasikan: kas tetap tanggal transfer, pembayaran unit = hari dipakai
                       **({"applied_on": ln["applied_on"]} if ln.get("applied_on") else {})})
    except HTTPException as exc:
        # Status unit berubah di sela (mis. dibatalkan) → baris yang sudah masuk tetap tercatat (idempoten),
        # sisanya ditinjau ops — TIDAK menebak alokasi baru diam-diam.
        await db.group_payments.update_one({"id": gp["id"], "state": "planned"},
                                           {"$set": {"state": "needs_review", "error": str(exc.detail)[:300]}})
        raise GroupError(f"Sebagian alokasi gagal diterapkan ({exc.detail}) — pembayaran ditandai perlu ditinjau",
                         status_code=409) from None
    await db.group_payments.update_one({"id": gp["id"], "state": "planned"},
                                       {"$set": {"state": "applied", "applied_at": now_iso()}})
    confirmed = await evaluate_dp_gate(db, g, user)
    await sync_group_invoices(db, g["id"])
    fresh = await db.group_payments.find_one({"id": gp["id"]}, {"_id": 0})
    if notify and not fresh.get("audit_at"):
        await record(db, actor=user, action="create", entity_type="group_payment", entity_id=gp["id"],
                     summary=(f"Pembayaran grup {g.get('code')} {rp(gp['amount'])} → {len(gp['plan'])} unit"
                              + (f", titipan {rp(gp['unapplied_amount'])}" if money(gp.get("unapplied_amount")) else "")
                              + (f", PPh 23 {rp(gp['withholding']['amount'])}" if gp.get("withholding") else "")))
        await db.group_payments.update_one({"id": gp["id"]}, {"$set": {"audit_at": now_iso()}})
    if money(fresh.get("unapplied_amount")) > 0:
        from services.notifications import create_task
        await create_task(db, f"group-unapplied:{gp['id']}", {
            "type": "group_unapplied_funds",
            "title": f"Titipan grup {g.get('code')}: {rp(fresh['unapplied_amount'])}",
            "body": "Uang diterima melebihi tagihan unit aktif (lebih bayar / transfer terlambat). Alokasikan "
                    "ke unit atau kembalikan (refund) dari halaman grup.",
            "ref_type": "booking_group", "ref_id": g["id"], "scheduled_at": now_iso(), "target_role": "manager"})
    if (fresh.get("possible_duplicate") or {}).get("of"):
        from services.notifications import create_task
        await create_task(db, f"group-dup:{gp['id']}", {
            "type": "group_payment_duplicate",
            "title": f"Kemungkinan pembayaran ganda grup {g.get('code')}: {rp(fresh['amount'])}",
            "body": ("Nominal & tanggal transfer sama dengan penerimaan lain di grup ini. Cocokkan dengan mutasi "
                     "bank; bila memang ganda, kembalikan kelebihannya (titipan/batal unit). Tidak diblokir."),
            "ref_type": "booking_group", "ref_id": g["id"], "scheduled_at": now_iso(), "target_role": "manager"})
    if notify:
        await deliver_payment_event(db, g, fresh)
    kids = await _children(db, g["id"])
    return safe_doc({**fresh, "confirmed_units": confirmed, "summary": derive_group(g, kids)})


async def deliver_payment_event(db, g: dict, gp: dict) -> None:
    """Satu WA `payment.recorded` per penerimaan grup + penanda `event_at` (H-08)."""
    if gp.get("kind") != "receipt" or gp.get("state") != "applied" or gp.get("event_at"):
        return
    kids = await _children(db, g["id"])
    s = derive_group(g, kids)
    titip = money(gp.get("unapplied_amount"))
    await emit(db, "payment.recorded", {
        "payment_id": gp["id"], "booking_id": kids[0]["id"] if kids else None, "group_id": g["id"],
        "code": g.get("code"), "customer_name": g.get("customer_name"), "phone": await _customer_phone(db, g),
        "amount": float(gp["amount"]), "type": "group", "type_label": f"pembayaran {s['active_units']} unit",
        "outstanding": float(s["outstanding"]),
        "outstanding_note": ("Pembayaran Anda sudah lunas." if s["outstanding"] <= 0 else
                             f"Sisa tagihan {rp(s['outstanding'])}.")
        + (f" Kelebihan {rp(titip)} kami catat sebagai titipan." if titip else ""),
    }, source="booking_groups", ref_type="booking_group", ref_id=g["id"],
        dedupe_key=f"payment.recorded:group:{gp['id']}")
    await db.group_payments.update_one({"id": gp["id"], "event_at": None}, {"$set": {"event_at": now_iso()}})


async def evaluate_dp_gate(db, g: dict, user=None) -> int:
    """Gerbang DP GRUP: semua anak `hold` dikonfirmasi SERENTAK saat setiap DP unit terpenuhi (R5-02)."""
    kids = await _children(db, g["id"])
    holds = [k for k in kids if k.get("status") == "hold"]
    if not holds or any(money(k.get("paid_amount")) < _dp_of(k) for k in holds):
        return 0
    ts, n = now_iso(), 0
    for k in holds:
        res = await db.bookings.update_one({"id": k["id"], "group_id": g["id"], "status": "hold"},
                                           {"$set": {"status": "confirmed", "dp_met_at": ts}})
        n += res.modified_count
    if n:
        await db.booking_groups.update_one({"id": g["id"], "confirmed_at": None}, {"$set": {"confirmed_at": ts}})
        await record(db, actor=user or {}, action="update", entity_type="booking_group", entity_id=g["id"],
                     summary=f"DP grup {g.get('code')} terpenuhi → {n} unit dikonfirmasi serentak")
        await deliver_confirmed_event(db, g)
    return n


async def deliver_confirmed_event(db, g: dict) -> None:
    from services import booking_flow as bf
    kids = await _children(db, g["id"])
    if not kids:
        return
    s = derive_group(g, kids)
    await bf.emit_booking_confirmed(db, kids[0], overrides={
        "group_id": g["id"], "code": g.get("code"), "customer_name": g.get("customer_name"),
        "phone": await _customer_phone(db, g), "total_amount": float(s["total_amount"]),
        "paid_amount": float(s["paid_amount"]), "vehicle_name": f"{s['active_units']} unit ({g.get('code')})",
        "start_datetime": s["start_datetime"]}, source="booking_groups",
        dedupe_key=f"booking.confirmed:group:{g['id']}")
    await db.booking_groups.update_one({"id": g["id"], "confirmed_event_at": None},
                                       {"$set": {"confirmed_event_at": now_iso()}})


# ---------------------------------------------------------------- titipan (H-04)

async def _receipt_or_404(db, gid: str, gpid: str) -> dict:
    gp = await db.group_payments.find_one({"id": gpid, "group_id": gid, "kind": "receipt"}, {"_id": 0})
    if not gp:
        raise GroupError("Penerimaan grup tidak ditemukan", status_code=404)
    return gp


async def change_receipt_date(db, gp_id: str, value, reason: str, user) -> dict:
    """KU-03: luruskan tanggal transfer satu penerimaan grup beserta semua baris unitnya (satu transfer = satu tanggal)."""
    from services.finance_controls import assert_open, transaction_date
    first = await db.group_payments.find_one({"id": gp_id, "kind": "receipt"}, {"_id": 0, "group_id": 1})
    if not first:
        raise GroupError("Pembayaran tidak ditemukan", status_code=404)
    async with group_op(db, first["group_id"], "payment_date"):
        gp = await _receipt_or_404(db, first["group_id"], gp_id)
        if gp.get("reversed_by_id"):
            raise GroupError("Penerimaan ini sudah dibalik — tanggalnya tidak bisa diubah", status_code=409)
        if gp.get("state") != "applied":
            raise GroupError("Penerimaan ini belum selesai diterapkan — muat ulang", status_code=409)
        await assert_open(db, gp.get("paid_at"), "Tanggal transfer lama")
        new = await transaction_date(db, value, "Tanggal transfer")
        await db.group_payments.update_one({"id": gp_id}, {"$set": {"paid_at": new, "business_date": wib_date(new)}})
        await db.payments.update_many({"group_payment_id": gp_id, "type": {"$nin": ["refund", "reversal"]}}, {"$set": {"paid_at": new}})
        await record(db, actor=user, action="update", entity_type="group_payment", entity_id=gp_id,
                     before={"paid_at": gp.get("paid_at")}, after={"paid_at": new},
                     summary=f"Ubah tanggal bayar grup {gp.get('group_code')} {wib_date(gp.get('paid_at'))} → {wib_date(new)}: {reason.strip()[:160]}")
        return safe_doc({**gp, "paid_at": new, "business_date": wib_date(new)})


async def apply_unapplied(db, gid: str, body, user) -> dict:
    """Alokasikan titipan ke unit (DP dulu, lalu yang berangkat paling awal). Baris baru ditambahkan ke rencana
    penerimaan asal dengan tanggal kas asal (paid_at) — kas bulan penerimaan tidak berubah."""
    key = (getattr(body, "idempotency_key", None) or "").strip() or new_id("apl")
    async with group_op(db, gid, "apply_unapplied"):
        g = await group_or_404(db, gid)
        require_finance_group(g)
        gp = await _receipt_or_404(db, gid, body.group_payment_id)
        if any(a.get("key") == key for a in gp.get("applications") or []):
            return await group_detail(db, gid)
        if gp.get("reversed_by_id"):
            raise GroupError("Penerimaan ini sudah dibalik (salah catat)", status_code=409)
        if gp.get("state") != "applied":
            raise GroupError("Penerimaan ini belum selesai diterapkan — muat ulang", status_code=409)
        avail = money(gp.get("unapplied_amount"))
        want = money(body.amount) if getattr(body, "amount", None) else avail
        if want <= 0 or want > avail:
            raise GroupError(f"Nominal alokasi harus 1–{rp(avail)} (titipan tersedia)")
        kids = await _children(db, gid)
        lines, left = plan_allocation(want, kids, start_line=len(gp.get("plan") or []) + 1)
        lines = [{**ln, "applied_on": now_iso()} for ln in lines]
        used = want - left
        if used <= 0:
            raise GroupError("Tidak ada sisa tagihan unit aktif — titipan hanya bisa dikembalikan (refund)")
        res = await db.group_payments.update_one(
            {"id": gp["id"], "state": "applied", "unapplied_amount": avail, "applications.key": {"$ne": key}},
            {"$inc": {"unapplied_amount": -used}, "$push": {"plan": {"$each": lines},
                                                            "applications": {"key": key, "amount": used, "at": now_iso(),
                                                                             "by": (user or {}).get("id")}},
             "$set": {"state": "planned"}})
        if not res.modified_count:
            raise GroupError("Titipan baru saja berubah — muat ulang", status_code=409)
        gp = await db.group_payments.find_one({"id": gp["id"]}, {"_id": 0})
        await _apply(db, g, gp, user, notify=False)
        await record(db, actor=user, action="update", entity_type="group_payment", entity_id=gp["id"],
                     summary=f"Alokasikan titipan grup {g.get('code')} {rp(used)} → {len(lines)} unit")
    return await group_detail(db, gid)


async def refund_unapplied(db, gid: str, body, user) -> dict:
    """Kembalikan titipan (kas keluar). Dokumen refund ditulis DULU (planned), lalu titipan penerimaan asal
    dikurangi dengan CAS ber-penanda (idempoten), lalu refund `applied` — crash di mana pun bisa dilanjutkan."""
    from services.refs import PAYMENT_METHODS, must_be_choice
    key = (getattr(body, "idempotency_key", None) or "").strip() or None
    method = must_be_choice(getattr(body, "method", None), PAYMENT_METHODS, field_label="Metode pengembalian",
                            default="transfer")
    async with group_op(db, gid, "refund_unapplied"):
        g = await group_or_404(db, gid)
        require_finance_group(g)
        if key:
            prior = await db.group_payments.find_one({"idempotency_key": key}, {"_id": 0})
            if prior:
                if prior.get("group_id") != gid or prior.get("kind") != "refund":
                    raise GroupError("Kunci idempoten sudah dipakai untuk transaksi lain", status_code=409)
                await _finish_titipan_refund(db, prior)
                return await group_detail(db, gid)
        gp = await _receipt_or_404(db, gid, body.group_payment_id)
        if gp.get("reversed_by_id") or await db.group_payments.find_one({"kind": "reversal", "reverses_id": gp["id"]}, {"_id": 1}):
            raise GroupError("Penerimaan ini sudah dibalik (salah catat)", status_code=409)
        # S-11 (sama dgn refund booking & kredit pelanggan): yang mengembalikan titipan ≠ yang mencatat
        # penerimaannya — dulu jalur grup tanpa pemisahan tugas (ops bisa mencatat lebih bayar lalu
        # mengembalikannya sendiri).
        from services.finance_controls import assert_segregation
        await assert_segregation(db, user, gp.get("recorded_by"), "pengembalian titipan grup")
        avail = money(gp.get("unapplied_amount"))
        amount = money(body.amount) if getattr(body, "amount", None) else avail
        if amount <= 0 or amount > avail:
            raise GroupError(f"Nominal pengembalian harus 1–{rp(avail)} (titipan tersedia)")
        ts = now_iso()
        ref = {"id": new_id("gpy"), "group_id": gid, "group_code": g.get("code"), "kind": "refund",
               "source": "titipan", "source_id": gp["id"], "amount": -amount, "method": method,
               "note": (getattr(body, "note", "") or "")[:400], "state": "planned", "plan": [],
               # L-19 (sama dgn refund batal): ini KEPUTUSAN pengembalian — titipan langsung berkurang, tetapi kas
               # keluar baru saat ditandai ditransfer + bukti di menu Refund (pentransfer ≠ pemutus, S-11).
               "refund_status": "pending",
               "idempotency_key": key, "recorded_by": (user or {}).get("id"), "paid_at": ts,
               "business_date": wib_date(ts), "recorded_at": ts, "created_at": ts, "event_at": ts}
        try:
            await db.group_payments.insert_one(dict(ref))
        except DuplicateKeyError:
            raise GroupError("Pengembalian dengan kunci ini sedang diproses — muat ulang", status_code=409) from None
        await _finish_titipan_refund(db, ref)
        await record(db, actor=user, action="refund", entity_type="group_payment", entity_id=ref["id"],
                     summary=f"Kembalikan titipan grup {g.get('code')} {rp(amount)} ({method})")
    return await group_detail(db, gid)


async def mark_titipan_refund_paid(db, refund_id: str, patch: dict):
    """L-19: pengembalian titipan yang diputuskan (`refund_status=pending`) → DITRANSFER (+bukti). Dipanggil dari
    POST /finance/refunds/{id}/pay (antrean refund bersama); CAS pada `pending` (dua klik = satu transfer)."""
    return await db.group_payments.update_one(
        {"id": refund_id, "kind": "refund", "source": "titipan", "refund_status": "pending"}, {"$set": patch})


async def _finish_titipan_refund(db, ref: dict) -> None:
    if ref.get("state") == "applied":
        return
    amount = -money(ref.get("amount"))
    done = await db.group_payments.find_one({"id": ref["source_id"], "titipan_refunds": ref["id"]}, {"_id": 1})
    if not done:
        res = await db.group_payments.update_one(
            {"id": ref["source_id"], "unapplied_amount": {"$gte": amount}, "titipan_refunds": {"$ne": ref["id"]}},
            {"$inc": {"unapplied_amount": -amount, "titipan_refunded": amount}, "$push": {"titipan_refunds": ref["id"]}})
        if not res.modified_count:
            await db.group_payments.update_one({"id": ref["id"], "state": "planned"}, {"$set": {
                "state": "needs_review", "error": "Titipan sumber tidak cukup"}})
            raise GroupError("Titipan sudah berubah — pengembalian ditandai perlu ditinjau", status_code=409)
    await db.group_payments.update_one({"id": ref["id"], "state": "planned"},
                                       {"$set": {"state": "applied", "applied_at": now_iso()}})


# ---------------------------------------------------------------- pembalik salah catat (L-18 sisa / NH-16)

async def reverse_group_payment(db, gid: str, gpid: str, body, user) -> dict:
    """Pembalik PENERIMAAN grup yang salah catat (owner, alasan wajib): `group_payments{kind=reversal,
    reverses_id}` dengan baris NEGATIF persis per unit (berpasangan dengan baris asal, termasuk titipan yang
    sudah dialokasikan kemudian) + titipan tersisa dibalik. Tanpa hapus/ubah baris lama; kwitansi lama
    ditandai batal. Rencana disimpan dulu (planned) → baris idempoten (`gp:{rev}:{n}`) → titipan (CAS
    ber-penanda) → applied; operasi terputus dilanjutkan klik ulang / penyapu.
    Ditolak bila uang penerimaan itu sudah bergerak (titipan dikembalikan, unit dibatalkan/terbayar kurang)."""
    reason = (getattr(body, "reason", "") or "").strip()
    if len(reason) < 3:
        raise GroupError("Alasan pembalik wajib diisi")
    async with group_op(db, gid, "reverse"):
        g = await group_or_404(db, gid)
        require_finance_group(g)
        gp = await _receipt_or_404(db, gid, gpid)
        prior = await db.group_payments.find_one({"kind": "reversal", "reverses_id": gpid}, {"_id": 0})
        if prior:  # klik ulang / lanjutan setelah crash
            await _finish_group_reversal(db, g, prior, user)
            return await group_detail(db, gid)
        if gp.get("state") != "applied":
            raise GroupError("Penerimaan ini belum selesai diterapkan — muat ulang", status_code=409)
        if money(gp.get("titipan_refunded")) > 0:
            raise GroupError("Sebagian titipan penerimaan ini sudah dikembalikan — pembalik otomatis ditolak "
                             "(koreksi manual oleh owner)", status_code=409)
        kids = {k["id"]: k for k in await _children(db, gid)}
        need = {}
        for ln in gp.get("plan") or []:
            need[ln["booking_id"]] = need.get(ln["booking_id"], 0) + money(ln.get("amount"))
        for bid, amt in need.items():
            k = kids.get(bid) or {}
            if k.get("status") == "cancelled":
                raise GroupError(f"Unit {k.get('code') or bid} sudah dibatalkan — uangnya sudah diproses denda/realokasi; "
                                 "pembalik otomatis ditolak", status_code=409)
            if money(k.get("paid_amount")) < amt:
                raise GroupError(f"Terbayar unit {k.get('code') or bid} kurang dari alokasi penerimaan ini — "
                                 "uangnya sudah dipindah/dikembalikan", status_code=409)
        ts = now_iso()
        lines = [{"line_no": i + 1, "booking_id": ln["booking_id"], "code": ln.get("code"), "amount": -money(ln.get("amount")),
                  "type": "reversal", "reverses_line": ln.get("line_no")} for i, ln in enumerate(gp.get("plan") or [])]
        rev = {"id": new_id("gpy"), "group_id": gid, "group_code": g.get("code"), "kind": "reversal",
               "reverses_id": gpid, "amount": -money(gp.get("amount")), "method": gp.get("method"),
               "note": f"Pembalik penerimaan {rp(gp.get('amount'))}: {reason}"[:400], "reason": reason[:300],
               "state": "planned", "plan": lines, "titipan_reversed": money(gp.get("unapplied_amount")),
               "idempotency_key": None, "recorded_by": (user or {}).get("id"), "paid_at": ts,
               "business_date": wib_date(ts), "recorded_at": ts, "created_at": ts, "event_at": ts}
        try:
            await db.group_payments.insert_one(dict(rev))
        except DuplicateKeyError:
            raise GroupError("Penerimaan ini sedang/sudah dibalik — muat ulang", status_code=409) from None
        await _finish_group_reversal(db, g, rev, user)
        await record(db, actor=user, action="reverse", entity_type="group_payment", entity_id=gpid,
                     summary=f"Balik penerimaan grup {g.get('code')} {rp(gp.get('amount'))} ({len(lines)} baris unit"
                             + (f", titipan {rp(rev['titipan_reversed'])}" if rev["titipan_reversed"] else "")
                             + f"): {reason[:80]}")
    return await group_detail(db, gid)


async def _finish_group_reversal(db, g: dict, rev: dict, user) -> None:
    from services.group_docs import sync_group_invoices
    from services.payments_core import post_group_line
    if rev.get("state") == "applied":
        return
    for ln in rev.get("plan") or []:
        await post_group_line(
            db, booking_id=ln["booking_id"], amount=ln["amount"], ptype="reversal", method=rev.get("method") or "transfer",
            cash_effect="in", key=f"gp:{rev['id']}:{ln['line_no']}", user=user,
            note=f"Pembalik baris {ln.get('reverses_line')} penerimaan grup {g.get('code')}: {rev.get('reason') or ''}",
            extra={"group_id": g["id"], "group_payment_id": rev["id"], "line_no": ln["line_no"],
                   "reverses_group_payment": rev["reverses_id"], "paid_at": rev.get("paid_at") or now_iso()})
    tit = money(rev.get("titipan_reversed"))
    if tit and not await db.group_payments.find_one({"id": rev["reverses_id"], "titipan_reversals": rev["id"]}, {"_id": 1}):
        res = await db.group_payments.update_one(
            {"id": rev["reverses_id"], "unapplied_amount": {"$gte": tit}, "titipan_reversals": {"$ne": rev["id"]}},
            {"$inc": {"unapplied_amount": -tit, "titipan_reversed": tit}, "$push": {"titipan_reversals": rev["id"]}})
        if not res.modified_count:
            await db.group_payments.update_one({"id": rev["id"], "state": "planned"}, {"$set": {
                "state": "needs_review", "error": "Titipan penerimaan asal sudah berubah"}})
            raise GroupError("Titipan penerimaan asal sudah berubah — pembalik ditandai perlu ditinjau", status_code=409)
    src = await db.group_payments.find_one({"id": rev["reverses_id"]}, {"_id": 0}) or {}
    mark = {"reversed_by_id": rev["id"], "reversed_at": rev.get("created_at"), "reversal_reason": rev.get("reason")}
    if src.get("receipt_no"):  # kwitansi lama ditandai batal dengan alasan (nomor tetap tersimpan)
        mark.update({"receipt_voided_at": now_iso(), "receipt_void_reason": f"Pembalik salah catat: {rev.get('reason') or ''}"[:240]})
    await db.group_payments.update_one({"id": rev["reverses_id"], "reversed_by_id": None}, {"$set": mark})
    await db.group_payments.update_one({"id": rev["id"], "state": "planned"},
                                       {"$set": {"state": "applied", "applied_at": now_iso()}})
    await sync_group_invoices(db, g["id"], keep_paid=False)  # uangnya memang tidak pernah ada
    # Invoice yang terbuka lagi karena pembalik tetapi sudah BASI (unit batal/jadwal ulang/penyesuaian sesudah
    # terbit) di-void & diterbitkan ulang utk sisa tagihan unit aktif — dulu invoice lama hidup lagi dgn unit
    # batal & tanggal lama di PDF-nya (siap dikirim WA ke pelanggan). Uji E2E UI 2026-12-20.
    from services.group_docs import void_group_invoices
    await void_group_invoices(db, g, f"Pembalik penerimaan: {rev.get('reason') or ''}"[:200], user=user,
                              only_stale=True)
    from services.payments_core import alert_dp_short_after_reversal
    kids = [{**k, "dp_amount": _dp_of(k)} for k in await _children(db, g["id"])]
    await alert_dp_short_after_reversal(db, kids, ref_type="booking_group", ref_id=g["id"], label=f"grup {g.get('code')}")


async def update_withholding(db, gid: str, gpid: str, body, user) -> dict:
    """Perbarui data PPh 23 (mis. bukti potong diterima). Data saja — tidak menggerakkan alokasi/kas."""
    async with group_op(db, gid, "withholding"):
        g = await group_or_404(db, gid)
        require_finance_group(g)
        gp = await _receipt_or_404(db, gid, gpid)
        wh = _withholding(body, money(gp.get("amount")))
        await db.group_payments.update_one({"id": gpid}, {"$set": {"withholding": wh}})
        await record(db, actor=user, action="update", entity_type="group_payment", entity_id=gpid,
                     summary=(f"PPh 23 penerimaan grup {g.get('code')}: "
                              + (f"{rp(wh['amount'])} ({wh['status']}, bukti {wh['bukti_potong_no'] or '-'})"
                                 if wh else "dihapus")))
    return await group_detail(db, gid)


# ---------------------------------------------------------------- batal seluruh grup (tanpa uang)

async def has_money(db, gid: str) -> bool:
    if await db.bookings.find_one({"group_id": gid, "paid_amount": {"$gt": 0}}, {"_id": 1}):
        return True
    return bool(await db.group_payments.find_one({"group_id": gid, "kind": "receipt",
                                                  "unapplied_amount": {"$gt": 0}}, {"_id": 1}))


async def pending_group_proof(db, gid: str):
    return await db.payment_proofs.find_one({"group_id": gid, "status": "pending"}, {"_id": 0, "id": 1})


async def cancel_group(db, gid: str, reason: str, user) -> dict:
    """Batalkan SEMUA unit yang belum berjalan — hanya bila belum ada uang masuk. Grup yang sudah dibayar
    dibatalkan lewat `cancel-units` (pratinjau denda → realokasi → refund; services/group_ops)."""
    from services.booking_cancel import apply_cancel_effects
    from services.ops_integrity import cancel_fields  # L-68: bentuk pembatalan seragam
    from services.trips import release_booking_resources
    async with group_op(db, gid, "cancel"):
        g = await group_or_404(db, gid)
        require_finance_group(g)
        kids = await _children(db, gid)
        live = [k for k in kids if k.get("status") not in ("cancelled", "completed")]
        if any(k.get("status") == "ongoing" for k in live):
            raise GroupError("Ada unit yang sedang berjalan — selesaikan dulu, lalu batalkan unit lain")
        if await has_money(db, gid):
            raise GroupError("Grup sudah menerima pembayaran — gunakan Batalkan unit (pratinjau denda/realokasi/"
                             "refund) agar uangnya tercatat")
        if await pending_group_proof(db, gid):
            raise GroupError("Ada bukti transfer grup yang menunggu verifikasi — verifikasi atau tolak dulu")
        n, ts = 0, now_iso()
        for k in live:
            won = await db.bookings.find_one_and_update(
                {"id": k["id"], "status": {"$in": ["pending", "hold", "confirmed"]},
                 "paid_amount": {"$in": [0, 0.0, None]}},
                {"$set": cancel_fields("group", reason or f"Grup {g.get('code')} dibatalkan", user=user, ts=ts)})
            if won:
                n += 1
                await release_booking_resources(db, k)
                await apply_cancel_effects(db, k, ts=ts, reason=f"Grup {g.get('code')} dibatalkan")
        from services.group_docs import void_group_invoices
        await void_group_invoices(db, g, f"Grup {g.get('code')} dibatalkan", reissue=False)
        await record(db, actor=user, action="cancel", entity_type="booking_group", entity_id=gid,
                     summary=f"Batalkan grup {g.get('code')}: {n} unit" + (f" — {reason[:120]}" if reason else ""))
        if n:
            await emit(db, "booking.cancelled", {
                "booking_id": kids[0]["id"], "group_id": gid, "code": g.get("code"),
                "customer_name": g.get("customer_name"), "phone": await _customer_phone(db, g),
                "destination": kids[0].get("destination") or "tujuan Anda",
                "start_datetime": kids[0].get("start_datetime"),
                "cancellation_reason": reason or "", "vehicle_name": f"{n} unit ({g.get('code')})",
            }, source="booking_groups", ref_type="booking_group", ref_id=gid,
                dedupe_key=f"booking.cancelled:group:{gid}")
    return await group_detail(db, gid)


# ---------------------------------------------------------------- perpanjang batas hold grup

async def extend_hold(db, gid: str, body, user) -> dict:
    """Perpanjang batas hold SEMUA unit `hold` grup SERENTAK (INV-G6: satu batas untuk semua anak) di bawah
    `active_op` (penyapu hold memegang kunci yang sama → tak bisa membatalkan di tengah perpanjangan).
    Tulis: anak (CAS status hold) lalu grup (CAS nilai lama) + riwayat `hold_extensions`; kunci idempoten →
    klik ganda = satu perpanjangan; satu WA `booking.hold_extended` per perpanjangan."""
    key = (getattr(body, "idempotency_key", None) or "").strip() or None
    reason = (getattr(body, "reason", "") or "").strip()[:200]
    async with group_op(db, gid, "extend_hold"):
        g = await group_or_404(db, gid)
        require_finance_group(g)
        if key and any(x.get("key") == key for x in g.get("hold_extensions") or []):
            return await group_detail(db, gid)
        kids = await _children(db, gid)
        holds = [k for k in kids if k.get("status") == "hold"]
        if not holds:
            raise GroupError("Tidak ada unit hold — batas DP hanya bisa diperpanjang selama grup menunggu DP")
        now = datetime.now(timezone.utc)
        old_iso = g.get("hold_expires_at")
        old = parse_iso(old_iso)
        if getattr(body, "hold_expires_at", None):
            new = parse_iso(aware_iso(body.hold_expires_at, "Batas hold baru"))
        else:
            hours = int(getattr(body, "hours", None) or 24)
            if not 1 <= hours <= MAX_HOLD_EXTEND_HOURS:
                raise GroupError(f"Perpanjangan 1–{MAX_HOLD_EXTEND_HOURS} jam")
            new = max(old or now, now) + timedelta(hours=hours)
        if new <= now:
            raise GroupError("Batas hold baru harus di masa depan")
        if old and new <= old:
            raise GroupError("Batas hold baru harus setelah batas sekarang — gunakan Batalkan unit untuk mempercepat")
        if new > now + timedelta(hours=MAX_HOLD_EXTEND_HOURS):
            raise GroupError(f"Batas hold maksimal {MAX_HOLD_EXTEND_HOURS} jam dari sekarang")
        starts = [parse_iso(k.get("start_datetime")) for k in holds if parse_iso(k.get("start_datetime"))]
        if starts and new >= min(starts):
            first = min(holds, key=lambda k: str(k.get("start_datetime") or ""))
            raise GroupError(f"Batas hold tidak boleh melewati jadwal berangkat unit pertama ({first.get('code')})")
        new_iso, ts = new.isoformat(), now_iso()
        for k in holds:  # anak dulu: crash di sela → klik ulang (kunci sama) menghitung nilai yang sama
            await db.bookings.update_one({"id": k["id"], "group_id": gid, "status": "hold"},
                                         {"$set": {"hold_expires_at": new_iso, "hold_extended_at": ts}})
        res = await db.booking_groups.update_one(
            {"id": gid, "hold_expires_at": old_iso},
            {"$set": {"hold_expires_at": new_iso, "updated_at": ts},
             "$push": {"hold_extensions": {"key": key or new_id("hex"), "from": old_iso, "to": new_iso, "at": ts,
                                           "by": (user or {}).get("id"), "by_name": (user or {}).get("name"),
                                           "reason": reason}}})
        if not res.modified_count:
            raise GroupError("Batas hold grup baru saja berubah — muat ulang", status_code=409)
        # Alarm "DP kurang & batas lewat" (expire_hold) sudah ditindaklanjuti → tutup & bebaskan kunci dedupe-nya
        # agar batas BARU yang lewat lagi tetap memicu alarm (dulu kunci permanen per grup).
        await db.notification_tasks.update_many(
            {"dedupe_key": f"hold-partial-dp-group:{gid}"},
            {"$set": {"status": "dismissed", "dedupe_key": f"hold-partial-dp-group:{gid}:diperpanjang:{ts}"}})
        await record(db, actor=user, action="update", entity_type="booking_group", entity_id=gid,
                     summary=(f"Perpanjang hold grup {g.get('code')} ({len(holds)} unit): "
                              f"{old_iso or '-'} → {new_iso}" + (f" — {reason}" if reason else "")))
        await _event_hold_extended(db, {**g, "hold_expires_at": new_iso}, kids)
    return await group_detail(db, gid)


async def _event_hold_extended(db, g: dict, kids: list) -> None:
    from services.group_public import status_link
    s = derive_group(g, kids)
    url = await status_link(db, g)
    await emit(db, "booking.hold_extended", {
        "booking_id": kids[0]["id"], "group_id": g["id"], "code": g.get("code"),
        "customer_name": g.get("customer_name"), "phone": await _customer_phone(db, g),
        "vehicle_name": f"{s['active_units']} unit ({g.get('code')})", "hold_expires_at": g["hold_expires_at"],
        "dp_amount": float(s["dp_outstanding"]), "start_datetime": s.get("start_datetime") or "",
        "status_hint": (f"Unggah bukti transfer di halaman status grup: {url}" if url
                        else "Kirim bukti transfer DP dengan membalas pesan ini."),
    }, source="booking_groups", ref_type="booking_group", ref_id=g["id"],
        dedupe_key=f"booking.hold_extended:group:{g['id']}:{g['hold_expires_at']}")


async def link_quotation(db, gid: str, quotation_id: str) -> None:
    """L-66: tautan grup ← penawaran asal. Satu-satunya penulis `booking_groups.quotation_id` (INV-GROUP-01:
    koleksi grup hanya ditulis modul grup — dulu routers/quotations.py menulis langsung)."""
    await db.booking_groups.update_one({"id": gid}, {"$set": {"quotation_id": quotation_id}})


# ---------------------------------------------------------------- hold grup lewat batas (penyapu)

async def expire_hold(db, gid: str) -> int:
    """Hold grup lewat batas (dipanggil penyapu notifications.scan). Ada uang/titipan/bukti tertunda/operasi
    berjalan → TIDAK dibatalkan, ops diberi alarm (K-01a). Tanpa uang → semua unit hold batal, satu WA."""
    from services.booking_cancel import apply_cancel_effects
    from services.notifications import _upsert
    from services.trips import release_booking_resources
    g = await db.booking_groups.find_one({"id": gid}, {"_id": 0})
    if not g or g.get("finance_mode") == FINANCE_LEGACY:
        return 0
    try:
        async with group_op(db, gid, "expire", wait=0):
            kids = await _children(db, gid)
            holds = [k for k in kids if k.get("status") == "hold"]
            if not holds:
                return 0
            money_in = await has_money(db, gid)
            proof = await pending_group_proof(db, gid)
            planned = await db.group_payments.find_one({"group_id": gid, "state": "planned"}, {"_id": 1})
            if money_in or proof or planned:
                why = ("bukti transfer grup menunggu verifikasi" if proof else
                       "sebagian DP grup sudah masuk" if money_in else "pembayaran grup sedang diterapkan")
                return await _upsert(db, f"hold-partial-dp-group:{gid}", {
                    "type": "booking_hold_partial_dp",
                    "title": f"DP grup kurang & batas hold lewat: {g.get('code')}",
                    "body": (f"{g.get('customer_name')} — {why}. Grup TIDAK dibatalkan otomatis: tagih sisa DP, "
                             "verifikasi bukti, atau batalkan unit dengan pratinjau denda/refund di halaman grup."),
                    "ref_type": "booking_group", "ref_id": gid, "booking_id": holds[0]["id"],
                    "scheduled_at": now_iso(), "target_role": "manager"})
            ts, n = now_iso(), 0
            for bk in holds:
                won = await db.bookings.find_one_and_update(
                    {"id": bk["id"], "status": "hold", "paid_amount": {"$in": [0, 0.0, None]}},
                    {"$set": {"status": "cancelled", "hold_expired_at": ts}})
                if not won:
                    continue
                n += 1
                await release_booking_resources(db, bk)
                await apply_cancel_effects(db, bk, reason="Hold DP kedaluwarsa")
            if not n:
                return 0
            from services.group_docs import void_group_invoices
            await void_group_invoices(db, g, "Hold DP grup kedaluwarsa", reissue=False)
            created = await _upsert(db, f"hold-expired:group:{gid}", {
                "type": "booking_hold_expired", "title": f"Hold kedaluwarsa: {g.get('code')}",
                "body": f"{g.get('customer_name')} — DP tak masuk sebelum batas waktu; semua unit grup dibatalkan.",
                "ref_type": "booking", "ref_id": holds[0]["id"], "booking_id": holds[0]["id"],
                "scheduled_at": ts, "target_role": "manager"})
            await emit(db, "booking.hold_expired", {
                "booking_id": holds[0]["id"], "group_id": gid, "code": g.get("code"),
                "customer_name": g.get("customer_name"), "phone": await _customer_phone(db, g),
                "vehicle_name": f"{n} unit ({g.get('code')})",
            }, source="scheduler", ref_type="booking", ref_id=holds[0]["id"],
                dedupe_key=f"evt-hold-expired:group:{gid}")
            return created
    except GroupError:
        return 0  # operasi grup lain sedang berjalan → putaran penyapu berikutnya


# ---------------------------------------------------------------- ketersediaan (matriks armada)

async def availability_matrix(db, start: str, end: str) -> dict:
    """Semua armada aktif untuk satu periode: tersedia/bentrok/perawatan + estimasi tarif & DP."""
    from services.availability import BLOCKED_VEHICLE_STATUSES
    from services.pricing import dp_amount_for
    s_iso, e_iso = aware_iso(start, "Mulai"), aware_iso(end, "Selesai")
    if parse_iso(e_iso) <= parse_iso(s_iso):
        raise GroupError("Periode tidak valid (selesai harus setelah mulai)")
    pct = await get_dp_percent(db)
    rounding = (await get_pricing_rules(db)).get("rounding")
    vehicles = await db.vehicles.find({}, {"_id": 0}).sort("name", 1).to_list(500)
    rows = []
    for v in vehicles:
        if str(v.get("status") or "").lower() in BLOCKED_VEHICLE_STATUSES:
            continue
        conf = await find_conflicts(db, v["id"], s_iso, e_iso)
        maint = await find_maintenance_conflicts(db, v["id"], s_iso, e_iso)
        est = await _auto_base(db, v, s_iso, e_iso)
        rows.append({"vehicle_id": v["id"], "name": v.get("name"), "plate_number": v.get("plate_number"),
                     "type": v.get("type"), "capacity": v.get("capacity") or v.get("seats"),
                     "ownership": v.get("ownership"),
                     "available": not conf and not maint,
                     "conflicts": [c.get("code") for c in conf],
                     "maintenance": [(m.get("title") or m.get("type") or "perawatan") for m in maint],
                     "est_price": est, "est_dp": dp_amount_for(est, pct, rounding) if est else 0})
    return {"start": s_iso, "end": e_iso, "days": span_days(s_iso, e_iso), "dp_percent": pct, "vehicles": rows}


# ---------------------------------------------------------------- WA per grup (H-12)

DAMPED_EVENTS = ("payment.recorded", "booking.confirmed", "booking.cancelled", "booking.rescheduled",
                 "booking.hold_expired", "booking.hold_created", "booking.hold_extended", "trip.assigned",
                 "booking.departure_due", "trip.completed")


async def damp_target(db, event: dict):
    """Event pelanggan PER UNIT milik anak grup → WA pelanggannya diredam (satu WA per grup). Event tingkat
    grup membawa `group_id` di payload dan tidak diredam. Return booking anak (diredam) atau None."""
    payload = event.get("payload") or {}
    if event.get("type") not in DAMPED_EVENTS or payload.get("group_id") or not payload.get("booking_id"):
        return None
    bk = await db.bookings.find_one({"id": payload["booking_id"]},
                                    {"_id": 0, "id": 1, "group_id": 1, "group_code": 1, "group_finance_mode": 1})
    return bk if is_group_finance(bk) else None


async def on_child_event(db, event: dict, child: dict) -> None:
    """Agregator event per unit → SATU event grup bila relevan: semua unit ditugaskan (trip.assigned),
    keberangkatan per hari WIB (departure_due), semua unit selesai (trip.completed + ulasan)."""
    etype, payload = event.get("type"), event.get("payload") or {}
    if etype not in ("trip.assigned", "booking.departure_due", "trip.completed"):
        return
    g = await db.booking_groups.find_one({"id": child["group_id"]}, {"_id": 0})
    if not g or g.get("finance_mode") == FINANCE_LEGACY:
        return
    kids = await _children(db, g["id"])
    active = [k for k in kids if k.get("status") != "cancelled"]
    if not active:
        return
    lead = active[0]
    base = {"group_id": g["id"], "booking_id": lead["id"], "code": g.get("code"),
            "customer_name": g.get("customer_name"), "phone": await _customer_phone(db, g),
            "company": payload.get("company") or "", "destination": lead.get("destination") or "tujuan Anda",
            "pickup": payload.get("pickup") or lead.get("origin") or "sesuai kesepakatan",
            "start_datetime": derive_group(g, kids)["start_datetime"],
            "vehicle_name": f"{len(active)} unit ({g.get('code')})"}
    if etype == "trip.assigned":
        from services.trips import _ACTIVE_TRIP_STATUSES
        trips = await db.trips.find({"booking_id": {"$in": [k["id"] for k in active]},
                                     "status": {"$in": list(_ACTIVE_TRIP_STATUSES)}},
                                    {"_id": 0, "booking_id": 1, "driver_id": 1}).to_list(200)
        by = {t["booking_id"]: t.get("driver_id") for t in trips if t.get("driver_id")}
        if any(k["id"] not in by for k in active if k.get("status") in ("confirmed", "hold")):
            return  # tunggu sampai SEMUA unit aktif punya sopir → satu WA berisi daftar
        names = {d["id"]: d for d in await db.drivers.find({"id": {"$in": list(by.values())}},
                                                           {"_id": 0, "id": 1, "name": 1, "phone": 1}).to_list(60)}
        pairs = [f"{k.get('vehicle_name')}: {(names.get(by.get(k['id'])) or {}).get('name') or k.get('driver_name') or '-'}"
                 for k in active]
        sig = hashlib.sha1("|".join(f"{k['id']}={by.get(k['id'])}" for k in active).encode()).hexdigest()[:12]
        await emit(db, "trip.assigned", {**base, "driver_name": "; ".join(pairs), "driver_phone": "lihat daftar"},
                   source="booking_groups", ref_type="booking_group", ref_id=g["id"],
                   dedupe_key=f"trip.assigned:group:{g['id']}:{sig}")
    elif etype == "booking.departure_due":
        day = wib_date(parse_iso((await db.bookings.find_one({"id": child["id"]}, {"_id": 0, "start_datetime": 1})
                                  or {}).get("start_datetime")))
        same = [k for k in active if wib_date(k.get("start_datetime")) == day]
        await emit(db, "booking.departure_due", {
            **base, "when": payload.get("when") or "", "vehicle_name": f"{len(same)} unit ({g.get('code')})",
            "driver_name": ", ".join(sorted({k.get("driver_name") or "-" for k in same}))},
            source="scheduler", ref_type="booking_group", ref_id=g["id"],
            dedupe_key=f"evt-departure:group:{g['id']}:{day}")
    elif etype == "trip.completed":
        if any(k.get("status") != "completed" for k in active):
            return
        await emit(db, "trip.completed", base, source="booking_groups", ref_type="booking_group",
                   ref_id=g["id"], dedupe_key=f"trip.completed:group:{g['id']}")


async def review_target(db, booking: dict):
    """Ulasan SATU per grup (H-12): anak grup → None sampai semua unit aktif selesai; lalu unit pertama
    (kode GRP) sekali saja. Booking biasa dikembalikan apa adanya."""
    if not is_group_finance(booking):
        return booking
    kids = await _children(db, booking.get("group_id"))
    active = [k for k in kids if k.get("status") != "cancelled"]
    if not active or any(k.get("status") != "completed" for k in active):
        return None
    lead = active[0]
    if lead["id"] != booking.get("id") and await db.review_requests.find_one({"booking_id": lead["id"]}, {"_id": 1}):
        return None
    return {**lead, "code": booking.get("group_code") or lead.get("code")}


# ---------------------------------------------------------------- migrasi rombongan lama E20 (H-15)

async def migrate_legacy(db) -> int:
    """Rombongan E20 lama (booking ber-`group_id` tanpa dokumen grup) → `booking_groups` berkode GRP dengan
    `finance_mode=per_unit_legacy`: uang, invoice, & batal TETAP per unit (tidak ada uang dipindah).
    Idempoten: hanya anak tanpa `group_code` yang disentuh; crash di tengah → putaran berikut melanjutkan."""
    gids = await db.bookings.distinct("group_id", {"group_id": {"$type": "string", "$ne": ""},
                                                   "group_code": {"$in": [None, ""]}})
    made = 0
    for gid in gids:
        g = await db.booking_groups.find_one({"id": gid}, {"_id": 0})
        kids = await db.bookings.find({"group_id": gid}, {"_id": 0}).sort("start_datetime", 1).to_list(500)
        if not kids:
            continue
        if not g:
            customers = {k.get("customer_id") for k in kids}
            ts = now_iso()
            g = {"id": gid, "code": await next_free_code(db, "booking_group", lambda k: f"GRP-{k:04d}", "booking_groups"),
                 "customer_id": kids[0].get("customer_id"), "customer_name": kids[0].get("customer_name"),
                 "state": "active", "finance_mode": FINANCE_LEGACY, "legacy": True, "unit_count": len(kids),
                 "kind": "multi_unit" if len({k.get("vehicle_id") for k in kids}) == len(kids) else "multi_leg",
                 "mixed_customers": len(customers) > 1, "pricing_mode": "per_unit", "package_total": None,
                 "require_dp": any(k.get("hold_expires_at") for k in kids), "dp_percent": None,
                 "hold_expires_at": None, "note": "Rombongan lama (E20) — dimigrasikan; dibayar per unit",
                 "idempotency_key": None, "request_hash": None, "confirmed_at": None,
                 "created_event_at": ts, "confirmed_event_at": ts, "public_token_version": 1, "active_op": None,
                 "created_by": "migration", "created_at": min(str(k.get("created_at") or ts) for k in kids),
                 "updated_at": ts, "migrated_at": ts}
            try:
                await db.booking_groups.insert_one(dict(g))
                made += 1
            except DuplicateKeyError:
                g = await db.booking_groups.find_one({"id": gid}, {"_id": 0})
                if not g:
                    continue
        await db.bookings.update_many({"group_id": gid, "group_code": {"$in": [None, ""]}}, {"$set": {
            "group_code": g["code"], "group_finance_mode": g.get("finance_mode") or FINANCE_LEGACY,
            "group_size": g.get("unit_count") or len(kids)}})
    return made


# ---------------------------------------------------------------- penyapu (dipanggil scheduler)

async def sweep(db) -> dict:
    """(1) grup `creating` macet → anak tanpa uang dihapus, grup `failed`; (2) pembayaran grup `planned`
    macet → diterapkan ulang (idempoten per baris); (3) operasi grup (batal unit/jadwal ulang) macet →
    dilanjutkan dari rencana tersimpan; (4) event grup yang belum terkirim (penanda) → dikirim (H-08)."""
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=STUCK_MINUTES)).isoformat()
    grace = (datetime.now(timezone.utc) - timedelta(minutes=EVENT_GRACE_MINUTES)).isoformat()
    failed = resumed = ops = events = 0
    async for g in db.booking_groups.find({"state": "creating", "created_at": {"$lt": cutoff}}, {"_id": 0}):
        await db.bookings.delete_many({"group_id": g["id"], "paid_amount": {"$in": [0, 0.0, None]}})
        res = await db.booking_groups.update_one({"id": g["id"], "state": "creating"},
                                                 {"$set": {"state": "failed", "active_op": None, "updated_at": now_iso()}})
        failed += res.modified_count
    # Realokasi/refund milik operasi batal unit (`op_id`) dilanjutkan oleh `resume_op`, bukan di sini.
    async for gp in db.group_payments.find({"state": "planned", "created_at": {"$lt": grace},
                                            "op_id": {"$in": [None, ""]}}, {"_id": 0}):
        g = await db.booking_groups.find_one({"id": gp["group_id"]}, {"_id": 0})
        if not g:
            continue
        try:
            async with group_op(db, g["id"], "sweep-payment", wait=0):
                cur = await db.group_payments.find_one({"id": gp["id"], "state": "planned"}, {"_id": 0})
                if cur and cur.get("kind") == "refund" and cur.get("source") == "titipan":
                    await _finish_titipan_refund(db, cur)
                elif cur and cur.get("kind") == "receipt":
                    await _apply(db, g, cur, {"id": "system", "name": "Penyapu grup"},
                                 notify=not cur.get("applications"))
                elif cur and cur.get("kind") == "reversal":
                    await _finish_group_reversal(db, g, cur, {"id": cur.get("recorded_by") or "system", "name": "Penyapu grup"})
            resumed += 1
        except HTTPException:
            pass  # sibuk / sudah ditandai needs_review
        except Exception as exc:  # noqa: BLE001 — satu dokumen rusak tak boleh menghentikan penyapu
            logger.warning("penyapu grup: pembayaran %s gagal dilanjutkan: %s", gp.get("id"), exc)
    from services.group_ops import resume_op
    async for op in db.group_ops.find({"state": {"$in": ["planned", "applying"]}, "created_at": {"$lt": grace}},
                                      {"_id": 0}):
        try:
            await resume_op(db, op)
            ops += 1
        except HTTPException:
            pass
        except Exception as exc:  # noqa: BLE001
            logger.warning("penyapu grup: operasi %s gagal dilanjutkan: %s", op.get("id"), exc)
    async for g in db.booking_groups.find({"state": "active", "created_event_at": None,
                                           "updated_at": {"$lt": grace}}, {"_id": 0}):
        await deliver_created_event(db, g)
        events += 1
    async for g in db.booking_groups.find({"state": "active", "confirmed_at": {"$ne": None},
                                           "confirmed_event_at": None}, {"_id": 0}):
        if str(g.get("confirmed_at")) < grace:
            await deliver_confirmed_event(db, g)
            events += 1
    async for gp in db.group_payments.find({"kind": "receipt", "state": "applied", "event_at": None,
                                            "created_at": {"$lt": grace}}, {"_id": 0}):
        g = await db.booking_groups.find_one({"id": gp["group_id"]}, {"_id": 0})
        if g:
            await deliver_payment_event(db, g, gp)
            events += 1
    return {"failed_groups": failed, "resumed_payments": resumed, "resumed_ops": ops, "events": events}


async def ensure_indexes(db) -> None:
    await db.booking_groups.create_index("id", unique=True)
    await db.booking_groups.create_index("code", unique=True)
    await db.booking_groups.create_index("idempotency_key", unique=True,
                                         partialFilterExpression={"idempotency_key": {"$type": "string"}})
    await db.booking_groups.create_index([("state", 1), ("created_at", -1)])
    await db.booking_groups.create_index([("state", 1), ("created_event_at", 1)])
    await db.group_payments.create_index("id", unique=True)
    await db.group_payments.create_index("idempotency_key", unique=True,
                                         partialFilterExpression={"idempotency_key": {"$type": "string"}})
    await db.group_payments.create_index("receipt_no", unique=True,
                                         partialFilterExpression={"receipt_no": {"$type": "string"}})
    await db.group_payments.create_index([("group_id", 1), ("created_at", -1)])
    await db.group_payments.create_index([("state", 1), ("created_at", 1)])
    await db.group_payments.create_index("reverses_id", unique=True, name="uniq_group_reversal",  # L-18: 1 pembalik/penerimaan
                                         partialFilterExpression={"reverses_id": {"$type": "string"}})
    await db.group_ops.create_index("id", unique=True)
    await db.group_ops.create_index("idempotency_key", unique=True,
                                    partialFilterExpression={"idempotency_key": {"$type": "string"}})
    await db.group_ops.create_index([("group_id", 1), ("created_at", -1)])
    await db.group_ops.create_index([("state", 1), ("created_at", 1)])
    await db.bookings.create_index([("group_id", 1), ("group_index", 1)], unique=True, name="group_index_unique",
                                   partialFilterExpression={"group_id": {"$type": "string"}})
    await db.invoices.create_index([("group_id", 1), ("status", 1)],
                                   partialFilterExpression={"group_id": {"$type": "string"}})
    await db.payment_proofs.create_index([("group_id", 1), ("status", 1)],
                                         partialFilterExpression={"group_id": {"$type": "string"}})
    # H-20: validator koleksi `$jsonSchema` (bawaan moderate/warn — services.group_integrity).
    from services.group_integrity import ensure_validators
    await ensure_validators(db)
    # H-15: rombongan lama E20 → grup per_unit_legacy (idempoten; dipanggil saat startup).
    await migrate_legacy(db)
