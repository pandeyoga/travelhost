"""routers/audit_logs.py — Audit Log viewer (Phase 8 / A1).

GET /api/audit-logs — daftar jejak audit (terbaru dulu). Akses section 'audit'
(owner-only). Append-only: TIDAK ada endpoint tulis/ubah/hapus via API.
Filter: entity_type, action, q (cari di summary/aktor/entity), limit, skip.

GET /api/audit-logs/verify — S-13 ronde 2: periksa rantai hash (owner). Baca-saja; hasil pemeriksaan
sendiri dicatat sebagai entri audit `verify` (siapa memeriksa & hasilnya).
"""
import re
from fastapi import APIRouter, Depends, Query

from core_utils import safe_doc
from db import get_db
from dependencies import require_role, require_section
from services import audit as audit_svc

router = APIRouter(prefix="/api", tags=["audit_logs"])
AUDIT = require_section("audit")
OWNER = require_role("owner")


@router.get("/audit-logs/verify")
async def verify_audit_chain(from_seq: int = Query(default=1, ge=1),
                             limit: int = Query(default=200000, ge=1, le=500000),
                             user=Depends(OWNER)):
    db = get_db()
    res = await audit_svc.verify_chain(db, from_seq=from_seq, limit=limit)
    await audit_svc.record(db, actor=user, action="verify", entity_type="audit_chain",
                           entity_id=str((res.get("head") or {}).get("seq") or ""),
                           summary=(f"Verifikasi rantai audit: {'UTUH' if res['ok'] else 'RUSAK'} — "
                                    f"{res['checked']} entri, {res['breaks_total']} masalah, "
                                    f"{res['unchained_after_start']} tanpa rantai"))
    return safe_doc(res)


@router.get("/audit-logs")
async def list_audit_logs(
    entity_type: str = Query(default=None),
    action: str = Query(default=None),
    q: str = Query(default=None),
    limit: int = Query(default=100, le=500),
    skip: int = Query(default=0, ge=0),
    user=Depends(AUDIT),
):
    query = {}
    if entity_type:
        query["entity_type"] = entity_type
    if action:
        query["action"] = action
    if q:
        rx = {"$regex": re.escape(str(q)), "$options": "i"}  # R3-07
        query["$or"] = [
            {"summary": rx}, {"actor_name": rx},
            {"entity_id": rx}, {"entity_type": rx},
        ]
    docs = await get_db().audit_logs.find(query, {"_id": 0}).sort("timestamp", -1).skip(skip).to_list(limit)
    return safe_doc(docs)
