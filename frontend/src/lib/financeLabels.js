// financeLabels.js — label & helper Keuangan yang dipakai BERSAMA halaman Keuangan & Laporan.
// Dulu `CAT_LABEL` + `lastMonths` disalin persis di Finance.jsx & Reports.jsx dan keduanya lupa
// `sewa_mitra` (biaya sewa unit mitra dari settlement sub-charter) → laporan menampilkan kunci mentah.
// Sinkron backend services/finance.EXPENSE_CATEGORIES (dijaga tests/test_fix_keuangan3.py).
export const CAT_LABEL = {
  bbm: "BBM / Solar", tol: "Tol & Parkir", uang_jalan: "Uang Jalan", gaji_driver: "Gaji/Fee Sopir",
  sewa_mitra: "Sewa Unit Mitra", gaji_staf: "Gaji Staf", sewa_kantor: "Sewa Kantor",
  listrik_internet: "Listrik & Internet", iklan: "Iklan & Promosi", pajak: "Pajak & Perizinan", other: "Lainnya",
};
// Biaya dari modul lain yang ikut tampil di rincian laba-rugi.
export const COST_LABEL = { ...CAT_LABEL, perawatan: "Perawatan Armada", piutang_dihapus: "Piutang Dihapus" };
// Kategori yang dicatat manual (gaji sopir & sewa mitra dibuat otomatis oleh modul Payroll/Sub-charter).
export const MANUAL_CATEGORIES = ["bbm", "tol", "uang_jalan", "gaji_staf", "sewa_kantor", "listrik_internet", "iklan", "pajak", "other"];

/** Aturan pendapatan (backend services/revenue.BASES). */
export const BASIS = [["settled", "Saat lunas"], ["cash", "Uang diterima"], ["accrual", "Perjalanan selesai"]];
export const BASIS_LABEL = Object.fromEntries(BASIS);
export const KIND_LABEL = {
  lunas: "Lunas", tambahan: "Biaya tambahan", koreksi: "Koreksi", denda: "Denda batal", hapus_buku: "Piutang dihapus",
  selesai: "Perjalanan selesai", dp: "DP", settlement: "Pelunasan", full: "Pembayaran penuh", refund: "Refund",
  reversal: "Pembalik", penalty: "Denda",
};

/** Tanggal hari ini (WIB) YYYY-MM-DD — batas atas & isi awal kolom tanggal transfer/biaya. */
export const todayWib = () => new Date(Date.now() + 7 * 3600e3).toISOString().slice(0, 10);
/** ISO tersimpan → YYYY-MM-DD WIB untuk <input type="date">. */
export const toWibDate = (iso) => (iso ? new Date(new Date(iso).getTime() + 7 * 3600e3).toISOString().slice(0, 10) : "");

/** [[YYYY-MM, "Oktober 2026"], …] untuk n bulan terakhir (bulan berjalan WIB lebih dulu). */
export function lastMonths(n = 6) {
  const [y, m] = todayWib().split("-").map(Number);
  return Array.from({ length: n }, (_, i) => {
    const dt = new Date(y, m - 1 - i, 1);
    return [`${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}`,
      dt.toLocaleDateString("id-ID", { month: "long", year: "numeric" })];
  });
}
