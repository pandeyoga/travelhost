"""services/geo.py — helper waktu & geospasial bersama.

- parse_iso(): ISO-8601 (mendukung 'Z' & '+00:00') -> datetime aware UTC.
- haversine_km(): jarak great-circle (fallback bila OSRM tak tersedia).
- valid_coord(): validasi rentang lat/lng (INV-6).
- BUSINESS_TZ / business_date(): zona & tanggal operasional (WIB) — SSOT "hari apa ini" untuk
  surcharge akhir pekan/libur, syarat promo, batas periode jadwal. Data tetap disimpan UTC.
"""
from datetime import date, datetime, timedelta, timezone
from math import asin, cos, radians, sin, sqrt
from typing import Optional


BUSINESS_TZ = timezone(timedelta(hours=7))  # WIB — operasional Jawa–Bali


def business_date(value=None):
    """Tanggal kalender WIB untuk `value` (ISO/datetime; None → sekarang). None bila tak terbaca.

    Keberangkatan Sabtu 06:00 WIB = Jumat 23:00 UTC; memakai `.date()` UTC membuatnya
    dianggap hari kerja (surcharge & promo akhir pekan hilang).
    """
    dt = datetime.now(timezone.utc) if value is None else parse_iso(value)
    return dt.astimezone(BUSINESS_TZ).date() if dt else None


_MONTHS_ID = ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")


def fmt_wib(value) -> str:
    """ISO/datetime → "28 Okt 2026 16.00 WIB" (teks notifikasi & WA; data tetap UTC)."""
    dt = parse_iso(value)
    if not dt:
        return "" if value is None else str(value)
    w = dt.astimezone(BUSINESS_TZ)
    return f"{w.day} {_MONTHS_ID[w.month - 1]} {w.year} {w:%H.%M} WIB"


def parse_iso(value) -> Optional[datetime]:
    """Konversi string ISO/atau datetime menjadi datetime aware UTC. None bila gagal."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        s = str(value).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(s)
        except Exception:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_input_dt(value) -> Optional[datetime]:
    """L-50/E-66: waktu dari INPUT API (form/integrasi) → datetime aware UTC; None bila tak terbaca.

    Beda dgn `parse_iso` (untuk data TERSIMPAN, naif = UTC lama): waktu TANPA zona di input ditafsirkan
    sebagai jam dinding WIB (zona bisnis) secara eksplisit — "2027-01-10T08:00" = 08.00 WIB (dulu 15.00
    WIB), tanggal-saja "2027-01-10" = 00.00 WIB. Waktu ber-offset/`Z` dipakai apa adanya. Form ERP kini
    selalu mengirim offset +07:00, jadi penafsiran ini hanya menyentuh klien API/integrasi lama.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        s = str(value).strip()
        if not s:
            return None
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=BUSINESS_TZ)
    return dt.astimezone(timezone.utc)


def is_business_date(value) -> bool:
    """L-49: tanggal/waktu bisnis wajib ISO-8601 ('YYYY-MM-DD' atau tanggal-waktu ISO). '31/12/2026',
    '2026-13-01', teks bebas → False. Dipakai validator skema (422) sebelum nilai masuk DB."""
    s = str(value or "").strip()
    if not s:
        return True
    if len(s) == 10:
        try:
            date.fromisoformat(s)
            return True
        except ValueError:
            return False
    return len(s) >= 16 and s[4] == "-" and s[10] in "T " and parse_input_dt(s) is not None


def business_month(value=None) -> str:
    """'YYYY-MM' menurut kalender WIB untuk ISO/datetime (None → bulan ini). Tanggal murni apa adanya."""
    s = str(value or "")
    if value is not None and len(s) == 10:
        return s[:7]
    d = business_date(value)
    return d.strftime("%Y-%m") if d else s[:7]


def month_range_wib(period: str) -> dict:
    """Filter Mongo field ISO-UTC yang jatuh di bulan WIB `YYYY-MM` (pengganti regex "^YYYY-MM" atas
    string UTC — dulu transaksi 1 Des 00.00–06.59 WIB masuk laporan November; audit E-27)."""
    y, m = (int(x) for x in str(period)[:7].split("-"))
    lo = datetime(y, m, 1, tzinfo=BUSINESS_TZ).astimezone(timezone.utc)
    hi = datetime(y + (m == 12), m % 12 + 1, 1, tzinfo=BUSINESS_TZ).astimezone(timezone.utc)
    return {"$gte": lo.isoformat(), "$lt": hi.isoformat()}


def wib_month_expr(expr):
    """Ekspresi agregasi: string ISO → 'YYYY-MM' WIB (data tak terbaca → potongan string lama)."""
    return {"$ifNull": [{"$dateToString": {"format": "%Y-%m", "timezone": "+07:00", "date": {
        "$dateFromString": {"dateString": expr, "onError": None, "onNull": None}}}},
        {"$substrBytes": [expr, 0, 7]}]}


def window_bounds(start, end):
    """SSOT jendela berbasis tanggal (perawatan armada): (mulai, selesai-eksklusif) UTC aware.

    'YYYY-MM-DD' = hari WIB utuh dan tanggal selesai INKLUSIF — perawatan 20–21 Des memblok
    20 Des 00.00 WIB s/d 22 Des 00.00 WIB. Dulu tanggal murni dibaca 00.00 UTC (07.00 WIB) dengan
    interval setengah-terbuka: hari terakhir, subuh hari pertama & perawatan 1 hari tidak memblok
    booking (audit E-18). Nilai tak terbaca → (None, None).
    """
    def one(v, is_end):
        s = str(v or "").strip()
        if len(s) == 10:
            try:
                d = date.fromisoformat(s)
            except ValueError:
                return None
            if is_end:
                d += timedelta(days=1)
            return datetime(d.year, d.month, d.day, tzinfo=BUSINESS_TZ).astimezone(timezone.utc)
        return parse_iso(v) if s else None
    a, b = one(start, False), one(end, True)
    return (a, b) if a and b else (None, None)


def valid_coord(lat, lng) -> bool:
    try:
        return -90.0 <= float(lat) <= 90.0 and -180.0 <= float(lng) <= 180.0
    except (TypeError, ValueError):
        return False


def haversine_km(lat1, lng1, lat2, lng2) -> float:
    """Jarak great-circle (km). Dipakai sebagai fallback estimasi bila OSRM gagal."""
    r = 6371.0
    dlat = radians(float(lat2) - float(lat1))
    dlng = radians(float(lng2) - float(lng1))
    a = sin(dlat / 2) ** 2 + cos(radians(float(lat1))) * cos(radians(float(lat2))) * sin(dlng / 2) ** 2
    return round(2 * r * asin(sqrt(a)), 2)
