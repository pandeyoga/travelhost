"""Regresi perbaikan audit 2026-12-16 — domain INFRASTRUKTUR & INTEGRITAS (L-73..L-82).

Butuh backend hidup + seed demo (pola sama dgn test_audit_fixes_r6b.py). Tes yang mengubah struktur
(indeks/migrasi/seed) memakai DB SEMENTARA ber-nama acak di server Mongo yang sama dan menghapusnya
di `finally` — DB uji utama tidak disentuh selain data ber-tag acak yang dibersihkan.
"""
import asyncio
import json
import os
import random
import shutil
import stat
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import requests

from test_audit_fixes_r6b import API, ENV, ROOT, _db, _login, _run  # konvensi login demo & helper DB

PY = sys.executable
SCRIPTS = ROOT / "scripts"
DEPLOY = ROOT / "deploy"


def _tag():
    return f"inf{random.randint(10000, 99999)}"


def _tmp_db_name():
    return f"{ENV.get('DB_NAME', 'test_database')}_tmp_{random.randint(100000, 999999)}"


def _run_tmp(coro_fn):
    """Jalankan `coro_fn(db)` pada DB sementara (dihapus sesudahnya)."""
    from motor.motor_asyncio import AsyncIOMotorClient
    if not ENV.get("MONGO_URL"):
        pytest.skip("MONGO_URL tidak tersedia")
    name = _tmp_db_name()

    async def go():
        client = AsyncIOMotorClient(ENV["MONGO_URL"])
        try:
            return await coro_fn(client[name])
        finally:
            await client.drop_database(name)
            client.close()
    return asyncio.run(go())


def _env(**extra):
    env = {k: v for k, v in os.environ.items()}
    env.update({k: v for k, v in ENV.items() if isinstance(v, str)})
    env.update(extra)
    return env


# ============================================================================ L-75 pemeriksa integritas
def _checker(db_name, *args, tmp_path):
    out = tmp_path / f"integ_{random.randint(1, 10**6)}.json"
    p = subprocess.run([PY, str(SCRIPTS / "verify_data_integrity.py"), "--mongo-url", ENV["MONGO_URL"],
                        "--db", db_name, "--json", str(out), *args],
                       capture_output=True, text=True, timeout=180, env=_env())
    data = json.loads(out.read_text()) if out.exists() else {}
    return p.returncode, {f["check"].split(" ")[0]: f for f in data.get("findings", [])}, p.stdout


def test_integrity_checker_read_only_any_db(tmp_path):
    """L-75: pemeriksa dulu hanya untuk DB seed (`to_list(5000)` memotong, koleksi kosong = FAIL, tanpa
    jaminan baca-saja). Kini bisa diarahkan ke DB mana pun, baca-saja, dengan ringkasan JSON."""
    _db()
    sys.path.insert(0, str(SCRIPTS))
    import verify_data_integrity as vdi

    class _Fake:
        def __getitem__(self, n):
            return self

    ro = vdi.ReadOnlyDB(_Fake())
    for op in ("insert_one", "update_many", "delete_many", "drop", "create_index", "find_one_and_update"):
        with pytest.raises(vdi.ReadOnlyError):
            getattr(ro.bookings, op)
    with pytest.raises(vdi.ReadOnlyError):
        ro.bookings.aggregate([{"$match": {}}, {"$out": "x"}])

    rc, found, out = _checker(ENV.get("DB_NAME", "test_database"), "--production", tmp_path=tmp_path)
    assert rc in (0, 1) and "BACA-SAJA" in out  # DB uji bersama boleh berisi sisa tes lain → bukan 2/crash
    assert {"INV-2", "INV-8", "INV-25", "INV-26", "INV-27"} <= set(found)
    empty = _tmp_db_name()  # DB kosong: mode produksi = peringatan, mode seed = gagal
    assert _checker(empty, "--production", tmp_path=tmp_path)[0] == 0
    assert _checker(empty, tmp_path=tmp_path)[0] == 1


def test_inv26_standby_trip_is_not_false_positive(tmp_path):
    """L-75 / R2-09: INV-26 dulu menuntut armada `on_trip` untuk trip `standby`, padahal dispatch sengaja
    baru menandai armada saat sopir berangkat → gate MERAH palsu setiap ada trip terjadwal."""
    db = _db()
    tag = _tag()
    cust = db.customers.find_one({}, {"_id": 0, "id": 1, "name": 1})
    vid, bid, tid = f"veh_{tag}", f"bk_{tag}", f"trp_{tag}"
    db.vehicles.insert_one({"id": vid, "code": f"V-{tag}", "name": "Uji INV26", "status": "available",
                            "capacity": 7, "odometer": 0})
    db.bookings.insert_one({"id": bid, "code": f"TST-{tag}".upper(), "status": "confirmed",
                            "customer_id": cust["id"], "customer_name": cust["name"], "vehicle_id": vid,
                            "vehicle_name": "Uji INV26", "start_datetime": "2071-01-01T01:00:00+00:00",
                            "end_datetime": "2071-01-02T01:00:00+00:00", "base_price": 100000,
                            "total_amount": 100000, "paid_amount": 0, "payment_status": "belum_bayar"})
    db.trips.insert_one({"id": tid, "booking_id": bid, "vehicle_id": vid, "status": "standby",
                         "revenue": 100000, "profit": 100000})
    try:
        _, found, out = _checker(ENV.get("DB_NAME", "test_database"), tmp_path=tmp_path)
        assert not [v for v in found["INV-26"]["samples"] if f"V-{tag}" in v], out
        # trip yang SUDAH berjalan dengan armada 'available' tetap pelanggaran sungguhan
        db.trips.update_one({"id": tid}, {"$set": {"status": "on_trip"}})
        rc, found, out = _checker(ENV.get("DB_NAME", "test_database"), tmp_path=tmp_path)
        assert rc == 1 and f"V-{tag}:trip-berjalan-tapi-available" in found["INV-26"]["samples"], out
    finally:
        db.trips.delete_one({"id": tid})
        db.bookings.delete_one({"id": bid})
        db.vehicles.delete_one({"id": vid})


def test_relation_registry_matches_delete_guards():
    """L-75 / R2-09: penjaga hapus mengizinkan sopir/mitra dengan RIWAYAT dihapus, tetapi verify_schema
    memerahkan rujukannya. Kini satu registri: yang ditahan penjaga = yang 'aktif' di registri, dan
    riwayat ber-snapshot dianggap sah oleh pemeriksa."""
    from services import relations as rl
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    bk_rel = next(r for r in rl.RELATIONS if (r.coll, r.field) == ("bookings", "driver_id"))
    ids = []
    try:
        for st in bk_rel.active["in"]:  # setiap status aktif di registri WAJIB ditahan penjaga hapus
            did = f"drv_{tag}{st}"
            ids.append(did)
            db.drivers.insert_one({"id": did, "name": f"Uji {st}", "status": "offline"})
            db.bookings.insert_one({"id": f"bk_{tag}{st}", "status": st, "driver_id": did, "driver_name": "x"})
            r = requests.delete(f"{API}/drivers/{did}", headers=owner, timeout=20)
            assert r.status_code == 400, (st, r.text)
            assert _run(lambda d, did=did: rl.blocking_references(d, "drivers", did)) == ["bookings.driver_id"]
        # riwayat (selesai) → penjaga mengizinkan; pemeriksa menganggap sah karena snapshot ada
        did = f"drv_{tag}hist"
        ids.append(did)
        db.drivers.insert_one({"id": did, "name": "Uji riwayat", "status": "offline"})
        db.bookings.insert_one({"id": f"bk_{tag}hist", "status": "completed", "driver_id": did,
                                "driver_name": "Uji riwayat"})
        assert requests.delete(f"{API}/drivers/{did}", headers=owner, timeout=20).status_code == 200
        # L-60 (domain master): hapus = ARSIP → master tetap ada, rujukan tidak menggantung. Data LAMA hasil
        # hapus permanen disimulasikan dengan menghapus dokumen langsung agar semantik pemeriksa tetap diuji.
        assert (db.drivers.find_one({"id": did}) or {}).get("archived") is True
        db.drivers.delete_one({"id": did})
        rows = _run(lambda d: rl.check(d))
        row = next(x for x in rows if x["rel"] is bk_rel)
        assert row["history_ok"] >= 1
        assert not [x for x in row["dangling"] if f"bk_{tag}" in x]
        # riwayat TANPA snapshot = peringatan (bukan sah diam-diam); booking AKTIF menggantung = pelanggaran
        db.bookings.update_one({"id": f"bk_{tag}hist"}, {"$set": {"driver_name": ""}})
        db.bookings.insert_one({"id": f"bk_{tag}dang", "status": "confirmed", "driver_id": f"drv_{tag}gone",
                                "driver_name": "x"})
        row = next(x for x in _run(lambda d: rl.check(d)) if x["rel"] is bk_rel)
        assert any(f"bk_{tag}hist" in x for x in row["history_no_snapshot"])
        assert any(f"bk_{tag}dang" in x for x in row["dangling"])
        # mitra: sub-charter aktif menahan, yang batal (snapshot partner_name) tidak
        pid = f"ptn_{tag}"
        db.partners.insert_one({"id": pid, "name": "Mitra uji", "status": "active"})
        db.subcharters.insert_one({"id": f"sbc_{tag}", "partner_id": pid, "partner_name": "Mitra uji",
                                   "status": "requested", "booking_id": f"bk_{tag}hist"})
        assert requests.delete(f"{API}/partners/{pid}", headers=owner, timeout=20).status_code == 400
        db.subcharters.update_one({"id": f"sbc_{tag}"}, {"$set": {"status": "cancelled"}})
        assert requests.delete(f"{API}/partners/{pid}", headers=owner, timeout=20).status_code == 200
        sub_rel = next(r for r in rl.RELATIONS if (r.coll, r.field) == ("subcharters", "partner_id"))
        row = next(x for x in _run(lambda d: rl.check(d)) if x["rel"] is sub_rel)
        assert not [x for x in row["dangling"] if tag in x]
    finally:
        db.bookings.delete_many({"id": {"$regex": f"^bk_{tag}"}})
        db.drivers.delete_many({"id": {"$in": ids}})
        db.subcharters.delete_many({"id": f"sbc_{tag}"})
        db.partners.delete_many({"id": f"ptn_{tag}"})
        db.audit_logs.delete_many({"entity_id": {"$regex": tag}})


# ============================================================================ L-80 pemantauan integritas
def test_integrity_monitor_detects_notifies_and_does_not_fix():
    """L-80 / R1-13: dulu tak ada pengukuran integritas di produksi. Kini job terjadwal menghitung invarian
    uang, menyimpan hasil, membuat SATU notifikasi ops per hari per pola — tanpa memperbaiki data."""
    from services import integrity_monitor as im

    async def go(db):
        await db.bookings.insert_many([
            {"id": "bk_a", "code": "BK-1", "status": "confirmed", "total_amount": 1000, "paid_amount": 500},
            {"id": "bk_b", "code": "BK-1", "status": "confirmed", "total_amount": 1000, "paid_amount": 1500},
            {"id": "bk_c", "code": "BK-3", "status": "cancelled", "total_amount": 0, "paid_amount": 300},
            {"id": "bk_d", "code": "BK-4", "status": "confirmed", "total_amount": 1000, "paid_amount": 400},
        ])
        await db.payments.insert_many([
            {"id": "pay_1", "booking_id": "bk_b", "amount": 1500, "receipt_no": "KW-1"},
            {"id": "pay_2", "booking_id": "bk_c", "amount": 300, "receipt_no": "KW-1"},
            {"id": "pay_3", "booking_id": "bk_d", "amount": 400.0004},  # sisa float lama ≠ selisih
        ])
        await db.invoices.insert_many([
            {"id": "inv_1", "number": "INV-1", "booking_id": "bk_c", "status": "sent", "type": "dp"},
            {"id": "inv_2", "number": "INV-2", "booking_id": "bk_c", "status": "sent", "type": "cancellation_fee"},
            {"id": "inv_3", "number": "INV-3", "booking_id": "bk_c", "status": "void", "type": "dp"},
        ])
        res = await im.compute(db)
        assert res["counts"] == {"paid_mismatch": 1, "overpaid": 1, "open_invoice_cancelled": 1,
                                 "duplicate_numbers": 2}, res
        assert not res["ok"]
        first = await im.run(db, source="test")
        await im.run(db, source="test")
        assert await db[im.RUNS].count_documents({}) == 2
        notes = await db.notification_tasks.find({"type": "integrity_alert"}).to_list(10)
        assert len(notes) == 1 and notes[0]["target_role"] == "manager"  # dedupe per hari+pola
        assert (await db.bookings.find_one({"id": "bk_a"}))["paid_amount"] == 500  # tidak diperbaiki
        # penjadwal: tak jalan lagi sebelum interval lewat; jalan bila state lama
        assert await im.run_if_due(db) is None
        await db.settings.update_one({"key": im.STATE_KEY},
                                     {"$set": {"value.last_run_at": "2020-01-01T00:00:00+00:00"}})
        assert (await im.run_if_due(db))["id"] != first["id"]
        summ = await im.summary(db)
        assert summ["ok"] is False and len(summ["history"]) == 3
    _run_tmp(go)


def test_integrity_summary_endpoint_owner_only():
    """L-80: ringkasan integritas untuk owner (section 'audit'); ops ditolak."""
    db = _db()
    owner = _login("owner@demo.local")
    ops = _login("ops@demo.local")
    assert requests.get(f"{API}/integrity/summary", headers=ops, timeout=20).status_code == 403
    assert requests.post(f"{API}/integrity/run", headers=ops, timeout=20).status_code == 403
    r = requests.post(f"{API}/integrity/run", headers=owner, timeout=60)
    assert r.status_code == 200, r.text
    run = r.json()
    try:
        assert set(run["counts"]) == {"paid_mismatch", "overpaid", "open_invoice_cancelled", "duplicate_numbers"}
        s = requests.get(f"{API}/integrity/summary", headers=owner, timeout=20).json()
        assert s["last_run"]["id"] == run["id"] and s["interval_minutes"] >= 5
    finally:  # notifikasi bila DB uji bersama kebetulan berisi anomali milik tes lain
        db.notification_tasks.delete_many({"ref_id": run["id"]})


# ============================================================================ L-79 migrasi berversi
def test_versioned_migrations_run_once_and_are_recorded():
    """L-79 / R1-07: migrasi startup dulu heuristik tanpa catatan & jalan tiap boot. Kini berversi di
    `schema_migrations`: sekali-jalan tak diulang, gagal tidak menggagalkan boot & dicoba ulang."""
    from services import migrations as mg
    calls = {"n": 0}

    async def flaky(db):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("gagal sementara")
        return {"ok": True}

    async def go(db):
        await db.events.insert_one({"id": "evt_1", "dedupe_key": None})
        await db.partner_settlements.create_index("subcharter_id", unique=True)  # indeks lama
        out = await mg.run_pending(db, "pre")
        assert {o["name"] for o in out} == {m.name for m in mg.MIGRATIONS if m.phase == "pre"}
        assert all(o["status"] == "done" for o in out), out
        assert "dedupe_key" not in await db.events.find_one({"id": "evt_1"})
        assert not (await db.partner_settlements.index_information()).get("subcharter_id_1", {}).get("unique")
        assert await mg.run_pending(db, "pre") == []  # sudah selesai → tak diulang
        rec = await db[mg.COLL].find_one({"_id": "2026-07-01-events-unset-null-dedupe-key"})
        assert rec["status"] == "done" and rec["attempts"] == 1 and "finished_at" in rec
        # repeatable: jalan tiap panggilan & tercatat
        rep = [mg.Migration("sync-uji", lambda d: asyncio.sleep(0, result={"n": 1}), "post", repeatable=True)]
        await mg.run_pending(db, "post", rep)
        await mg.run_pending(db, "post", rep)
        assert (await db[mg.COLL].find_one({"_id": "sync-uji"}))["runs"] == 2
        # gagal → tercatat 'failed' (tak melempar), lalu dicoba lagi & sukses
        fl = [mg.Migration("2099-01-01-uji-gagal", flaky, "pre")]
        assert (await mg.run_pending(db, "pre", fl))[0]["status"] == "failed"
        assert (await db[mg.COLL].find_one({"_id": "2099-01-01-uji-gagal"}))["status"] == "failed"
        assert (await mg.run_pending(db, "pre", fl))[0]["status"] == "done"
    _run_tmp(go)
    # backend yang sedang hidup sudah menjalankan & mencatat semua migrasi saat startup
    recs = {d["_id"]: d for d in _db().schema_migrations.find({})}
    for m in mg.MIGRATIONS:
        assert recs.get(m.name, {}).get("status") == "done", m.name


# ============================================================================ L-82 folder & impor media
def test_media_folder_dedupe_unique_and_atomic_find_or_create():
    """L-82 / R4-31: unggah bukti pertama bersamaan → folder 'Bukti Pembayaran' kembar atau 500; impor
    konten paralel → foto kembar ber-import_key sama. Kini kembar lama digabung (tanpa menghapus aset),
    indeks unik dipasang, dan cari-atau-buat atomik."""
    from pymongo.errors import DuplicateKeyError
    from services import media_lib as ml
    from services import migrations as mg
    from services.booking_public import _proof_folder_id

    async def go(db):
        await db[ml.FOLDERS].create_index([("parent_id", 1), ("name", 1)])  # indeks lama non-unik
        await db[ml.FOLDERS].insert_many([
            {"id": "mdf_a", "name": "Bukti Pembayaran", "parent_id": "", "created_at": "2026-01-01"},
            {"id": "mdf_b", "name": "Bukti Pembayaran", "parent_id": "", "created_at": "2026-02-01"},
            {"id": "mdf_c", "name": "Sub", "parent_id": "mdf_a", "created_at": "2026-01-01"},
            {"id": "mdf_d", "name": "Sub", "parent_id": "mdf_b", "created_at": "2026-02-01"},
        ])
        await db[ml.MEDIA].insert_many([
            {"id": "med_1", "folder_id": "mdf_b", "deleted": False, "import_key": "k1", "created_at": "1"},
            {"id": "med_2", "folder_id": "mdf_d", "deleted": False, "import_key": "k1", "created_at": "2"},
        ])
        r1 = await mg.m_media_folders_unique_parent_name(db)
        r2 = await mg.m_media_assets_unique_import_key(db)
        assert r1["merged_folders"] == 2 and r2["released_assets"] == 1
        assert await db[ml.FOLDERS].count_documents({}) == 2  # Bukti Pembayaran + Sub
        assert {a["folder_id"] for a in await db[ml.MEDIA].find({}).to_list(None)} == {"mdf_a", "mdf_c"}
        assert await db[ml.MEDIA].count_documents({"deleted": False}) == 2  # tak ada aset dihapus
        assert (await db[ml.FOLDERS].index_information())["parent_id_1_name_1"]["unique"]
        await ml.ensure_indexes(db)  # tak bentrok dgn indeks hasil migrasi
        with pytest.raises(DuplicateKeyError):
            await db[ml.MEDIA].insert_one({"id": "med_3", "import_key": "k1", "deleted": False})
        await db[ml.MEDIA].insert_one({"id": "med_4", "import_key": "k1", "deleted": True})  # arsip boleh
        # cari-atau-buat paralel → satu folder, semua pemanggil mendapat id yang sama
        got = await asyncio.gather(*[_proof_folder_id(db) for _ in range(8)])
        assert len(set(got)) == 1 and got[0] == "mdf_a"
        got = await asyncio.gather(*[ml.ensure_folder(db, "Konten Situs", "", {"email": "t"}) for _ in range(8)])
        assert len(set(got)) == 1
        assert await db[ml.FOLDERS].count_documents({"name": "Konten Situs"}) == 1
        with pytest.raises(ml.MediaLibError):  # dulu: lolos ke 500 saat balapan
            await ml.create_folder(db, "Konten Situs", "", {"email": "t"})
        # hapus folder yang subfoldernya bentrok nama dgn saudara di induk → ditolak rapi, bukan setengah jalan
        await ml.create_folder(db, "Sub", "", {"email": "t"})
        with pytest.raises(ml.MediaLibError):
            await ml.delete_folder(db, "mdf_a")
        assert await db[ml.FOLDERS].find_one({"id": "mdf_a"})
    _run_tmp(go)


def test_parallel_content_import_creates_no_duplicates(tmp_path):
    """L-82: dua `import_content.py` paralel dulu membuat 13–15 foto & folder kembar."""
    assets = ROOT / "content_import" / "assets"
    if not assets.is_dir():
        pytest.skip("content_import/assets tidak ada")
    _db()
    name = _tmp_db_name()
    env = _env(DB_NAME=name, UPLOAD_DIR=str(tmp_path / "uploads"), MEDIA_BACKEND="local",
               MEDIA_LOCAL_DIR=str(tmp_path / "uploads" / "media"))
    try:
        procs = [subprocess.Popen([PY, str(SCRIPTS / "import_content.py"), "--skip-testimonials"],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
                 for _ in range(2)]
        outs = [p.communicate(timeout=300)[0] for p in procs]
        assert all(p.returncode == 0 for p in procs), outs
        from pymongo import MongoClient
        db = MongoClient(ENV["MONGO_URL"])[name]
        dup_keys = list(db.media_assets.aggregate([
            {"$match": {"import_key": {"$type": "string"}, "deleted": False}},
            {"$group": {"_id": "$import_key", "n": {"$sum": 1}}}, {"$match": {"n": {"$gt": 1}}}]))
        dup_folders = list(db.media_folders.aggregate([
            {"$group": {"_id": {"p": "$parent_id", "n": "$name"}, "n": {"$sum": 1}}}, {"$match": {"n": {"$gt": 1}}}]))
        assert dup_keys == [] and dup_folders == []
        assert db.media_assets.count_documents({"import_key": {"$regex": "^content_import:"}, "deleted": False}) > 0
    finally:
        from pymongo import MongoClient
        MongoClient(ENV["MONGO_URL"]).drop_database(name)


# ============================================================================ L-77 seed ulang
def test_seed_reset_clears_activity_data_and_keeps_real_data_guard(tmp_path):
    """L-77 / E-65: seed ulang dulu meninggalkan fee sopir, pencairan, grup, kunci & aset bukti → yatim."""
    from pymongo import MongoClient
    _db()
    name = _tmp_db_name()
    up = tmp_path / "uploads"
    env = _env(DB_NAME=name, UPLOAD_DIR=str(up), MEDIA_LOCAL_DIR=str(up / "media"))
    db = MongoClient(ENV["MONGO_URL"])[name]
    seed = [PY, str(SCRIPTS / "seed_data.py")]
    try:
        assert subprocess.run(seed, capture_output=True, env=env, timeout=180).returncode == 0
        proof = up / "media" / "x" / "proof.png"
        proof.parent.mkdir(parents=True)
        proof.write_bytes(b"png")
        (up / "pod").mkdir(parents=True)
        (up / "pod" / "pod1.jpg").write_bytes(b"jpg")
        for coll in ("driver_fee_entries", "driver_withdrawals", "booking_groups", "group_payments",
                     "booking_locks", "login_failures", "integrity_runs"):
            db[coll].insert_one({"id": f"x_{coll}", "driver_id": "drv_hilang"})
        db.media_assets.insert_many([
            {"id": "med_p", "source": "payment_proof", "storage_path": "x/proof.png", "storage_backend": "local"},
            {"id": "med_l", "source": "landing", "storage_path": "x/lib.png"}])
        db.trips.insert_one({"id": "trp_pod", "pod": {"photo_url": "/api/uploads/pod/pod1.jpg"}})
        assert subprocess.run(seed, capture_output=True, env=env, timeout=180).returncode == 0
        for coll in ("driver_fee_entries", "driver_withdrawals", "booking_groups", "group_payments",
                     "booking_locks", "login_failures", "integrity_runs"):
            assert db[coll].count_documents({}) == 0, coll
        assert not db.media_assets.find_one({"id": "med_p"}) and not proof.exists()
        assert db.media_assets.find_one({"id": "med_l"})  # pustaka/konten tidak disentuh
        assert not (up / "pod" / "pod1.jpg").exists()
        # penjaga data asli tetap: DB berisi akun non-demo → seed menolak, data utuh
        db.users.insert_one({"id": "usr_real", "email": "pemilik@usaha.id"})
        db.driver_fee_entries.insert_one({"id": "dfe_real"})
        r = subprocess.run(seed, capture_output=True, env=env, timeout=180)
        assert r.returncode == 2 and db.driver_fee_entries.find_one({"id": "dfe_real"})
    finally:
        MongoClient(ENV["MONGO_URL"]).drop_database(name)


# ============================================================================ L-74 daya tahan tulis
def test_write_concern_majority_journal_and_optional_replset():
    """L-74 / R1-09: klien dulu `w:1` di memori. Kini w:majority + journal (aman di standalone); replica
    set 1 node opsional lewat skrip idempoten yang TIDAK dijalankan otomatis (K-13)."""
    _db()
    sys.path.insert(0, str(ROOT / "backend"))
    import db as appdb
    assert appdb._client.write_concern.document == {"w": "majority", "j": True}
    assert appdb.durability_options("mongodb://h/?w=1") == {"journal": True}  # opsi URL menang
    assert appdb.durability_options("mongodb://h", {"MONGO_WRITE_CONCERN": "0"}) == {"w": 0, "journal": False}
    rs = (DEPLOY / "enable_replset.sh").read_text()
    assert "rs.initiate" in rs and "replicaSet=rs0" in rs and "--replSet" in rs
    for f in ("install_vps.sh", "update.sh"):
        assert "enable_replset" not in (DEPLOY / f).read_text(), f"{f} tak boleh mengaktifkan replica set otomatis"
    compose = (DEPLOY / "docker-compose.yml").read_text()
    assert "${MONGO_EXTRA_ARGS:-}" in compose and "${MONGO_URL_INTERNAL:-" in compose and "mongodb://mongo:27017" in compose
    assert "\"--logpath\", \"/dev/null\"" not in compose and "max-size" in compose  # log mongod tak dibuang
    assert "--oplog" in (DEPLOY / "backup.sh").read_text()


# ============================================================================ L-73 backup offsite & uji pulih
_STUB_DOCKER = textwrap.dedent('''\
    #!/usr/bin/env bash
    S="$STUB_STATE"; echo "docker $*" >> "$S/calls.log"
    if [ "$1" = compose ]; then shift
      case "$1" in
        ps) echo cid; exit 0;;
        exec) shift; [ "$1" = "-T" ] && shift; svc="$1"; shift
          if [ "$svc" = backend ] && [ "$1" = tar ]; then d=$(mktemp -d); echo b > "$d/a.png"; tar czf - -C "$d" .; rm -rf "$d"; exit 0; fi
          if [ "$svc" = backend ] && [ "$1" = sh ]; then cat > /dev/null; exit 0; fi
          if [ "$svc" = backend ] && [ "$1" = python ]; then shift; [ "$1" = "-c" ] && exec python3 "$@"; exit 0; fi
          exit 0;;
        *) exit 0;;
      esac
    fi
    if [ "$1" = exec ]; then shift; [ "$1" = "-i" ] && shift; shift
      case "$1" in
        mongosh) ev="$*"
          if echo "$ev" | grep -q hello; then echo ""; exit 0; fi
          if echo "$ev" | grep -q "mode:"; then echo '{"db":"travel","mode":"standalone","counts":{"payments":7,"users":4}}'; exit 0; fi
          if echo "$ev" | grep -q getCollectionNames; then echo "${STUB_COUNTS:-{\\"payments\\":7,\\"users\\":4\\}}"; exit 0; fi
          echo 1; exit 0;;
        mongodump) printf 'DUMP %s\\n' "$*" | gzip; exit 0;;
        mongorestore) echo "$*" >> "$S/restore.log"; cat > /dev/null; exit 0;;
      esac
    fi
    [ "$1" = inspect ] && { echo img; exit 0; }
    exit 0
''')
_STUB_RCLONE = textwrap.dedent('''\
    #!/usr/bin/env bash
    m() { echo "$STUB_REMOTE/${1#*:}"; }
    case "$1" in
      copyto) if [[ "$2" == *:* ]]; then cp "$(m "$2")" "$3"; else mkdir -p "$(dirname "$(m "$3")")"; cp "$2" "$(m "$3")"; fi;;
      lsf) ls -1 "$(m "$2")";;
    esac
''')


def _stub_env(tmp_path, env_lines):
    repo = tmp_path / "repo"
    (repo / "deploy").mkdir(parents=True)
    for f in ("backup.sh", "restore_test.sh"):
        shutil.copy(DEPLOY / f, repo / "deploy" / f)
    (repo / "deploy" / ".env").write_text("\n".join(["DB_NAME=travel", *env_lines]) + "\n")
    bindir, state, remote = tmp_path / "bin", tmp_path / "state", tmp_path / "remote"
    for d in (bindir, state, remote):
        d.mkdir(exist_ok=True)
    for name, body in (("docker", _STUB_DOCKER), ("rclone", _STUB_RCLONE)):
        (bindir / name).write_text(body)
        (bindir / name).chmod((bindir / name).stat().st_mode | stat.S_IEXEC)
    env = _env(PATH=f"{bindir}:{os.environ.get('PATH', '')}", STUB_STATE=str(state), STUB_REMOTE=str(remote),
               GNUPGHOME=str(tmp_path / "gnupg"))
    (tmp_path / "gnupg").mkdir(mode=0o700, exist_ok=True)
    return repo, env, remote, state


def test_backup_offsite_warns_when_unset_and_uploads_encrypted(tmp_path):
    """L-73: dulu backup hanya lokal di disk VPS yang sama. Tanpa target → PERINGATAN jelas (tidak gagal);
    dengan target → bundel TERENKRIPSI diunggah; target tanpa kunci → tidak dikirim polos."""
    if not shutil.which("gpg"):
        pytest.skip("gpg tidak tersedia")
    repo, env, remote, state = _stub_env(tmp_path, [])
    r = subprocess.run(["bash", "deploy/backup.sh"], cwd=repo, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "backup OFFSITE belum diatur" in r.stderr, r.stderr
    assert list((repo / "deploy" / "backups").glob("*.manifest.json"))

    (repo / "deploy" / ".env").write_text("DB_NAME=travel\nBACKUP_OFFSITE_TARGET=b2:bkt/travel\n")
    r = subprocess.run(["bash", "deploy/backup.sh"], cwd=repo, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "TIDAK dikirim keluar tanpa enkripsi" in r.stderr
    assert not list(remote.rglob("*"))
    r = subprocess.run(["bash", "deploy/backup.sh"], cwd=repo, env={**env, "BACKUP_OFFSITE_REQUIRED": "1"},
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 1

    secret = f"uji-{random.randint(10**6, 10**7)}"
    (repo / "deploy" / ".env").write_text(f"DB_NAME=travel\nBACKUP_OFFSITE_TARGET=b2:bkt/travel\n"
                                          f"BACKUP_GPG_PASSPHRASE={secret}\n")
    r = subprocess.run(["bash", "deploy/backup.sh"], cwd=repo, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    up = list(remote.rglob("*.bundle.tar.gpg"))
    assert len(up) == 1 and b"DUMP" not in up[0].read_bytes()  # tak ada isi polos di offsite
    # jalur bencana: unduh bundel terbaru → pulihkan (dekripsi + ekstrak + mongorestore)
    r = subprocess.run(["bash", "deploy/backup.sh", "fetch", "latest"], cwd=repo, env=env,
                       capture_output=True, text=True, timeout=60)
    fetched = r.stdout.strip().splitlines()[-1]
    r = subprocess.run(["bash", "deploy/backup.sh", "restore", fetched], cwd=repo, env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "--nsInclude=travel.*" in (state / "restore.log").read_text()


def test_restore_test_compares_counts_with_manifest(tmp_path):
    """L-73: tak ada uji pulih. restore_test.sh memulihkan arsip terbaru ke Mongo SEMENTARA dan GAGAL bila
    jumlah dokumen koleksi uang hasil pulih lebih sedikit dari manifest saat backup."""
    repo, env, remote, state = _stub_env(tmp_path, [])
    assert subprocess.run(["bash", "deploy/backup.sh"], cwd=repo, env=env, capture_output=True,
                          timeout=60).returncode == 0
    ok = subprocess.run(["bash", "deploy/restore_test.sh"], cwd=repo, env=env, capture_output=True, text=True,
                        timeout=60)
    assert ok.returncode == 0 and "UJI PULIH: LULUS" in ok.stdout, ok.stdout + ok.stderr
    bad = subprocess.run(["bash", "deploy/restore_test.sh"], cwd=repo,
                         env={**env, "STUB_COUNTS": '{"payments":2,"users":4}'},
                         capture_output=True, text=True, timeout=60)
    assert bad.returncode == 1 and "KURANG" in bad.stdout
    calls = (state / "calls.log").read_text()
    assert "docker run -d --rm --name travel-restore-test" in calls  # container sementara, bukan produksi
    assert "exec -i cid mongorestore" not in calls
    log = (repo / "deploy" / "backups" / "restore_test.log").read_text()
    assert "LULUS" in log and "GAGAL" in log


# ============================================================================ L-78 konkurensi
def test_concurrency_gate_runs_real_parallel_scenarios():
    """L-78 / R1-04: gate dulu berkeyakinan "1 worker = serial" dan menghitung error sebagai SKIP."""
    _db()
    src = (SCRIPTS / "verify_concurrency.py").read_text()
    assert "request ter-serialize; guard" not in src and "dianggap SKIP" not in src
    r = subprocess.run([PY, str(SCRIPTS / "verify_concurrency.py")], capture_output=True, text=True, timeout=180,
                       env=_env(API_BASE=API[:-len("/api")]))
    assert r.returncode == 0, r.stdout
    for c in ("C1 RC-01 aman", "C2 INV-4 aman", "C3 INV-8 aman"):
        assert c in r.stdout, r.stdout
    assert "single-worker serialize" not in (SCRIPTS / "forensic_repro.py").read_text()


# ============================================================================ L-81 / L-76 proses & dokumen
def test_ci_gate_and_codeowners_cover_money_modules():
    """L-81 / R1-15: tanpa CI & tanpa review terpisah untuk modul uang."""
    import yaml
    co = (ROOT / ".github" / "CODEOWNERS").read_text()
    for path in ("/backend/routers/payments.py", "/backend/services/payments_core.py", "/backend/routers/booking*.py",
                 "/backend/services/migrations.py", "/deploy/"):
        assert path in co
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "backend.yml").read_text())
    steps = " ".join(s.get("run", "") for j in wf["jobs"].values() for s in j["steps"])
    assert "flake8 --select=F,E9" in steps and "verify_guardrail_registry" in steps
    assert "mongo" in wf["jobs"]["integrity"]["services"] and "verify_concurrency.py" in steps
    flake8 = shutil.which("flake8") or str(Path(PY).with_name("flake8"))
    if not Path(flake8).exists():
        pytest.skip("flake8 tak terpasang")
    step = next(s["run"] for s in wf["jobs"]["static"]["steps"] if "flake8 --select" in s.get("run", ""))
    r = subprocess.run(["bash", "-c", step.replace("flake8 ", f"{flake8} ", 1)], cwd=ROOT,
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout  # gate CI hijau pada kode sekarang


def test_ssot_docs_list_domain_invariants_and_live_register():
    """L-76: INVARIANTS.md dulu hanya menyebut INV-1..INV-23; register temuan BUG_REGISTRY.md dirujuk
    11 berkas tetapi tidak ada."""
    inv = (ROOT / "memory" / "INVARIANTS.md").read_text()
    for k in ("INV-25", "INV-26", "INV-27", "services/relations.py", "integrity_monitor", "schema_migrations"):
        assert k in inv, k
    reg = ROOT / "memory" / "BUG_REGISTRY.md"
    assert reg.exists() and "docs/audit/2026-12-16-audit-data-lanjutan.md" in reg.read_text()
