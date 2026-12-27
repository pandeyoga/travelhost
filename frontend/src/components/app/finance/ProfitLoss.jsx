// ProfitLoss — tab Laba-Rugi: ringkasan bulan, jembatan DP ditahan, biaya per kategori, per unit, dan rincian
// booking di balik angkanya. Aturan pendapatan (`basis`) dipilih di kepala halaman Keuangan.
import { useCallback, useEffect, useState } from "react";
import { ArrowLeftRight, ListTree, Percent, PieChart as PieIcon, TrendingUp, Truck, Wrench } from "lucide-react";
import apiClient from "@/services/apiClient";
import { LoadingState, EmptyState, ErrorState } from "@/components/shared/DataStates";
import { COST_LABEL, KIND_LABEL } from "@/lib/financeLabels";
import { formatCurrency, formatDate } from "@/utils/formatters";

const REVENUE_LABEL = {
  settled: "Pendapatan (booking lunas)", cash: "Pendapatan (uang diterima)", accrual: "Pendapatan (perjalanan selesai)",
};

function Head({ icon: Icon, color, title, children }) {
  return (
    <div className={`section-head ${children ? "flex-wrap gap-2" : ""}`}>
      <div className="flex shrink-0 items-center gap-2"><Icon size={16} style={{ color }} /><h2>{title}</h2></div>
      {children}
    </div>
  );
}

export default function ProfitLoss({ period, basis }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const load = useCallback(() => {
    if (!basis) return;
    setLoading(true);
    apiClient.get("/finance/pl-full", { params: { period, basis } })
      .then((r) => { setData(r.data); setError(null); })
      .catch(() => setError("Gagal memuat laba-rugi"))
      .finally(() => setLoading(false));
  }, [period, basis]);
  useEffect(() => { load(); }, [load]);

  if (loading) return <LoadingState rows={3} testId="pl-loading" />;
  if (error) return <ErrorState message={error} onRetry={load} />;
  if (!data) return <EmptyState title="Belum ada data" description="Laba-rugi belum tersedia untuk periode ini." testId="pl-empty" />;

  const accrual = data.basis === "accrual";
  const positive = (data.profit || 0) >= 0;
  const lines = [
    ...(accrual ? [
      ["Pendapatan diakui (perjalanan selesai)", data.revenue_breakdown?.services, "#0058CC"],
      ["Pendapatan denda pembatalan", data.revenue_breakdown?.cancellation_fees, "#0058CC"],
    ] : [[REVENUE_LABEL[data.basis], data.revenue, "#0058CC"]]),
    ["Biaya Operasional", data.operational_expenses, "#FF3B30"],
    ["Biaya Perawatan", data.maintenance_cost, "#FF9500"],
    ...(accrual ? [["Piutang dihapuskan", data.written_off, "#C0271E"]] : []),
    ["Total Biaya", data.total_cost, "#C0271E"],
  ];

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2" data-testid="pl-panel">
      <section className="section-card">
        <Head icon={TrendingUp} color="#34C759" title="Ringkasan Laba-Rugi" />
        <div className="section-body space-y-3">
          <p className={`rounded-[10px] px-3 py-2 text-[11.5px] ${accrual ? "bg-[#FFF4E5] text-[#8C4A00]" : "bg-[#F5F6F8] text-[#6B6B73]"}`} data-testid="pl-basis-note">{data.basis_note}</p>
          {lines.map(([l, v, c]) => (
            <div key={l} className="flex items-center justify-between gap-3 rounded-[10px] border border-[#F2F2F5] px-3 py-2.5">
              <span className="text-[13px] text-[#3C3C43]">{l}</span>
              <span className="text-[14px] font-bold tabular-nums" style={{ color: c }}>{formatCurrency(v || 0)}</span>
            </div>
          ))}
          <div className="flex items-center justify-between rounded-[10px] px-3 py-3" style={{ background: positive ? "rgba(52,199,89,0.10)" : "rgba(255,59,48,0.10)" }}>
            <span className="text-[13px] font-semibold" style={{ color: positive ? "#126E2C" : "#A8221A" }}>Laba Bersih</span>
            <span className="text-[18px] font-bold tabular-nums" style={{ color: positive ? "#126E2C" : "#A8221A" }} data-testid="pl-profit">{formatCurrency(data.profit)}</span>
          </div>
          <div className="flex items-center justify-between px-1 text-[12.5px] text-[#6B6B73]">
            <span className="flex items-center gap-1"><Percent size={13} /> Margin</span>
            <span className="font-semibold tabular-nums text-[#1C1C1E]">{data.margin || 0}%</span>
          </div>
          {accrual ? (
            <div className="space-y-1 px-1 text-[12px] text-[#6B6B73]" data-testid="pl-accrual-extra">
              <div className="flex justify-between"><span>Kas diterima periode ini</span><span className="tabular-nums">{formatCurrency(data.cash_received)}</span></div>
              <div className="flex justify-between"><span>Uang muka diterima (kewajiban, akhir periode)</span><span className="tabular-nums font-semibold text-[#1C1C1E]">{formatCurrency(data.deferred_revenue)}</span></div>
            </div>
          ) : null}
        </div>
      </section>

      {data.bridge ? <Bridge bridge={data.bridge} heldCosts={data.held_costs_total} /> : null}

      <section className={`section-card ${data.bridge ? "lg:col-span-2" : ""}`}>
        <Head icon={PieIcon} color="#007AFF" title="Biaya per Kategori" />
        <div className="section-body"><Categories rows={[...(data.expense_by_category || []), { category: "perawatan", amount: data.maintenance_cost }]} /></div>
      </section>

      <Detail period={period} basis={data.basis} />
      <Units rows={data.per_unit || []} rest={data.unassigned} />
    </div>
  );
}

// Uang yang diterima vs pendapatan: menjawab "kenapa uang masuk bulan ini beda dengan pendapatannya".
function Bridge({ bridge: b, heldCosts }) {
  const rows = [
    ["Uang diterima dari pelanggan", b.received], ["Titipan/kredit yang dipakai", b.from_credit],
    ["Potongan PPh 23 pelanggan", b.withheld_tax], ["Dikembalikan ke pelanggan", b.refunds],
    ["Menjadi pendapatan bulan ini", -b.recognized],
  ].filter(([l, v]) => v || l.startsWith("Uang") || l.startsWith("Menjadi"));
  return (
    <section className="section-card" data-testid="pl-bridge">
      <Head icon={ArrowLeftRight} color="#FF9500" title="DP Ditahan" />
      <div className="section-body space-y-2">
        <Row label="DP ditahan di awal bulan" value={b.opening} strong testId="bridge-opening" />
        {rows.map(([l, v]) => <Row key={l} label={l} value={v} signed />)}
        <Row label="DP ditahan di akhir bulan" value={b.closing} strong testId="bridge-closing" />
        <p className="px-1 pt-1 text-[12px] text-[#6B6B73]">
          DP ditahan adalah uang pelanggan yang sudah diterima tetapi bookingnya belum dihitung sebagai pendapatan.
          {heldCosts ? <> Biaya {formatCurrency(heldCosts)} untuk booking itu juga menunggu dan masuk di bulan yang sama dengan pendapatannya.</> : null}
        </p>
      </div>
    </section>
  );
}

function Row({ label, value, strong, signed, testId }) {
  const sign = signed && value ? (value < 0 ? "− " : "+ ") : "";
  return (
    <div className={`flex items-center justify-between gap-3 px-3 py-2 text-[13px] ${strong ? "rounded-[10px] bg-[#FFF8EC] font-bold text-[#1C1C1E]" : "text-[#3C3C43]"}`} data-testid={testId}>
      <span>{label}</span>
      <span className="whitespace-nowrap tabular-nums">{sign}{formatCurrency(signed ? Math.abs(value || 0) : value || 0)}</span>
    </div>
  );
}

function Categories({ rows }) {
  const used = rows.filter((c) => c.amount).sort((a, b) => b.amount - a.amount);
  if (!used.length) return <p className="py-8 text-center text-[13px] text-[#6B6B73]" data-testid="pl-cat-empty">Belum ada biaya pada bulan ini.</p>;
  const max = Math.max(...used.map((c) => Math.abs(c.amount)));
  return (
    <div className="space-y-3" data-testid="pl-cat-list">
      {used.map((c) => (
        <div key={c.category}>
          <div className="mb-1 flex items-center justify-between text-[12.5px]">
            <span className="text-[#3C3C43]">{COST_LABEL[c.category] || c.category}</span>
            <span className="font-semibold tabular-nums text-[#1C1C1E]">{formatCurrency(c.amount)}</span>
          </div>
          <div className="h-2 overflow-hidden rounded-full bg-[#F0F1F4]">
            <div className="h-full rounded-full bg-[#007AFF]" style={{ width: `${(Math.abs(c.amount) / max) * 100}%` }} />
          </div>
        </div>
      ))}
    </div>
  );
}

const Th = ({ children, right }) => <th className={`px-3 py-2.5 first:pl-4 ${right ? "text-right" : ""}`}>{children}</th>;
const Td = ({ children, right, className = "" }) => <td className={`px-3 py-2.5 first:pl-4 ${right ? "text-right tabular-nums" : ""} ${className}`}>{children}</td>;
const TableHead = ({ children }) => (
  <thead><tr className="border-b border-[#EFF0F2] text-left text-[10.5px] uppercase tracking-wide text-[#8E8E93]">{children}</tr></thead>
);

// KU-07: dulu angka pendapatan tidak bisa ditelusuri ke bookingnya.
function Detail({ period, basis }) {
  const [view, setView] = useState("revenue");
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  const load = useCallback(() => {
    setData(null);
    apiClient.get("/finance/pl-detail", { params: { period, basis } })
      .then((r) => { setData(r.data); setError(null); })
      .catch(() => setError("Gagal memuat rincian"));
  }, [period, basis]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { if (basis !== "settled" && view.startsWith("held")) setView("revenue"); }, [basis, view]);

  const tabs = [["revenue", "Pendapatan"], ["costs", "Biaya"],
    ...(basis === "settled" ? [["held", "DP ditahan"], ["held_costs", "Biaya ditahan"]] : [])];
  const rows = data?.[view] || [];
  const sum = rows.reduce((a, r) => a + (view === "held" ? r.held : r.amount), 0);

  return (
    <section className="section-card lg:col-span-2" data-testid="pl-detail">
      <Head icon={ListTree} color="#0058CC" title="Rincian">
        <div className="flex flex-wrap gap-1">
          {tabs.map(([k, l]) => (
            <button key={k} type="button" className={`tab-button ${view === k ? "active" : ""}`} onClick={() => setView(k)} data-testid={`pl-detail-${k}`}>
              {l}{data ? ` (${(data[k] || []).length})` : ""}
            </button>
          ))}
        </div>
      </Head>
      {error ? <ErrorState message={error} onRetry={load} /> : !data ? <LoadingState rows={2} testId="pl-detail-loading" />
        : rows.length === 0 ? <p className="py-8 text-center text-[13px] text-[#6B6B73]" data-testid="pl-detail-empty">Tidak ada baris untuk bulan ini.</p>
        : (
          <div className="max-h-[420px] overflow-auto">
            <table className="w-full text-[12.5px]" data-testid={`pl-detail-table-${view}`}>
              {view === "held" ? (
                <TableHead><Th>Booking</Th><Th>Berangkat</Th><Th>Keterangan</Th><Th right>Total</Th><Th right>DP ditahan</Th></TableHead>
              ) : (
                <TableHead><Th>Dihitung</Th><Th>{view === "revenue" ? "Booking" : "Biaya"}</Th><Th>{view === "revenue" ? "Jenis" : "Booking"}</Th><Th right>Nilai</Th></TableHead>
              )}
              <tbody>
                {rows.map((r, i) => (
                  <tr key={`${r.id || r.booking_id}-${r.date || ""}-${i}`} className="border-b border-[#F6F6F8]">
                    {view === "held" ? (
                      <>
                        <Td><b>{r.code || "-"}</b> · {r.customer_name || "-"}</Td>
                        <Td className="whitespace-nowrap">{formatDate(r.start_datetime)}</Td>
                        <Td>{r.reason_label}</Td>
                        <Td right>{formatCurrency(r.total_amount)}</Td>
                        <Td right className="font-bold">{formatCurrency(r.held)}</Td>
                      </>
                    ) : (
                      <>
                        <Td className="whitespace-nowrap">{formatDate(r.date)}</Td>
                        <Td>{view === "revenue" ? <><b>{r.code || "-"}</b> · {r.customer_name || "-"}</> : <>{COST_LABEL[r.category] || r.category}{r.note ? <span className="text-[#6B6B73]"> · {r.note}</span> : null}</>}</Td>
                        <Td>{view === "revenue" ? KIND_LABEL[r.kind] || r.kind : r.code || "-"}</Td>
                        <Td right className="font-bold">{formatCurrency(r.amount)}</Td>
                      </>
                    )}
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr className="bg-[#FAFAFB] font-bold">
                  <td className="px-3 py-2.5 pl-4" colSpan={view === "held" ? 4 : 3}>Jumlah</td>
                  <td className="px-3 py-2.5 text-right tabular-nums" data-testid="pl-detail-sum">{formatCurrency(sum)}</td>
                </tr>
              </tfoot>
            </table>
          </div>
        )}
    </section>
  );
}

function Units({ rows, rest }) {
  const hasRest = rest && (rest.revenue || rest.operational_expenses || rest.maintenance);
  const all = [...rows, ...(hasRest ? [{ vehicle_id: "none", vehicle_name: "Tanpa unit (kantor, gaji, booking tanpa armada)", ...rest }] : [])];
  return (
    <section className="section-card lg:col-span-2">
      <Head icon={Truck} color="#AF52DE" title="Laba-Rugi per Unit" />
      <div className="overflow-x-auto">
        {all.length === 0 ? (
          <p className="py-8 text-center text-[13px] text-[#6B6B73]" data-testid="pl-unit-empty">Belum ada armada tercatat.</p>
        ) : (
          <table className="w-full text-[12.5px]">
            <TableHead>
              <Th>Armada</Th><Th right>Pendapatan</Th><Th right>Operasional</Th>
              <Th right><span className="inline-flex items-center gap-1"><Wrench size={11} /> Perawatan</span></Th><Th right>Laba</Th>
            </TableHead>
            <tbody data-testid="pl-unit-list">
              {all.map((u) => (
                <tr key={u.vehicle_id} className="border-b border-[#F6F6F8] hover:bg-[#FAFAFB]" data-testid={`pl-unit-${u.vehicle_id}`}>
                  <Td className="font-semibold text-[#1C1C1E]">{u.vehicle_name}</Td>
                  <Td right className="text-[#0058CC]">{formatCurrency(u.revenue)}</Td>
                  <Td right className="text-[#FF3B30]">{formatCurrency(u.operational_expenses)}</Td>
                  <Td right className="text-[#A85B00]">{formatCurrency(u.maintenance)}</Td>
                  <td className="px-3 py-2.5 text-right font-bold tabular-nums" style={{ color: u.profit >= 0 ? "#126E2C" : "#A8221A" }}>{formatCurrency(u.profit)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}
