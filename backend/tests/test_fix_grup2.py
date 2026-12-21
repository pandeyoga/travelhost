"""Regresi perbaikan audit 2026-12-16 — domain MULTI-UNIT ronde 2 (grup GRP-xxxx): sisa H-20 + fitur grup.

- H-20 (a) validator koleksi `$jsonSchema` grup (moderate/warn → bisa dinaikkan ke error),
  (b) INV-G1..G16 di pemeriksa baca-saja & pemantau terjadwal, (c) guardrail AST INV-GROUP-01.
- Perpanjang hold grup (semua unit hold serentak, idempoten, satu WA), detektor duplikat LUNAK pembayaran grup,
  laporan "transaksi vs unit" (L-65/C-11).
Butuh backend hidup + seed demo (pola test_fix_grup.py). Data uji ber-id acak & dibersihkan di `finally`;
skenario korupsi data memakai DB SEMENTARA (salinan grup nyata) yang dihapus sesudahnya.
"""
import asyncio
import json
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import requests

from test_fix_grup import (API, ENV, ROOT, _cash_invariant, _cleanup, _create, _db, _detail, _login, _pay,
                           _period, _run)

PY = sys.executable
SNAP_COLLS = ("booking_groups", "bookings", "group_payments", "group_ops", "payments", "invoices")


@pytest.fixture(scope="module")
def owner():
    return _login("owner@demo.local")


@pytest.fixture(scope="module")
def fleet():
    """4 armada + 1 pelanggan uji (id acak, pola test_fix_grup) — dihapus di akhir modul."""
    db = _db()
    tag = uuid.uuid4().hex[:8]
    vehicles = [{"id": f"veh_tg2{tag}{i}", "code": f"TG2-{tag}-{i}", "name": f"Uji Grup2 {tag} #{i}",
                 "plate_number": f"UJ2 {i}{tag[:3]}", "type": "hiace_premio", "capacity": 14, "status": "available",
                 "day_rate": 1_000_000, "publish_to_web": False, "created_at": "2026-12-16T00:00:00+00:00"}
                for i in range(4)]
    phone = f"0897{uuid.uuid4().int % 10**8:08d}"
    cust = {"id": f"cus_tg2{tag}", "name": f"PT Uji Grup2 {tag}", "phone": phone, "phone_normalized": "62" + phone[1:],
            "created_at": "2026-12-16T00:00:00+00:00"}
    db.vehicles.insert_many([dict(v) for v in vehicles])
    db.customers.insert_one(dict(cust))
    try:
        yield {"vehicles": vehicles, "drivers": [], "customer": cust}
    finally:
        db.vehicles.delete_many({"id": {"$in": [v["id"] for v in vehicles]}})
        db.customers.delete_one({"id": cust["id"]})


def _tmp(fn):
    """Jalankan `fn(db, name)` pada DB sementara (dihapus sesudahnya)."""
    from motor.motor_asyncio import AsyncIOMotorClient
    if not ENV.get("MONGO_URL"):
        pytest.skip("MONGO_URL tidak tersedia")
    name = f"{ENV.get('DB_NAME', 'test_database')}_g2_{uuid.uuid4().hex[:8]}"

    async def go():
        client = AsyncIOMotorClient(ENV["MONGO_URL"])
        try:
            return await fn(client[name], name)
        finally:
            await client.drop_database(name)
            client.close()
    return asyncio.run(go())


def _snapshot(db, gid):
    """Salinan data satu grup nyata (hasil alur API) — dasar skenario korupsi di DB sementara."""
    ids = [b["id"] for b in db.bookings.find({"group_id": gid}, {"id": 1})]
    return {
        "booking_groups": list(db.booking_groups.find({"id": gid}, {"_id": 0})),
        "bookings": list(db.bookings.find({"group_id": gid}, {"_id": 0})),
        "group_payments": list(db.group_payments.find({"group_id": gid}, {"_id": 0})),
        "group_ops": list(db.group_ops.find({"group_id": gid}, {"_id": 0})),
        "payments": list(db.payments.find({"booking_id": {"$in": ids}}, {"_id": 0})),
        "invoices": list(db.invoices.find({"$or": [{"group_id": gid}, {"booking_id": {"$in": ids}}]}, {"_id": 0})),
    }


async def _load(db, snap):
    for c in SNAP_COLLS:
        await db[c].delete_many({})
    for c, docs in snap.items():
        if docs:
            await db[c].insert_many([dict(d) for d in docs])


def _mine(res, code):
    """Temuan INV-G yang menyebut grup ini (DB uji bersama bisa berisi grup tes lain yang sedang berjalan)."""
    return {k: [s for s in v if code in s] for k, v in res["samples"].items() if any(code in s for s in v)}


# ============================================================================ H-20 (a) validator $jsonSchema

def test_group_collection_validators_warn_by_default_and_can_be_raised_to_error(monkeypatch):
    """H-20/G-01: dulu 0/78 koleksi punya validator. Kini tiga koleksi grup dipasangi `$jsonSchema` saat startup
    (moderate/warn: pelanggaran dicatat, tulis tidak diblokir); env `GROUP_VALIDATION_ACTION=error` menaikkannya."""
    from pymongo.errors import WriteError
    from services import group_integrity as gi
    live = _db()
    for c in gi.GROUP_COLLECTIONS:  # terpasang di DB backend saat startup (booking_groups.ensure_indexes)
        info = live.command("listCollections", filter={"name": c})["cursor"]["firstBatch"]
        assert info and info[0]["options"].get("validator"), c
        assert info[0]["options"]["validationLevel"] in ("moderate", "strict")

    async def go(db, _name):
        monkeypatch.delenv("GROUP_VALIDATION_ACTION", raising=False)
        out = await gi.ensure_validators(db)
        assert set(out.values()) == {"moderate/warn"}, out
        bad = {"id": "grp_bad", "code": "XX-1", "state": "bogus", "finance_mode": "group", "unit_count": 50,
               "created_at": "2026-12-16T00:00:00+00:00", "total_amount": 5}
        await db.booking_groups.insert_one(dict(bad))  # warn → tetap tersimpan (tidak mengunci usaha kecil)
        res = await gi.compute(db)
        assert res["counts"]["schema"] == 1 and "booking_groups:grp_bad" in res["samples"]["schema"]
        assert res["counts"]["G5"] == 1  # angka turunan tersimpan
        monkeypatch.setenv("GROUP_VALIDATION_ACTION", "error")
        assert set((await gi.ensure_validators(db)).values()) == {"moderate/error"}  # idempoten (collMod)
        with pytest.raises(WriteError):
            await db.booking_groups.insert_one({**bad, "id": "grp_bad2"})
        with pytest.raises(WriteError):  # tanda nominal per jenis: penerimaan wajib > 0
            await db.group_payments.insert_one({"id": "gpy_x", "group_id": "g", "kind": "receipt", "amount": -5,
                                                "state": "applied", "created_at": "2026-12-16T00:00:00+00:00"})
        await db.booking_groups.insert_one({"id": "grp_ok", "code": "GRP-0001", "state": "active",
                                            "finance_mode": "group", "unit_count": 2, "public_token_version": 1,
                                            "created_at": "2026-12-16T00:00:00+00:00", "active_op": None})
        monkeypatch.setenv("GROUP_VALIDATION_ACTION", "nilai-aneh")  # tak dikenal → bawaan aman
        assert gi.validation_mode() == ("moderate", "warn")
    _tmp(go)


# ============================================================================ H-20 (b) INV-G di pemeriksa & pemantau

def test_inv_g_checks_clean_on_real_flow_and_detect_each_corruption(owner, fleet):
    """H-20: INV-G1..G16 dulu hanya di spesifikasi. Kini dihitung dari data: alur API nyata (buat, bayar, titipan)
    → nol temuan; tiap korupsi yang mungkin terjadi di produksi (crash di sela, penulis liar) → terdeteksi."""
    from services import group_integrity as gi
    db = _db()
    g = _create(owner, fleet, n=3, require_dp=True, price=1_000_000)
    try:
        assert _pay(owner, g["id"], 100_000).status_code == 200  # DP unit pertama sebagian
        live = _run(lambda d: gi.compute(d, sample=None))
        assert not _mine(live, g["code"]), _mine(live, g["code"])
        snap = _snapshot(db, g["id"])
        kids = sorted(snap["bookings"], key=lambda b: b["group_index"])
        gp = next(p for p in snap["group_payments"] if p["kind"] == "receipt")
        ts = "2026-12-16T00:00:00+00:00"

        async def scenarios(t, _name):
            await _load(t, snap)
            base = await gi.compute(t)
            assert not any(base["counts"].values()), base["samples"]  # salinan bersih = nol temuan
            cases = {
                "G1": lambda: t.bookings.delete_one({"id": kids[2]["id"]}),
                "G2": lambda: t.bookings.insert_one({**{k: v for k, v in kids[0].items()}, "id": "bk_dup",
                                                     "code": "BK-DUP"}),
                "G3": lambda: t.group_payments.update_one({"id": gp["id"]}, {"$inc": {"unapplied_amount": 1000}}),
                "G4": lambda: t.group_payments.insert_one({
                    "id": "gpy_rl", "group_id": g["id"], "group_code": g["code"], "kind": "reallocation",
                    "amount": 0, "state": "applied", "plan": [{"line_no": 1, "booking_id": kids[0]["id"],
                                                                "amount": -5000}], "created_at": ts}),
                "G5": lambda: t.booking_groups.update_one({"id": g["id"]}, {"$set": {"total_amount": 1}}),
                "G6": lambda: t.bookings.update_one({"id": kids[1]["id"]},
                                                    {"$set": {"hold_expires_at": "2099-01-01T00:00:00+00:00"}}),
                "G7": lambda: asyncio.gather(*[t.bookings.update_one({"id": k["id"]}, {"$set": {
                    "paid_amount": k["dp_amount"]}}) for k in kids]),
                "G8": lambda: t.invoices.insert_many([
                    {"id": f"inv_g{i}", "number": f"INV-G{i}", "scope": "group", "group_id": g["id"],
                     "status": "sent", "type": "full"} for i in range(2)]),
                "G9": lambda: t.bookings.update_one({"id": kids[2]["id"]}, {"$set": {
                    "status": "cancelled", "paid_amount": 50_000, "cancellation_fee": 0}}),
                "G10": lambda: t.group_ops.insert_one({"id": "gop_x", "group_id": g["id"], "group_code": g["code"],
                                                       "kind": "cancel_units", "state": "needs_review", "plan": {},
                                                       "created_at": ts, "error": "uji"}),
                "G11": lambda: t.payments.insert_one({"id": "pay_liar", "booking_id": kids[1]["id"], "amount": 10}),
                "G12": lambda: t.payments.insert_one({"id": "pay_x", "booking_id": kids[0]["id"], "amount": 777,
                                                      "group_payment_id": gp["id"], "cash_effect": "in",
                                                      "idempotency_key": "liar"}),
                "G13": lambda: t.bookings.update_many({"id": {"$in": [kids[0]["id"], kids[1]["id"]]}},
                                                      {"$set": {"driver_id": "drv_sama"}}),
                "G14": lambda: t.booking_groups.update_one({"id": g["id"]}, {"$set": {"public_token": "rahasia"}}),
                "G15": lambda: t.bookings.update_one({"id": kids[0]["id"]},
                                                     {"$set": {"start_datetime": "2090-01-01T00:00:00"}}),
                "G16": lambda: t.booking_groups.update_one({"id": g["id"]}, {"$set": {
                    "pricing_mode": "package", "package_total": 1}}),
                "schema": lambda: t.booking_groups.update_one({"id": g["id"]}, {"$set": {"state": "aneh"}}),
            }
            got = {}
            for key, mutate in cases.items():
                await _load(t, snap)
                await mutate()
                res = await gi.compute(t)
                got[key] = res["counts"][key]
                assert res["ok"] is False
            return got
        got = _tmp(scenarios)
        assert all(n >= 1 for n in got.values()), got
        assert set(got) == set(gi.LABELS)  # setiap invarian terhitung punya skenario korupsi
    finally:
        _cleanup(db, g["id"])


def test_inv_g_has_no_false_positive_after_full_money_flow(owner, fleet):
    """H-20: pemeriksa tidak boleh MERAH-palsu pada alur sah yang paling rumit: paket berbobot, DP grup, invoice
    grup, batal unit (denda → realokasi), titipan + refund titipan, jadwal ulang subset unit."""
    from services import group_integrity as gi
    db = _db()
    g = _create(owner, fleet, n=3, require_dp=True, price=[1_000_000, 2_000_000, 3_000_000],
                pricing_mode="package", package_total=6_000_000)
    try:
        assert _pay(owner, g["id"], 3_000_000).status_code == 200
        inv = requests.post(f"{API}/booking-groups/{g['id']}/invoices", headers=owner, json={"kind": "full"}, timeout=60)
        assert inv.status_code == 200, inv.text
        kids = sorted(_detail(owner, g["id"])["bookings"], key=lambda b: b["group_index"])
        cu = requests.post(f"{API}/booking-groups/{g['id']}/cancel-units", headers=owner, timeout=60, json={
            "booking_ids": [kids[0]["id"]], "fees": [{"booking_id": kids[0]["id"], "fee": 100_000}],
            "idempotency_key": str(uuid.uuid4())})
        assert cu.status_code == 200, cu.text
        out = _detail(owner, g["id"])["summary"]["outstanding"]
        over = _pay(owner, g["id"], out + 300_000, accept_unapplied=True)
        assert over.status_code == 200 and over.json()["unapplied_amount"] == 300_000
        rf = requests.post(f"{API}/booking-groups/{g['id']}/unapplied/refund", headers=owner, timeout=30, json={
            "group_payment_id": over.json()["id"], "amount": 100_000, "idempotency_key": str(uuid.uuid4())})
        assert rf.status_code == 200, rf.text
        s, e = (datetime.fromisoformat(kids[1][k]) + timedelta(days=3) for k in ("start_datetime", "end_datetime"))
        rs = requests.post(f"{API}/booking-groups/{g['id']}/reschedule", headers=owner, timeout=60, json={
            "units": [{"booking_id": kids[1]["id"], "start_datetime": s.isoformat(), "end_datetime": e.isoformat()}],
            "reprice": False, "idempotency_key": str(uuid.uuid4())})
        assert rs.status_code == 200, rs.text
        res = _run(lambda d: gi.compute(d, sample=None))
        assert not _mine(res, g["code"]), _mine(res, g["code"])
        _cash_invariant(db, g["id"])
    finally:
        _cleanup(db, g["id"])


def test_checker_and_monitor_report_inv_g_without_changing_money_counts(owner, fleet, tmp_path):
    """H-20/L-75/L-80: skrip pemeriksa (baca-saja, DB mana pun) melaporkan INV-G per butir; pemantau terjadwal
    menyimpan `group_counts` + satu notifikasi ops — `counts` invarian uang inti tidak berubah bentuk."""
    from services import integrity_monitor as im
    db = _db()
    g = _create(owner, fleet, n=2, require_dp=True, price=1_000_000)
    try:
        snap = _snapshot(db, g["id"])

        async def go(t, name):
            await _load(t, snap)

            def check():
                out = tmp_path / f"g2_{uuid.uuid4().hex[:6]}.json"
                p = subprocess.run([PY, str(ROOT / "scripts" / "verify_data_integrity.py"), "--mongo-url",
                                    ENV["MONGO_URL"], "--db", name, "--production", "--json", str(out)],
                                   capture_output=True, text=True, timeout=180)
                data = json.loads(out.read_text())
                return p, {f["check"].split(" ")[0]: f for f in data["findings"]}
            p, found = check()
            g_keys = {k for k in found if k.startswith("INV-G")}
            assert {"INV-G1", "INV-G6", "INV-G12", "INV-G16", "INV-G-SCHEMA"} <= g_keys, p.stdout
            assert all(found[k]["violations"] == 0 for k in g_keys), p.stdout
            await t.bookings.update_one({"group_id": g["id"], "group_index": 1},
                                        {"$set": {"hold_expires_at": "2099-01-01T00:00:00+00:00"}})
            p, found = check()
            assert p.returncode == 1 and found["INV-G6"]["violations"] == 1, p.stdout
            run = await im.run(t, source="test")
            assert set(run["counts"]) == {"paid_mismatch", "overpaid", "open_invoice_cancelled", "duplicate_numbers"}
            assert run["group_counts"]["G6"] == 1 and run["ok"] is False
            note = await t.notification_tasks.find_one({"type": "integrity_alert"})
            assert note and "INV-G6" in note["body"]
            assert (await im.summary(t))["group_labels"]["G6"]
        _tmp(go)
    finally:
        _cleanup(db, g["id"])


# ============================================================================ H-20 (c) guardrail INV-GROUP-01

def test_group_writer_guardrail_registered_and_bites():
    """H-20: dulu routers/quotations.py menulis `booking_groups` langsung (jalur kedua tanpa lease/CAS).
    Kini penjaga AST INV-GROUP-01 hijau pada kode sekarang, MERAH pada pola lama, ter-wire di gate/CI/SSOT."""
    p = subprocess.run([PY, str(ROOT / "scripts" / "guardrails" / "verify_group_writers.py")],
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0 and "INV-GROUP-01" in p.stdout, p.stdout
    sys.path.insert(0, str(ROOT / "scripts" / "guardrails"))
    import verify_group_writers as vg
    old = ('async def _convert_to_group(db, quo):\n'
           '    await db.booking_groups.update_one({"id": 1}, {"$set": {"quotation_id": quo["id"]}})\n')
    assert vg.scan_source("backend/routers/quotations.py", old)
    assert not vg.scan_source("backend/services/booking_groups.py", old)
    marker = ('async def record_payment(db, b):\n'
              '    await db.bookings.update_one({"id": b}, {"$inc": {"paid_amount": 1}, "$push": {"group_lines": "k"}})\n')
    assert vg.scan_source("backend/services/payments_core.py", marker)  # hanya post_group_line
    assert "booking_groups.update_one" not in (ROOT / "backend" / "routers" / "quotations.py").read_text()
    assert "verify_group_writers.py" in (ROOT / "scripts" / "gate.sh").read_text()
    assert "INV-GROUP-01" in (ROOT / "memory" / "INVARIANTS.md").read_text()
    assert "verify_group_writers" in (ROOT / ".github" / "workflows" / "backend.yml").read_text()
    reg = subprocess.run([PY, str(ROOT / "scripts" / "guardrails" / "verify_guardrail_registry.py")],
                         capture_output=True, text=True, timeout=120)
    assert reg.returncode == 0, reg.stdout


# ============================================================================ perpanjang hold grup

def test_extend_hold_all_units_at_once_idempotent_one_wa(owner, fleet):
    """Fitur grup: dulu batas hold grup tak bisa diperpanjang (hanya batal/menunggu hangus). Kini SEMUA unit hold
    diperpanjang serentak (satu batas — INV-G6), klik ganda = satu perpanjangan, satu WA, tak melewati keberangkatan."""
    db = _db()
    g = _create(owner, fleet, n=3, require_dp=True, price=1_000_000, period=_period(days=2, hours_from_now=60))
    try:
        url = f"{API}/booking-groups/{g['id']}/extend-hold"
        mkt = _login("marketing@demo.local")
        assert requests.post(url, headers=mkt, json={"hours": 6}, timeout=30).status_code == 403
        assert requests.post(url, headers=owner, json={"hold_expires_at": "2027-01-01T08:00:00"},
                             timeout=30).status_code == 400  # waktu naif ditolak
        old = datetime.fromisoformat(db.booking_groups.find_one({"id": g["id"]})["hold_expires_at"])
        key = str(uuid.uuid4())
        for _ in range(2):  # klik ganda
            r = requests.post(url, headers=_login("ops@demo.local"), timeout=30,
                              json={"hours": 24, "reason": "minta waktu transfer", "idempotency_key": key})
            assert r.status_code == 200, r.text
        d = r.json()
        new = datetime.fromisoformat(d["hold_expires_at"])
        assert new == old + timedelta(hours=24) and len(d["hold_extensions"]) == 1
        assert {b["hold_expires_at"] for b in d["bookings"] if b["status"] == "hold"} == {d["hold_expires_at"]}
        evts = list(db.events.find({"type": "booking.hold_extended", "ref_id": g["id"]}))
        assert len(evts) == 1 and evts[0]["payload"]["group_id"] == g["id"]
        assert db.automation_rules.find_one({"event_type": "booking.hold_extended", "enabled": True})
        # +24 jam lagi melewati keberangkatan unit pertama (≈60 jam) → ditolak; maksimal 168 jam
        assert requests.post(url, headers=owner, json={"hours": 24}, timeout=30).status_code == 400
        assert requests.post(url, headers=owner, json={"hours": 200}, timeout=30).status_code == 422
        # hold yang SUDAH lewat (penyapu belum jalan) diperpanjang dari SEKARANG, bukan dari batas lama
        past = "2020-01-01T00:00:00+00:00"
        db.booking_groups.update_one({"id": g["id"]}, {"$set": {"hold_expires_at": past}})
        db.bookings.update_many({"group_id": g["id"], "status": "hold"}, {"$set": {"hold_expires_at": past}})
        alarm = f"hold-partial-dp-group:{g['id']}"  # alarm penyapu (DP kurang & batas lewat) yang ditindaklanjuti
        db.notification_tasks.insert_one({"id": f"ntf_{uuid.uuid4().hex[:12]}", "dedupe_key": alarm,
                                          "status": "pending", "ref_type": "booking_group", "ref_id": g["id"]})
        r = requests.post(url, headers=owner, json={"hours": 6}, timeout=30)
        assert r.status_code == 200, r.text
        assert not db.notification_tasks.find_one({"dedupe_key": alarm})  # batas baru lewat → alarm baru bisa muncul
        assert db.notification_tasks.find_one({"ref_id": g["id"], "status": "dismissed",
                                               "dedupe_key": {"$regex": f"^{alarm}:diperpanjang"}})
        got = datetime.fromisoformat(r.json()["hold_expires_at"])
        assert abs((got - datetime.now(timezone.utc)) - timedelta(hours=6)) < timedelta(minutes=2)
        from services.group_integrity import compute
        assert not _mine(_run(lambda dd: compute(dd, sample=None)), g["code"])  # INV-G6 tetap sah
    finally:
        _cleanup(db, g["id"])
    g2 = _create(owner, fleet, n=2, require_dp=False, price=1_000_000)
    try:  # grup tanpa unit hold → tidak ada yang diperpanjang
        assert requests.post(f"{API}/booking-groups/{g2['id']}/extend-hold", headers=owner, json={"hours": 6},
                             timeout=30).status_code == 400
    finally:
        _cleanup(db, g2["id"])


# ============================================================================ detektor duplikat lunak

def test_soft_duplicate_group_payment_warns_but_does_not_block(owner, fleet):
    """NH-03/NH-16: dua staf mencatat transfer yang sama (kunci idempoten beda) dulu lolos diam-diam. Kini pratinjau
    & penyimpanan memberi PERINGATAN (nominal & tanggal sama / baru dicatat) + notifikasi ops — tidak memblokir."""
    db = _db()
    g = _create(owner, fleet, n=2, price=1_000_000)
    try:
        first = _pay(owner, g["id"], 300_000)
        assert first.status_code == 200 and first.json().get("possible_duplicate") is None
        prev = requests.post(f"{API}/booking-groups/{g['id']}/payments/preview", headers=owner, timeout=30,
                             json={"amount": 300_000})
        assert [d["id"] for d in prev.json()["possible_duplicates"]] == [first.json()["id"]]
        other = requests.post(f"{API}/booking-groups/{g['id']}/payments/preview", headers=owner, timeout=30,
                              json={"amount": 250_000})
        assert other.json()["possible_duplicates"] == []
        second = _pay(owner, g["id"], 300_000)
        assert second.status_code == 200, second.text  # peringatan, BUKAN blokir
        dup = second.json()["possible_duplicate"]
        assert dup["of"] == [first.json()["id"]] and "nominal" in dup["reason"]
        assert db.notification_tasks.find_one({"dedupe_key": f"group-dup:{second.json()['id']}"})
        d = _detail(owner, g["id"])
        assert d["summary"]["paid_amount"] == 600_000
        assert next(p for p in d["payments"] if p["id"] == second.json()["id"])["possible_duplicate"]
        _cash_invariant(db, g["id"])
    finally:
        _cleanup(db, g["id"])


# ============================================================================ laporan transaksi vs unit (L-65/C-11)

def test_report_transactions_vs_units_counts_group_once(owner):
    """L-65/C-11: laporan dulu hanya menghitung dokumen booking (rombongan 3 unit = 3 "pesanan"). Kini ringkasan
    transaksi vs unit: grup = 1 transaksi / N unit, batal tidak dihitung, nilai Σ total."""
    from services.geo import month_range_wib
    from services.reports import txn_vs_units

    async def go(t, _name):
        s = "2031-05-10T01:00:00+00:00"
        await t.bookings.insert_many([
            {"id": "b1", "status": "confirmed", "start_datetime": s, "total_amount": 1_000_000},
            {"id": "b2", "status": "cancelled", "start_datetime": s, "total_amount": 9_000_000},
            {"id": "b3", "status": "confirmed", "start_datetime": "2031-06-10T01:00:00+00:00", "total_amount": 5},
            *[{"id": f"k{i}", "group_id": "grp_x", "status": "cancelled" if i == 3 else "confirmed",
               "start_datetime": s, "total_amount": 2_000_000} for i in (1, 2, 3)],
        ])
        return await txn_vs_units(t, month_range_wib("2031-05"))
    r = _tmp(go)
    assert r["single"] == {"transactions": 1, "units": 1, "value": 1_000_000}
    assert r["group"] == {"transactions": 1, "units": 2, "value": 4_000_000}
    assert (r["transactions"], r["units"], r["avg_units_per_group"]) == (2, 3, 2)
    rep = requests.get(f"{API}/reports/summary", headers=owner, timeout=60)
    assert rep.status_code == 200 and {"single", "group", "units"} <= set(rep.json()["transactions_vs_units"])
    xl = requests.get(f"{API}/reports/export", headers=owner, timeout=60)
    assert xl.status_code == 200 and xl.content[:2] == b"PK"
