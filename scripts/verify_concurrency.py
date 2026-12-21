#!/usr/bin/env python3
"""verify_concurrency.py — GATE anti-regresi CONCURRENCY dengan skenario PARALEL NYATA.

Skenario (semua request ditembak bersamaan lewat `asyncio.gather` ke backend hidup):
  C1  RC-01 / INV-2  — 6 pembayaran @300rb ke satu booking bertagihan 1jt: Σ diterima ≤ total dan
                       paid_amount == Σ pembayaran (tak boleh overpay walau balapan).
  C2  INV-4          — 5 booking ARMADA SAMA & jam TUMPANG-TINDIH bersamaan: paling banyak SATU menang.
  C3  INV-8          — 6 booking bersamaan pada jendela waktu BERBEDA: semua sukses & kode booking unik.

PENTING (audit 2026-12-16, L-78 / R1-04): keyakinan lama "uvicorn 1 worker = request ter-serialize"
KELIRU. Satu worker asyncio MENYELANG request di setiap `await` (I/O Mongo), jadi cek-lalu-tulis tanpa
operasi atomik/kunci TETAP bisa balapan walau hanya ada satu proses. Gate ini karenanya menembak
paralel sungguhan dan memeriksa INVARIAN pada data hasil, bukan berasumsi serialisasi.

Hasil: backend mati / login gagal → SKIP (rc 0; gate.sh sendiri mencatat SKIP bila backend mati).
Pelanggaran invarian ATAU error tak terduga dalam skenario → FAIL (rc 1) — dulu error dihitung SKIP
sehingga gate bisa "hijau" tanpa pernah menguji apa pun (R1-03).
Env: API_BASE (default http://localhost:8001), MONGO_URL, DB_NAME, ADMIN_EMAIL, ADMIN_PASS.
Usage: cd /app && python scripts/verify_concurrency.py
"""
import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / "backend" / ".env")
except Exception:
    pass
import httpx  # noqa: E402
from pymongo import MongoClient  # noqa: E402

API = os.environ.get("API_BASE", "http://localhost:8001").rstrip("/")
ADMIN = {"email": os.environ.get("ADMIN_EMAIL", "owner@demo.local"),
         "password": os.environ.get("ADMIN_PASS", "demo12345")}
G, Y, R, B, X = "\033[92m", "\033[93m", "\033[91m", "\033[1m", "\033[0m"
DBC = MongoClient(os.environ["MONGO_URL"])[os.environ.get("DB_NAME", "test_database")]
fails = 0
skips = 0
CREATED = {"bookings": set()}


def ok(m):
    print(f"  {G}[OK]{X} {m}")


def fail(m):
    global fails
    fails += 1
    print(f"  {R}[FAIL]{X} {m}")


def skip(m):
    global skips
    skips += 1
    print(f"  {Y}[SKIP]{X} {m}")


def _track(resps):
    for x in resps:
        try:
            body = x.json()
        except ValueError:
            continue
        if x.status_code == 200 and isinstance(body, dict) and str(body.get("id", "")).startswith("bk_"):
            CREATED["bookings"].add(body["id"])


async def _booking(c, H, cust, veh, start, end, price=1000000):
    return await c.post(f"{API}/api/bookings", headers=H, json={
        "customer_id": cust["id"], "vehicle_id": veh["id"],
        "start_datetime": start, "end_datetime": end, "base_price": price})


async def c1_payments(c, H, cust, veh):
    total = 1000000
    r = await _booking(c, H, cust, veh, "2028-05-10T08:00:00+00:00", "2028-05-11T08:00:00+00:00", total)
    _track([r])
    if r.status_code != 200:
        fail(f"C1 buat booking → {r.status_code} {r.text[:120]}")
        return
    bkid = r.json()["id"]
    rs = await asyncio.gather(*[c.post(f"{API}/api/payments", headers=H,
                                       json={"booking_id": bkid, "amount": 300000, "type": "dp"})
                                for _ in range(6)])
    codes = [x.status_code for x in rs]
    if any(code >= 500 for code in codes):
        fail(f"C1 5xx saat pembayaran paralel: HTTP={codes}")
    total_paid = sum(float(p.get("amount", 0)) for p in DBC.payments.find({"booking_id": bkid}))
    bk = DBC.bookings.find_one({"id": bkid}, {"_id": 0, "paid_amount": 1}) or {}
    paid_field = float(bk.get("paid_amount", 0) or 0)
    if total_paid > total + 0.01:
        fail(f"C1 INV-2 DILANGGAR (overpay): Σpayments={total_paid:,.0f} > total={total:,.0f} (HTTP={codes}).")
    elif abs(paid_field - total_paid) > 0.01:
        fail(f"C1 paid_amount({paid_field:,.0f}) != Σpayments({total_paid:,.0f}) — drift INV-2 (HTTP={codes}).")
    else:
        ok(f"C1 RC-01 aman: {codes.count(200)}×200, Σ={total_paid:,.0f} ≤ total={total:,.0f} (HTTP={codes}).")


async def c2_double_booking(c, H, cust, veh):
    rs = await asyncio.gather(*[_booking(c, H, cust, veh, "2028-06-10T08:00:00+00:00",
                                         "2028-06-12T08:00:00+00:00") for _ in range(5)])
    _track(rs)
    codes = [x.status_code for x in rs]
    won = codes.count(200)
    if any(code >= 500 for code in codes):
        fail(f"C2 5xx saat booking paralel armada sama: HTTP={codes}")
    elif won > 1:
        fail(f"C2 INV-4 DILANGGAR: {won} booking tumpang-tindih pada armada sama diterima (HTTP={codes}).")
    elif won == 0:
        fail(f"C2 tak satu pun booking diterima — skenario tak menguji apa pun (HTTP={codes}).")
    else:
        ok(f"C2 INV-4 aman: 1 dari 5 booking paralel armada sama diterima (HTTP={codes}).")


async def c3_numbering(c, H, cust, vehs):
    reqs = []
    for i in range(6):
        day = 10 + 3 * i
        reqs.append(_booking(c, H, cust, vehs[i % len(vehs)], f"2028-08-{day:02d}T08:00:00+00:00",
                             f"2028-08-{day + 1:02d}T08:00:00+00:00"))
    rs = await asyncio.gather(*reqs)
    _track(rs)
    codes = [x.status_code for x in rs]
    made = [x.json().get("code") for x in rs if x.status_code == 200]
    if codes.count(200) != len(rs):
        fail(f"C3 booking paralel tanpa bentrok seharusnya semua diterima (HTTP={codes}).")
    elif len(set(made)) != len(made) or not all(made):
        fail(f"C3 INV-8 DILANGGAR: kode booking kembar/kosong pada pembuatan paralel: {made}")
    else:
        ok(f"C3 INV-8 aman: {len(made)} booking paralel, kode unik ({', '.join(made)}).")


async def main():
    print(f"\n{B}{'='*60}{X}\n  CONCURRENCY GATE (paralel nyata)  API={API}\n{B}{'='*60}{X}")
    async with httpx.AsyncClient(follow_redirects=True, timeout=30) as c:
        try:
            r = await c.get(f"{API}/api/", timeout=5)
            if r.status_code >= 500:
                raise Exception("5xx")
        except Exception:
            print(f"{Y}  Backend belum berjalan — SKIP (Phase 0).{X}")
            return 0
        r = await c.post(f"{API}/api/auth/login", json=ADMIN)
        if r.status_code != 200:
            print(f"{Y}  Login gagal — SKIP.{X}")
            return 0
        H = {"Authorization": f"Bearer {r.json()['token']}"}
        custs = (await c.get(f"{API}/api/customers", headers=H)).json()
        vehs = [v for v in (await c.get(f"{API}/api/vehicles", headers=H)).json()
                if v.get("status") in (None, "available", "on_trip")]
        if not custs or not vehs:
            skip("Data seed kurang — SKIP.")
            return _summary()
        for name, coro in (("C1", c1_payments(c, H, custs[0], vehs[0])),
                           ("C2", c2_double_booking(c, H, custs[0], vehs[0])),
                           ("C3", c3_numbering(c, H, custs[0], vehs))):
            try:
                await coro
            except Exception as ex:  # noqa: BLE001 — error skenario = FAIL (bukan SKIP diam-diam)
                fail(f"{name} error tak terduga: {type(ex).__name__}: {ex}")
    return _summary()


def _cleanup():
    # Cascade side-effect (pesan WA otomasi, outbox konversi, automation_runs, audit, notifikasi) lewat
    # pembersih SSOT guardrail (INV-CLEAN-01) — dipanggil SEBELUM booking dihapus (butuh kode booking).
    try:
        sys.path.insert(0, str(ROOT / "scripts" / "guardrails"))
        from _common import purge_guard_artifacts
        purge_guard_artifacts(extra_ids=list(CREATED["bookings"]))
    except Exception as ex:  # noqa: BLE001 — bersih-bersih tak boleh menggagalkan gate
        print(f"{Y}  pembersihan cascade dilewati: {ex}{X}")
    for b in CREATED["bookings"]:
        DBC.bookings.delete_one({"id": b})
        DBC.payments.delete_many({"booking_id": b})
        DBC.trips.delete_many({"booking_id": b})
        DBC.invoices.delete_many({"booking_id": b})
        DBC.audit_logs.delete_many({"entity_id": b})
        DBC.events.delete_many({"ref_id": b})
        # Hygiene: notification_tasks ikut dibersihkan (top-level & payload) agar tidak
        # meninggalkan FK menggantung yang membuat verify_schema MERAH-palsu di run berikutnya.
        DBC.notification_tasks.delete_many({"booking_id": b})
        DBC.notification_tasks.delete_many({"payload.booking_id": b})


def _summary():
    _cleanup()
    print(f"\n{B}{'='*60}{X}\n  {R}FAIL {fails}{X} | {Y}SKIP {skips}{X}\n{B}{'='*60}{X}")
    if fails:
        print(f"{R}{B}  CONCURRENCY REGRESI — invarian bocor saat request paralel.{X}\n")
        return 1
    print(f"{G}{B}  Concurrency aman (RC-01 / INV-2 / INV-4 / INV-8).{X}\n")
    return 0


if __name__ == "__main__":
    try:
        rc = asyncio.run(main())
    except Exception as ex:  # noqa: BLE001
        _cleanup()
        print(f"{R}  Gate error: {type(ex).__name__}: {ex} — dihitung FAIL (bukan SKIP).{X}")
        rc = 1
    sys.exit(rc)
