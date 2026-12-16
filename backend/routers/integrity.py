"""routers/integrity.py — ringkasan pemantauan integritas data uang (owner; audit L-80).

GET  /api/integrity/summary  — hasil pemeriksaan terakhir + riwayat singkat (section 'audit' = owner)
POST /api/integrity/run      — jalankan pemeriksaan sekarang (baca-saja; tidak memperbaiki data)
"""
from fastapi import APIRouter, Depends, Query

from core_utils import safe_doc
from db import get_db
from dependencies import require_section
from services import integrity_monitor

router = APIRouter(prefix="/api", tags=["integrity"])
OWNER = require_section("audit")


@router.get("/integrity/summary")
async def integrity_summary(history: int = Query(default=10, ge=1, le=100), user=Depends(OWNER)):
    return safe_doc(await integrity_monitor.summary(get_db(), history=history))


@router.post("/integrity/run")
async def integrity_run(user=Depends(OWNER)):
    return safe_doc(await integrity_monitor.run(get_db(), source=f"manual:{user.get('email') or user.get('id')}"))
