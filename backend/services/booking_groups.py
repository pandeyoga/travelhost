"""services/booking_groups.py — BOOKING MULTI-UNIT "satu transaksi" (grup, kode GRP-xxxx).

Permintaan klien 16/12/2026: satu pelanggan memesan beberapa unit (≥5) sekaligus tanpa input satu per satu.
Desain mengikuti audit R5 (docs/audit): grup = INDUK tipis; tiap unit tetap 1 booking anak (dispatch, trip,
fee sopir, kalender, invoice per unit tidak berubah). Yang ditambahkan di level grup:

- `booking_groups` — kode GRP, pelanggan, jumlah unit (2–30), mode DP, batas hold BERSAMA, idempotensi.
  Grup TIDAK menyimpan total/terbayar/status tampilan: semuanya DITURUNKAN dari anak (`derive_group`) —
  satu sumber angka (INV-G5).
- Pembuatan = saga tanpa transaksi (MongoDB standalone): grup `creating` → anak di-insert di bawah kunci
  armada+sopir → `active`. Gagal di tengah → anak dihapus & grup `failed`; crash → penyapu (`sweep`).
  Kunci idempoten + sidik permintaan: klik ganda/ulang jaringan = satu grup (R4-19).
- Pembayaran grup (`group_payments`): satu transfer pelanggan → RENCANA alokasi disimpan DULU (R5-01:
  dihitung ulang saat retry = nominal salah), lalu diterapkan per unit lewat jalur pembayaran atomik yang sama
  (services.payments_core, kunci `gp:{id}:{baris}`). Alokasi DP-dulu, lalu unit yang berangkat paling awal
  (R5 §7.4; proporsional terbukti gagal ±99% kasus). Kelebihan bayar ditolak (titipan = P1, R5-03).
- Gerbang DP PER GRUP (R5-02): unit `hold` dikonfirmasi SERENTAK saat semua DP unit terpenuhi — dulu DP
  sebagian memecah grup (sebagian unit confirmed, sisanya hangus disapu).
- Satu WhatsApp per grup (K-21): dibuat/instruksi DP, pembayaran, konfirmasi.
"""
import hashlib
import json
from contextlib import AsyncExitStack
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from core_utils import money, new_id, now_iso, safe_doc
from services.audit import record
from services.availability import (assert_vehicle_bookable, driver_lock, find_conflicts,
                                   find_driver_conflicts, find_maintenance_conflicts, named_lock,
                                   vehicle_lock)
from services.counters import next_booking_code, next_free_code
from services.events import emit
from services.finance import derive_payment_status
from services.geo import parse_input_dt
from services.pricing import compute_quote, get_dp_percent, get_pricing_rules, span_days

GROUP_MIN_UNITS, GROUP_MAX_UNITS = 2, 30
RECEIVING = ("hold", "confirmed", "ongoing", "completed")  # anak yang menerima alokasi pembayaran
STUCK_MINUTES = 10


class GroupError(HTTPException):
    def __init__(self, detail: str, status_code: int = 400):
        super().__init__(status_code=status_code, detail=detail)


def request_hash(payload: dict) -> str:
    """Sidik permintaan (sha256 JSON kanonik) — kunci idempoten sama + isi berbeda = 409."""
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


async def _auto_base(db, vehicle: dict, s_iso: str, e_iso: str) -> int:
    rules = await get_pricing_rules(db)
    op = await db.settings.find_one({"key": "operational"}, {"_id": 0})
    holidays = (op.get("value") or {}).get("holidays", []) if op else []
    quote = compute_quote(rules, vehicle_type=vehicle.get("type"), days=span_days(s_iso, e_iso),
                          when=s_iso, holidays=holidays, include_travel=True, day_rate=vehicle.get("day_rate"))
    return money(quote["total"])


def _overlap(a_s, a_e, b_s, b_e) -> bool:
    return a_s < b_e and b_s < a_e


async def _prepare_units(db, units) -> list:
    """Validasi SEMUA unit sebelum menulis apa pun (armada, sopir, tanggal, master rute, bentrok)."""
    from services.refs import destination_or_400, origin_or_400
    prepared = []
    for idx, u in enumerate(units):
        label = f"Unit #{idx + 1}"
        vehicle = await db.vehicles.find_one({"id": u.vehicle_id}, {"_id": 0})
        if not vehicle:
            raise GroupError(f"{label}: armada tidak ditemukan")
        assert_vehicle_bookable(vehicle)
        driver = None
        if u.driver_id:
            driver = await db.drivers.find_one({"id": u.driver_id}, {"_id": 0})
            if not driver:
                raise GroupError(f"{label}: driver tidak ditemukan")
        s_dt, e_dt = parse_input_dt(u.start_datetime), parse_input_dt(u.end_datetime)  # L-50: naif = WIB
        if not s_dt or not e_dt:
            raise GroupError(f"{label}: format tanggal tidak valid")
        if e_dt <= s_dt:
            raise GroupError(f"{label}: tanggal selesai harus setelah mulai")
        s_iso, e_iso = s_dt.isoformat(), e_dt.isoformat()
        destination = await destination_or_400(db, u.destination, field_label=f"{label}: destinasi")
        origin = await origin_or_400(db, u.origin, field_label=f"{label}: titik jemput")
        add_ons = [a.model_dump() if hasattr(a, "model_dump") else dict(a) for a in (u.add_ons or [])]
        base = money(u.base_price)
        if base <= 0:
            base = await _auto_base(db, vehicle, s_iso, e_iso)
        if base <= 0:
            raise GroupError(f"{label} ({vehicle.get('name')}): tarif otomatis tidak tersedia — isi harga manual")
        total = money(base + sum(float(a.get("amount", 0) or 0) for a in add_ons))
        prepared.append({"u": u, "vehicle": vehicle, "driver": driver, "s_iso": s_iso, "e_iso": e_iso,
                         "s_dt": s_dt, "e_dt": e_dt, "add_ons": add_ons, "base": base, "total": total,
                         "destination": destination, "origin": origin})
    # Bentrok ANTAR-unit dalam grup — armada sama ATAU sopir sama dengan waktu beririsan (INV-G13;
    # dulu hanya armada: satu sopir bisa dijanjikan ke dua unit sekaligus).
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


async def _check_availability(db, prepared) -> None:
    """Cek otoritatif (dipanggil DI DALAM kunci armada & sopir)."""
    for idx, p in enumerate(prepared):
        name = p["vehicle"].get("name")
        conf = await find_conflicts(db, p["u"].vehicle_id, p["s_iso"], p["e_iso"])
        if conf:
            raise GroupError(f"Unit #{idx + 1} ({name}): bentrok booking aktif "
                             + ", ".join(c.get("code", c.get("id")) for c in conf))
        maint = await find_maintenance_conflicts(db, p["u"].vehicle_id, p["s_iso"], p["e_iso"])
        if maint:
            raise GroupError(f"Unit #{idx + 1} ({name}): masa perawatan "
                             + ", ".join((m.get("title") or m.get("type") or "perawatan") for m in maint))
        if p["u"].driver_id:
            dconf = await find_driver_conflicts(db, p["u"].driver_id, p["s_iso"], p["e_iso"])
            if dconf:
                raise GroupError(f"Unit #{idx + 1}: driver bentrok {dconf[0].get('code')}")


def _hash_body(body) -> str:
    return request_hash({"customer_id": body.customer_id, "require_dp": bool(body.require_dp),
                         "note": body.note or "",
                         "units": [u.model_dump() if hasattr(u, "model_dump") else dict(u) for u in body.units]})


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
    prepared = await _prepare_units(db, body.units)
    ts = now_iso()
    hold = {}
    require_dp = bool(body.require_dp) and (await get_dp_percent(db)) > 0  # E-35: DP 0% → langsung confirmed
    if require_dp:
        flow = await bf.get_flow(db)
        pct = await get_dp_percent(db)
        rounding = (await get_pricing_rules(db)).get("rounding")
        base_now = datetime.now(timezone.utc)  # SATU batas hold untuk semua unit (INV-G6)
        hold = {"dp_percent": pct, "hold_hours": None, "hold_expires_at": None}
        for p in prepared:
            p["hold"] = bf.hold_fields(total=p["total"], dp_percent=pct, now=base_now,
                                       hold_hours=flow.get("approval_hold_hours") or 24, rounding=rounding)
        hold["hold_expires_at"] = prepared[0]["hold"]["hold_expires_at"]
        hold["hold_hours"] = prepared[0]["hold"]["hold_hours"]
    gid = new_id("grp")
    group = {
        "id": gid, "code": await next_free_code(db, "booking_group", lambda k: f"GRP-{k:04d}", "booking_groups"),
        "customer_id": body.customer_id, "customer_name": customer.get("name"),
        "state": "creating", "finance_mode": "group", "unit_count": n,
        "require_dp": require_dp, "dp_percent": hold.get("dp_percent"),
        "hold_expires_at": hold.get("hold_expires_at"), "note": body.note or "",
        "idempotency_key": idem, "request_hash": rhash, "confirmed_at": None,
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
            for idx, p in enumerate(prepared):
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
                    "notes": body.note or "", "created_at": ts, "source": "erp_group",
                    "group_id": gid, "group_code": group["code"], "group_size": n, "group_index": idx + 1,
                    **(p.get("hold") or {}),
                }
                await db.bookings.insert_one(dict(doc))
                children.append(doc)
    except BaseException:
        # Saga: tanpa transaksi → kompensasi. Anak baru belum punya pembayaran/trip → aman dihapus.
        # Grup yang tak pernah jadi ikut dihapus agar formulir yang diperbaiki (armada lain) bisa
        # dikirim ulang dengan kunci idempoten yang sama. Crash proses → penyapu menandai `failed`.
        await db.bookings.delete_many({"group_id": gid, "paid_amount": {"$in": [0, 0.0, None]}})
        await db.booking_groups.delete_one({"id": gid, "state": "creating"})
        raise
    await db.booking_groups.update_one({"id": gid, "state": "creating"},
                                       {"$set": {"state": "active", "updated_at": now_iso()}})
    group["state"] = "active"
    summary = derive_group(group, children)
    await record(db, actor=user, action="create", entity_type="booking_group", entity_id=gid,
                 summary=(f"Buat booking multi-unit {group['code']}: {n} unit ({customer.get('name')}) — "
                          f"total Rp {summary['total_amount']:,}").replace(",", "."))
    await _notify_created(db, group, children, summary, customer)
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


async def _notify_created(db, group, children, summary, customer) -> None:
    """Satu WA per grup (K-21). Mode DP → instruksi DP Σ per unit; tanpa DP → konfirmasi."""
    from services import booking_flow as bf
    lead = children[0]
    cust = await db.customers.find_one({"id": group["customer_id"]}, {"_id": 0, "phone": 1}) or {}
    unit_label = f"{group['unit_count']} unit ({group['code']})"
    if group["require_dp"]:
        await emit(db, "booking.hold_created", {
            "booking_id": lead["id"], "group_id": group["id"], "code": group["code"],
            "customer_name": customer.get("name"), "phone": cust.get("phone"),
            "vehicle_name": unit_label, "total_amount": float(summary["total_amount"]),
            "dp_amount": float(summary["dp_required"]), "hold_expires_at": group.get("hold_expires_at") or "",
            "start_datetime": summary.get("start_datetime") or "", "status_url": "",
            "status_hint": "Kirim bukti transfer DP dengan membalas pesan ini.",
        }, source="booking_groups", ref_type="booking_group", ref_id=group["id"],
            dedupe_key=f"booking.hold_created:group:{group['id']}")
    else:
        await bf.emit_booking_confirmed(db, lead, overrides={
            "code": group["code"], "customer_name": customer.get("name"), "phone": cust.get("phone"),
            "total_amount": float(summary["total_amount"]), "vehicle_name": unit_label,
            "start_datetime": summary.get("start_datetime")}, source="booking_groups",
            dedupe_key=f"booking.confirmed:group:{group['id']}")


# ---------------------------------------------------------------- turunan (satu sumber angka)

def _dp_of(b: dict) -> int:
    dp = money(b.get("dp_amount"))
    if dp <= 0 and b.get("dp_percent") is not None:
        dp = money(money(b.get("total_amount")) * float(b.get("dp_percent") or 0) / 100.0)
    return dp


def _order(children):
    return sorted(children, key=lambda b: (str(b.get("start_datetime") or ""), int(b.get("group_index") or 0)))


def derive_group(group: dict, children: list) -> dict:
    """Ringkasan grup DITURUNKAN dari anak (tidak pernah disimpan — INV-G5)."""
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
    return {
        "status": status, "status_counts": counts, "unit_count": len(children), "active_units": len(active),
        "total_amount": total, "paid_amount": paid_active, "retained_cancelled": retained,
        "outstanding": max(total - paid_active, 0),
        "payment_status": derive_payment_status(paid_active, total),
        "dp_required": dp_required, "dp_paid": dp_paid, "dp_outstanding": max(dp_required - dp_paid, 0),
        "start_datetime": min(starts) if starts else None, "end_datetime": max(ends) if ends else None,
    }


async def _children(db, gid: str) -> list:
    return await db.bookings.find({"group_id": gid}, {"_id": 0}).sort("group_index", 1).to_list(GROUP_MAX_UNITS + 5)


async def group_or_404(db, gid: str) -> dict:
    g = await db.booking_groups.find_one({"id": gid}, {"_id": 0})
    if not g:
        raise GroupError("Grup booking tidak ditemukan", status_code=404)
    return g


async def group_detail(db, gid: str) -> dict:
    g = await group_or_404(db, gid)
    kids = await _children(db, gid)
    pays = await db.group_payments.find({"group_id": gid}, {"_id": 0}).sort("created_at", -1).to_list(500)
    return safe_doc({**g, "summary": derive_group(g, kids), "bookings": kids, "payments": pays})


async def list_groups(db, *, q: str = "", status: str = "", limit: int = 100, skip: int = 0) -> list:
    query = {"state": "active"}
    if q:
        import re
        rx = {"$regex": re.escape(q.strip()), "$options": "i"}
        query["$or"] = [{"code": rx}, {"customer_name": rx}]
    groups = await db.booking_groups.find(query, {"_id": 0}).sort("created_at", -1).skip(skip).to_list(limit)
    if not groups:
        return []
    kids = await db.bookings.find({"group_id": {"$in": [g["id"] for g in groups]}}, {"_id": 0}).to_list(5000)
    by = {}
    for k in kids:
        by.setdefault(k["group_id"], []).append(k)
    out = []
    for g in groups:
        s = derive_group(g, by.get(g["id"], []))
        if status and s["status"] != status:
            continue
        out.append({**g, "summary": s})
    return safe_doc(out)


# ---------------------------------------------------------------- pembayaran grup

def plan_allocation(amount: int, children: list) -> tuple:
    """Alokasi deterministik (R5 §7.4): DP unit `hold` dulu, lalu sisa ke unit yang berangkat paling awal.
    Tanpa pembulatan: Σ baris + sisa == amount. Return (lines, unplaced)."""
    order = [c for c in _order(children) if c.get("status") in RECEIVING]
    left = money(amount)
    alloc = {c["id"]: 0 for c in order}
    for c in order:  # 1) DP dulu
        if c.get("status") != "hold" or left <= 0:
            continue
        cap = max(money(c.get("total_amount")) - money(c.get("paid_amount")), 0)
        need = max(_dp_of(c) - money(c.get("paid_amount")), 0)
        a = min(need, left, cap)
        alloc[c["id"]] += a
        left -= a
    for c in order:  # 2) sisa: jatuh tempo terdekat dulu
        if left <= 0:
            break
        cap = max(money(c.get("total_amount")) - money(c.get("paid_amount")) - alloc[c["id"]], 0)
        a = min(cap, left)
        alloc[c["id"]] += a
        left -= a
    lines, no = [], 0
    for c in order:
        if alloc[c["id"]] > 0:
            no += 1
            lines.append({"line_no": no, "booking_id": c["id"], "code": c.get("code"),
                          "vehicle_name": c.get("vehicle_name"), "amount": alloc[c["id"]],
                          "type": "dp" if c.get("status") == "hold" else "settlement"})
    return lines, left


async def preview_payment(db, gid: str, amount) -> dict:
    g = await group_or_404(db, gid)
    kids = await _children(db, gid)
    lines, left = plan_allocation(money(amount), kids)
    s = derive_group(g, kids)
    return {"lines": lines, "unplaced": left, "outstanding": s["outstanding"], "dp_outstanding": s["dp_outstanding"]}


async def record_group_payment(db, gid: str, body, user) -> dict:
    """Satu transfer pelanggan → baris per unit. Rencana disimpan sebelum diterapkan (resume aman)."""
    from services.refs import PAYMENT_METHODS, must_be_choice
    amount = money(body.amount)
    if amount <= 0:
        raise GroupError("Nominal pembayaran harus lebih dari 0")
    method = must_be_choice(body.method, PAYMENT_METHODS, field_label="Metode pembayaran", default="transfer")
    idem = (getattr(body, "idempotency_key", None) or "").strip() or None
    async with named_lock(db, f"group:{gid}", "Pembayaran grup sedang diproses, coba lagi sebentar"):
        g = await group_or_404(db, gid)
        if g.get("state") != "active":
            raise GroupError("Grup belum/tidak aktif")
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
        if left > 0:
            s = derive_group(g, kids)
            raise GroupError(f"Pembayaran melebihi sisa tagihan grup (sisa Rp {s['outstanding']:,})".replace(",", "."))
        gp = {"id": new_id("gpy"), "group_id": gid, "group_code": g.get("code"), "kind": "receipt",
              "amount": amount, "method": method, "note": (body.note or "")[:400], "state": "planned",
              "plan": lines, "idempotency_key": idem, "recorded_by": (user or {}).get("id"),
              "paid_at": now_iso(), "created_at": now_iso()}
        try:
            await db.group_payments.insert_one(dict(gp))
        except DuplicateKeyError:
            raise GroupError("Pembayaran dengan kunci ini sedang diproses — muat ulang", status_code=409) from None
        return await _apply(db, g, gp, user)


async def _apply(db, g: dict, gp: dict, user) -> dict:
    """Terapkan rencana (idempoten per baris), lalu gerbang DP grup + satu WA."""
    from services.payments_core import record_payment
    try:
        for ln in gp["plan"]:
            await record_payment(db, SimpleNamespace(
                booking_id=ln["booking_id"], amount=ln["amount"], type=ln["type"], method=gp["method"],
                note=f"Pembayaran grup {g.get('code')} (baris {ln['line_no']})" + (f" — {gp['note']}" if gp.get("note") else ""),
                idempotency_key=f"gp:{gp['id']}:{ln['line_no']}"), user,
                notify=False, promote=False,
                extra={"group_id": g["id"], "group_payment_id": gp["id"], "line_no": ln["line_no"]})
    except HTTPException as exc:
        # Status unit berubah di sela (mis. dibatalkan per unit) → baris yang sudah masuk tetap tercatat
        # (idempoten), sisanya ditinjau ops — TIDAK menebak alokasi baru diam-diam.
        await db.group_payments.update_one({"id": gp["id"], "state": "planned"},
                                           {"$set": {"state": "needs_review", "error": str(exc.detail)[:300]}})
        raise GroupError(f"Sebagian alokasi gagal diterapkan ({exc.detail}) — pembayaran ditandai perlu ditinjau",
                         status_code=409) from None
    await db.group_payments.update_one({"id": gp["id"], "state": "planned"},
                                       {"$set": {"state": "applied", "applied_at": now_iso()}})
    confirmed = await evaluate_dp_gate(db, g, user)
    kids = await _children(db, g["id"])
    s = derive_group(g, kids)
    await record(db, actor=user, action="create", entity_type="group_payment", entity_id=gp["id"],
                 summary=(f"Pembayaran grup {g.get('code')} Rp {money(gp['amount']):,} → "
                          f"{len(gp['plan'])} unit").replace(",", "."))
    cust = await db.customers.find_one({"id": g.get("customer_id")}, {"_id": 0, "phone": 1}) or {}
    await emit(db, "payment.recorded", {
        "payment_id": gp["id"], "booking_id": kids[0]["id"] if kids else None, "group_id": g["id"],
        "code": g.get("code"), "customer_name": g.get("customer_name"), "phone": cust.get("phone"),
        "amount": float(gp["amount"]), "type": "group", "type_label": f"pembayaran {s['active_units']} unit",
        "outstanding": float(s["outstanding"]),
        "outstanding_note": ("Pembayaran Anda sudah lunas." if s["outstanding"] <= 0 else
                             f"Sisa tagihan Rp {s['outstanding']:,}.".replace(",", ".")),
    }, source="booking_groups", ref_type="booking_group", ref_id=g["id"],
        dedupe_key=f"payment.recorded:group:{gp['id']}")
    out = await db.group_payments.find_one({"id": gp["id"]}, {"_id": 0})
    return safe_doc({**out, "confirmed_units": confirmed, "summary": s})


async def evaluate_dp_gate(db, g: dict, user=None) -> int:
    """Gerbang DP GRUP: semua anak `hold` dikonfirmasi SERENTAK saat setiap DP unit terpenuhi (R5-02)."""
    from services import booking_flow as bf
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
        kids = await _children(db, g["id"])
        s = derive_group(g, kids)
        cust = await db.customers.find_one({"id": g.get("customer_id")}, {"_id": 0, "phone": 1}) or {}
        await bf.emit_booking_confirmed(db, kids[0], overrides={
            "code": g.get("code"), "customer_name": g.get("customer_name"), "phone": cust.get("phone"),
            "total_amount": float(s["total_amount"]), "paid_amount": float(s["paid_amount"]),
            "vehicle_name": f"{s['active_units']} unit ({g.get('code')})", "start_datetime": s["start_datetime"]},
            source="booking_groups", dedupe_key=f"booking.confirmed:group:{g['id']}")
    return n


# ---------------------------------------------------------------- batal seluruh grup (tanpa uang)

async def cancel_group(db, gid: str, reason: str, user) -> dict:
    """Batalkan SEMUA unit yang belum berjalan — hanya bila belum ada uang masuk. Grup yang sudah dibayar
    dibatalkan per unit (denda/refund tercatat per unit lewat Batalkan booking)."""
    from services.booking_cancel import apply_cancel_effects
    from services.ops_integrity import cancel_fields  # L-68: bentuk pembatalan seragam
    from services.trips import release_booking_resources
    async with named_lock(db, f"group:{gid}", "Grup sedang diproses, coba lagi sebentar"):
        g = await group_or_404(db, gid)
        kids = await _children(db, gid)
        live = [k for k in kids if k.get("status") not in ("cancelled", "completed")]
        if any(k.get("status") == "ongoing" for k in live):
            raise GroupError("Ada unit yang sedang berjalan — selesaikan dulu, lalu batalkan unit lain per unit")
        if any(money(k.get("paid_amount")) > 0 for k in kids):
            raise GroupError("Grup sudah menerima pembayaran — batalkan per unit dengan denda/refund agar uangnya tercatat")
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
        await record(db, actor=user, action="cancel", entity_type="booking_group", entity_id=gid,
                     summary=f"Batalkan grup {g.get('code')}: {n} unit" + (f" — {reason[:120]}" if reason else ""))
        if n:
            cust = await db.customers.find_one({"id": g.get("customer_id")}, {"_id": 0, "phone": 1}) or {}
            await emit(db, "booking.cancelled", {
                "booking_id": kids[0]["id"], "group_id": gid, "code": g.get("code"),
                "customer_name": g.get("customer_name"), "phone": cust.get("phone"),
                "cancellation_reason": reason or "", "vehicle_name": f"{n} unit ({g.get('code')})",
            }, source="booking_groups", ref_type="booking_group", ref_id=gid,
                dedupe_key=f"booking.cancelled:group:{gid}")
    return await group_detail(db, gid)


# ---------------------------------------------------------------- ketersediaan (matriks armada)

async def availability_matrix(db, start: str, end: str) -> dict:
    """Semua armada aktif untuk satu periode: tersedia/bentrok/perawatan + estimasi tarif & DP."""
    from services.availability import BLOCKED_VEHICLE_STATUSES
    from services.pricing import dp_amount_for
    s_dt, e_dt = parse_input_dt(start), parse_input_dt(end)  # L-50
    if not s_dt or not e_dt or e_dt <= s_dt:
        raise GroupError("Periode tidak valid (selesai harus setelah mulai)")
    s_iso, e_iso = s_dt.isoformat(), e_dt.isoformat()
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


# ---------------------------------------------------------------- penyapu (dipanggil scheduler)

async def sweep(db) -> dict:
    """(1) grup `creating` yang macet (crash di tengah saga) → anak tanpa uang dihapus, grup `failed`;
    (2) pembayaran grup `planned` yang macet → diterapkan ulang (idempoten per baris)."""
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=STUCK_MINUTES)).isoformat()
    failed = resumed = 0
    async for g in db.booking_groups.find({"state": "creating", "created_at": {"$lt": cutoff}}, {"_id": 0}):
        await db.bookings.delete_many({"group_id": g["id"], "paid_amount": {"$in": [0, 0.0, None]}})
        res = await db.booking_groups.update_one({"id": g["id"], "state": "creating"},
                                                 {"$set": {"state": "failed", "updated_at": now_iso()}})
        failed += res.modified_count
    async for gp in db.group_payments.find({"state": "planned", "created_at": {"$lt": cutoff}}, {"_id": 0}):
        g = await db.booking_groups.find_one({"id": gp["group_id"]}, {"_id": 0})
        if not g:
            continue
        try:
            async with named_lock(db, f"group:{g['id']}"):
                await _apply(db, g, gp, {"id": "system", "name": "Penyapu grup"})
            resumed += 1
        except HTTPException:
            pass  # sudah ditandai needs_review oleh _apply
    return {"failed_groups": failed, "resumed_payments": resumed}


async def groups_with_money(db, group_ids) -> set:
    """Grup yang sudah menerima uang di salah satu anaknya (penyapu hold memperlakukan grup sbg satu)."""
    ids = [g for g in set(group_ids) if g]
    if not ids:
        return set()
    return set(await db.bookings.distinct("group_id", {"group_id": {"$in": ids}, "paid_amount": {"$gt": 0}}))


async def ensure_indexes(db) -> None:
    await db.booking_groups.create_index("id", unique=True)
    await db.booking_groups.create_index("code", unique=True)
    await db.booking_groups.create_index("idempotency_key", unique=True,
                                         partialFilterExpression={"idempotency_key": {"$type": "string"}})
    await db.booking_groups.create_index([("state", 1), ("created_at", -1)])
    await db.group_payments.create_index("id", unique=True)
    await db.group_payments.create_index("idempotency_key", unique=True,
                                         partialFilterExpression={"idempotency_key": {"$type": "string"}})
    await db.group_payments.create_index([("group_id", 1), ("created_at", -1)])
    await db.group_payments.create_index([("state", 1), ("created_at", 1)])
    await db.bookings.create_index([("group_id", 1), ("group_index", 1)], unique=True, name="group_index_unique",
                                   partialFilterExpression={"group_id": {"$type": "string"}})
