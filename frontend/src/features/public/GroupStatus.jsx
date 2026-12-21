import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { CalendarClock, Landmark, Loader2, MessageCircle, RefreshCw, Search, Upload, Users } from "lucide-react";
import { toast } from "sonner";
import PageHero from "@/components/public/PageHero";
import { formatCurrency, formatDateTime } from "@/utils/formatters";
import { getGroupStatus, lookupGroup, uploadGroupProof } from "@/services/bookingApi";
import { useLangValue } from "@/hooks/useLang";
import { bi } from "@/lib/i18n";
import { bookingStatusLabel, bookingStatusTone } from "@/lib/statusLabels";

// GroupStatus — halaman status PESANAN GRUP multi-unit (GRP-xxxx) TANPA akun (H-11).
// Tautan ber-token HMAC (dikirim via WA saat grup dibuat) atau kode GRP + nomor WhatsApp. Payload server
// = allowlist (tanpa telepon/alamat/id internal). Bukti transfer di sini dialokasikan ops ke unit (DP dulu).
const TONE_CLS = {
  warning: "bg-[hsl(var(--warning,38_92%_50%))]/15 text-foreground",
  info: "bg-primary/10 text-primary",
  success: "bg-primary/10 text-primary",
  danger: "bg-[hsl(var(--destructive))]/10 text-[hsl(var(--destructive))]",
  neutral: "bg-secondary text-secondary-foreground",
};
const PROOF_LABEL = { pending: ["Diverifikasi", "Being verified"], verified: ["Diterima", "Accepted"], rejected: ["Ditolak", "Rejected"] };

function ProofForm({ code, token, suggested, onDone }) {
  const lang = useLangValue();
  const [file, setFile] = useState(null);
  const [amount, setAmount] = useState(suggested ? String(suggested) : "");
  const [sender, setSender] = useState("");
  const [bank, setBank] = useState("");
  const [sending, setSending] = useState(false);
  const submit = async (e) => {
    e.preventDefault();
    if (!file) { toast.error(bi("Pilih foto bukti transfer", "Choose a transfer receipt photo", lang)); return; }
    setSending(true);
    try {
      await uploadGroupProof(code, { token, file, amount: Number(amount) || 0, senderName: sender, bank });
      toast.success(bi("Bukti transfer terkirim — kami verifikasi segera", "Receipt sent — we will verify it shortly", lang));
      setFile(null);
      onDone();
    } catch (err) {
      toast.error(err?.response?.data?.detail || bi("Gagal mengunggah bukti", "Upload failed", lang));
    } finally { setSending(false); }
  };
  const field = "mt-1 w-full rounded-lg border border-input bg-background px-3 py-2.5 text-[14px] text-foreground outline-none focus:border-ring";
  return (
    <form onSubmit={submit} className="mt-4 space-y-3" data-testid="group-proof-form">
      <div>
        <label className="text-[12.5px] font-medium text-foreground/80">{bi("Nominal transfer", "Amount transferred", lang)}</label>
        <input type="number" min={0} value={amount} onChange={(e) => setAmount(e.target.value)} className={field} data-testid="group-proof-amount" />
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label className="text-[12.5px] font-medium text-foreground/80">{bi("Nama pengirim", "Sender name", lang)}</label>
          <input value={sender} onChange={(e) => setSender(e.target.value)} className={field} data-testid="group-proof-sender" />
        </div>
        <div>
          <label className="text-[12.5px] font-medium text-foreground/80">{bi("Bank pengirim", "Sender bank", lang)}</label>
          <input value={bank} onChange={(e) => setBank(e.target.value)} placeholder="BCA / Mandiri / …" className={field} data-testid="group-proof-bank" />
        </div>
      </div>
      <input type="file" accept="image/*" onChange={(e) => setFile(e.target.files?.[0] || null)}
        className="block w-full text-[13px] text-muted-foreground" data-testid="group-proof-file" />
      <button type="submit" disabled={sending} data-testid="group-proof-submit"
        className="cta-shine flex w-full items-center justify-center gap-2 rounded-lg py-3 text-[14px] font-semibold text-primary-foreground disabled:opacity-60"
        style={{ background: "var(--gradient-cta)" }}>
        {sending ? <Loader2 size={15} className="animate-spin" /> : <Upload size={15} />} {bi("Kirim bukti transfer", "Send transfer receipt", lang)}
      </button>
    </form>
  );
}

export default function GroupStatus() {
  const lang = useLangValue();
  const [params, setParams] = useSearchParams();
  const code = params.get("code") || "";
  const token = params.get("token") || "";
  const [status, setStatus] = useState(null);
  const [loading, setLoading] = useState(Boolean(code && token));
  const [error, setError] = useState("");
  const [form, setForm] = useState({ code: code || "", phone: "" });
  const [looking, setLooking] = useState(false);

  const load = useCallback(async () => {
    if (!code || !token) return;
    setLoading(true);
    setError("");
    try {
      setStatus(await getGroupStatus(code, token));
    } catch (e) {
      setError(e?.response?.data?.detail || bi("Tautan status grup tidak valid atau kedaluwarsa.", "This group status link is invalid or has expired.", lang));
      setStatus(null);
    } finally { setLoading(false); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [code, token]);

  useEffect(() => { load(); }, [load]);

  const doLookup = async (e) => {
    e.preventDefault();
    if (!form.code.trim() || !form.phone.trim()) {
      toast.error(bi("Isi kode GRP & nomor WhatsApp", "Enter the GRP code & WhatsApp number", lang)); return;
    }
    setLooking(true);
    try {
      const res = await lookupGroup({ code: form.code.trim().toUpperCase(), phone: form.phone.trim() });
      setParams({ code: res.code, token: res.token });
    } catch (err) {
      toast.error(err?.response?.data?.detail || bi("Pesanan grup tidak ditemukan", "Group booking not found", lang));
    } finally { setLooking(false); }
  };

  const tone = TONE_CLS[bookingStatusTone(status?.status)] || TONE_CLS.neutral;
  const accounts = status?.payment?.bank_accounts || [];
  const due = status ? (status.dp_outstanding > 0 ? status.dp_outstanding : status.outstanding) : 0;
  // Instruksi transfer mengikuti tahap: "Transfer DP …" (teks pengaturan alur) HANYA selama menunggu DP;
  // setelah dikonfirmasi = instruksi pelunasan; lunas/batal/selesai = tanpa instruksi & rekening.
  const awaitingDp = status?.status === "hold" || Number(status?.dp_outstanding || 0) > 0;
  const openStatus = ["hold", "confirmed", "ongoing"].includes(status?.status);
  const instruction = !status || due <= 0 || !openStatus ? ""
    : awaitingDp ? (status.payment?.instructions || bi("Transfer DP grup sesuai nominal di atas, lalu unggah bukti transfer di bawah.",
      "Transfer the group deposit shown above, then upload the transfer receipt below.", lang))
      : bi("Transfer sisa pembayaran sesuai nominal di atas ke salah satu rekening, lalu unggah bukti transfer di bawah. Tim kami memverifikasi maksimal 1×24 jam kerja.",
        "Transfer the remaining balance shown above to one of the accounts, then upload the transfer receipt below. We verify within 1 business day.", lang);
  const retained = Number(status?.retained_cancelled || 0);

  return (
    <div>
      <PageHero eyebrow={bi("Pesanan Grup", "Group Booking", lang)} title={bi("Status pesanan multi-unit", "Multi-unit booking status", lang)}
        subtitle={bi("Satu transaksi untuk beberapa unit — cukup kode GRP dan nomor WhatsApp pemesan.", "One transaction for several units — just the GRP code and the booker's WhatsApp number.", lang)}
        image="https://images.unsplash.com/photo-1521737604893-d14cc237f11d?q=80&w=2000&auto=format&fit=crop"
        breadcrumb={[{ label: bi("Beranda", "Home", lang), to: "/" }, { label: bi("Pesanan Grup", "Group Booking", lang) }]} />

      <section className="mx-auto max-w-5xl px-4 py-12 sm:px-6 lg:px-8">
        {!code || !token || error ? (
          <form onSubmit={doLookup} className="mx-auto max-w-lg rounded-2xl border border-border bg-card p-6" data-testid="group-lookup-form">
            <h2 className="font-fraunces text-2xl text-foreground">{bi("Cek pesanan grup", "Check group booking", lang)}</h2>
            {error ? (
              <p className="mt-2 rounded-lg bg-[hsl(var(--destructive))]/10 px-3 py-2 text-[12.5px] text-[hsl(var(--destructive))]"
                data-testid="group-status-error">{error}</p>
            ) : null}
            <div className="mt-4 space-y-4">
              <input value={form.code} onChange={(e) => setForm((f) => ({ ...f, code: e.target.value.toUpperCase() }))}
                placeholder="GRP-0001" data-testid="group-lookup-code"
                className="w-full rounded-lg border border-input bg-background px-3 py-2.5 font-mono text-[14px] text-foreground outline-none focus:border-ring" />
              <input value={form.phone} onChange={(e) => setForm((f) => ({ ...f, phone: e.target.value }))}
                placeholder="0812xxxxxxx" data-testid="group-lookup-phone"
                className="w-full rounded-lg border border-input bg-background px-3 py-2.5 text-[14px] text-foreground outline-none focus:border-ring" />
              <button type="submit" disabled={looking} data-testid="group-lookup-submit"
                className="cta-shine flex w-full items-center justify-center gap-2 rounded-lg py-3 text-[14px] font-semibold text-primary-foreground disabled:opacity-60"
                style={{ background: "var(--gradient-cta)" }}>
                {looking ? <Loader2 size={15} className="animate-spin" /> : <Search size={15} />} {bi("Lihat status", "View status", lang)}
              </button>
            </div>
          </form>
        ) : loading && !status ? (
          <div className="flex items-center justify-center gap-2 rounded-2xl border border-border bg-card py-24 text-muted-foreground" data-testid="group-status-loading">
            <Loader2 size={18} className="animate-spin" /> {bi("Memuat status…", "Loading status…", lang)}
          </div>
        ) : status ? (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-[1.1fr_.9fr]">
            <div className="space-y-4">
              <div className="rounded-2xl border border-border bg-card p-6" data-testid="group-status-card">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <p className="text-[12px] uppercase tracking-wide text-muted-foreground">{bi("Kode pesanan grup", "Group booking code", lang)}</p>
                    <p className="font-mono text-2xl font-semibold tabular-nums text-foreground" data-testid="group-status-code">{status.code}</p>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className={`rounded-full px-3 py-1.5 text-[12px] font-semibold ${tone}`} data-testid="group-status-pill">
                      {bookingStatusLabel(status.status, { lang })}
                    </span>
                    <button onClick={load} className="icon-button rounded-lg border border-border p-2" title={bi("Muat ulang", "Refresh", lang)}
                      data-testid="group-status-refresh"><RefreshCw size={14} /></button>
                  </div>
                </div>
                <p className="mt-3 text-[13.5px] leading-relaxed text-muted-foreground" data-testid="group-status-message">{status.message}</p>
                {status.hold_expires_at ? (
                  <p className="mt-3 flex items-center gap-1.5 rounded-xl border border-border px-4 py-3 text-[13px] text-foreground">
                    <CalendarClock size={14} className="text-primary" /> {bi("Batas DP grup", "Group deposit deadline", lang)}: <b>{formatDateTime(status.hold_expires_at)}</b>
                  </p>
                ) : null}
                <dl className="mt-5 grid grid-cols-2 gap-3 border-t border-border pt-4 text-[13px] sm:grid-cols-4">
                  <div><dt className="text-muted-foreground">{bi("Total", "Total", lang)}</dt><dd className="font-semibold tabular-nums">{formatCurrency(status.total_amount)}</dd></div>
                  <div><dt className="text-muted-foreground">{bi("Terbayar", "Paid", lang)}</dt><dd className="font-semibold tabular-nums">{formatCurrency(status.paid_amount)}</dd></div>
                  <div><dt className="text-muted-foreground">{bi("Sisa", "Remaining", lang)}</dt><dd className="font-semibold tabular-nums">{formatCurrency(status.outstanding)}</dd></div>
                  <div><dt className="text-muted-foreground">{bi("Sisa DP", "Deposit due", lang)}</dt><dd className="font-semibold tabular-nums">{formatCurrency(status.dp_outstanding)}</dd></div>
                </dl>
              </div>
              <div className="rounded-2xl border border-border bg-card p-5" data-testid="group-status-units">
                <h3 className="flex items-center gap-1.5 text-[15px] font-semibold text-foreground"><Users size={15} /> {status.active_units} {bi("unit aktif", "active units", lang)}</h3>
                <div className="mt-2 divide-y divide-border">
                  {(status.units || []).map((u) => (
                    <div key={u.index} className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-[13px]">
                      <span className="text-foreground">#{u.index} · {u.vehicle_name || "-"}</span>
                      <span className="text-muted-foreground">{formatDateTime(u.start_datetime)} – {formatDateTime(u.end_datetime)}</span>
                      <span className="rounded-full bg-secondary px-2 py-0.5 text-[11.5px] text-secondary-foreground">{bookingStatusLabel(u.status, { lang })}</span>
                    </div>
                  ))}
                </div>
              </div>
              <Link to="/contact" className="inline-flex items-center gap-1.5 rounded-lg border border-border px-4 py-2.5 text-[13px] font-semibold text-foreground"
                data-testid="group-need-help"><MessageCircle size={14} /> {bi("Butuh bantuan / batal sebagian", "Need help / partial cancellation", lang)}</Link>
            </div>

            <div className="rounded-2xl border border-border bg-card p-6" data-testid="group-payment-panel">
              <h3 className="flex items-center gap-1.5 text-[15px] font-semibold text-foreground"><Landmark size={15} /> {bi("Pembayaran", "Payment", lang)}</h3>
              {due > 0 ? (
                <p className="mt-2 text-[13.5px] text-muted-foreground">
                  {status.dp_outstanding > 0 ? bi("DP grup yang perlu ditransfer", "Group deposit to transfer", lang) : bi("Sisa pembayaran", "Remaining balance", lang)}:{" "}
                  <b className="font-mono tabular-nums text-foreground" data-testid="group-amount-due">{formatCurrency(due)}</b>
                </p>
              ) : <p className="mt-2 text-[13.5px] text-muted-foreground" data-testid="group-no-balance">{bi("Tidak ada tagihan terbuka.", "No open balance.", lang)}</p>}
              {retained > 0 ? (
                <p className="mt-2 text-[13px] text-muted-foreground" data-testid="group-retained-cancelled">
                  {bi("Denda pembatalan ditahan", "Cancellation fee retained", lang)}: <b className="tabular-nums text-foreground">{formatCurrency(retained)}</b>
                </p>
              ) : null}
              {instruction ? (
                <p className="mt-2 text-[12.5px] leading-relaxed text-muted-foreground" data-testid="group-payment-instruction">{instruction}</p>
              ) : null}
              {accounts.length && due > 0 && openStatus ? (
                <div className="mt-3 space-y-2">
                  {accounts.map((a, i) => (
                    <div key={i} className="rounded-xl border border-border px-4 py-3 text-[13px]">
                      <p className="text-[12px] uppercase tracking-wide text-muted-foreground">{a.bank}</p>
                      <p className="font-mono font-semibold tabular-nums text-foreground">{a.number}</p>
                      <p className="text-[12px] text-muted-foreground">a/n {a.holder}</p>
                    </div>
                  ))}
                </div>
              ) : null}
              {status.can_upload_proof ? <ProofForm code={code} token={token} suggested={due} onDone={load} /> : null}
              {(status.proofs || []).length ? (
                <ul className="mt-4 space-y-2" data-testid="group-proof-list">
                  {status.proofs.map((p) => (
                    <li key={p.id} className="rounded-xl border border-border px-4 py-2.5 text-[12.5px]">
                      <span className="font-semibold text-foreground">{formatCurrency(p.amount_claimed)}</span> ·{" "}
                      {bi(...(PROOF_LABEL[p.status] || [p.status, p.status]), lang)} · {formatDateTime(p.created_at)}
                      {p.reject_reason ? <span className="block text-[hsl(var(--destructive))]">{p.reject_reason}</span> : null}
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          </div>
        ) : null}
      </section>
    </div>
  );
}
