// bookingRules.js — aturan tampilan aksi booking di ERP (Booking, Kalender, panel pesanan web).
// Cermin aturan backend (routers/booking_lifecycle.py, bookings.cancel/reschedule) supaya tombol
// yang PASTI ditolak server tidak ditawarkan. Server tetap otoritatif: pesan `detail`-nya selalu
// ditampilkan apa adanya bila aturan di sini tertinggal (mis. aturan baru di server).

// Sumber pesanan dari situs publik: wizard pesan online (`web_booking`) & permintaan khusus
// (`public`, formulir /booking/permintaan). Dulu hanya `web_booking` yang dianggap online, jadi
// permintaan khusus tampil "Manual" dan tidak masuk panel "Pesanan Website Masuk".
export const WEB_SOURCES = ["web_booking", "public", "website"];
export const isWebSource = (source) => WEB_SOURCES.includes(source);

export const COMPLETABLE = ["confirmed", "ongoing"];
export const EDITABLE = ["hold", "confirmed", "ongoing"];
export const REJECTABLE = ["pending", "hold"];

const startMs = (b) => {
  const t = new Date(b?.start_datetime || "").getTime();
  return Number.isNaN(t) ? null : t;
};

// Selesai: hanya terkonfirmasi/berjalan yang jadwal mulainya sudah lewat (server: 400 selain itu).
export const canComplete = (b, now = Date.now()) => {
  if (!b || !COMPLETABLE.includes(b.status)) return false;
  const s = startMs(b);
  return s !== null && s <= now;
};

// Anak grup GRP-xxxx yang uang/batal/jadwal ulangnya dikelola di LEVEL GRUP (cermin backend
// services/booking_groups.is_group_finance): punya group_code dan mode keuangan bukan rombongan lama
// (`per_unit_legacy`). Jalur per-unit (bayar/jadwal ulang/batal) untuk unit ini dijawab 409 server →
// tombolnya disembunyikan dan diganti tautan "Kelola di grup". Ubah (sopir/rute/catatan) tetap per unit.
export const GROUP_LEGACY_MODE = "per_unit_legacy";
export const isGroupManaged = (b) => Boolean(b?.group_code) && (b.group_finance_mode || "group") !== GROUP_LEGACY_MODE;
export const groupPath = (b) => (b?.group_id ? `/app/bookings/groups/${b.group_id}` : "");

// Anak booking multi-unit (group_code) dibayar di level GRUP (alokasi DP-dulu + konfirmasi serentak).
// Rombongan lama (`per_unit_legacy`) tetap dibayar per unit — server menerimanya (routers/payments.py) dan
// halaman grupnya mengarahkan ke sini; dulu tombol Bayar ikut tersembunyi (jalan buntu).
export const canPay = (b) => Boolean(b) && !isGroupManaged(b)
  && !["cancelled", "pending"].includes(b.status) && b.payment_status !== "lunas"; // L-26: `selesai` lama bukan berarti lunas

export const canSendInvoiceWa = (b) => Boolean(b?.has_invoice);

// DP yang masih kurang: status hold (DP wajib) atau DP tercatat tapi belum tertutup.
export function dpShortfall(b) {
  const dp = Number(b?.dp_amount || 0);
  const paid = Number(b?.paid_amount || 0);
  if (dp <= 0 || paid >= dp) return 0;
  return dp - paid;
}
