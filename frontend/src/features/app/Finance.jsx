import { useCallback, useEffect, useState } from "react";
import { Navigate } from "react-router-dom";
import { toast } from "sonner";
import {
  Banknote, Wallet, TrendingUp, Plus, FileText, Receipt, Download,
  Calendar, CalendarRange, FileSpreadsheet, Lock, PiggyBank, SlidersHorizontal,
  GitCompareArrows, Waves, Send, Loader2, Users, Pencil, Trash2, Undo2,
} from "lucide-react";
import apiClient from "@/services/apiClient";
import { LoadingState, EmptyState, ErrorState } from "@/components/shared/DataStates";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { formatCurrency, formatDate } from "@/utils/formatters";
import ExpenseFormDialog from "@/components/app/ExpenseFormDialog";
import ConfirmDialog from "@/components/shared/ConfirmDialog";
import InvoiceFormDialog from "@/components/app/InvoiceFormDialog";
import InvoiceEditDialog from "@/components/app/InvoiceEditDialog";
import FinanceReconciliation from "@/components/app/FinanceReconciliation";
import FinanceCashflow from "@/components/app/FinanceCashflow";
import FinanceReceivables from "@/components/app/FinanceReceivables";
import PayrollManager from "@/components/app/PayrollManager";
import DriverWithdrawalsPanel from "@/components/app/DriverWithdrawalsPanel";
import FinanceRefunds from "@/components/app/FinanceRefunds";
import ReceiptsPanel, { openPdf } from "@/components/app/ReceiptsPanel";
import ProfitLoss from "@/components/app/finance/ProfitLoss";
import YearlyRecap from "@/components/app/finance/YearlyRecap";
import CustomerCredits from "@/components/app/finance/CustomerCredits";
import RulesDialog from "@/components/app/finance/RulesDialog";
import useMonthList from "@/components/app/finance/useMonthList";
import { ListFooter, ScopeToggle } from "@/components/app/finance/ListControls";
import { Eye, ReceiptText } from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { canAccess } from "@/config/navigationConfig";
import { BASIS, BASIS_LABEL, CAT_LABEL, lastMonths } from "@/lib/financeLabels";
import { INVOICE_STATUS } from "@/lib/statusLabels";

const TABS = [
  ["pl", "Laba-Rugi", TrendingUp],
  ["yearly", "Rekap Tahun", CalendarRange],
  ["expenses", "Pengeluaran", Receipt],
  ["invoices", "Invoice", FileText],
  ["receipts", "Kwitansi", ReceiptText],
  ["ar", "Piutang", Wallet],
  ["recon", "Rekonsiliasi", GitCompareArrows],
  ["cashflow", "Arus Kas", Waves],
  ["refunds", "Refund & Titipan", Undo2],
  ["payroll", "Payroll", Users],
  ["fees", "Fee Driver", Banknote],
];
// Label status invoice = SSOT lib/statusLabels (sama dengan PDF invoice & halaman grup).
const INV_STATUS = Object.fromEntries(Object.entries(INVOICE_STATUS).map(([k, v]) => [k, { l: v.label, tone: v.tone }]));
const KIND_TONE = { dp: "tone-warning", settlement: "tone-info", full: "tone-neutral" };

// Ponsel (≈390px): angka rupiah 24px dulu melebar keluar kartu. Sekarang baris KPI selebar halaman
// (2 kolom < lg, 4 kolom ≥ lg), font mengecil saat kartu sempit, dan angka sangat besar turun baris
// di spasi ("Rp" / angka), bukan meluap.
function Kpi({ icon: Icon, label, value, color, sub }) {
  return (
    <div className="kpi-card min-w-0 !p-3 sm:!p-4" data-testid={`fin-kpi-${label}`}>
      <div className="kpi-top min-w-0">
        <span className="kpi-icon shrink-0" style={{ background: `${color}18` }}><Icon size={16} style={{ color }} /></span>
        <span className="kpi-label truncate">{label}</span>
      </div>
      <p className="kpi-value tabular-nums break-words !text-[18px] sm:!text-[24px] lg:!text-[18px] xl:!text-[24px]">{formatCurrency(value || 0)}</p>
      {sub ? <p className="truncate text-[11px] text-[#6B6B73]" title={sub}>{sub}</p> : null}
    </div>
  );
}

async function downloadFile(url, filename) {
  try {
    const res = await apiClient.get(url, { responseType: "blob" });
    const blobUrl = window.URL.createObjectURL(res.data);
    const a = document.createElement("a");
    a.href = blobUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.URL.revokeObjectURL(blobUrl);
  } catch (e) {
    toast.error("Gagal mengunduh file");
  }
}

export default function Finance() {
  const { user } = useAuth();
  const months = lastMonths(24);
  const [tab, setTab] = useState("pl");
  const [period, setPeriod] = useState(months[0][0]);
  const [summary, setSummary] = useState(null);
  const [exporting, setExporting] = useState("");
  // Aturan pendapatan berlaku untuk SELURUH halaman (KPI, laba-rugi, rekap, ekspor). Dulu pilihan Kas/Akrual hanya
  // mengubah satu panel sementara KPI & file ekspor tetap kas. Bawaan = aturan utama dari pengaturan owner.
  const [controls, setControls] = useState(null);
  const [basis, setBasis] = useState("");
  const [rulesOpen, setRulesOpen] = useState(false);
  useEffect(() => {
    apiClient.get("/finance/controls").then((r) => { setControls(r.data); setBasis(r.data.revenue_basis); }).catch(() => setBasis("settled"));
  }, []);

  const loadSummary = useCallback(() => {
    if (!basis) return;
    apiClient.get("/finance/summary", { params: { period, basis } }).then((r) => setSummary(r.data)).catch(() => setSummary(null));
  }, [period, basis]);
  useEffect(() => { loadSummary(); }, [loadSummary]);

  const exportReport = async (format) => {
    setExporting(format);
    const ext = format === "pdf" ? "pdf" : "xlsx";
    await downloadFile(`/finance/export?format=${format}&period=${period}&basis=${basis}`, `laporan-keuangan-${period}.${ext}`);
    setExporting("");
  };

  // RBAC: hanya owner/ops_admin (section 'finance') boleh mengakses halaman Keuangan (termasuk Payroll).
  if (user && !canAccess(user.role, "finance")) {
    return <Navigate to="/app/dashboard" replace />;
  }

  const s = summary || {};
  const main = controls?.revenue_basis;
  const locked = controls?.books_closed_through;
  const monthLabel = (months.find(([k]) => k === period) || [period, period])[1];

  return (
    <div className="space-y-4" data-testid="finance-page">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className={`grid w-full grid-cols-2 gap-2 sm:gap-3 ${basis === "settled" ? "lg:grid-cols-5" : "lg:grid-cols-4"}`}>
          <Kpi icon={Banknote} label="Pendapatan" value={s.revenue} color="#0058CC" sub={basis === "cash" ? BASIS_LABEL.cash : `Uang diterima ${formatCurrency(s.cash_received || 0)}`} />
          <Kpi icon={Receipt} label="Pengeluaran" value={s.expenses} color="#FF3B30" />
          <Kpi icon={TrendingUp} label="Laba Bersih" value={s.profit} color="#34C759" />
          {basis === "settled" ? <Kpi icon={PiggyBank} label="DP Ditahan" value={s.held} color="#5856D6" sub="Belum menjadi pendapatan" /> : null}
          <Kpi icon={Wallet} label="Piutang (AR)" value={s.outstanding_ar} color="#FF9500" sub="Posisi hari ini" />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Calendar size={15} className="text-[#8E8E93]" />
          <Select value={period} onValueChange={setPeriod}>
            <SelectTrigger className="w-[160px]" data-testid="finance-period"><SelectValue /></SelectTrigger>
            <SelectContent>{(months.some(([k]) => k === period) ? months : [[period, monthLabel], ...months]).map(([k, l]) => <SelectItem key={k} value={k}>{l}</SelectItem>)}</SelectContent>
          </Select>
          <Select value={basis} onValueChange={setBasis}>
            <SelectTrigger className="w-[230px]" data-testid="finance-basis"><SelectValue placeholder="Aturan pendapatan" /></SelectTrigger>
            <SelectContent>{BASIS.map(([k, l]) => <SelectItem key={k} value={k}>{l}{k === main ? " (utama)" : ""}</SelectItem>)}</SelectContent>
          </Select>
          {locked && period <= locked ? <span className="status-pill tone-neutral" data-testid="finance-locked"><Lock size={11} /> Bulan terkunci</span> : null}
          {user?.role === "owner" ? (
            <button className="secondary-button" onClick={() => setRulesOpen(true)} disabled={!controls} data-testid="finance-rules-open"><SlidersHorizontal size={14} /> Aturan &amp; kunci</button>
          ) : null}
          <button className="secondary-button" disabled={Boolean(exporting)} onClick={() => exportReport("pdf")} data-testid="finance-export-pdf">
            {exporting === "pdf" ? <Loader2 size={14} className="animate-spin" /> : <Download size={14} />} PDF
          </button>
          <button className="secondary-button" disabled={Boolean(exporting)} onClick={() => exportReport("excel")} data-testid="finance-export-excel">
            {exporting === "excel" ? <Loader2 size={14} className="animate-spin" /> : <FileSpreadsheet size={14} />} Excel
          </button>
        </div>
      </div>

      {main && basis !== main ? (
        <p className="rounded-[10px] bg-[#FFF4E5] px-3 py-2 text-[12px] text-[#8C4A00]" data-testid="finance-basis-other">
          Anda melihat angka &quot;{BASIS_LABEL[basis]}&quot;. Beranda dan Laporan memakai aturan utama: &quot;{BASIS_LABEL[main]}&quot;.
        </p>
      ) : null}

      <div className="tab-bar">
        {TABS.map(([k, l, Icon]) => (
          <button key={k} className={`tab-button ${tab === k ? "active" : ""}`} onClick={() => setTab(k)} data-testid={`tab-finance-${k}`}>
            <Icon size={14} /> {l}
          </button>
        ))}
      </div>

      {tab === "pl" && <ProfitLoss period={period} basis={basis} key={rulesKey(controls)} />}
      {tab === "yearly" && <YearlyRecap period={period} basis={basis} key={rulesKey(controls)} onPick={(m) => { setPeriod(m); setTab("pl"); }} />}
      {tab === "expenses" && <Expenses period={period} monthLabel={monthLabel} onChanged={loadSummary} />}
      {tab === "invoices" && <Invoices period={period} monthLabel={monthLabel} onChanged={loadSummary} />}
      {tab === "receipts" && <ReceiptsPanel period={period} monthLabel={monthLabel} onChanged={loadSummary} />}
      {tab === "ar" && <FinanceReceivables onChanged={loadSummary} />}
      {tab === "recon" && <FinanceReconciliation onChanged={loadSummary} />}
      {tab === "cashflow" && <FinanceCashflow />}
      {tab === "refunds" && <div className="space-y-4"><FinanceRefunds onChanged={loadSummary} /><CustomerCredits onChanged={loadSummary} /></div>}
      {tab === "payroll" && <PayrollManager onChanged={loadSummary} />}
      {tab === "fees" && <DriverWithdrawalsPanel onChanged={loadSummary} />}
      <RulesDialog open={rulesOpen} onOpenChange={setRulesOpen} controls={controls}
        onSaved={(c) => { setControls(c); setBasis(c.revenue_basis); loadSummary(); }} />
    </div>
  );
}

// Aturan berubah → panel dimuat ulang walau pilihan aturan di layar sama.
const rulesKey = (c) => (c ? `${c.revenue_basis}-${c.revenue_month_rule}-${c.cost_follows_booking}` : "awal");

function Expenses({ period, monthLabel, onChanged }) {
  const list = useMonthList("/expenses", period, "Gagal memuat pengeluaran");
  const { rows, loading, error, load } = list;
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(null);
  const [delTarget, setDelTarget] = useState(null);
  const [busy, setBusy] = useState(false);

  const doDelete = async () => {
    if (!delTarget) return;
    setBusy(true);
    try {
      await apiClient.delete(`/expenses/${delTarget.id}`);
      toast.success("Pengeluaran diarsipkan");
      setDelTarget(null); load(); onChanged && onChanged();
    } catch (e) { toast.error(e?.response?.data?.detail || "Gagal menghapus pengeluaran"); }
    finally { setBusy(false); }
  };

  const addBtn = (
    <button className="primary-button" onClick={() => { setEditing(null); setOpen(true); }} data-testid="expense-add"><Plus size={14} /> Tambah Pengeluaran</button>
  );

  return (
    <div className="space-y-3" data-testid="expenses-panel">
      <div className="flex flex-wrap items-center justify-between gap-2"><ScopeToggle list={list} label={monthLabel} testId="expenses" />{addBtn}</div>
      {loading ? <LoadingState testId="expenses-loading" />
        : error ? <ErrorState message={error} onRetry={load} />
        : rows.length === 0 ? <EmptyState title="Belum ada pengeluaran" description={list.scope === "month" ? `Tidak ada biaya bertanggal ${monthLabel}.` : "Catat BBM, tol, sewa kantor, dan lainnya."} testId="expenses-empty" action={addBtn} />
        : (
          <section className="section-card">
            <div className="section-head"><div className="flex items-center gap-2"><Receipt size={16} className="text-[#FF3B30]" /><h2>Daftar Pengeluaran</h2></div></div>
            <div className="divide-y divide-[#F2F2F5]" data-testid="expenses-list">
              {rows.map((e) => (
                <div key={e.id} className="flex items-center justify-between gap-3 px-4 py-3" data-testid={`expense-${e.id}`}>
                  <div className="min-w-0">
                    <p className="text-[13px] font-semibold text-[#1C1C1E]">{CAT_LABEL[e.category] || e.category}{e.booking_code ? ` · ${e.booking_code}` : ""}</p>
                    <p className="truncate text-[11.5px] text-[#6B6B73]">{e.note || "-"} · {formatDate(e.expense_date || e.created_at)}</p>
                  </div>
                  <div className="flex flex-shrink-0 items-center gap-2">
                    <span className="text-[14px] font-bold tabular-nums text-[#FF3B30]">-{formatCurrency(e.amount)}</span>
                    <button className="icon-button !h-8 !w-8" title="Edit" onClick={() => { setEditing(e); setOpen(true); }} data-testid={`expense-edit-${e.id}`}><Pencil size={14} /></button>
                    <button className="icon-button !h-8 !w-8 !text-[#A8221A]" title="Hapus" onClick={() => setDelTarget(e)} data-testid={`expense-delete-${e.id}`}><Trash2 size={14} /></button>
                  </div>
                </div>
              ))}
            </div>
            <ListFooter list={list} testId="expenses" />
          </section>
        )}
      <ExpenseFormDialog open={open} onOpenChange={setOpen} initial={editing} onSaved={() => { load(); onChanged && onChanged(); }} />
      <ConfirmDialog open={Boolean(delTarget)} onOpenChange={(v) => !v && setDelTarget(null)} title="Hapus pengeluaran?"
        description={delTarget ? `${CAT_LABEL[delTarget.category] || delTarget.category} ${formatCurrency(delTarget.amount)} dikeluarkan dari laporan dan disimpan di arsip.` : ""}
        busy={busy} onConfirm={doDelete} testId="expense-delete-confirm" />
    </div>
  );
}

function Invoices({ period, monthLabel, onChanged }) {
  const list = useMonthList("/invoices", period, "Gagal memuat invoice");
  const { rows, loading, error, load } = list;
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(null);
  const [delTarget, setDelTarget] = useState(null);
  const [busy, setBusy] = useState(false);
  const [waBusy, setWaBusy] = useState("");

  const doDelete = async () => {
    if (!delTarget) return;
    setBusy(true);
    try {
      await apiClient.delete(`/invoices/${delTarget.id}`);
      toast.success(`Invoice ${delTarget.number} diarsipkan`);
      setDelTarget(null); load(); onChanged && onChanged();
    } catch (e) { toast.error(e?.response?.data?.detail || "Gagal menghapus invoice"); }
    finally { setBusy(false); }
  };

  const setStatus = async (id, status) => {
    try { await apiClient.patch(`/invoices/${id}`, { status }); toast.success("Status invoice diperbarui"); load(); onChanged && onChanged(); }
    catch (e) { toast.error(e?.response?.data?.detail || "Gagal memperbarui status"); }
  };

  const sendWa = async (id) => {
    setWaBusy(id);
    try {
      const r = await apiClient.post(`/invoices/${id}/send-wa`);
      toast.success(`Invoice ${r.data?.number || ""} terkirim via WhatsApp`);
      load(); onChanged && onChanged();
    } catch (e) { toast.error(e?.response?.data?.detail || "Gagal mengirim invoice via WhatsApp"); }
    finally { setWaBusy(""); }
  };

  const addBtn = (
    <button className="primary-button" onClick={() => setOpen(true)} data-testid="invoice-add"><Plus size={14} /> Buat Invoice</button>
  );

  return (
    <div className="space-y-3" data-testid="invoices-panel">
      <div className="flex flex-wrap items-center justify-between gap-2"><ScopeToggle list={list} label={monthLabel} testId="invoices" />{addBtn}</div>
      {loading ? <LoadingState testId="invoices-loading" />
        : error ? <ErrorState message={error} onRetry={load} />
        : rows.length === 0 ? <EmptyState title="Belum ada invoice" description={list.scope === "month" ? `Tidak ada invoice yang dibuat pada ${monthLabel}.` : "Terbitkan faktur dari booking."} testId="invoices-empty" action={addBtn} />
        : (
          <section className="section-card">
            <div className="section-head"><div className="flex items-center gap-2"><FileText size={16} className="text-[#007AFF]" /><h2>Daftar Invoice</h2></div></div>
            <div className="divide-y divide-[#F2F2F5]" data-testid="invoices-list">
              {rows.map((inv) => {
                const st = INV_STATUS[inv.status] || { l: inv.status, tone: "neutral" };
                return (
                  <div key={inv.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3" data-testid={`invoice-${inv.id}`}>
                    <div className="min-w-0">
                      <p className="flex items-center gap-2 text-[13px] font-bold text-[#1C1C1E]">
                        <span className="font-mono">{inv.number}</span>
                        <span className={`status-pill ${KIND_TONE[inv.kind] || "tone-neutral"}`} data-testid={`invoice-kind-${inv.id}`}>{inv.kind_label || "Tagihan"}</span>
                        <span className={`status-pill tone-${st.tone}`}>{st.l}</span>
                      </p>
                      <p className="truncate text-[11.5px] text-[#6B6B73]">{inv.customer_name} · {inv.booking_code} · jatuh tempo {formatDate(inv.due_at)}{inv.kind === "dp" ? ` · DP ${inv.dp_percent}%` : ""}{inv.subtotal ? ` · total ${formatCurrency(inv.subtotal)}` : ""}</p>
                    </div>
                    <div className="flex flex-shrink-0 items-center gap-2">
                      <span className="text-[14px] font-bold tabular-nums text-[#1C1C1E]">{formatCurrency(inv.amount)}</span>
                      {/* Pilihan = transisi sah dari server (`next_status`); lunas/sebagian ikut pembayaran. */}
                      <Select value={inv.status} onValueChange={(v) => setStatus(inv.id, v)} disabled={!(inv.next_status || []).length}>
                        <SelectTrigger className="h-8 w-[120px]" data-testid={`invoice-status-${inv.id}`}><SelectValue /></SelectTrigger>
                        <SelectContent>
                          {[inv.status, ...(inv.next_status || [])].filter((v) => INV_STATUS[v]).map((v) => <SelectItem key={v} value={v}>{INV_STATUS[v].l}</SelectItem>)}
                        </SelectContent>
                      </Select>
                      <button className="icon-button !h-8 !w-8" title="Lihat PDF" onClick={() => openPdf(`/invoices/${inv.id}/pdf`)} data-testid={`invoice-view-${inv.id}`}><Eye size={14} /></button>
                      <button className="icon-button !h-8 !w-8 !text-[#127A36]" title="Kirim PDF via WhatsApp" disabled={waBusy === inv.id} onClick={() => sendWa(inv.id)} data-testid={`invoice-wa-${inv.id}`}>{waBusy === inv.id ? <Loader2 size={14} className="animate-spin" /> : <Send size={14} />}</button>
                      <button className="icon-button !h-8 !w-8" title="Unduh PDF" onClick={() => downloadFile(`/invoices/${inv.id}/export?format=pdf`, `${inv.number}.pdf`)} data-testid={`invoice-pdf-${inv.id}`}><Download size={14} /></button>
                      <button className="icon-button !h-8 !w-8" title="Unduh Excel" onClick={() => downloadFile(`/invoices/${inv.id}/export?format=excel`, `${inv.number}.xlsx`)} data-testid={`invoice-xlsx-${inv.id}`}><FileSpreadsheet size={14} /></button>
                      <button className="icon-button !h-8 !w-8" title="Edit" onClick={() => setEditing(inv)} data-testid={`invoice-edit-${inv.id}`}><Pencil size={14} /></button>
                      {["draft", "void"].includes(inv.status) ? (
                        <button className="icon-button !h-8 !w-8 !text-[#A8221A]" title="Hapus" onClick={() => setDelTarget(inv)} data-testid={`invoice-delete-${inv.id}`}><Trash2 size={14} /></button>
                      ) : null}
                    </div>
                  </div>
                );
              })}
            </div>
            <ListFooter list={list} testId="invoices" />
          </section>
        )}
      <InvoiceFormDialog open={open} onOpenChange={setOpen} onSaved={() => { load(); onChanged && onChanged(); }} />
      <InvoiceEditDialog open={Boolean(editing)} onOpenChange={(v) => !v && setEditing(null)} invoice={editing} onSaved={() => { load(); onChanged && onChanged(); }} />
      <ConfirmDialog open={Boolean(delTarget)} onOpenChange={(v) => !v && setDelTarget(null)} title="Hapus invoice?"
        description={delTarget ? `Invoice ${delTarget.number} (${formatCurrency(delTarget.amount)}) dikeluarkan dari daftar dan disimpan di arsip.` : ""}
        busy={busy} onConfirm={doDelete} testId="invoice-delete-confirm" />
    </div>
  );
}
