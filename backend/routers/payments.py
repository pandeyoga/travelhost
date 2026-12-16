"""routers/payments.py — pencatatan pembayaran booking (DP/pelunasan).

INV-2: total pembayaran tidak melebihi total tagihan booking.
INV-3: payment_status booking diturunkan ulang setelah tiap pembayaran.
Akses section 'finance' (owner/ops_admin). Router thin; logika di services/finance.py.
"""
from fastapi import APIRouter, Depends, Header, HTTPException, Query

from core_utils import safe_doc
from db import get_db
from dependencies import require_section
from schemas import PaymentCreate
from services import payments_core

router = APIRouter(prefix="/api", tags=["payments"])
FIN = require_section("finance")


@router.get("/payments")
async def list_payments(booking_id: str = Query(default=None), limit: int = Query(default=200, le=500),
                       skip: int = Query(default=0, ge=0), user=Depends(FIN)):
    query = {}
    if booking_id:
        query["booking_id"] = booking_id
    docs = await get_db().payments.find(query, {"_id": 0}).sort("paid_at", -1).skip(skip).to_list(limit)
    return safe_doc(docs)


@router.post("/payments")
async def create_payment(body: PaymentCreate, user=Depends(FIN),
                         idempotency_key: str = Header(default=None, alias="Idempotency-Key")):
    db = get_db()
    bk = await db.bookings.find_one({"id": body.booking_id},
                                    {"_id": 0, "group_code": 1, "group_finance_mode": 1, "status": 1})
    from services.booking_groups import is_group_finance  # rombongan lama (per_unit_legacy) tetap per unit
    if bk and is_group_finance(bk) and bk.get("status") != "cancelled":
        # Multi-unit: pembayaran anak grup dicatat di level GRUP (alokasi DP-dulu + gerbang DP grup);
        # pembayaran per unit akan memecah grup (unit dikonfirmasi satu per satu). Sisa denda pembatalan
        # per unit (booking batal) tetap lewat sini.
        raise HTTPException(status_code=409, detail=(
            f"Booking ini bagian dari grup {bk['group_code']} — catat pembayaran di halaman grup"))
    return await payments_core.record_payment(db, body, user, idempotency_key=idempotency_key)
