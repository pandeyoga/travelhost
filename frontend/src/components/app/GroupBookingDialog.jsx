// GroupBookingDialog — BOOKING MULTI-UNIT satu transaksi (grup GRP-xxxx, services/booking_groups.py).
// Permintaan klien: 1 pelanggan memesan ≥5 unit sekaligus TANPA input satu per satu. Jadwal & rute diisi
// SEKALI, lalu armada dipilih dari matriks ketersediaan (centang). Sopir/harga per unit opsional.
// Kunci idempoten dibuat saat dialog dibuka & dipakai ulang saat kirim ulang → klik ganda = satu grup.
// H-16: waktu dikirim ber-zona WIB (+07:00) — dulu toISOString() memakai zona peramban.
// H-14: mode harga PAKET — satu harga untuk semua unit, dibagi server berbobot tarif (pratinjau /quote).
import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { CheckCircle2, Loader2, Search, Users, XCircle, Wrench } from "lucide-react";
import apiClient from "@/services/apiClient";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { formatCurrency } from "@/utils/formatters";
import DestinationSelect from "@/components/app/DestinationSelect";
import PickupPointSelect from "@/components/app/PickupPointSelect";

const MIN_UNITS = 2;
const MAX_UNITS = 30;
const NO_DRIVER = "__none__";

function toIso(localValue) {
  // datetime-local ("2027-01-05T08:00") = jam operasional WIB → kirim dengan offset eksplisit +07:00.
  if (!localValue || Number.isNaN(new Date(`${localValue}:00+07:00`).getTime())) return "";
  return `${localValue.length === 16 ? `${localValue}:00` : localValue}+07:00`;
}
const newKey = () => (crypto?.randomUUID?.() || `grp-${Date.now()}-${Math.random()}`);

export default function GroupBookingDialog({ open, onOpenChange, onCreated }) {
  const navigate = useNavigate();
  const [opts, setOpts] = useState({ customers: [], drivers: [] });
  const [customerId, setCustomerId] = useState("");
  const [note, setNote] = useState("");
  const [requireDp, setRequireDp] = useState(true);
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [origin, setOrigin] = useState("");
  const [destination, setDestination] = useState("");
  const [matrix, setMatrix] = useState(null); // {vehicles, dp_percent, days}
  const [loadingMatrix, setLoadingMatrix] = useState(false);
  const [filter, setFilter] = useState("");
  const [picked, setPicked] = useState({}); // vehicle_id -> {driver_id, base_price}
  const [saving, setSaving] = useState(false);
  const [idemKey, setIdemKey] = useState("");
  const [pricingMode, setPricingMode] = useState("per_unit");
  const [packageTotal, setPackageTotal] = useState("");
  const [quote, setQuote] = useState(null);

  useEffect(() => {
    if (!open) return;
    setCustomerId(""); setNote(""); setRequireDp(true); setStart(""); setEnd("");
    setOrigin(""); setDestination(""); setMatrix(null); setPicked({}); setFilter("");
    setPricingMode("per_unit"); setPackageTotal(""); setQuote(null);
    setIdemKey(newKey());
    Promise.all([apiClient.get("/customers"), apiClient.get("/drivers")])
      .then(([c, d]) => setOpts({
        customers: Array.isArray(c.data) ? c.data : [],
        drivers: Array.isArray(d.data) ? d.data : [],
      })).catch(() => {});
  }, [open]);

  // Matriks ketersediaan armada utk periode bersama (server: bentrok booking + perawatan + tarif & DP).
  useEffect(() => {
    if (!open) return undefined;
    const s = toIso(start); const e = toIso(end);
    if (!s || !e || new Date(e) <= new Date(s)) { setMatrix(null); return undefined; }
    const timer = setTimeout(() => {
      setLoadingMatrix(true);
      apiClient.post("/booking-groups/availability", { start_datetime: s, end_datetime: e })
        .then(({ data }) => {
          setMatrix(data);
          // Unit yang sudah dicentang tapi kini bentrok → dilepas (jangan diam-diam ikut tersimpan).
          setPicked((cur) => Object.fromEntries(Object.entries(cur)
            .filter(([vid]) => (data.vehicles || []).some((v) => v.vehicle_id === vid && v.available))));
        })
        .catch((err) => { setMatrix(null); toast.error(err?.response?.data?.detail || "Gagal memuat ketersediaan armada"); })
        .finally(() => setLoadingMatrix(false));
    }, 350);
    return () => clearTimeout(timer);
  }, [open, start, end]);

  const vehicles = useMemo(() => matrix?.vehicles || [], [matrix]);
  const shown = useMemo(() => {
    const q = filter.trim().toLowerCase();
    return vehicles.filter((v) => !q || `${v.name} ${v.plate_number} ${v.type}`.toLowerCase().includes(q));
  }, [vehicles, filter]);
  const pickedIds = Object.keys(picked);
  const pickedRows = vehicles.filter((v) => picked[v.vehicle_id]);
  const priceOf = (v) => (Number(picked[v.vehicle_id]?.base_price) > 0 ? Number(picked[v.vehicle_id].base_price) : Number(v.est_price) || 0);
  const dpOf = (v) => {
    const pct = Number(matrix?.dp_percent || 0);
    if (Number(picked[v.vehicle_id]?.base_price) > 0) return Math.round(priceOf(v) * pct / 100);
    return Number(v.est_dp) || 0;
  };
  const grandTotal = pickedRows.reduce((s, v) => s + priceOf(v), 0);
  const dpTotal = pickedRows.reduce((s, v) => s + dpOf(v), 0);
  const unpriced = pickedRows.filter((v) => !(priceOf(v) > 0)).length;

  // Sopir sama di dua unit (periode bersama = pasti beririsan) → server menolak; tandai di form.
  const dupDrivers = useMemo(() => {
    const seen = {}; const dup = new Set();
    Object.entries(picked).forEach(([vid, p]) => {
      if (!p.driver_id) return;
      if (seen[p.driver_id]) { dup.add(vid); dup.add(seen[p.driver_id]); } else seen[p.driver_id] = vid;
    });
    return dup;
  }, [picked]);

  const toggle = (v) => {
    if (!v.available) return;
    setPicked((cur) => {
      const next = { ...cur };
      if (next[v.vehicle_id]) delete next[v.vehicle_id];
      else if (Object.keys(next).length < MAX_UNITS) next[v.vehicle_id] = { driver_id: "", base_price: "" };
      else toast.message(`Maksimal ${MAX_UNITS} unit per transaksi`);
      return next;
    });
  };
  const setPick = (vid, patch) => setPicked((cur) => ({ ...cur, [vid]: { ...cur[vid], ...patch } }));

  const isPackage = pricingMode === "package";
  const canSubmit = customerId && start && end && pickedIds.length >= MIN_UNITS && !dupDrivers.size
    && !unpriced && !saving && (!isPackage || Number(packageTotal) > 0);

  const buildPayload = () => ({
    customer_id: customerId, note, require_dp: Boolean(requireDp), idempotency_key: idemKey,
    pricing_mode: pricingMode, package_total: isPackage ? Number(packageTotal) || 0 : null,
    units: pickedRows.map((v) => ({
      vehicle_id: v.vehicle_id, driver_id: picked[v.vehicle_id]?.driver_id || null,
      origin: origin || "", destination: destination || "",
      start_datetime: toIso(start), end_datetime: toIso(end),
      base_price: Number(picked[v.vehicle_id]?.base_price) || 0,
    })),
  });

  // Mode paket: pembagian per unit dihitung SERVER (berbobot tarif, Σ = harga paket) — FE hanya menampilkan.
  const quoteKey = isPackage && customerId && pickedIds.length >= MIN_UNITS && Number(packageTotal) > 0
    ? JSON.stringify(buildPayload()) : "";
  useEffect(() => {
    if (!quoteKey) { setQuote(null); return undefined; }
    const t = setTimeout(() => {
      apiClient.post("/booking-groups/quote", JSON.parse(quoteKey)).then(({ data }) => setQuote(data))
        .catch((e) => { setQuote(null); toast.error(e?.response?.data?.detail || "Gagal menghitung pembagian paket"); });
    }, 400);
    return () => clearTimeout(t);
  }, [quoteKey]);
  const shareOf = (vid) => (quote?.units || []).find((u) => u.vehicle_id === vid)?.package_share;
  const shownTotal = isPackage ? (Number(packageTotal) || 0) : grandTotal;
  const shownDp = isPackage ? (quote?.dp_total ?? 0) : dpTotal;

  const submit = async () => {
    setSaving(true);
    try {
      const { data } = await apiClient.post("/booking-groups", buildPayload());
      toast.success(`${data.code} dibuat: ${data.bookings.length} unit · Total ${formatCurrency(data.summary.total_amount)}`);
      onOpenChange(false);
      if (onCreated) onCreated(data);
      navigate(`/app/bookings/groups/${data.id}`);
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Gagal membuat booking multi-unit");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-3xl" data-testid="group-booking-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><Users size={18} /> Booking Multi-Unit</DialogTitle>
          <DialogDescription>
            Satu pelanggan, beberapa unit, satu transaksi. Isi jadwal &amp; rute sekali, lalu centang armadanya.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div>
              <label className="mb-1 block text-[12px] font-semibold text-[#6B6B73]">Pelanggan</label>
              <Select value={customerId} onValueChange={setCustomerId}>
                <SelectTrigger data-testid="gb-customer"><SelectValue placeholder="Pilih pelanggan" /></SelectTrigger>
                <SelectContent>{opts.customers.map((c) => <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>)}</SelectContent>
              </Select>
            </div>
            <div className="sm:col-span-2">
              <label className="mb-1 block text-[12px] font-semibold text-[#6B6B73]">Catatan (opsional)</label>
              <Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Rombongan tur / acara kantor …" data-testid="gb-note" />
            </div>
          </div>

          <div className="rounded-xl border border-[#E5E5EA] bg-[#FAFAFC] p-3">
            <div className="mb-2 text-[12px] font-semibold text-[#1C1C1E]">Jadwal &amp; rute bersama (semua unit)</div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-[11px] font-semibold text-[#6B6B73]">Mulai</label>
                <Input type="datetime-local" value={start} onChange={(e) => setStart(e.target.value)} data-testid="gb-start" />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-semibold text-[#6B6B73]">Selesai</label>
                <Input type="datetime-local" value={end} onChange={(e) => setEnd(e.target.value)} data-testid="gb-end" />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-semibold text-[#6B6B73]">Titik jemput</label>
                <PickupPointSelect value={origin} onChange={setOrigin} testId="gb-origin" />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-semibold text-[#6B6B73]">Tujuan</label>
                <DestinationSelect value={destination} onChange={setDestination} testId="gb-destination" />
              </div>
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-3 text-[12.5px] text-[#3a3f4a]" data-testid="gb-pricing">
              <span className="font-semibold text-[#1C1C1E]">Harga:</span>
              {[["per_unit", "Per unit"], ["package", "Paket (satu harga)"]].map(([v, l]) => (
                <label key={v} className="flex cursor-pointer items-center gap-1.5">
                  <input type="radio" name="gb-pricing" checked={pricingMode === v} onChange={() => setPricingMode(v)}
                    className="h-4 w-4 accent-[#007AFF]" data-testid={`gb-pricing-${v}`} /> {l}
                </label>
              ))}
              {isPackage ? (
                <Input type="number" min={0} value={packageTotal} onChange={(e) => setPackageTotal(e.target.value)}
                  placeholder="Total harga paket (Rp)" className="!h-8 w-48 text-[12px]" data-testid="gb-package-total" />
              ) : null}
            </div>
            <label className="mt-2 flex cursor-pointer items-center gap-2 text-[12.5px] text-[#3a3f4a]">
              <input type="checkbox" checked={requireDp} onChange={(e) => setRequireDp(e.target.checked)} className="h-4 w-4 accent-[#007AFF]" data-testid="gb-require-dp" />
              <span><span className="font-semibold text-[#1C1C1E]">Wajib DP</span> — unit dikunci (hold) dan dikonfirmasi serentak setelah DP grup lunas.</span>
            </label>
          </div>

          <div className="rounded-xl border border-[#E5E5EA] bg-white">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E5E5EA] px-3 py-2">
              <div className="text-[13px] font-semibold text-[#1C1C1E]">
                Pilih armada <span className="font-normal text-[#6B6B73]">({pickedIds.length} dipilih · min {MIN_UNITS}, maks {MAX_UNITS})</span>
              </div>
              {matrix ? (
                <div className="relative">
                  <Search size={12} className="absolute left-2 top-1/2 -translate-y-1/2 text-[#8E8E93]" />
                  <Input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Cari armada"
                    className="!h-8 w-44 pl-6 text-[12px]" data-testid="gb-filter" />
                </div>
              ) : null}
            </div>
            {!matrix ? (
              <div className="px-3 py-6 text-center text-[12px] text-[#8E8E93]" data-testid="gb-matrix-empty">
                {loadingMatrix ? <span className="inline-flex items-center gap-1"><Loader2 size={12} className="animate-spin" /> Memeriksa ketersediaan…</span>
                  : "Isi tanggal mulai & selesai untuk melihat armada yang tersedia."}
              </div>
            ) : (
              <div className="max-h-[300px] divide-y divide-[#F0F0F3] overflow-y-auto" data-testid="gb-matrix">
                {shown.map((v) => {
                  const on = Boolean(picked[v.vehicle_id]);
                  return (
                    <div key={v.vehicle_id} className={`px-3 py-2 ${on ? "bg-[#F2F7FF]" : ""}`} data-testid={`gb-veh-${v.vehicle_id}`}>
                      <label className={`flex items-center gap-2 ${v.available ? "cursor-pointer" : "opacity-60"}`}>
                        <input type="checkbox" className="h-4 w-4 accent-[#007AFF]" checked={on} disabled={!v.available}
                          onChange={() => toggle(v)} data-testid={`gb-pick-${v.vehicle_id}`} />
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-[13px] font-semibold text-[#1C1C1E]">{v.name}</span>
                          <span className="block truncate text-[11px] text-[#8E8E93]">
                            {v.plate_number || "—"}{v.capacity ? ` · ${v.capacity} kursi` : ""}{v.ownership === "partner" ? " · mitra" : ""}
                          </span>
                        </span>
                        <span className="shrink-0 text-right text-[12px]">
                          {v.available ? (
                            <span className="inline-flex items-center gap-1 text-[#126E2C]"><CheckCircle2 size={12} /> {formatCurrency(v.est_price)}</span>
                          ) : v.maintenance.length ? (
                            <span className="inline-flex items-center gap-1 text-[#8C4A00]" title={v.maintenance.join(", ")}><Wrench size={12} /> Perawatan</span>
                          ) : (
                            <span className="inline-flex items-center gap-1 text-[#A8221A]" title={v.conflicts.join(", ")}><XCircle size={12} /> Bentrok {v.conflicts[0] || ""}</span>
                          )}
                        </span>
                      </label>
                      {on ? (
                        <div className="mt-2 grid grid-cols-1 gap-2 pl-6 sm:grid-cols-2">
                          <Select value={picked[v.vehicle_id].driver_id || NO_DRIVER}
                            onValueChange={(d) => setPick(v.vehicle_id, { driver_id: d === NO_DRIVER ? "" : d })}>
                            <SelectTrigger className={`!h-8 text-[12px] ${dupDrivers.has(v.vehicle_id) ? "!border-[#D93025]" : ""}`} data-testid={`gb-drv-${v.vehicle_id}`}>
                              <SelectValue placeholder="Sopir (opsional)" />
                            </SelectTrigger>
                            <SelectContent>
                              <SelectItem value={NO_DRIVER}>Sopir menyusul</SelectItem>
                              {opts.drivers.map((d) => <SelectItem key={d.id} value={d.id}>{d.name}</SelectItem>)}
                            </SelectContent>
                          </Select>
                          <Input type="number" min={0} className="!h-8 text-[12px]" value={picked[v.vehicle_id].base_price}
                            onChange={(e) => setPick(v.vehicle_id, { base_price: e.target.value })}
                            placeholder={isPackage ? `Bobot/harga acuan (kosong = tarif ${formatCurrency(v.est_price)})`
                              : `Harga (kosong = tarif ${formatCurrency(v.est_price)})`} data-testid={`gb-price-${v.vehicle_id}`} />
                          {isPackage && shareOf(v.vehicle_id) != null ? (
                            <p className="text-[11px] text-[#0A5BD3] sm:col-span-2" data-testid={`gb-share-${v.vehicle_id}`}>
                              Porsi paket: {formatCurrency(shareOf(v.vehicle_id))}
                            </p>
                          ) : null}
                          {dupDrivers.has(v.vehicle_id) ? <p className="text-[11px] text-[#A8221A] sm:col-span-2">Sopir ini dipilih di unit lain pada jadwal yang sama.</p> : null}
                        </div>
                      ) : null}
                    </div>
                  );
                })}
                {!shown.length ? <div className="px-3 py-4 text-center text-[12px] text-[#8E8E93]">Tidak ada armada cocok.</div> : null}
              </div>
            )}
          </div>

          <div className="grid grid-cols-1 gap-2 rounded-lg bg-[#F7F8FA] px-3 py-2 sm:grid-cols-2" data-testid="gb-summary">
            <div className="flex items-center justify-between gap-2 sm:block">
              <span className="text-[12px] text-[#6B6B73]">Total {pickedIds.length} unit{matrix ? ` · ${matrix.days} hari` : ""}</span>
              <span className="block text-[15px] font-bold tabular-nums text-[#1C1C1E]" data-testid="gb-grand-total">{formatCurrency(shownTotal)}</span>
            </div>
            {requireDp ? (
              <div className="flex items-center justify-between gap-2 sm:block sm:text-right">
                <span className="text-[12px] text-[#6B6B73]">DP grup ({matrix?.dp_percent ?? "—"}% per unit)</span>
                <span className="block text-[15px] font-bold tabular-nums text-[#0A5BD3]" data-testid="gb-dp-total">{formatCurrency(shownDp)}</span>
              </div>
            ) : null}
            <p className="text-[11px] text-[#8E8E93] sm:col-span-2">
              {isPackage ? "Paket dibagi ke unit berbobot tarif (Σ porsi = harga paket); angka final dari server." :
                "Angka final dihitung server saat disimpan (tarif, add-on, pembulatan DP)."} Jadwal dibaca sebagai WIB.
            </p>
          </div>
        </div>

        <DialogFooter className="mt-2">
          <button className="secondary-button" onClick={() => onOpenChange(false)} data-testid="gb-cancel">Batal</button>
          <button className="primary-button" disabled={!canSubmit} onClick={submit} data-testid="gb-submit">
            {saving ? <Loader2 size={14} className="animate-spin" /> : null} Simpan {pickedIds.length || ""} Unit
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
