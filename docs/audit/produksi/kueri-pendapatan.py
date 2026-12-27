"""kueri-pendapatan.py — bandingkan pendapatan per bulan menurut 3 aturan (BACA-SAJA, 2026-12-23).

Permintaan klien: DP ditahan dulu, baru menjadi pendapatan pada bulan booking LUNAS. Skrip ini menunjukkan
dampaknya pada data nyata SEBELUM aturan laporan diubah:
  kas masuk  = aturan sekarang (uang dihitung pada bulan diterima)
  lunas      = permintaan klien (seluruh nilai booking dihitung pada bulan pelunasan)
  berangkat  = pembanding (nilai booking dihitung pada bulan keberangkatan)

Hanya find dengan proyeksi angka/tanggal/kode. Tidak menulis apa pun. Tidak mengambil nama, telepon, atau catatan.
Jalankan: cd /opt/travel/deploy && docker compose exec -T backend python - < kueri-pendapatan.py
"""
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from pymongo import MongoClient

db = MongoClient(os.environ.get("MONGO_URL", "mongodb://127.0.0.1:27017"),
                 serverSelectionTimeoutMS=8000)[os.environ.get("DB_NAME", "travel")]
WIB = timezone(timedelta(hours=7))


def dt(v):
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(WIB)


def bln(d):
    return d.strftime("%Y-%m") if d else "?"


def uang(v):
    return int(round(float(v or 0)))


def rp(v):
    return f"{uang(v):,}".replace(",", ".")


pays = defaultdict(list)
for p in db.payments.find({"apply_state": {"$ne": "pending"}},
                          {"_id": 0, "booking_id": 1, "amount": 1, "type": 1, "paid_at": 1, "cash_effect": 1,
                           "refund_status": 1, "refund_paid_at": 1}):
    pays[p.get("booking_id")].append(p)

kas, lunas, berangkat = defaultdict(int), defaultdict(int), defaultdict(int)
masuk_total = defaultdict(int)   # semua yang menutup tagihan (termasuk PPh 23), untuk saldo DP ditahan
refund_tunda = 0
daftar = {k: [] for k in ("beda_bulan", "lunas_sebelum", "lunas_sesudah", "lewat_belum_lunas", "lewat_belum_selesai",
                          "input_susulan", "biaya_susulan")}
status = defaultdict(int)
now = datetime.now(WIB)

for b in db.bookings.find({}, {"_id": 0, "id": 1, "code": 1, "status": 1, "total_amount": 1, "paid_amount": 1,
                               "start_datetime": 1, "end_datetime": 1, "cancelled_at": 1, "adjustments": 1,
                               "created_at": 1}):
    status[b.get("status")] += 1
    kode, total = b.get("code") or b["id"], uang(b.get("total_amount"))
    mulai, akhir = dt(b.get("start_datetime")), dt(b.get("end_datetime"))
    adj = [(dt(a.get("at")), uang(a.get("amount"))) for a in b.get("adjustments") or []]
    ev = []
    for p in pays.get(b["id"], []):
        nilai, tgl = uang(p.get("amount")), dt(p.get("paid_at"))
        if p.get("type") == "refund":
            if p.get("refund_status") == "pending":
                refund_tunda += abs(nilai)
                continue
            tgl = dt(p.get("refund_paid_at")) or tgl
        if p.get("cash_effect") not in (False, "none"):
            kas[bln(tgl)] += nilai
        if p.get("type") != "refund" and tgl:
            ev.append((tgl, "bayar", nilai))
    ev += [(t, "adj", 0) for t, _ in adj if t]
    ev.sort(key=lambda x: x[0])
    batal = b.get("status") == "cancelled"
    cum = diakui = 0
    bulan_lunas = None
    for t, jenis, nilai in ev:
        cum += nilai
        masuk_total[bln(t)] += nilai
        tagihan = total - sum(n for ta, n in adj if ta and ta > t)
        if tagihan > 0 and cum >= tagihan and tagihan > diakui:
            lunas[bln(t)] += tagihan - diakui
            diakui, bulan_lunas = tagihan, bln(t)
    if batal:
        ditahan = max(uang(b.get("paid_amount")), 0)
        m = bln(dt(b.get("cancelled_at")) or now)
        lunas[m] += ditahan - diakui
        berangkat[m] += ditahan
        masuk_total[m] -= cum - ditahan
        continue
    if b.get("status") in ("confirmed", "ongoing", "completed"):
        berangkat[bln(mulai)] += total
    masuk = [t for t, j, n in ev if j == "bayar" and n > 0]
    if bulan_lunas and masuk and bln(masuk[0]) != bulan_lunas:
        daftar["beda_bulan"].append(kode)
    if bulan_lunas and mulai and bulan_lunas < bln(mulai):
        daftar["lunas_sebelum"].append(kode)
    if bulan_lunas and mulai and bulan_lunas > bln(mulai):
        daftar["lunas_sesudah"].append(kode)
    if akhir and akhir < now and b.get("status") in ("confirmed", "ongoing", "completed"):
        if not bulan_lunas:
            daftar["lewat_belum_lunas"].append(kode)
        if b.get("status") != "completed":
            daftar["lewat_belum_selesai"].append(kode)
    dibuat = dt(b.get("created_at"))
    if mulai and dibuat and dibuat > mulai:
        daftar["input_susulan"].append(kode)

for e in db.expenses.find({"booking_id": {"$nin": [None, ""]}}, {"_id": 0, "booking_id": 1, "created_at": 1, "category": 1}):
    b = db.bookings.find_one({"id": e["booking_id"]}, {"_id": 0, "start_datetime": 1, "code": 1}) or {}
    if b and bln(dt(e.get("created_at"))) != bln(dt(b.get("start_datetime"))):
        daftar["biaya_susulan"].append(f"{b.get('code')}:{e.get('category')}")

bulan = sorted(m for m in set(kas) | set(lunas) | set(berangkat) if m != "?")
print("PENDAPATAN PER BULAN (Rp)")
print(f"{'bulan':<9}{'kas masuk':>16}{'saat lunas':>16}{'saat berangkat':>17}{'DP ditahan akhir':>19}")
saldo = 0
for m in bulan:
    saldo += masuk_total[m] - lunas[m]
    print(f"{m:<9}{rp(kas[m]):>16}{rp(lunas[m]):>16}{rp(berangkat[m]):>17}{rp(saldo):>19}")
print(f"{'TOTAL':<9}{rp(sum(kas.values())):>16}{rp(sum(lunas.values())):>16}{rp(sum(berangkat.values())):>17}")
if refund_tunda:
    print(f"Refund diputuskan tetapi belum ditransfer: Rp {rp(refund_tunda)}")
print("\nSTATUS BOOKING:", dict(status), "| baris pembayaran:", sum(len(v) for v in pays.values()))
JUDUL = {
    "beda_bulan": "DP dan pelunasan beda bulan (kasus yang diminta klien)",
    "lunas_sebelum": "Lunas SEBELUM bulan berangkat (perlu keputusan: ikut bulan lunas atau bulan berangkat)",
    "lunas_sesudah": "Lunas SESUDAH bulan berangkat",
    "lewat_belum_lunas": "Sudah lewat tanggal pulang tetapi belum lunas (uangnya akan tertahan terus)",
    "lewat_belum_selesai": "Sudah lewat tanggal pulang tetapi belum ditandai Selesai",
    "input_susulan": "Booking dibuat SESUDAH tanggal berangkat (data susulan: tanggal bayar = tanggal input)",
    "biaya_susulan": "Biaya tercatat di bulan yang beda dari bulan berangkat",
}
print("\nKASUS YANG PERLU DIPERHATIKAN")
for k, j in JUDUL.items():
    print(f"- {j}: {len(daftar[k])}" + (f"  {', '.join(daftar[k][:12])}" if daftar[k] else ""))
