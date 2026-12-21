"""Regresi perbaikan audit 2026-12-16 — domain MULTI-UNIT (grup GRP-xxxx): H-04..H-08, H-10..H-12, H-14..H-16.

Butuh backend hidup + seed demo. Data uji ber-id acak (armada, sopir, pelanggan, periode jauh di depan) dan
dibersihkan di `finally`. Ekspektasi terbalik: dulu rusak (ditolak / per unit / hilang) → kini benar.
"""
import asyncio
import os
import random
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

ENV = {**dotenv_values(ROOT / "backend" / ".env"), **os.environ}
API = (ENV.get("REACT_APP_BACKEND_URL") or "http://127.0.0.1:8001").rstrip("/") + "/api"
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


def _login(email):
    try:
        r = requests.post(f"{API}/auth/login", json={"email": email, "password": "demo12345"}, timeout=20)
    except requests.RequestException:
        pytest.skip("backend tidak hidup")
    if r.status_code != 200:
        pytest.skip(f"login {email} gagal ({r.status_code})")
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _db():
    if not ENV.get("MONGO_URL"):
        pytest.skip("MONGO_URL tidak tersedia")
    from pymongo import MongoClient
    return MongoClient(ENV["MONGO_URL"])[ENV.get("DB_NAME", "test_database")]


def _run(fn):
    from motor.motor_asyncio import AsyncIOMotorClient

    async def go():
        client = AsyncIOMotorClient(ENV["MONGO_URL"])
        try:
            return await fn(client[ENV.get("DB_NAME", "test_database")])
        finally:
            client.close()
    return asyncio.run(go())


def _tag():
    return uuid.uuid4().hex[:8]


@pytest.fixture(scope="module")
def owner():
    return _login("owner@demo.local")


@pytest.fixture(scope="module")
def fleet():
    """6 armada + 2 sopir + 1 pelanggan uji (id acak) — dihapus di akhir modul."""
    db = _db()
    tag = _tag()
    vehicles = [{"id": f"veh_tg{tag}{i}", "code": f"TG-{tag}-{i}", "name": f"Uji Grup {tag} #{i}",
                 "plate_number": f"UJ {i}{tag[:3]}", "type": "hiace_premio", "capacity": 14, "status": "available",
                 "day_rate": 1_000_000, "publish_to_web": False, "created_at": "2026-12-16T00:00:00+00:00"}
                for i in range(6)]
    drivers = [{"id": f"drv_tg{tag}{i}", "name": f"Sopir Uji {tag}{i}", "phone": f"0899{random.randint(10**7, 10**8 - 1)}",
                "status": "offline", "created_at": "2026-12-16T00:00:00+00:00"} for i in range(2)]
    phone = f"0898{random.randint(10**7, 10**8 - 1)}"
    cust = {"id": f"cus_tg{tag}", "name": f"PT Uji Grup {tag}", "phone": phone, "phone_normalized": "62" + phone[1:],
            "created_at": "2026-12-16T00:00:00+00:00"}
    db.vehicles.insert_many([dict(v) for v in vehicles])
    db.drivers.insert_many([dict(d) for d in drivers])
    db.customers.insert_one(dict(cust))
    try:
        yield {"vehicles": vehicles, "drivers": drivers, "customer": cust}
    finally:
        db.vehicles.delete_many({"id": {"$in": [v["id"] for v in vehicles]}})
        db.drivers.delete_many({"id": {"$in": [d["id"] for d in drivers]}})
        db.customers.delete_one({"id": cust["id"]})


def _period(days=3, hours_from_now=None):
    if hours_from_now is not None:
        s = datetime.now(timezone.utc) + timedelta(hours=hours_from_now)
    else:
        s = datetime(random.randint(2050, 2095), random.randint(1, 12), 5, 1, 0, tzinfo=timezone.utc)
    return s.isoformat(), (s + timedelta(days=days) - timedelta(hours=1)).isoformat()


def _create(owner, fleet, n=3, require_dp=False, price=None, period=None, **extra):
    s, e = period or _period()
    units = [{"vehicle_id": v["id"], "start_datetime": s, "end_datetime": e,
              **({"base_price": price if not isinstance(price, list) else price[i]} if price else {})}
             for i, v in enumerate(fleet["vehicles"][:n])]
    body = {"customer_id": fleet["customer"]["id"], "require_dp": require_dp, "note": "uji fix grup",
            "idempotency_key": str(uuid.uuid4()), "units": units, **extra}
    for _ in range(3):
        r = requests.post(f"{API}/booking-groups", headers=owner, json=body, timeout=60)
        if r.status_code != 409:
            break
    assert r.status_code == 200, r.text
    return r.json()


def _pay(owner, gid, amount, **extra):
    return requests.post(f"{API}/booking-groups/{gid}/payments", headers=owner, timeout=60,
                         json={"amount": amount, "method": "transfer", "idempotency_key": str(uuid.uuid4()), **extra})


def _detail(owner, gid):
    r = requests.get(f"{API}/booking-groups/{gid}", headers=owner, timeout=30)
    assert r.status_code == 200, r.text
    return r.json()


def _cleanup(db, gid):
    ids = [b["id"] for b in db.bookings.find({"group_id": gid}, {"id": 1})]
    for c in ("payments", "invoices", "trips", "notification_tasks", "review_requests"):
        db[c].delete_many({"booking_id": {"$in": ids}})
    db.invoices.delete_many({"group_id": gid})
    media = [p.get("media_id") for p in db.payment_proofs.find({"group_id": gid}, {"media_id": 1})]
    db.payment_proofs.delete_many({"group_id": gid})
    from services.media_store import local_file
    for m in db.media_assets.find({"id": {"$in": media}}, {"_id": 0}):
        path = local_file(m.get("storage_path") or "", m.get("storage_backend") or "") if m.get("storage_path") else None
        if path and path.is_file():
            path.unlink()
    db.media_assets.delete_many({"id": {"$in": media}})
    db.events.delete_many({"$or": [{"ref_id": gid}, {"ref_id": {"$in": ids}}]})
    db.notification_tasks.delete_many({"ref_id": gid})
    db.bookings.delete_many({"group_id": gid})
    db.group_payments.delete_many({"group_id": gid})
    db.group_ops.delete_many({"group_id": gid})
    db.booking_groups.delete_one({"id": gid})


def _cash_invariant(db, gid):
    """INV-G12: Σ kas grup (penerimaan + refund) = Σ payments ber-kas anak + Σ titipan."""
    gps = list(db.group_payments.find({"group_id": gid}))
    ids = [b["id"] for b in db.bookings.find({"group_id": gid}, {"id": 1})]
    cash_gp = sum(p["amount"] for p in gps if p["kind"] in ("receipt", "refund"))
    cash_rows = sum(p["amount"] for p in db.payments.find({"booking_id": {"$in": ids}, "cash_effect": {"$ne": "none"}}))
    titip = sum(p.get("unapplied_amount") or 0 for p in gps if p["kind"] == "receipt")  # refund titipan ikut cash_gp
    assert cash_gp == cash_rows + titip, (cash_gp, cash_rows, titip)
    for b in db.bookings.find({"group_id": gid}):  # paid_amount == Σ payments per unit (INV-2)
        assert b["paid_amount"] == sum(p["amount"] for p in db.payments.find({"booking_id": b["id"]})), b["code"]


# ------------------------------------------------------------------------------------------- H-04 titipan

def test_overpay_becomes_titipan_then_refund_is_idempotent(owner, fleet):
    """H-04: dulu lebih bayar grup DITOLAK (uang pelanggan tak punya tempat). Kini dengan konfirmasi eksplisit
    kelebihan dicatat sebagai titipan (unapplied), bisa dikembalikan; kas grup tetap seimbang."""
    db = _db()
    g = _create(owner, fleet, n=2, price=1_000_000)
    try:
        total = g["summary"]["total_amount"]
        assert _pay(owner, g["id"], total + 400_000).status_code == 400  # tanpa konfirmasi → tidak diam-diam
        r = _pay(owner, g["id"], total + 400_000, accept_unapplied=True)
        assert r.status_code == 200, r.text
        gp = r.json()
        assert gp["unapplied_amount"] == 400_000 and sum(ln["amount"] for ln in gp["plan"]) == total
        d = _detail(owner, g["id"])
        assert d["summary"]["outstanding"] == 0 and d["summary"]["unapplied_amount"] == 400_000
        assert db.notification_tasks.find_one({"dedupe_key": f"group-unapplied:{gp['id']}"})
        # Tidak ada sisa tagihan → titipan tak bisa dialokasikan, hanya dikembalikan.
        ap = requests.post(f"{API}/booking-groups/{g['id']}/unapplied/apply", headers=owner, timeout=30,
                           json={"group_payment_id": gp["id"]})
        assert ap.status_code == 400
        key = str(uuid.uuid4())
        body = {"group_payment_id": gp["id"], "amount": 150_000, "method": "transfer", "idempotency_key": key}
        for _ in range(2):  # klik ganda = satu refund
            rf = requests.post(f"{API}/booking-groups/{g['id']}/unapplied/refund", headers=owner, json=body, timeout=30)
            assert rf.status_code == 200, rf.text
        refunds = list(db.group_payments.find({"group_id": g["id"], "kind": "refund"}))
        assert len(refunds) == 1 and refunds[0]["amount"] == -150_000 and refunds[0]["state"] == "applied"
        src = db.group_payments.find_one({"id": gp["id"]})
        assert src["unapplied_amount"] == 250_000 and src["titipan_refunded"] == 150_000
        too_much = requests.post(f"{API}/booking-groups/{g['id']}/unapplied/refund", headers=owner, timeout=30,
                                 json={"group_payment_id": gp["id"], "amount": 300_000})
        assert too_much.status_code == 400
        _cash_invariant(db, g["id"])
    finally:
        _cleanup(db, g["id"])


def test_late_transfer_to_expired_group_is_titipan(owner, fleet):
    """H-04/NH-04: transfer yang datang setelah hold grup hangus dulu ditolak → kini seluruhnya titipan."""
    db = _db()
    g = _create(owner, fleet, n=2, require_dp=True, price=1_000_000)
    try:
        db.bookings.update_many({"group_id": g["id"]}, {"$set": {"hold_expires_at": "2020-01-01T00:00:00+00:00"}})
        from services.notifications import scan
        _run(scan)
        assert {b["status"] for b in db.bookings.find({"group_id": g["id"]})} == {"cancelled"}
        r = _pay(owner, g["id"], 600_000, accept_unapplied=True)
        assert r.status_code == 200, r.text
        assert r.json()["plan"] == [] and r.json()["unapplied_amount"] == 600_000
        assert requests.post(f"{API}/booking-groups/{g['id']}/cancel", headers=owner, json={"reason": "x"},
                             timeout=30).status_code == 400  # ada uang (titipan) → bukan batal tanpa uang
        _cash_invariant(db, g["id"])
    finally:
        _cleanup(db, g["id"])


# ------------------------------------------------------------------------------------------- H-05 PPh 23

def test_withholding_pph23_is_data_only(owner, fleet):
    db = _db()
    g = _create(owner, fleet, n=2, price=1_000_000)
    try:
        bad = _pay(owner, g["id"], 100_000, withholding={"amount": 200_000})
        assert bad.status_code == 400
        r = _pay(owner, g["id"], 980_000, withholding={"amount": 20_000, "bukti_potong_no": "BP-001"})
        assert r.status_code == 200, r.text
        wh = r.json()["withholding"]
        assert wh["amount"] == 20_000 and wh["status"] == "pending" and "konsultan" in wh["note"]
        d = _detail(owner, g["id"])
        assert d["summary"]["paid_amount"] == 980_000  # potongan TIDAK dialokasikan / bukan kas
        assert d["summary"]["withholding_pending"] == 20_000
        up = requests.put(f"{API}/booking-groups/{g['id']}/payments/{r.json()['id']}/withholding", headers=owner,
                          json={"amount": 20_000, "bukti_potong_no": "BP-001", "status": "received"}, timeout=30)
        assert up.status_code == 200 and up.json()["summary"]["withholding_pending"] == 0
        _cash_invariant(db, g["id"])
    finally:
        _cleanup(db, g["id"])


# ------------------------------------------------------------------------------------------- H-06 kwitansi

def test_group_receipt_per_transfer_with_stamp_duty_flag(owner, fleet):
    """H-06: dulu kwitansi per BARIS alokasi (satu transfer → N kwitansi), tanpa penanda meterai. Kini satu
    kwitansi bernomor per penerimaan; > Rp5.000.000 bertanda wajib meterai (Rp5.000.000 pas tidak)."""
    db = _db()
    g = _create(owner, fleet, n=3, price=4_000_000)
    try:
        big = _pay(owner, g["id"], 6_000_000).json()
        exact = _pay(owner, g["id"], 5_000_000).json()
        r1 = requests.post(f"{API}/booking-groups/{g['id']}/payments/{big['id']}/receipt", headers=owner, timeout=30)
        assert r1.status_code == 200, r1.text
        rc = r1.json()
        assert rc["receipt_no"] and rc["stamp_duty_required"] is True and rc["stamp_duty_borne_by"] == "company"
        again = requests.post(f"{API}/booking-groups/{g['id']}/payments/{big['id']}/receipt", headers=owner, timeout=30)
        assert again.json()["receipt_no"] == rc["receipt_no"]
        r2 = requests.post(f"{API}/booking-groups/{g['id']}/payments/{exact['id']}/receipt", headers=owner, timeout=30)
        assert r2.json()["stamp_duty_required"] is False and r2.json()["receipt_no"] != rc["receipt_no"]
        pdf = requests.get(f"{API}/booking-groups/{g['id']}/payments/{big['id']}/receipt/pdf", headers=owner, timeout=60)
        assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
        line = db.payments.find_one({"group_payment_id": big["id"]})
        per_line = requests.post(f"{API}/payments/{line['id']}/receipt", headers=owner, timeout=30)
        assert per_line.status_code == 409  # bukan kwitansi per baris alokasi
    finally:
        _cleanup(db, g["id"])


# ------------------------------------------------------------------------------------------- H-07 invoice grup

def test_group_invoice_exclusive_and_paid_basis_not_double_counted(owner, fleet):
    db = _db()
    g = _create(owner, fleet, n=3, price=1_000_000)
    try:
        total = g["summary"]["total_amount"]
        r = requests.post(f"{API}/booking-groups/{g['id']}/invoices", headers=owner, json={"kind": "full"}, timeout=30)
        assert r.status_code == 200, r.text
        inv = r.json()
        assert inv["scope"] == "group" and inv["booking_id"] is None and len(inv["booking_ids"]) == 3
        assert inv["amount"] == total and len(inv["lines"]) == 3
        assert requests.post(f"{API}/booking-groups/{g['id']}/invoices", headers=owner, json={"kind": "full"},
                             timeout=30).status_code == 409  # invoice grup terbuka belum dibayar
        child = g["bookings"][0]["id"]
        unit = requests.post(f"{API}/invoices", headers=owner, json={"booking_id": child, "kind": "full"}, timeout=30)
        assert unit.status_code == 409  # INV-G8: tak ada invoice non-denda per unit utk anak grup
        _pay(owner, g["id"], total // 2)
        assert db.invoices.find_one({"id": inv["id"]})["status"] == "partial"
        from services.finance_automation import reconciliation, sync_invoice_statuses
        _run(sync_invoice_statuses)
        assert db.invoices.find_one({"id": inv["id"]})["status"] == "partial"  # tidak turun ke 'sent'
        item = next(i for i in _run(reconciliation)["items"] if i["invoice_id"] == inv["id"])
        assert item["paid"] == total // 2 and item["group_id"] == g["id"]
        _pay(owner, g["id"], total - total // 2)
        assert db.invoices.find_one({"id": inv["id"]})["status"] == "paid"
        pdf = requests.get(f"{API}/invoices/{inv['id']}/pdf", headers=owner, timeout=60)
        assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
        rows = requests.get(f"{API}/bookings", headers=owner, timeout=30).json()
        assert next(b for b in rows if b["id"] == child)["has_invoice"] is True
    finally:
        _cleanup(db, g["id"])


# ------------------------------------------------------------------------------------------- H-10 batal sebagian

def test_partial_cancel_reallocates_then_refunds_without_fake_cash(owner, fleet):
    """H-10: dulu unit berbayar dibatalkan per unit (refund palsu + bayar ulang) atau ditolak. Kini denda →
    realokasi (pasangan Σ=0, non-kas) → refund; preview = eksekusi; jalur tunggal → 409."""
    db = _db()
    g = _create(owner, fleet, n=3, require_dp=True, price=2_000_000)
    try:
        assert _pay(owner, g["id"], 2_500_000).json()["confirmed_units"] == 3
        kids = sorted(_detail(owner, g["id"])["bookings"], key=lambda b: b["group_index"])
        u1, u2, u3 = kids
        assert (u1["paid_amount"], u2["paid_amount"], u3["paid_amount"]) == (1_300_000, 600_000, 600_000)
        body = {"booking_ids": [u1["id"]], "fees": [{"booking_id": u1["id"], "fee": 200_000}],
                "reason": "uji", "idempotency_key": str(uuid.uuid4())}
        pv = requests.post(f"{API}/booking-groups/{g['id']}/cancel-units/preview", headers=owner, json=body, timeout=30)
        assert pv.status_code == 200, pv.text
        plan = pv.json()
        assert plan["realloc_total"] == 1_100_000 and plan["refund_total"] == 0 and plan["retained_total"] == 200_000
        assert requests.post(f"{API}/bookings/{u2['id']}/cancel", headers=owner, json={}, timeout=30).status_code == 409
        assert requests.post(f"{API}/bookings/{u2['id']}/reschedule", headers=owner, timeout=30, json={
            "start_datetime": u2["start_datetime"], "end_datetime": u2["end_datetime"]}).status_code == 409
        for _ in range(2):  # kunci sama = satu operasi
            ex = requests.post(f"{API}/booking-groups/{g['id']}/cancel-units", headers=owner, json=body, timeout=60)
            assert ex.status_code == 200, ex.text
        by = {b["id"]: b for b in db.bookings.find({"group_id": g["id"]})}
        assert by[u1["id"]]["status"] == "cancelled" and by[u1["id"]]["paid_amount"] == 200_000  # INV-G9
        assert by[u2["id"]]["paid_amount"] == 1_700_000 and by[u3["id"]]["paid_amount"] == 600_000
        realloc = list(db.payments.find({"booking_id": {"$in": list(by)}, "type": "realokasi"}))
        assert len(realloc) == 2 and sum(p["amount"] for p in realloc) == 0
        assert {p["cash_effect"] for p in realloc} == {"none"}
        assert not db.payments.find_one({"booking_id": {"$in": list(by)}, "type": "refund"})
        fee_inv = db.invoices.find_one({"booking_id": u1["id"], "type": "cancellation_fee"})
        assert fee_inv and fee_inv["status"] == "paid"
        assert db.group_ops.count_documents({"group_id": g["id"], "kind": "cancel_units", "state": "applied"}) == 1
        assert db.events.count_documents({"type": "booking.cancelled", "ref_id": g["id"]}) == 1
        assert db.events.count_documents({"type": "booking.cancelled", "ref_id": u1["id"]}) == 0
        _cash_invariant(db, g["id"])
        # Sisa unit dibatalkan tanpa denda → tak ada unit penerima → refund seluruhnya (kas keluar).
        rest = requests.post(f"{API}/booking-groups/{g['id']}/cancel-units", headers=owner, timeout=60, json={
            "booking_ids": [u2["id"], u3["id"]], "idempotency_key": str(uuid.uuid4())})
        assert rest.status_code == 200, rest.text
        refunds = list(db.payments.find({"booking_id": {"$in": list(by)}, "type": "refund"}))
        assert sum(p["amount"] for p in refunds) == -2_300_000 and {p["cash_effect"] for p in refunds} == {"out"}
        assert rest.json()["summary"]["status"] == "cancelled"
        _cash_invariant(db, g["id"])
    finally:
        _cleanup(db, g["id"])


def test_partial_cancel_reallocates_dp_first_and_confirms_group(owner, fleet):
    """Uang unit batal menutup DP unit hold lain DULU (DP-dulu), lalu gerbang DP grup mengonfirmasi serentak."""
    db = _db()
    g = _create(owner, fleet, n=3, require_dp=True, price=2_000_000)
    try:
        assert _pay(owner, g["id"], 1_200_000).json()["confirmed_units"] == 0  # DP u1+u2, u3 belum
        kids = sorted(_detail(owner, g["id"])["bookings"], key=lambda b: b["group_index"])
        ex = requests.post(f"{API}/booking-groups/{g['id']}/cancel-units", headers=owner, timeout=60, json={
            "booking_ids": [kids[0]["id"]], "idempotency_key": str(uuid.uuid4())})
        assert ex.status_code == 200, ex.text
        st = {b["id"]: b for b in db.bookings.find({"group_id": g["id"]})}
        assert st[kids[2]["id"]]["paid_amount"] == 600_000
        assert st[kids[1]["id"]]["status"] == st[kids[2]["id"]]["status"] == "confirmed"
        assert db.events.count_documents({"type": "booking.confirmed", "ref_id": kids[1]["id"]}) <= 1
        _cash_invariant(db, g["id"])
    finally:
        _cleanup(db, g["id"])


def test_plan_cancellation_properties():
    """Properti acak (port r5/alokasi_ideal): Σ retained + Σ dipindah + Σ refund == Σ terbayar unit batal;
    tujuan tak pernah melebihi sisa tagihannya; Σ realokasi = Σ diterima unit tersisa."""
    from services.group_ops import plan_cancellation
    rnd = random.Random(7)
    for _ in range(400):
        n = rnd.randint(2, 8)
        kids = []
        for i in range(n):
            total = rnd.randint(1, 50) * 100_000
            kids.append({"id": f"b{i}", "code": f"B{i}", "group_index": i + 1,
                         "status": rnd.choice(["hold", "confirmed", "completed", "cancelled"]),
                         "total_amount": total, "paid_amount": rnd.randint(0, total), "dp_amount": total * 3 // 10,
                         "start_datetime": f"2030-01-0{rnd.randint(1, 9)}T00:00:00+00:00"})
        cancel = [k["id"] for k in kids if k["status"] in ("hold", "confirmed") and rnd.random() < 0.5]
        if not cancel:
            continue
        fees = {c: rnd.randint(0, 3) * 100_000 for c in cancel}
        plan = plan_cancellation(kids, cancel, fees, reallocate=rnd.random() < 0.8)
        paid = sum(k["paid_amount"] for k in kids if k["id"] in cancel)
        assert plan["retained_total"] + plan["realloc_total"] + plan["refund_total"] == paid
        by = {k["id"]: k for k in kids}
        got = {}
        for m in plan["moves"]:
            assert m["to"] not in cancel and by[m["to"]]["status"] != "cancelled"
            got[m["to"]] = got.get(m["to"], 0) + m["amount"]
        for bid, amt in got.items():
            assert by[bid]["paid_amount"] + amt <= by[bid]["total_amount"]


# ------------------------------------------------------------------------------------------- H-14

def test_package_split_weighted_and_reschedule_subset(owner, fleet):
    """H-14: dulu tak ada harga paket & jadwal ulang grup (per unit tak diblok). Kini paket dibagi berbobot
    tarif (Σ share = paket, INV-G16), jadwal ulang subset satu operasi + satu WA; bentrok antar-unit ditolak."""
    from services.group_ops import split_package
    assert split_package(5_000_000, [1, 1, 1], [0, 1, 2]) == [1_666_667, 1_666_667, 1_666_666]
    assert sum(split_package(7_777_777, [3, 5, 11, 0], [3, 2, 1, 0])) == 7_777_777
    db = _db()
    start, end = _period()
    q = requests.post(f"{API}/booking-groups/quote", headers=owner, timeout=30, json={
        "customer_id": fleet["customer"]["id"], "pricing_mode": "package", "package_total": 3_000_000,
        "units": [{"vehicle_id": v["id"], "start_datetime": start, "end_datetime": end, "base_price": p}
                  for v, p in zip(fleet["vehicles"][:3], (1_000_000, 2_000_000, 3_000_000))]})
    assert q.status_code == 200, q.text
    assert [u["package_share"] for u in q.json()["units"]] == [500_000, 1_000_000, 1_500_000]
    g = _create(owner, fleet, n=3, price=[1_000_000, 2_000_000, 3_000_000], period=(start, end),
                pricing_mode="package", package_total=3_000_000)
    try:
        kids = sorted(g["bookings"], key=lambda b: b["group_index"])
        assert sum(b["package_share"] for b in kids) == 3_000_000 == g["summary"]["total_amount"]
        assert g["pricing_mode"] == "package"
        new_s = (datetime.fromisoformat(start) + timedelta(days=20)).isoformat()
        new_e = (datetime.fromisoformat(end) + timedelta(days=20)).isoformat()
        clash = requests.post(f"{API}/booking-groups/{g['id']}/reschedule", headers=owner, timeout=60, json={
            "units": [{"booking_id": kids[0]["id"], "start_datetime": start, "end_datetime": end,
                       "vehicle_id": kids[1]["vehicle_id"]}]})
        assert clash.status_code == 400 and "armada sama" in clash.json()["detail"]
        naive = requests.post(f"{API}/booking-groups/{g['id']}/reschedule", headers=owner, timeout=60, json={
            "units": [{"booking_id": kids[1]["id"], "start_datetime": new_s[:19], "end_datetime": new_e[:19]}]})
        assert naive.status_code == 400  # H-16: waktu tanpa zona ditolak
        r = requests.post(f"{API}/booking-groups/{g['id']}/reschedule", headers=owner, timeout=60, json={
            "units": [{"booking_id": kids[1]["id"], "start_datetime": new_s, "end_datetime": new_e}],
            "reason": "uji", "idempotency_key": str(uuid.uuid4())})
        assert r.status_code == 200, r.text
        moved = db.bookings.find_one({"id": kids[1]["id"]})
        assert moved["start_datetime"][:16] == new_s[:16] and moved["total_amount"] == 1_000_000
        assert db.bookings.find_one({"id": kids[0]["id"]})["start_datetime"][:16] == start[:16]
        assert db.events.count_documents({"type": "booking.rescheduled", "ref_id": g["id"]}) == 1
        assert sum(b["total_amount"] for b in db.bookings.find({"group_id": g["id"]})) == 3_000_000
    finally:
        _cleanup(db, g["id"])


def test_reschedule_reprice_per_unit_then_titipan_applies(owner, fleet):
    """Harga ulang per unit (tarif periode baru) + titipan yang tadinya tak muat kini bisa dialokasikan."""
    db = _db()
    g = _create(owner, fleet, n=2)
    try:
        total = g["summary"]["total_amount"]
        gp = _pay(owner, g["id"], total + 300_000, accept_unapplied=True).json()
        kids = sorted(g["bookings"], key=lambda b: b["group_index"])
        s = datetime.fromisoformat(kids[0]["start_datetime"]) + timedelta(days=40)
        r = requests.post(f"{API}/booking-groups/{g['id']}/reschedule", headers=owner, timeout=60, json={
            "units": [{"booking_id": kids[0]["id"], "start_datetime": s.isoformat(),
                       "end_datetime": (s + timedelta(days=6)).isoformat()}], "reprice": True})
        assert r.status_code == 200, r.text
        assert r.json()["summary"]["total_amount"] > total
        ap = requests.post(f"{API}/booking-groups/{g['id']}/unapplied/apply", headers=owner, timeout=60,
                           json={"group_payment_id": gp["id"], "idempotency_key": str(uuid.uuid4())})
        assert ap.status_code == 200, ap.text
        src = db.group_payments.find_one({"id": gp["id"]})
        assert src["unapplied_amount"] == 0 and len(src["plan"]) > len(gp["plan"])
        _cash_invariant(db, g["id"])
    finally:
        _cleanup(db, g["id"])


# ------------------------------------------------------------------------------------------- H-08

def test_active_op_lease_and_event_outbox_and_crash_resume(owner, fleet):
    """H-08: (a) operasi grup kedua saat `active_op` berlaku → 409, lease habis → boleh; (b) event dibuat yang
    hilang karena crash sesudah aktivasi dikirim penyapu; (c) crash di antara tulis baris & `$inc` → lanjut
    tanpa ganda."""
    db = _db()
    g = _create(owner, fleet, n=2, require_dp=True, price=1_000_000)
    try:
        future = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        db.booking_groups.update_one({"id": g["id"]}, {"$set": {"active_op": {
            "id": "gop_other", "kind": "cancel_units", "owner": "x", "lease_until": future}}})
        busy = _pay(owner, g["id"], 100_000)
        assert busy.status_code == 409 and "sedang diproses" in busy.json()["detail"]
        db.booking_groups.update_one({"id": g["id"]}, {"$set": {"active_op.lease_until": "2020-01-01T00:00:00+00:00"}})
        assert _pay(owner, g["id"], 100_000).status_code == 200
        assert db.booking_groups.find_one({"id": g["id"]})["active_op"] is None
        # (b) outbox: event dibuat hilang (crash setelah aktivasi)
        db.events.delete_many({"ref_id": g["id"], "type": "booking.hold_created"})
        db.booking_groups.update_one({"id": g["id"]}, {"$set": {"created_event_at": None,
                                                                "updated_at": "2020-01-01T00:00:00+00:00"}})
        from services.booking_groups import sweep
        _run(sweep)
        assert db.events.count_documents({"ref_id": g["id"], "type": "booking.hold_created"}) == 1
        assert db.booking_groups.find_one({"id": g["id"]})["created_event_at"]
        # (c) penerimaan `planned` yang barisnya sudah tertulis tapi `$inc` belum (crash) → penyapu melanjutkan
        kid = sorted(g["bookings"], key=lambda b: b["group_index"])[1]
        gpid = f"gpy_t{_tag()}"
        db.group_payments.insert_one({
            "id": gpid, "group_id": g["id"], "group_code": g["code"], "kind": "receipt", "amount": 50_000,
            "method": "transfer", "note": "", "state": "planned", "unapplied_amount": 0, "titipan_refunded": 0,
            "titipan_refunds": [], "applications": [], "event_at": None, "paid_at": "2026-12-16T00:00:00+00:00",
            "plan": [{"line_no": 1, "booking_id": kid["id"], "code": kid["code"], "amount": 50_000, "type": "dp"}],
            "created_at": "2020-01-01T00:00:00+00:00"})
        db.payments.insert_one({"id": f"pay_t{_tag()}", "booking_id": kid["id"], "amount": 50_000, "type": "dp",
                                "method": "transfer", "cash_effect": "in", "group_line": True,
                                "idempotency_key": f"gp:{gpid}:1", "group_id": g["id"], "group_payment_id": gpid,
                                "paid_at": "2026-12-16T00:00:00+00:00"})
        before = db.bookings.find_one({"id": kid["id"]})["paid_amount"]
        _run(sweep)
        _run(sweep)
        assert db.group_payments.find_one({"id": gpid})["state"] == "applied"
        assert db.bookings.find_one({"id": kid["id"]})["paid_amount"] == before + 50_000
        assert db.payments.count_documents({"idempotency_key": f"gp:{gpid}:1"}) == 1
        _cash_invariant(db, g["id"])
    finally:
        _cleanup(db, g["id"])


# ------------------------------------------------------------------------------------------- H-11

def test_public_group_page_token_allowlist_and_group_proof(owner, fleet):
    db = _db()
    g = _create(owner, fleet, n=2, require_dp=True, price=1_000_000)
    try:
        link = requests.get(f"{API}/booking-groups/{g['id']}/public-link", headers=owner, timeout=30).json()
        tok = link["token"]
        assert link["path"].startswith("/booking/group?code=") and db.booking_groups.find_one(
            {"id": g["id"], "public_token": {"$exists": True}}) is None  # token tidak disimpan
        pub = requests.get(f"{API}/public/booking/group/{g['code']}", params={"token": tok}, timeout=30)
        assert pub.status_code == 200, pub.text
        text = pub.text
        for leak in (fleet["customer"]["phone"], fleet["customer"]["id"], g["id"], "customer_id", "media_url"):
            assert leak not in text
        assert pub.json()["dp_outstanding"] == g["summary"]["dp_required"] and len(pub.json()["units"]) == 2
        assert requests.get(f"{API}/public/booking/group/{g['code']}", params={"token": "1.salah"},
                            timeout=30).status_code == 404
        lk = requests.post(f"{API}/public/booking/group/lookup", timeout=30,
                           json={"code": g["code"], "phone": fleet["customer"]["phone"]})
        assert lk.status_code == 200 and lk.json()["token"] == tok
        assert requests.post(f"{API}/public/booking/group/lookup", timeout=30,
                             json={"code": g["code"], "phone": "081200000000"}).status_code == 404
        # Anak grup: halaman per unit tidak menerima bukti/batal (KP-31)
        from services.booking_public import status_payload
        child = db.bookings.find_one({"group_id": g["id"]}, {"_id": 0})
        sp = _run(lambda d: status_payload(d, child))
        assert sp["group_code"] == g["code"] and sp["can_upload_proof"] is False and sp["can_cancel"] is False
        up = requests.post(f"{API}/public/booking/group/{g['code']}/proof", timeout=60,
                           data={"token": tok, "amount": str(g["summary"]["dp_required"])},
                           files={"image": ("bukti.png", PNG, "image/png")})
        assert up.status_code == 200, up.text
        pid = up.json()["proof"]["id"]
        again = requests.post(f"{API}/public/booking/group/{g['code']}/proof", timeout=60, data={"token": tok},
                              files={"image": ("bukti.png", PNG, "image/png")})
        assert again.status_code == 400  # satu bukti menunggu per grup
        q = requests.get(f"{API}/bookings/payment-proofs", headers=owner, timeout=30).json()
        row = next(p for p in q["proofs"] if p["id"] == pid)
        assert row["booking"]["code"] == g["code"] and row["booking"]["is_group"] is True
        for _ in range(2):  # verifikasi lewat antrean lama (/bookings/{gid}/proofs/...) → pembayaran grup proof:{id}
            v = requests.post(f"{API}/bookings/{g['id']}/proofs/{pid}/verify", headers=owner, json={}, timeout=60)
            assert v.status_code == 200, v.text
        assert db.group_payments.count_documents({"idempotency_key": f"proof:{pid}"}) == 1
        assert {b["status"] for b in db.bookings.find({"group_id": g["id"]})} == {"confirmed"}
        rot = requests.post(f"{API}/booking-groups/{g['id']}/public-link/rotate", headers=owner, timeout=30).json()
        assert rot["token"] != tok and requests.get(f"{API}/public/booking/group/{g['code']}", params={
            "token": tok}, timeout=30).status_code == 404
        old = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
        db.bookings.update_many({"group_id": g["id"]}, {"$set": {"status": "completed", "end_datetime": old}})
        assert requests.get(f"{API}/public/booking/group/{g['code']}", params={"token": rot["token"]},
                            timeout=30).status_code == 410
    finally:
        _cleanup(db, g["id"])


# ------------------------------------------------------------------------------------------- H-12

def test_customer_wa_dampened_per_unit_and_aggregated_per_group(owner, fleet):
    db = _db()
    g = _create(owner, fleet, n=2, price=1_000_000, period=_period(days=1, hours_from_now=10))
    try:
        kids = sorted(g["bookings"], key=lambda b: b["group_index"])
        for k, d in zip(kids, fleet["drivers"]):
            r = requests.post(f"{API}/dispatch/{k['id']}/assign", headers=owner, timeout=60,
                              json={"driver_id": d["id"], "vehicle_id": k["vehicle_id"]})
            assert r.status_code == 200, r.text
        per_unit = list(db.events.find({"type": "trip.assigned", "ref_id": {"$in": [k["id"] for k in kids]}}))
        assert len(per_unit) == 2
        runs = list(db.automation_runs.find({"event_id": {"$in": [e["id"] for e in per_unit]}}))
        wa = [a for r_ in runs for a in r_.get("actions") or [] if a.get("type") == "send_wa"]
        assert wa and all(a["status"] == "skipped" and "diredam" in a["detail"] for a in wa)
        assert db.events.count_documents({"type": "trip.assigned", "ref_id": g["id"]}) == 1  # satu WA grup
        from services.notifications import scan
        _run(scan)
        assert db.events.count_documents({"type": "booking.departure_due", "ref_id": g["id"]}) == 1
        from services.booking_groups import review_target
        assert _run(lambda d: review_target(d, kids[0])) is None  # belum semua selesai → belum ada ulasan
        from services.events import emit
        db.bookings.update_one({"id": kids[0]["id"]}, {"$set": {"status": "completed"}})
        _run(lambda d: emit(d, "trip.completed", {"booking_id": kids[0]["id"], "code": kids[0]["code"]},
                            ref_type="booking", ref_id=kids[0]["id"], dedupe_key=f"trip.completed:{kids[0]['id']}"))
        assert db.events.count_documents({"type": "trip.completed", "ref_id": g["id"]}) == 0
        db.bookings.update_one({"id": kids[1]["id"]}, {"$set": {"status": "completed"}})
        _run(lambda d: emit(d, "trip.completed", {"booking_id": kids[1]["id"], "code": kids[1]["code"]},
                            ref_type="booking", ref_id=kids[1]["id"], dedupe_key=f"trip.completed:{kids[1]['id']}"))
        assert db.events.count_documents({"type": "trip.completed", "ref_id": g["id"]}) == 1
        tgt = _run(lambda d: review_target(d, db.bookings.find_one({"id": kids[1]["id"]}, {"_id": 0})))
        assert tgt["id"] == kids[0]["id"] and tgt["code"] == g["code"]  # satu ulasan per grup
    finally:
        _cleanup(db, g["id"])


# ------------------------------------------------------------------------------------------- H-15

def test_legacy_e20_group_migrated_per_unit_idempotent(owner, fleet):
    db = _db()
    tag = _tag()
    gid = f"grp_{tag}{tag}"
    s, e = _period()
    rows = [{"id": f"bk_lg{tag}{i}", "code": f"LG-{tag}-{i}", "customer_id": fleet["customer"]["id"],
             "customer_name": fleet["customer"]["name"], "vehicle_id": None, "status": "confirmed",
             "start_datetime": s, "end_datetime": e, "total_amount": 1_000_000, "paid_amount": 0,
             "group_id": gid, "group_index": i + 1, "group_size": 2, "created_at": "2026-01-01T00:00:00+00:00"}
            for i in range(2)]
    db.bookings.insert_many([dict(r) for r in rows])
    try:
        from services.booking_groups import migrate_legacy
        assert _run(migrate_legacy) >= 1
        grp_doc = db.booking_groups.find_one({"id": gid})
        assert grp_doc["finance_mode"] == "per_unit_legacy" and grp_doc["code"].startswith("GRP-")
        assert {b["group_finance_mode"] for b in db.bookings.find({"group_id": gid})} == {"per_unit_legacy"}
        _run(migrate_legacy)
        assert db.booking_groups.count_documents({"id": gid}) == 1
        per_unit = requests.post(f"{API}/payments", headers=owner, timeout=30,
                                 json={"booking_id": rows[0]["id"], "amount": 1000, "type": "dp"})
        assert per_unit.status_code == 200, per_unit.text  # rombongan lama TETAP dibayar per unit
        assert _pay(owner, gid, 1000).status_code == 409
        assert _detail(owner, gid)["finance_mode"] == "per_unit_legacy"
    finally:
        db.payments.delete_many({"booking_id": {"$in": [r["id"] for r in rows]}})
        _cleanup(db, gid)


# ------------------------------------------------------------------------------------------- H-16

def test_group_validation_offset_customer_and_note(owner, fleet):
    db = _db()
    s, e = _period()
    base = {"customer_id": fleet["customer"]["id"], "require_dp": False, "idempotency_key": str(uuid.uuid4())}
    units = [{"vehicle_id": v["id"], "start_datetime": s, "end_datetime": e, "base_price": 1_000_000}
             for v in fleet["vehicles"][:2]]
    naive = requests.post(f"{API}/booking-groups", headers=owner, timeout=30, json={
        **base, "units": [{**u, "start_datetime": s[:19], "end_datetime": e[:19]} for u in units]})
    assert naive.status_code == 400 and "zona" in naive.json()["detail"]
    other = requests.post(f"{API}/booking-groups", headers=owner, timeout=30, json={
        **base, "idempotency_key": str(uuid.uuid4()),
        "units": [units[0], {**units[1], "customer_id": "cus_lain"}]})
    assert other.status_code == 400 and "pelanggan yang sama" in other.json()["detail"]
    too_many = requests.post(f"{API}/booking-groups", headers=owner, timeout=30, json={
        **base, "units": [units[0]] * 31})
    assert too_many.status_code == 422
    g = _create(owner, fleet, n=2, price=1_000_000, note="catatan grup rahasia")
    try:
        assert {b.get("notes") for b in db.bookings.find({"group_id": g["id"]})} == {""}  # C-17
        assert db.booking_groups.find_one({"id": g["id"]})["note"] == "catatan grup rahasia"
    finally:
        _cleanup(db, g["id"])


def test_interrupted_cancel_op_resumed_by_sweeper_once(owner, fleet):
    """H-08/H-10: proses mati SESUDAH status unit berubah tetapi SEBELUM uang dipindah → penyapu melanjutkan
    rencana tersimpan (bukan menghitung ulang), sekali saja."""
    db = _db()
    g = _create(owner, fleet, n=2, price=1_000_000)
    try:
        _pay(owner, g["id"], 1_500_000)
        u1, u2 = sorted(_detail(owner, g["id"])["bookings"], key=lambda b: b["group_index"])
        plan = requests.post(f"{API}/booking-groups/{g['id']}/cancel-units/preview", headers=owner, timeout=30,
                             json={"booking_ids": [u1["id"]]}).json()
        assert plan["realloc_total"] == 500_000 and plan["refund_total"] == 500_000
        opid = f"gop_t{_tag()}"
        old = "2020-01-01T00:00:00+00:00"
        db.group_ops.insert_one({
            "id": opid, "group_id": g["id"], "group_code": g["code"], "kind": "cancel_units", "state": "applying",
            "plan": {k: plan[k] for k in ("units", "moves", "reallocate", "fee_total", "retained_total",
                                          "realloc_total", "refund_total")},
            "params": {"booking_ids": [u1["id"]], "fees": {}, "reallocate": True, "refund_method": "transfer",
                       "reason": "crash", "realloc_gp_id": f"gpy_r{_tag()}", "refund_gp_id": f"gpy_f{_tag()}"},
            "idempotency_key": None, "actor": None, "created_at": old, "finished_at": None, "event_at": None})
        db.bookings.update_one({"id": u1["id"]}, {"$set": {"status": "cancelled", "group_op_id": opid}})  # langkah 1 sudah
        from services.booking_groups import sweep
        _run(sweep)
        _run(sweep)
        assert db.group_ops.find_one({"id": opid})["state"] == "applied"
        by = {b["id"]: b for b in db.bookings.find({"group_id": g["id"]})}
        assert by[u1["id"]]["paid_amount"] == 0 and by[u2["id"]]["paid_amount"] == 1_000_000
        assert db.payments.count_documents({"booking_id": u1["id"], "type": "refund"}) == 1
        assert db.events.count_documents({"type": "booking.cancelled", "ref_id": g["id"]}) == 1
        _cash_invariant(db, g["id"])
    finally:
        _cleanup(db, g["id"])
