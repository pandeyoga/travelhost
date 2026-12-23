"""routers/expenses.py — pencatatan pengeluaran trip/booking (Phase 5).

Koleksi kanonik: `expenses`. FK: booking_id→bookings, trip_id→trips (keduanya opsional,
tapi bila diisi WAJIB valid — cegah referensi menggantung / 500).
Menjaga INV-5: bila expense terkait trip, trip.profit dihitung ulang.
Akses section 'finance' (owner/ops_admin). Router thin.
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from pymongo.errors import DuplicateKeyError

from core_utils import money, new_id, now_iso, safe_doc
from db import get_db
from dependencies import require_section
from schemas import ExpenseCreate, ExpenseUpdate
from services.audit import record
from services.driver_fee_ledger import is_system_expense
from services.finance import EXPENSE_CATEGORIES, EXPENSE_DATE_EXPR, expense_date_match, recompute_trip_profit
from services.finance_controls import assert_open, transaction_date

router = APIRouter(prefix="/api", tags=["expenses"])
FIN = require_section("finance")


def _category_or_400(value):
    """L-64/E-50: kategori di luar kamus DITOLAK (400) — dulu `BBM` diam-diam jadi `other` sehingga
    biaya BBM tercatat "lain-lain" di laba-rugi per kategori. Huruf besar/spasi dinormalkan."""
    from services.refs import must_be_choice
    raw = str(value if value is not None else "").strip().lower()
    return must_be_choice(raw, EXPENSE_CATEGORIES, field_label="Kategori biaya", default="other")


@router.get("/expenses")
async def list_expenses(booking_id: str = Query(default=None), trip_id: str = Query(default=None),
                        period: str = Query(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
                        limit: int = Query(default=300, le=1000), skip: int = Query(default=0, ge=0),
                        archived: bool = Query(default=False), user=Depends(FIN)):
    query = {}
    if archived:  # L-30: biaya yang "dihapus" tetap tersimpan di arsip (retensi dokumen)
        docs = await get_db().expense_archive.find(query, {"_id": 0}).sort("deleted_at", -1).skip(skip).to_list(limit)
        return safe_doc(docs)
    if booking_id:
        query["booking_id"] = booking_id
    if trip_id:
        query["trip_id"] = trip_id
    if period:  # KU-07: daftar mengikuti bulan yang dipilih, menurut tanggal biaya
        query.update(expense_date_match(period))
    docs = await get_db().expenses.aggregate([
        {"$match": query}, {"$addFields": {"_on": EXPENSE_DATE_EXPR}}, {"$sort": {"_on": -1, "created_at": -1, "id": 1}},
        {"$skip": skip}, {"$limit": limit}, {"$project": {"_id": 0, "_on": 0}}]).to_list(limit)
    return safe_doc(docs)


def _date_of(expense: dict):
    return expense.get("expense_date") or expense.get("created_at")


@router.post("/expenses")
async def create_expense(body: ExpenseCreate, user=Depends(FIN)):
    db = get_db()
    booking = None
    if body.booking_id:
        booking = await db.bookings.find_one({"id": body.booking_id}, {"_id": 0})
        if not booking:
            raise HTTPException(status_code=400, detail="Booking tidak ditemukan")
    if body.trip_id:
        trip = await db.trips.find_one({"id": body.trip_id}, {"_id": 0})
        if not trip:
            raise HTTPException(status_code=400, detail="Trip tidak ditemukan")
    category = _category_or_400(body.category)
    expense_date = await transaction_date(db, body.expense_date, "Tanggal biaya")
    doc = {
        "id": new_id("exp"),
        "booking_id": body.booking_id or None,
        "trip_id": body.trip_id or None,
        "category": category,
        "amount": money(body.amount),
        "note": body.note or "",
        "booking_code": (booking or {}).get("code"),
        "recorded_by": user.get("id"),
        "expense_date": expense_date, "created_at": now_iso(),
    }
    await db.expenses.insert_one(doc)
    if body.trip_id:
        await recompute_trip_profit(db, body.trip_id)
    await record(db, actor=user, action="create", entity_type="expense", entity_id=doc["id"],
                 after=doc,
                 summary=f"Catat pengeluaran {category} Rp {int(doc['amount']):,}".replace(",", "."))
    return safe_doc(doc)


@router.patch("/expenses/{expense_id}")
async def update_expense(expense_id: str, body: ExpenseUpdate, user=Depends(FIN)):
    db = get_db()
    before = await db.expenses.find_one({"id": expense_id}, {"_id": 0})
    if not before:
        raise HTTPException(status_code=404, detail="Pengeluaran tidak ditemukan")
    data_in = body.model_dump(exclude_unset=True)
    if is_system_expense(before) and any(k in data_in for k in ("amount", "category", "booking_id", "expense_date")):
        raise HTTPException(status_code=400, detail="Pengeluaran otomatis (payroll/fee sopir/sewa mitra) "
                            "tidak bisa diubah nominal/kategorinya di sini — ubah lewat modul asalnya")
    if set(data_in) - {"note"}:  # catatan boleh dilengkapi; nominal/kategori/tanggal bulan terkunci tidak
        await assert_open(db, _date_of(before), "Pengeluaran")
    updates = {}
    data = data_in
    if data.get("expense_date"):
        updates["expense_date"] = await transaction_date(db, data["expense_date"], "Tanggal biaya")
    if "booking_id" in data:
        bid = data["booking_id"] or None
        booking = await db.bookings.find_one({"id": bid}, {"_id": 0, "code": 1}) if bid else None
        if bid and not booking:
            raise HTTPException(status_code=400, detail="Booking tidak ditemukan")
        updates["booking_id"] = bid
        updates["booking_code"] = (booking or {}).get("code")
    if data.get("category") is not None:
        updates["category"] = _category_or_400(data["category"])
    if data.get("amount") is not None:
        updates["amount"] = money(data["amount"])
    if data.get("note") is not None:
        updates["note"] = data["note"]
    if updates:
        updates["updated_at"] = now_iso()
        await db.expenses.update_one({"id": expense_id}, {"$set": updates})
    if before.get("trip_id"):
        await recompute_trip_profit(db, before["trip_id"])
    doc = await db.expenses.find_one({"id": expense_id}, {"_id": 0})
    await record(db, actor=user, action="update", entity_type="expense", entity_id=expense_id,
                 before=before, after=doc, summary=f"Ubah pengeluaran {doc.get('category')}")
    return safe_doc(doc)


@router.delete("/expenses/{expense_id}")
async def delete_expense(expense_id: str, reason: str = Query(default="", max_length=300), user=Depends(FIN)):
    db = get_db()
    before = await db.expenses.find_one({"id": expense_id}, {"_id": 0})
    if not before:
        raise HTTPException(status_code=404, detail="Pengeluaran tidak ditemukan")
    if is_system_expense(before):
        raise HTTPException(status_code=400, detail="Pengeluaran otomatis (payroll/fee sopir/sewa mitra) "
                            "tidak bisa dihapus — batalkan lewat modul asalnya")
    await assert_open(db, _date_of(before), "Pengeluaran")
    # L-30/E-13: TIDAK dihapus permanen — dipindah ke arsip (siapa/kapan/alasan) lalu keluar dari laporan.
    # Retensi pembukuan (UU KUP) perlu dikonfirmasi ke konsultan; kunci bulan = `assert_open` di atas (KU-08).
    try:
        await db.expense_archive.insert_one({**before, "deleted_at": now_iso(), "deleted_by": user.get("id"),
                                             "deleted_by_name": user.get("name"),
                                             "delete_reason": (reason or "").strip() or "Dihapus dari daftar"})
    except DuplicateKeyError:
        pass  # sudah diarsipkan (retry) — lanjut hapus dari daftar aktif
    await db.expenses.delete_one({"id": expense_id})
    if before.get("trip_id"):
        await recompute_trip_profit(db, before["trip_id"])
    await record(db, actor=user, action="delete", entity_type="expense", entity_id=expense_id,
                 before=before,
                 summary=f"Arsipkan (hapus dari daftar) pengeluaran {before.get('category')} Rp {int(before.get('amount') or 0):,}".replace(",", "."))
    return {"ok": True, "id": expense_id, "archived": True}
