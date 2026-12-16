"""services/counters.py — Atomic sequence counters (Phase 8 / A2).

Mencegah duplikasi nomor seri (INV-8: bookings.code & invoices.number) saat ada
request bersamaan, dengan `find_one_and_update($inc)` yang ATOMIK pada koleksi
`counters`. Mengganti pola lama `max(...)+1` / scan-distinct yang rawan balapan.

Dokumen counter: { id: <scope>, seq: <int> }
  - scope 'booking'         -> BK-0001, BK-0002, ...
  - scope 'invoice:<YYYY>'  -> reset per tahun (aturan "invoice" di services.numbering)

Seed menginisialisasi counter agar nilai berikutnya tidak menabrak data awal.
Catatan: nomor dokumen (invoice/DP/pelunasan/denda/kwitansi) dirakit di
`services.numbering.generate` (memakai next_seq di sini) — JANGAN duplikasi format di file ini.
"""
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError


async def next_seq(db, scope: str) -> int:
    """Naikkan & kembalikan nilai urut atomik untuk `scope` (mulai dari 1).
    Upsert PARALEL pada scope baru: satu menang, yang kalah kena indeks unik `counters.id` → diulang
    (kini dokumennya ada) — dulu menghasilkan dua dokumen counter & nomor kembar (E-12/R4-08)."""
    for _ in range(5):
        try:
            doc = await db.counters.find_one_and_update(
                {"id": scope}, {"$inc": {"seq": 1}}, upsert=True, return_document=ReturnDocument.AFTER)
            return int(doc["seq"])
        except DuplicateKeyError:
            continue
    raise RuntimeError(f"counter {scope} gagal dinaikkan")


async def ensure_floor(db, scope: str, floor: int) -> None:
    """Pastikan counter ≥ `floor` secara ATOMIK (`$max`) — utk 'nomor awal' penomoran dokumen.
    Dulu cek-lalu-set: permintaan paralel sama-sama memakai nomor awal → nomor kembar."""
    if floor <= 0:
        return
    try:
        await db.counters.update_one({"id": scope}, {"$max": {"seq": int(floor)}}, upsert=True)
    except DuplicateKeyError:
        await db.counters.update_one({"id": scope}, {"$max": {"seq": int(floor)}})


async def next_free_code(db, scope: str, fmt, coll: str, field: str = "code", limit: int = 5000) -> str:
    """Nomor berikutnya dari counter yang BELUM dipakai di `coll.field` (counter tertinggal dari data
    — restore/impor/seed — dulu menghasilkan nomor kembar; kini juga dijaga indeks unik, audit E-12)."""
    code = fmt(await next_seq(db, scope))
    for _ in range(limit):
        if not await db[coll].find_one({field: code}, {"_id": 1}):
            return code
        code = fmt(await next_seq(db, scope))
    return code


async def next_booking_code(db) -> str:
    """Kode booking unik berurutan: BK-0001, BK-0002, ... (atomik, melewati kode terpakai)."""
    return await next_free_code(db, "booking", lambda n: f"BK-{n:04d}", "bookings")
