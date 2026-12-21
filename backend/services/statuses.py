"""services/statuses.py — KAMUS STATUS & ENUM (SSOT backend) — L-64 / R1-11 / R2-17.

Dulu himpunan status booking ditulis ulang ±15 kali (8 backend, 7 frontend) dengan isi berbeda:
laporan "booking per status" memakai `("draft", "confirmed", …)` sehingga `pending`/`hold` hilang
dari breakdown, sementara `draft` (tak pernah ditulis siapa pun) tampil sebagai baris nol abadi.
Modul ini satu-satunya sumber himpunan status yang dipakai laporan, pagar ketersediaan, tautan
jadwal, ekspor kalender, dsb. Pasangan frontend-nya: `frontend/src/lib/statusLabels.js` (label &
warna) — keduanya dijaga tes `test_fix_master.py::test_status_dictionary_is_single_source`.

Aturan: nilai di luar kamus DITOLAK (400) di tepi API (`must_be_choice`), bukan dikoersi diam-diam.
"""

# --- Booking ---------------------------------------------------------------------------------
# Urutan = urutan siklus hidup (dipakai laporan). `draft` sengaja TIDAK ada: tak pernah ditulis.
BOOKING_STATUSES = ("pending", "hold", "confirmed", "ongoing", "completed", "cancelled")
BOOKING_STATUS_LABEL = {
    "pending": "Menunggu Persetujuan", "hold": "Menunggu DP", "confirmed": "Terkonfirmasi",
    "ongoing": "Berjalan", "completed": "Selesai", "cancelled": "Dibatalkan",
}
# Mereservasi armada/sopir (anti double-booking, INV-4).
BOOKING_ACTIVE = ("hold", "confirmed", "ongoing")
# Masih "hidup" (belum final) — dipakai pagar hapus master (sopir/armada/pelanggan).
BOOKING_OPEN = ("pending", "hold", "confirmed", "ongoing")
BOOKING_CLOSED = ("completed", "cancelled")
# Pendapatan diakui/terikat (konversi iklan, RFM).
BOOKING_REVENUE = ("confirmed", "ongoing", "completed")

# --- Pembayaran booking (turunan services.finance.derive_payment_status) -----------------------
# `selesai` dihapus: tak pernah ditulis (RC-02) — hanya ada di registri lama.
PAYMENT_STATUSES = ("belum_bayar", "dp", "lunas")
PAYMENT_STATUS_LABEL = {"belum_bayar": "Belum Bayar", "dp": "DP", "lunas": "Lunas"}

# --- Trip --------------------------------------------------------------------------------------
TRIP_STATUSES = ("standby", "to_pickup", "on_trip", "completed", "cancelled")

# --- Lead (CRM) --------------------------------------------------------------------------------
LEAD_STAGES = ("new", "contacted", "quoted", "negotiation", "won", "lost")


# --- Kunci TRANSAKSI (L-65 / C-11) --------------------------------------------------------------
# Satu rombongan (grup GRP-xxxx, N unit) = SATU transaksi untuk metrik "jumlah pesanan", RFM,
# konversi iklan & rata-rata nilai pesanan. Metrik UTILISASI armada tetap per unit (dokumen).
def txn_key(booking: dict) -> str:
    gid = (booking or {}).get("group_id")
    return gid if isinstance(gid, str) and gid else (booking or {}).get("id")


# Ekspresi agregasi Mongo yang setara `txn_key`.
TXN_KEY_EXPR = {"$cond": [{"$gt": ["$group_id", ""]}, "$group_id", "$id"]}
