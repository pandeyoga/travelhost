"""routers/booking_groups.py — booking MULTI-UNIT satu transaksi (grup GRP-xxxx). Owner/ops_admin saja.

  POST /api/booking-groups                                  buat grup 2–30 unit (idempoten; per unit / paket)
  POST /api/booking-groups/quote                            pratinjau harga per unit, pembagian paket, Σ DP
  POST /api/booking-groups/availability                     matriks armada utk satu periode
  GET  /api/booking-groups · GET /{id}                      daftar & detail (ringkasan turunan)
  POST /{id}/payments/preview · POST /{id}/payments         alokasi satu transfer (DP dulu; sisa → titipan)
  POST /{id}/unapplied/apply · /unapplied/refund            alokasikan / kembalikan titipan (H-04)
  PUT  /{id}/payments/{gpid}/withholding                    data potongan PPh 23 (H-05)
  POST /{id}/payments/{gpid}/reverse                        pembalik penerimaan salah catat (owner, L-18)
  POST /{id}/payments/{gpid}/receipt (+ GET …/pdf, POST …/send-wa)  kwitansi per penerimaan (H-06)
  POST /{id}/invoices                                       invoice grup (H-07; PDF/kirim WA lewat /api/invoices/{id}/…)
  POST /{id}/cancel-units/preview · /cancel-units           batal sebagian: denda → realokasi → refund (H-10)
  POST /{id}/reschedule/preview · /reschedule               jadwal ulang subset unit (H-14)
  POST /{id}/extend-hold                                    perpanjang batas hold SEMUA unit hold serentak (satu WA)
  POST /{id}/cancel                                         batal seluruh unit (hanya bila belum ada uang)
  GET  /{id}/public-link · POST /{id}/public-link/rotate    tautan halaman status publik grup (H-11)
  POST /{id}/proofs/{pid}/verify · /reject                  verifikasi bukti transfer grup (H-11)

Logika di services/booking_groups.py, group_ops.py, group_docs.py, group_public.py.
"""
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from db import get_db
from dependencies import require_role
from schemas import (GroupAvailabilityRequest, GroupBookingCreate, GroupCancel, GroupCancelUnits, GroupExtendHold,
                     GroupInvoiceCreate, GroupPaymentCreate, GroupPaymentPreview, GroupProofReject, GroupProofVerify,
                     GroupReschedule, GroupUnappliedApply, GroupUnappliedRefund, GroupWithholding, PaymentReverse)
from services import booking_groups as grp
from services import group_docs as gdocs
from services import group_ops as gops
from services import group_public as gpub

router = APIRouter(prefix="/api", tags=["booking-groups"])
MANAGER = require_role("owner", "ops_admin")
OWNER = require_role("owner")


@router.post("/booking-groups")
async def create_booking_group(body: GroupBookingCreate, user=Depends(MANAGER)):
    return await grp.create_group(get_db(), body, user)


@router.post("/booking-groups/quote")
async def quote_booking_group(body: GroupBookingCreate, user=Depends(MANAGER)):
    return await grp.quote_group(get_db(), body)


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
    return await grp.preview_payment(get_db(), group_id, body.amount, body.paid_at)


@router.post("/booking-groups/{group_id}/payments")
async def create_group_payment(group_id: str, body: GroupPaymentCreate, user=Depends(MANAGER)):
    return await grp.record_group_payment(get_db(), group_id, body, user)


@router.post("/booking-groups/{group_id}/unapplied/apply")
async def apply_group_unapplied(group_id: str, body: GroupUnappliedApply, user=Depends(MANAGER)):
    return await grp.apply_unapplied(get_db(), group_id, body, user)


@router.post("/booking-groups/{group_id}/unapplied/refund")
async def refund_group_unapplied(group_id: str, body: GroupUnappliedRefund, user=Depends(MANAGER)):
    return await grp.refund_unapplied(get_db(), group_id, body, user)


@router.put("/booking-groups/{group_id}/payments/{gpid}/withholding")
async def set_group_withholding(group_id: str, gpid: str, body: GroupWithholding, user=Depends(MANAGER)):
    from types import SimpleNamespace
    return await grp.update_withholding(get_db(), group_id, gpid, SimpleNamespace(withholding=body), user)


@router.post("/booking-groups/{group_id}/payments/{gpid}/reverse")
async def reverse_group_payment(group_id: str, gpid: str, body: PaymentReverse, user=Depends(OWNER)):
    """L-18 (sisa): pembalik penerimaan grup salah catat — baris negatif berpasangan per unit + titipan."""
    return await grp.reverse_group_payment(get_db(), group_id, gpid, body, user)


@router.post("/booking-groups/{group_id}/payments/{gpid}/receipt")
async def issue_group_receipt(group_id: str, gpid: str, user=Depends(MANAGER)):
    return await gdocs.issue_receipt(get_db(), group_id, gpid, user)


@router.get("/booking-groups/{group_id}/payments/{gpid}/receipt/pdf")
async def group_receipt_pdf(group_id: str, gpid: str, download: bool = Query(default=False), user=Depends(MANAGER)):
    db = get_db()
    gp = await gdocs.issue_receipt(db, group_id, gpid, user)
    pdf = await gdocs.receipt_pdf(db, await grp.group_or_404(db, group_id), gp, user)
    disp = "attachment" if download else "inline"
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'{disp}; filename="{gp["receipt_no"].replace("/", "-")}.pdf"'})


@router.post("/booking-groups/{group_id}/payments/{gpid}/receipt/send-wa")
async def send_group_receipt(group_id: str, gpid: str, user=Depends(MANAGER)):
    return await gdocs.send_receipt_wa(get_db(), group_id, gpid, user)


@router.post("/booking-groups/{group_id}/invoices")
async def create_group_invoice(group_id: str, body: GroupInvoiceCreate, user=Depends(MANAGER)):
    return await gdocs.issue_group_invoice(get_db(), group_id, body, user)


@router.post("/booking-groups/{group_id}/cancel-units/preview")
async def preview_cancel_group_units(group_id: str, body: GroupCancelUnits, user=Depends(MANAGER)):
    return await gops.preview_cancel_units(get_db(), group_id, body)


@router.post("/booking-groups/{group_id}/cancel-units")
async def cancel_group_units(group_id: str, body: GroupCancelUnits, user=Depends(MANAGER)):
    return await gops.cancel_units(get_db(), group_id, body, user)


@router.post("/booking-groups/{group_id}/reschedule/preview")
async def preview_reschedule_group(group_id: str, body: GroupReschedule, user=Depends(MANAGER)):
    return await gops.preview_reschedule(get_db(), group_id, body)


@router.post("/booking-groups/{group_id}/reschedule")
async def reschedule_group(group_id: str, body: GroupReschedule, user=Depends(MANAGER)):
    return await gops.reschedule_units(get_db(), group_id, body, user)


@router.post("/booking-groups/{group_id}/extend-hold")
async def extend_group_hold(group_id: str, body: GroupExtendHold, user=Depends(MANAGER)):
    return await grp.extend_hold(get_db(), group_id, body, user)


@router.post("/booking-groups/{group_id}/cancel")
async def cancel_booking_group(group_id: str, body: GroupCancel, user=Depends(MANAGER)):
    return await grp.cancel_group(get_db(), group_id, (body.reason or "").strip(), user)


@router.get("/booking-groups/{group_id}/public-link")
async def group_public_link(group_id: str, user=Depends(MANAGER)):
    return await gpub.admin_link(get_db(), group_id)


@router.post("/booking-groups/{group_id}/public-link/rotate")
async def rotate_group_public_link(group_id: str, user=Depends(MANAGER)):
    return await gpub.rotate_token(get_db(), group_id, user)


@router.post("/booking-groups/{group_id}/proofs/{proof_id}/verify")
async def verify_group_proof(group_id: str, proof_id: str, body: GroupProofVerify, user=Depends(MANAGER)):
    return await gpub.verify_group_proof(get_db(), group_id, proof_id, amount=body.amount, method=body.method,
                                         note=body.note, paid_at=body.paid_at, user=user)


@router.post("/booking-groups/{group_id}/proofs/{proof_id}/reject")
async def reject_group_proof(group_id: str, proof_id: str, body: GroupProofReject, user=Depends(MANAGER)):
    return await gpub.reject_group_proof(get_db(), group_id, proof_id, body.reason, user)
