"""routers/booking_groups.py — booking MULTI-UNIT satu transaksi (grup GRP-xxxx).

  POST /api/booking-groups                       buat grup 2–30 unit (idempoten; saga semua-atau-tidak)
  POST /api/booking-groups/availability          matriks armada utk satu periode (+ estimasi tarif & DP)
  GET  /api/booking-groups                       daftar grup + ringkasan turunan
  GET  /api/booking-groups/{id}                  detail: grup, unit, pembayaran grup, ringkasan
  POST /api/booking-groups/{id}/payments/preview rencana alokasi (tanpa menyimpan)
  POST /api/booking-groups/{id}/payments         catat satu transfer → dialokasikan ke unit (DP dulu)
  POST /api/booking-groups/{id}/cancel           batal seluruh unit (hanya bila belum ada uang masuk)

Logika di services/booking_groups.py. Manajer (owner/ops_admin) saja: sopir & marketing tidak mengelola
pesanan multi-unit (permissions_config: bookings/finance).
"""
from fastapi import APIRouter, Depends, Query

from db import get_db
from dependencies import require_role
from schemas import (GroupAvailabilityRequest, GroupBookingCreate, GroupCancel, GroupPaymentCreate,
                     GroupPaymentPreview)
from services import booking_groups as grp

router = APIRouter(prefix="/api", tags=["booking-groups"])
MANAGER = require_role("owner", "ops_admin")


@router.post("/booking-groups")
async def create_booking_group(body: GroupBookingCreate, user=Depends(MANAGER)):
    return await grp.create_group(get_db(), body, user)


@router.post("/booking-groups/availability")
async def booking_group_availability(body: GroupAvailabilityRequest, user=Depends(MANAGER)):
    return await grp.availability_matrix(get_db(), body.start_datetime, body.end_datetime)


@router.get("/booking-groups")
async def list_booking_groups(q: str = Query(default="", max_length=80), status: str = Query(default="", max_length=20),
                              limit: int = Query(default=100, ge=1, le=300), skip: int = Query(default=0, ge=0),
                              user=Depends(MANAGER)):
    return await grp.list_groups(get_db(), q=q, status=status, limit=limit, skip=skip)


@router.get("/booking-groups/{group_id}")
async def get_booking_group(group_id: str, user=Depends(MANAGER)):
    return await grp.group_detail(get_db(), group_id)


@router.post("/booking-groups/{group_id}/payments/preview")
async def preview_group_payment(group_id: str, body: GroupPaymentPreview, user=Depends(MANAGER)):
    return await grp.preview_payment(get_db(), group_id, body.amount)


@router.post("/booking-groups/{group_id}/payments")
async def create_group_payment(group_id: str, body: GroupPaymentCreate, user=Depends(MANAGER)):
    return await grp.record_group_payment(get_db(), group_id, body, user)


@router.post("/booking-groups/{group_id}/cancel")
async def cancel_booking_group(group_id: str, body: GroupCancel, user=Depends(MANAGER)):
    return await grp.cancel_group(get_db(), group_id, (body.reason or "").strip(), user)
