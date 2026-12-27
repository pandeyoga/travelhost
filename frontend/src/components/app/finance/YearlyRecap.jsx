// YearlyRecap — rekap 12 bulan (KU-12). Klik bulan → buka laba-rugi bulan itu.
import { useCallback, useEffect, useState } from "react";
import { CalendarRange, ChevronLeft, ChevronRight } from "lucide-react";
import apiClient from "@/services/apiClient";
import { LoadingState, ErrorState } from "@/components/shared/DataStates";
import { todayWib } from "@/lib/financeLabels";
import { formatCurrency } from "@/utils/formatters";

const monthName = (k) => new Date(`${k}-15T00:00:00`).toLocaleDateString("id-ID", { month: "long" });

export default function YearlyRecap({ period, basis, onPick }) {
  const [year, setYear] = useState(Number(period.slice(0, 4)));
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  const load = useCallback(() => {
    if (!basis) return;
    apiClient.get("/finance/yearly", { params: { year, basis } })
      .then((r) => { setData(r.data); setError(null); }).catch(() => setError("Gagal memuat rekap tahunan"));
  }, [year, basis]);
  useEffect(() => { load(); }, [load]);

  if (error) return <ErrorState message={error} onRetry={load} />;
  if (!data) return <LoadingState rows={4} testId="yearly-loading" />;
  const held = data.basis === "settled";
  const now = todayWib().slice(0, 7);
  const cell = "px-3 py-2.5 text-right tabular-nums whitespace-nowrap";
  return (
    <section className="section-card" data-testid="yearly-panel">
      <div className="section-head">
        <div className="flex items-center gap-2"><CalendarRange size={16} className="text-[#007AFF]" /><h2>Rekap Tahun {data.year}</h2></div>
        <div className="flex items-center gap-1">
          <button className="icon-button !h-8 !w-8" title="Tahun sebelumnya" onClick={() => setYear((y) => y - 1)} data-testid="yearly-prev"><ChevronLeft size={14} /></button>
          <button className="icon-button !h-8 !w-8" title="Tahun berikutnya" onClick={() => setYear((y) => y + 1)} data-testid="yearly-next"><ChevronRight size={14} /></button>
        </div>
      </div>
      <p className="px-4 pt-3 text-[12px] text-[#6B6B73]">{data.basis_note}</p>
      <div className="overflow-x-auto">
        <table className="w-full text-[12.5px]" data-testid="yearly-table">
          <thead><tr className="border-b border-[#EFF0F2] text-left text-[10.5px] uppercase tracking-wide text-[#8E8E93]">
            <th className="px-4 py-2.5">Bulan</th><th className="px-3 py-2.5 text-right">Uang Diterima</th><th className="px-3 py-2.5 text-right">Pendapatan</th>
            <th className="px-3 py-2.5 text-right">Biaya</th><th className="px-3 py-2.5 text-right">Laba</th>
            {held ? <th className="px-3 py-2.5 text-right">DP Ditahan Akhir Bulan</th> : null}
          </tr></thead>
          <tbody>
            {data.months.map((m) => (
              <tr key={m.month} className={`border-b border-[#F6F6F8] ${m.month > now ? "text-[#8E8E93]" : ""}`} data-testid={`yearly-${m.month}`}>
                <td className="px-4 py-2.5"><button className="font-semibold text-[#0058CC]" onClick={() => onPick(m.month)}>{monthName(m.month)}</button></td>
                <td className={cell}>{formatCurrency(m.cash_received)}</td>
                <td className={cell}>{formatCurrency(m.revenue)}</td>
                <td className={cell}>{formatCurrency(m.expenses)}</td>
                <td className={`${cell} font-bold`} style={{ color: m.profit >= 0 ? "#126E2C" : "#A8221A" }}>{formatCurrency(m.profit)}</td>
                {held ? <td className={cell}>{formatCurrency(m.held)}</td> : null}
              </tr>
            ))}
          </tbody>
          <tfoot><tr className="bg-[#FAFAFB] font-bold" data-testid="yearly-total">
            <td className="px-4 py-2.5">Jumlah</td><td className={cell}>{formatCurrency(data.total.cash_received)}</td><td className={cell}>{formatCurrency(data.total.revenue)}</td>
            <td className={cell}>{formatCurrency(data.total.expenses)}</td><td className={cell}>{formatCurrency(data.total.profit)}</td>{held ? <td /> : null}
          </tr></tfoot>
        </table>
      </div>
    </section>
  );
}
