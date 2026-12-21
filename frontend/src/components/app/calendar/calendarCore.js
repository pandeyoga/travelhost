// calendarCore.js — konstanta + helper MURNI untuk Kalender Keberangkatan.
// Dipakai bersama oleh grid bulan, timeline minggu, day-list, panel detail, dan
// panel "Perlu Perhatian". Tidak ada dependensi React di sini (mudah diuji).
import { BOOKING_STATUS } from "@/lib/statusLabels";
import { calendarDateOf, shiftDate, toInstant, wibClock, wibDate, wibDayStartMs, wibHours } from "@/lib/wibTime";

// Label & warna status booking = SSOT lib/statusLabels (dipakai juga Booking, Dispatch, publik).
export const STATUS_TONE = Object.fromEntries(Object.entries(BOOKING_STATUS).map(([k, v]) => [k, v.tone]));
export const TONE_DOT = { success: "#34C759", info: "#007AFF", warning: "#FF9500", danger: "#FF3B30", neutral: "#8E8E93" };
export const STATUS_SHORT = Object.fromEntries(Object.entries(BOOKING_STATUS).map(([k, v]) => [k, v.short]));
export const STATUS_SHORT_EN = Object.fromEntries(Object.entries(BOOKING_STATUS).map(([k, v]) => [k, v.en]));
export const statusLabel = (s, lang = "id") => (lang === "en" ? STATUS_SHORT_EN : STATUS_SHORT)[s] || s || "-";
export const STATUS_LEGEND = [
  { tone: "info", label: "Terkonfirmasi" },
  { tone: "warning", label: "Menunggu ACC / DP · Berjalan" },
  { tone: "success", label: "Selesai" },
  { tone: "danger", label: "Dibatalkan" },
];
export const VEHICLE_PALETTE = ["#007AFF", "#34C759", "#FF9500", "#AF52DE", "#FF2D55", "#00C7BE", "#FFCC00", "#5856D6", "#FF6482", "#30B0C7"];
export const WEEKDAYS = ["Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min"];
export const MONTHS = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember"];
export const MONTHS_SHORT = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"];
export const STATUS_FILTERS = [
  { v: "all", l: "Semua status" },
  ...Array.from(["pending", "hold", "confirmed", "ongoing", "completed", "cancelled"], (v) => ({ v, l: BOOKING_STATUS[v].short })),
];
export const ACTIVE = ["hold", "confirmed", "ongoing"];
// Share-link jadwal: status yang boleh dibagikan + default (sinkron backend
// services/schedule_share.SHAREABLE_STATUSES / DEFAULT_STATUSES).
export const SHARE_STATUSES = ["pending", "hold", "confirmed", "ongoing", "completed", "cancelled"];
export const SHARE_DEFAULT_STATUSES = ["hold", "confirmed", "ongoing", "completed"];
export const HOUR_PX = 46;

// Label tipe armada: SSOT lib/vehicleTypes (sinkron backend services/pricing.VEHICLE_TYPE_LABELS).
export { VEHICLE_TYPE_LABEL, vtypeLabel } from "@/lib/vehicleTypes";

// --- Lapisan risiko ("Perlu Perhatian") -------------------------------------
// Sumber kebenaran ada di backend (services/attention.py). Di sini hanya gaya visual.
export const RISK_STYLE = {
  vehicle_conflict: { label: "Bentrok armada", fg: "#A8221A", bg: "#FFECE9", border: "#FFC4BD" },
  driver_conflict: { label: "Bentrok sopir", fg: "#A8221A", bg: "#FFECE9", border: "#FFC4BD" },
  maintenance_conflict: { label: "Tabrakan perawatan", fg: "#6B219A", bg: "#F6ECFD", border: "#E0C8F7" },
  hold_expired: { label: "Hold DP kedaluwarsa", fg: "#A8221A", bg: "#FFECE9", border: "#FFC4BD" },
  no_driver: { label: "Belum ada sopir", fg: "#8C4A00", bg: "#FFF4E5", border: "#FFDDAD" },
  hold_expiring: { label: "Tenggat DP mendekat", fg: "#8C4A00", bg: "#FFF4E5", border: "#FFDDAD" },
  pending_request: { label: "Permintaan menunggu", fg: "#0058CC", bg: "#EAF2FF", border: "#C7DCFF" },
  unpaid_soon: { label: "Belum dibayar", fg: "#8C4A00", bg: "#FFF4E5", border: "#FFDDAD" },
};
export const SEVERITY_STYLE = {
  high: { ring: "#FF3B30", fg: "#A8221A", bg: "#FFF3F1", border: "#FFD1CC", label: "Mendesak" },
  medium: { ring: "#FF9500", fg: "#8C4A00", bg: "#FFF8EC", border: "#FFE3B8", label: "Pantau" },
  low: { ring: "#8E8E93", fg: "#3C3C43", bg: "#F5F5F7", border: "#E5E5EA", label: "Info" },
};
export const riskLabel = (type) => (RISK_STYLE[type] || {}).label || type;
export const riskStyleOf = (type) => RISK_STYLE[type] || RISK_STYLE.no_driver;
export const severityStyleOf = (sev) => SEVERITY_STYLE[sev] || SEVERITY_STYLE.low;
export const CONFLICT_TYPES = ["vehicle_conflict", "driver_conflict", "maintenance_conflict"];

// --- Helper tanggal ---------------------------------------------------------
// Dua jenis nilai tanggal (L-50 lanjutan): (1) TANGGAL KALENDER sel grid/minggu = Date lokal yang hanya
// dibaca tahun/bulan/tanggalnya (`dayKey`, `buildGrid`); (2) INSTAN jadwal booking (ISO) yang SELALU
// dipetakan ke hari & jam WIB (`dayKeyOfIso`, `timeOfIso`, `spanDayKeys`) — apa pun zona perangkatnya.
export const pad = (n) => String(n).padStart(2, "0");
export const ymOf = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}`;
export const dayKey = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
export const dayKeyOfIso = (iso) => { const d = toInstant(iso); return Number.isNaN(d.getTime()) ? null : wibDate(d); };
export const timeOfIso = (iso) => wibClock(iso);
export const hourOfIso = (iso) => wibHours(iso);
export const dateOfKey = (dk) => calendarDateOf(dk);
export const dayStartMs = (dk) => wibDayStartMs(dk);
export const startOfDay = (d) => { const x = new Date(d); x.setHours(0, 0, 0, 0); return x; };
export const startOfWeek = (d) => { const x = startOfDay(d); const off = (x.getDay() + 6) % 7; x.setDate(x.getDate() - off); return x; };

// Booking batal TIDAK memakai unit: tidak dihitung "unit terpakai", tidak dibentang ke hari-hari
// berikutnya (hanya penanda redup di tanggal berangkat), dan baru ikut hitungan bila saringan status
// = Dibatalkan. Dulu unit batal grup tetap tergambar & terhitung di setiap hari rentangnya.
export const usesUnit = (e) => Boolean(e) && e.status !== "cancelled";

// --- Rentang multi-hari ------------------------------------------------------
// Booking 20–23 Des tampil di SETIAP tanggal pemakaian (dulu hanya tanggal berangkat). Selesai tepat
// 00.00 WIB tidak menghitung hari itu. Dibatasi MAX_SPAN_DAYS agar data rusak tak membanjiri kalender.
export const MAX_SPAN_DAYS = 62;
export function spanDayKeys(startIso, endIso) {
  const s = toInstant(startIso);
  if (Number.isNaN(s.getTime())) return [];
  let e = toInstant(endIso);
  if (Number.isNaN(e.getTime()) || e <= s) e = s;
  else if (wibHours(e) * 3600 < 1) e = new Date(e.getTime() - 1); // tepat 00.00 WIB → hari sebelumnya
  const out = [];
  let cur = wibDate(s);
  const last = wibDate(e);
  while (cur <= last && out.length < MAX_SPAN_DAYS) { out.push(cur); cur = shiftDate(cur, 1); }
  return out;
}

// Posisi hari dalam rentang: single (1 hari) | start (berangkat) | middle (sedang jalan) | end (kembali).
const SEG_ORDER = { single: 0, start: 0, middle: 1, end: 2 };
export function bucketByDay(events) {
  const m = {};
  events.forEach((e) => {
    // Batal: satu penanda di tanggal berangkat saja (unit tidak terpakai di hari-hari berikutnya).
    const keys = usesUnit(e) ? spanDayKeys(e.start_datetime, e.end_datetime) : spanDayKeys(e.start_datetime, e.start_datetime);
    keys.forEach((k, i) => {
      const pos = keys.length === 1 ? "single" : i === 0 ? "start" : i === keys.length - 1 ? "end" : "middle";
      (m[k] = m[k] || []).push({ ...e, _seg: { pos, day: i + 1, days: keys.length } });
    });
  });
  // Batal di urutan terakhir (redup) — tiga chip teratas sel = unit yang benar-benar jalan.
  Object.values(m).forEach((list) => list.sort((a, b) => (Number(!usesUnit(a)) - Number(!usesUnit(b)))
    || (SEG_ORDER[a._seg.pos] - SEG_ORDER[b._seg.pos])
    || (a.start_datetime || "").localeCompare(b.start_datetime || "")));
  return m;
}
export const isDeparture = (e) => !e._seg || e._seg.pos === "single" || e._seg.pos === "start";
// Teks pendek di depan nama pada chip kalender.
export function segPrefix(e, lang = "id") {
  const seg = e._seg || { pos: "single" };
  if (seg.pos === "middle") return `${lang === "en" ? "D" : "H"}${seg.day}/${seg.days}`;
  if (seg.pos === "end") return `${lang === "en" ? "to" : "s/d"} ${timeOfIso(e.end_datetime)}`;
  return timeOfIso(e.start_datetime);
}
export function segTitle(e) {
  const seg = e._seg || { pos: "single" };
  if (!usesUnit(e)) return "Dibatalkan · unit tidak terpakai";
  if (seg.pos === "single") return "Berangkat";
  if (seg.pos === "start") return `Berangkat · hari 1 dari ${seg.days}`;
  if (seg.pos === "end") return `Kembali · hari ${seg.day} dari ${seg.days}`;
  return `Sedang berjalan · hari ${seg.day} dari ${seg.days}`;
}
// Booking yang memakai unit di rentang instan [startMs, endExclMs) — untuk hitungan di header.
// Batas rentang = 00.00 WIB (`dayStartMs`), bukan tengah malam zona perangkat.
export const overlapsRange = (e, startMs, endExclMs) => {
  const s = toInstant(e.start_datetime).getTime();
  const en = usesUnit(e) ? toInstant(e.end_datetime).getTime() : NaN;  // batal = titik di jam berangkat
  if (Number.isNaN(s)) return false;
  return s < endExclMs && Math.max(Number.isNaN(en) ? s : en, s + 1) > startMs;
};

export function buildGrid(viewDate) {
  const first = new Date(viewDate.getFullYear(), viewDate.getMonth(), 1);
  const offset = (first.getDay() + 6) % 7;
  const start = new Date(first);
  start.setDate(first.getDate() - offset);
  return Array.from({ length: 42 }, (_, i) => { const d = new Date(start); d.setDate(start.getDate() + i); return d; });
}

// Susun event dalam satu hari ke lajur (lane) agar jadwal beririsan tampak berdampingan.
export function packLanes(segs) {
  const sorted = [...segs].sort((a, b) => a.startH - b.startH || a.endH - b.endH);
  const laneEnds = [];
  sorted.forEach((s) => {
    let lane = laneEnds.findIndex((end) => s.startH >= end - 0.001);
    if (lane === -1) { lane = laneEnds.length; laneEnds.push(s.endH); } else { laneEnds[lane] = s.endH; }
    s.lane = lane;
  });
  const laneCount = Math.max(laneEnds.length, 1);
  sorted.forEach((s) => { s.laneCount = laneCount; });
  return sorted;
}

export function weekLabelOf(days) {
  if (!days || !days.length) return "";
  const a = days[0]; const b = days[days.length - 1];
  return `${a.getDate()} ${MONTHS_SHORT[a.getMonth()]} – ${b.getDate()} ${MONTHS_SHORT[b.getMonth()]} ${b.getFullYear()}`;
}
