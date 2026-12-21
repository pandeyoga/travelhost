// wibTime.js — SATU zona bisnis untuk form & "hari ini" operasional (audit L-48/L-50, 2026-12-16).
// Jam yang diketik ops/pelanggan = jam dinding WIB (operasional Jawa–Bali), APA PUN zona browser-nya.
// Dulu form memakai zona browser (`new Date(v).toISOString()`) dan tombol "Hari Ini" memakai tanggal
// UTC — jemputan subuh tampil di hari yang salah & laptop ber-zona lain menggeser jam 1–7 jam.
// Backend menafsirkan waktu tanpa zona sebagai WIB juga (services/geo.parse_input_dt); form tetap
// mengirim offset +07:00 secara eksplisit.

export const BUSINESS_TZ = "Asia/Jakarta";
const OFFSET = "+07:00";
const OFFSET_MS = 7 * 3600 * 1000;

// "2026-12-20T05:00" (input datetime-local, jam WIB) → "2026-12-20T05:00:00+07:00".
export function wibInputToIso(localValue) {
  if (!localValue) return "";
  const v = String(localValue).trim();
  const m = v.match(/^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(:\d{2})?$/);
  if (!m) return "";
  const iso = `${m[1]}T${m[2]}${m[3] || ":00"}${OFFSET}`;
  return Number.isNaN(new Date(iso).getTime()) ? "" : iso;
}

// ISO (UTC/offset apa pun) → "YYYY-MM-DDTHH:mm" jam dinding WIB untuk <input type="datetime-local">.
export function isoToWibInput(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return new Date(d.getTime() + OFFSET_MS).toISOString().slice(0, 16);
}

// Tanggal WIB "YYYY-MM-DD" dari ISO/Date (tanpa argumen = sekarang).
export function wibDate(value) {
  const d = value === undefined ? new Date() : new Date(value);
  if (Number.isNaN(d.getTime())) return "";
  return new Date(d.getTime() + OFFSET_MS).toISOString().slice(0, 10);
}

// "YYYY-MM-DD" + n hari (aritmetika kalender murni, tanpa zona).
export function shiftDate(ymd, days) {
  const d = new Date(`${ymd}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return ymd;
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

// Hari ini (WIB) + offset hari.
export function wibToday(offset = 0) {
  return shiftDate(wibDate(), offset);
}

// --- Kalender (L-50 lanjutan, 2026-12-20) -------------------------------------------------------
// Kalender Keberangkatan & jadwal publik dulu mengelompokkan hari & menulis jam dengan zona PERANGKAT:
// di laptop ber-zona UTC/WITA booking 24 Des 14.00 → 26 Des 04.00 WIB hilang dari 26 Des dan jamnya
// bergeser. Semua kunci hari "YYYY-MM-DD" & label jam di kalender kini WIB lewat helper di bawah.
const DAY_MS = 86400000;
// Waktu tanpa zona ("2026-12-20T05:00") = jam dinding WIB (sama dgn utils/formatters & backend).
const NAIVE_DT = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/;

// ISO/Date → Date (instan). Tidak valid → Date NaN.
export function toInstant(value) {
  if (value instanceof Date) return new Date(value.getTime());
  if (value === null || value === undefined || value === "") return new Date(NaN);
  return new Date(typeof value === "string" && NAIVE_DT.test(value) ? `${value}+07:00` : value);
}

// Jam dinding WIB "HH.mm" (gaya id-ID) dari ISO; "" bila tidak valid.
export function wibClock(value) {
  const d = toInstant(value);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit", timeZone: BUSINESS_TZ });
}

// Jam WIB pecahan (0–<24) dari ISO, mis. 14.5 = 14.30 WIB; NaN bila tidak valid.
export function wibHours(value) {
  const t = toInstant(value).getTime();
  if (Number.isNaN(t)) return NaN;
  return (((t + OFFSET_MS) % DAY_MS) + DAY_MS) % DAY_MS / 3600000;
}

// Instan (ms) pukul 00.00 WIB pada tanggal "YYYY-MM-DD".
export function wibDayStartMs(ymd) {
  return new Date(`${ymd}T00:00:00${OFFSET}`).getTime();
}

// "YYYY-MM-DD" → Date LOKAL pada tanggal kalender itu (untuk grid/label bulan — bukan instan waktu).
export function calendarDateOf(ymd) {
  const [y, m, d] = String(ymd || "").split("-").map(Number);
  return y && m && d ? new Date(y, m - 1, d) : new Date(NaN);
}
