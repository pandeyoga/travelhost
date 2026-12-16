// formatters.js — format angka/tanggal gaya id-ID (dipakai dengan class tabular-nums).
// Tanggal/jam SELALU ditampilkan dalam zona bisnis WIB (L-50) — sama dengan cara form menafsirkan
// jam yang diketik (lib/wibTime), apa pun zona browser-nya.
import { BUSINESS_TZ } from "@/lib/wibTime";

export function formatCurrency(value) {
  const n = Number(value || 0);
  return new Intl.NumberFormat("id-ID", {
    style: "currency",
    currency: "IDR",
    maximumFractionDigits: 0,
  }).format(n);
}

export function formatQty(value) {
  const n = Number(value || 0);
  return new Intl.NumberFormat("id-ID").format(n);
}

// Tanggal-waktu TANPA zona ("2026-12-20T05:00", isian form) = jam dinding WIB — sama dgn backend
// (services/geo.parse_input_dt); dulu ditafsirkan zona perangkat.
const NAIVE_DT = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/;
function toDate(value) {
  return new Date(typeof value === "string" && NAIVE_DT.test(value) ? `${value}+07:00` : value);
}

export function formatDate(value) {
  if (!value) return "-";
  const d = toDate(value);
  if (Number.isNaN(d.getTime())) return "-";
  return d.toLocaleDateString("id-ID", { day: "2-digit", month: "short", year: "numeric", timeZone: BUSINESS_TZ });
}

export function formatDateTime(value) {
  if (!value) return "-";
  const d = toDate(value);
  if (Number.isNaN(d.getTime())) return "-";
  return d.toLocaleString("id-ID", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: BUSINESS_TZ,
  });
}

export function initials(name) {
  if (!name) return "?";
  return name
    .split(" ")
    .slice(0, 2)
    .map((p) => p[0])
    .join("")
    .toUpperCase();
}
