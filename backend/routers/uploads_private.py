"""routers/uploads_private.py — berkas unggahan lama yang TIDAK boleh publik (S-15, audit 2026-12-16).

Dulu `app.mount("/api/uploads", StaticFiles(uploads/))` menyajikan SEMUA isi folder unggahan tanpa
login: foto POD (wajah/tanda tangan penerima), berkas Media Library privat (bukti transfer, bukti
pencairan — cukup tahu jalurnya), dan gambar dokumen lama (TTD/cap). Kini hanya `cms/` & `spin360/`
yang di-mount statis (`server.py`); foto POD disajikan rute ini dan WAJIB login. Folder lain
(`media/`, `docs/`) tidak lagi tersaji lewat /api/uploads sama sekali — media dibaca lewat
`/api/public/media/{id}` (aset privat bertanda tangan), gambar dokumen dibaca server saat render PDF.
"""
import os
import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from dependencies import get_current_user

router = APIRouter(prefix="/api", tags=["uploads"])

PUBLIC_UPLOAD_DIRS = ("cms", "spin360")
_UPLOAD_DIR = Path(os.environ.get("UPLOAD_DIR", str(Path(__file__).resolve().parent.parent / "uploads")))
_POD_NAME = re.compile(r"^[A-Za-z0-9_\-]{1,160}\.(jpg|jpeg|png|webp)$")


@router.get("/uploads/pod/{name}")
async def pod_photo(name: str, user=Depends(get_current_user)):
    """Foto bukti layanan (POD) — hanya untuk pengguna login (nama berkas acak, `no-store`)."""
    if not _POD_NAME.match(name or ""):
        raise HTTPException(status_code=404, detail="Berkas tidak ditemukan")
    path = (_UPLOAD_DIR / "pod" / name).resolve()
    base = (_UPLOAD_DIR / "pod").resolve()
    if base not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="Berkas tidak ditemukan")
    return FileResponse(str(path), headers={"Cache-Control": "private, no-store"})
