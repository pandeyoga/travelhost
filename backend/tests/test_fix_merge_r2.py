"""Regresi celah SEMANTIK saat menggabungkan perbaikan putaran 2 (keuangan2 × grup2 × infra).

Masing-masing cabang lulus tesnya sendiri; celah muncul di pertemuan keduanya:
  1. Pembalik penerimaan grup (L-18, keuangan2) × pemeriksa INV-G (grup2): penerimaan yang dibalik
     dilaporkan G3 (titipan dibalik tak dihitung) & G12 (nominal pembalik tak dihitung) → alarm palsu.
  2. Baris payment `pending` (L-72, keuangan2) × pemantau integritas (infra): Σ payments menghitung baris
     yang belum berlaku → "paid ≠ Σpay" palsu.
  3. Pemasukan di Ringkasan/Analitik/Payroll = Σ SEMUA baris payments, sedangkan Keuangan → Laba-Rugi =
     definisi KAS (tanpa non-kas PPh 23, refund saat ditransfer, tanpa `pending`) → dua angka untuk bulan
     yang sama. Kini satu sumber: `services.finance.cash_payments_match` / `CASH_PAYMENTS_BASE`.
"""
import uuid

import requests

from test_audit_fixes_r6b import API, _db, _run
from test_fix_grup import _cleanup as _group_cleanup
from test_fix_grup import _create as _group_create
from test_fix_grup import _pay as _group_pay
from test_fix_grup import fleet, owner  # noqa: F401 — fixture modul


def _group_findings(code: str) -> dict:
    from services import group_integrity

    async def go(db):
        return await group_integrity.compute(db, sample=None)
    res = _run(go)
    return {k: [s for s in v if code in s] for k, v in res["samples"].items() if any(code in s for s in v)}


def test_reversed_group_receipt_with_titipan_is_not_flagged_by_group_integrity(owner, fleet):  # noqa: F811
    g = _group_create(owner, fleet, n=2, price=1_000_000)
    db = _db()
    try:
        total = g["summary"]["total_amount"]
        r = _group_pay(owner, g["id"], total + 300_000, accept_unapplied=True)
        assert r.status_code == 200, r.text
        assert _group_findings(g["code"]) == {}, "grup sehat sebelum pembalik"
        rv = requests.post(f"{API}/booking-groups/{g['id']}/payments/{r.json()['id']}/reverse", headers=owner,
                           json={"reason": "transfer milik grup lain"}, timeout=60)
        assert rv.status_code == 200, rv.text
        assert _group_findings(g["code"]) == {}, "pembalik sah tidak boleh memicu INV-G3/G12"
    finally:
        _group_cleanup(db, g["id"])


def test_integrity_monitor_ignores_pending_payment_rows():
    from services import integrity_monitor
    db, tag = _db(), uuid.uuid4().hex[:8]
    bid = f"bk_mr2_{tag}"
    db.bookings.insert_one({"id": bid, "code": f"MR2-{tag}", "status": "confirmed", "total_amount": 500_000,
                            "paid_amount": 0, "customer_id": f"cus_{tag}"})
    db.payments.insert_one({"id": f"pay_mr2_{tag}", "booking_id": bid, "amount": 200_000, "type": "dp",
                            "apply_state": "pending", "cash_effect": "in", "paid_at": "2026-12-16T03:00:00+00:00"})
    try:
        res = _run(lambda adb: integrity_monitor.compute(adb, sample=100000))
        bad = [s for v in res["samples"].values() for s in v if f"MR2-{tag}" in s]
        assert bad == [], f"baris pending (belum berlaku) tidak boleh dianggap uang: {bad}"
    finally:
        db.payments.delete_many({"booking_id": bid})
        db.bookings.delete_one({"id": bid})


def test_reports_revenue_matches_pl_and_cash_definition(owner):  # noqa: F811
    """Periode kosong (2003-02) diisi: 1 bayar kas, 1 PPh 23 non-kas, 1 baris pending, 1 refund belum
    ditransfer. Laba-Rugi kas = hanya bayar kas; Ringkasan = Laba-Rugi menurut aturan utama ("saat lunas":
    booking 900 rb baru terbayar bersih 650 rb → DP ditahan, belum pendapatan)."""
    db, tag = _db(), uuid.uuid4().hex[:8]
    bid = f"bk_mr2r_{tag}"
    at = "2003-02-10T03:00:00+00:00"
    db.bookings.insert_one({"id": bid, "code": f"MR2R-{tag}", "status": "completed", "total_amount": 900_000,
                            "paid_amount": 700_000, "customer_id": f"cus_{tag}"})
    rows = [
        {"amount": 700_000, "type": "settlement", "cash_effect": "in"},
        {"amount": 50_000, "type": "withholding", "cash_effect": "none"},
        {"amount": 90_000, "type": "settlement", "cash_effect": "in", "apply_state": "pending"},
        {"amount": -100_000, "type": "refund", "cash_effect": "out", "refund_status": "pending"},
    ]
    db.payments.insert_many([{"id": f"pay_mr2r_{tag}_{i}", "booking_id": bid, "paid_at": at, **r}
                             for i, r in enumerate(rows)])
    try:
        s = requests.get(f"{API}/reports/summary?period=2003-02", headers=owner, timeout=30)
        assert s.status_code == 200, s.text
        cash = requests.get(f"{API}/finance/pl-full?period=2003-02&basis=cash", headers=owner, timeout=30).json()
        assert cash["revenue"] == 700_000, cash
        pl = requests.get(f"{API}/finance/pl-full?period=2003-02", headers=owner, timeout=30)
        assert pl.status_code == 200, pl.text
        pl_rev = pl.json().get("revenue")
        assert pl_rev == 0 and pl.json()["bridge"]["closing"] == 650_000, pl.json()
        assert s.json()["revenue_total"] == pl_rev
        assert s.json()["revenue_by_month"][-1] == {**s.json()["revenue_by_month"][-1], "month": "2003-02",
                                                    "revenue": pl_rev}
    finally:
        db.payments.delete_many({"booking_id": bid})
        db.bookings.delete_one({"id": bid})


# ------------------------------------------------------------------ L-18 (sisa): penyesuaian tagihan anak grup
def test_group_child_bill_adjustment_updates_group_total_and_reissues_open_group_invoice(owner, fleet):  # noqa: F811
    """Dulu 409 "penyesuaian grup belum tersedia". Kini: total unit berubah atomik di bawah lease grup, total grup
    (turunan) ikut, invoice grup TERBUKA di-void & terbit ulang dgn total baru; potongan tetap owner saja;
    unit `hold` ditolak (DP grup dihitung dari total unit)."""
    from test_audit_fixes_r6b import _login
    db, ops = _db(), _login("ops@demo.local")
    g = _group_create(owner, fleet, n=2, price=1_000_000)
    try:
        kid = db.bookings.find_one({"group_id": g["id"], "group_index": 1})
        before = g["summary"]["total_amount"]
        inv = requests.post(f"{API}/booking-groups/{g['id']}/invoices", headers=owner, json={"kind": "full"}, timeout=30)
        assert inv.status_code == 200, inv.text
        url = f"{API}/finance/bookings/{kid['id']}/adjustments"
        assert requests.post(url, headers=ops, json={"label": "Potongan", "amount": -50_000}, timeout=30).status_code == 403
        r = requests.post(url, headers=ops, json={"label": "Jam tambahan 3 jam", "amount": 150_000, "reason": "uji"},
                          timeout=60)
        assert r.status_code == 200, r.text
        assert r.json()["total_amount"] == kid["total_amount"] + 150_000
        assert r.json()["group_invoices_voided"] == [inv.json()["number"]]
        d = requests.get(f"{API}/booking-groups/{g['id']}", headers=owner, timeout=30).json()
        assert d["summary"]["total_amount"] == before + 150_000
        assert db.invoices.find_one({"id": inv.json()["id"]})["status"] == "void"
        new = db.invoices.find_one({"group_id": g["id"], "scope": "group", "status": {"$ne": "void"}})
        assert new and new["number"] != inv.json()["number"] and new["amount"] == before + 150_000
        assert _group_findings(g["code"]) == {}
    finally:
        _group_cleanup(db, g["id"])
    h = _group_create(owner, fleet, n=2, price=1_000_000, require_dp=True)
    try:
        kid = db.bookings.find_one({"group_id": h["id"], "group_index": 1})
        assert kid["status"] == "hold"
        r = requests.post(f"{API}/finance/bookings/{kid['id']}/adjustments", headers=owner,
                          json={"label": "BBM", "amount": 100_000}, timeout=30)
        assert r.status_code == 409 and "DP grup" in r.text
        assert db.bookings.find_one({"id": kid["id"]})["total_amount"] == kid["total_amount"]
    finally:
        _group_cleanup(db, h["id"])


# ------------------------------------------------------------------ L-29 (sisa): indeks unik kunci kecil + pemantau
def test_unique_small_keys_migration_dedupes_then_indexes_and_monitor_reports_missing():
    """Dulu `geocode_cache.q`, `numbering_rules.key`, `user_onboarding.user_id`, `subcharters.code` tanpa indeks
    unik (upsert bersamaan → kembar) dan tak ada yang memeriksa indeks wajib benar-benar terbentuk."""
    from motor.motor_asyncio import AsyncIOMotorClient

    from services import integrity_monitor, migrations
    from test_audit_fixes_r6b import ENV
    name = f"l29_{uuid.uuid4().hex[:8]}"

    async def go(_):
        client = AsyncIOMotorClient(ENV["MONGO_URL"])
        db = client[name]
        try:
            await db.geocode_cache.insert_many([{"q": "bromo", "updated_at": "2026-01-01"},
                                                {"q": "bromo", "updated_at": "2026-02-01", "result": "baru"}])
            await db.numbering_rules.insert_many([{"key": "invoice", "updated_at": "2026-01-01"},
                                                  {"key": "invoice", "updated_at": "2026-03-01", "prefix": "X"}])
            await db.user_onboarding.insert_many([{"user_id": "u1", "completed": ["a"], "created_at": "1"},
                                                  {"user_id": "u1", "completed": ["b"], "created_at": "2"}])
            await db.subcharters.insert_many([{"id": "s1", "code": "SC-0001", "created_at": "1"},
                                              {"id": "s2", "code": "SC-0001", "created_at": "2"}])
            missing_before = await integrity_monitor.missing_unique_indexes(db)
            res = await migrations.m_unique_small_keys(db)
            geo = await db.geocode_cache.find({}, {"_id": 0}).to_list(None)
            rules = await db.numbering_rules.find({}, {"_id": 0}).to_list(None)
            onb = await db.user_onboarding.find({}, {"_id": 0}).to_list(None)
            scs = await db.subcharters.find({}, {"_id": 0}).sort("id", 1).to_list(None)
            missing_after = await integrity_monitor.missing_unique_indexes(db)
            dup_err = None
            try:
                await db.geocode_cache.insert_one({"q": "bromo"})
            except Exception as exc:  # noqa: BLE001
                dup_err = type(exc).__name__
            return res, geo, rules, onb, scs, missing_before, missing_after, dup_err
        finally:
            await client.drop_database(name)
            client.close()
    res, geo, rules, onb, scs, before, after, dup_err = _run(go)
    assert res == {"geocode_cache": 1, "numbering_rules": 1, "user_onboarding": 1, "subcharters_renamed": 1}
    assert geo == [{"q": "bromo", "updated_at": "2026-02-01", "result": "baru"}]
    assert rules == [{"key": "invoice", "updated_at": "2026-03-01", "prefix": "X"}]
    assert len(onb) == 1 and onb[0]["completed"] == ["a", "b"]
    assert [s["code"] for s in scs] == ["SC-0001", "SC-0001-2"] and scs[1]["code_original"] == "SC-0001"
    assert dup_err == "DuplicateKeyError"
    for k in ("geocode_cache.q", "numbering_rules.key", "user_onboarding.user_id", "subcharters.code"):
        assert k in before and k not in after
    assert "bookings.code" in after  # DB kosong tanpa startup backend → indeks wajib lain terlapor hilang


def test_live_backend_has_every_required_unique_index(owner):  # noqa: F811
    r = requests.post(f"{API}/integrity/run", headers=owner, timeout=120)
    assert r.status_code == 200, r.text
    assert r.json()["missing_indexes"] == [], r.json()["missing_indexes"]
