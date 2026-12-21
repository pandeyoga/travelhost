# A2 — Audit statis domain KEUANGAN (putaran 1)

Snapshot kode: `src/` @ **9e4bb3d** (baca-saja). Tanggal: 2026-12-16. Penulis: subagen A2.
Semua bukti `berkas:baris` relatif root snapshot @ 9e4bb3d. Tidak ada DB yang disentuh.

---

## 0. Ringkasan untuk pemilik (bahasa awam)

1. **Sopir dan admin marketing bisa melihat nilai booking pelanggan lain** di halaman Dasbor (6 booking terbaru: nama pelanggan, total, status bayar). Ini persis kelas bug yang sudah "diperbaiki" di modul Booking, tetapi lolos di Dasbor. (A2-01)
2. **Ada tiga jalan pembatalan yang tidak membukukan uang**: hold yang kedaluwarsa otomatis dan pembatalan mandiri oleh pelanggan membatalkan booking walau pelanggan sudah membayar sebagian DP. Uangnya tetap tercatat sebagai "terbayar" di booking batal, tanpa refund, tanpa denda, tanpa void invoice. (A2-02)
3. **Laporan Laba-Rugi bukan laba-rugi akuntansi.** Pendapatan = uang masuk bulan itu (termasuk DP untuk perjalanan bulan depan), sedangkan sebagian biaya diakui saat terjadi (fee sopir, payroll, sewa mitra). Tidak ada buku besar/jurnal, tidak ada tutup buku, dan angka bulan lalu bisa berubah kapan saja. Untuk PT, ini perlu dikonfirmasi ke konsultan pajak/akuntan (PSAK 72). (A2-04)
4. **Nomor invoice/kwitansi tidak dijamin unik oleh database**, dan tahun pada nomor memakai jam UTC (invoice yang terbit 1 Januari pukul 00:00–06:59 WIB bernomor tahun sebelumnya). (A2-05)
5. **Tombol "Selaraskan status" di Rekonsiliasi dapat menghidupkan kembali invoice DP milik booking yang sudah dibatalkan dan direfund**, lalu invoice itu bisa terkirim lagi ke pelanggan via WhatsApp sebagai tagihan. (A2-06)
6. **Admin operasional memegang seluruh siklus uang sendirian** (catat pembayaran, terbitkan kwitansi, hapus biaya, buat & bayar pencairan fee sopir ke rekening yang ia ketik sendiri, setujui & bayar payroll). Tidak ada pemisahan tugas. (A2-09)

Jumlah temuan: **Kritis 1 · Tinggi 9 · Sedang 13 · Rendah 4** (27 total).

---

## 1. Metode & cakupan

**Cakupan berkas (dibaca penuh):** `services/pricing.py`, `promos.py`, `finance.py`, `finance_automation.py`,
`finance_export.py`, `booking_cancel.py`, `documents.py`, `numbering.py`, `counters.py`, `driver_fee_ledger.py`,
`payroll.py`, `payroll_report.py`, `driver_report.py`, `reports.py`, `analytics.py`, `subcharter.py`,
`refs.py`, `booking_flow.py` (bagian DP), `notifications.py` (bagian hold), `trips.py` (penyelesaian trip/fee),
`exporter.py` (invoice/report); router `payments.py`, `invoices.py`, `finance.py`, `expenses.py`, `driver_fees.py`,
`payroll.py`, `reports.py`, `subcharters.py`, `partners.py` (pelunasan), `booking_admin.py` (verifikasi bukti &
approve-hold), `booking_lifecycle.py` (approve/reject), `bookings.py` (create/group/cancel/reschedule),
`dashboard.py`, `maintenance.py` (biaya), `documents.py` (RBAC); `schemas*.py` (uang), `permissions_config.py`,
`dependencies.py`, `server.py` (indeks), `core_utils.py`. Frontend (spot-check): `features/app/Finance.jsx`,
`Dashboard.jsx`, `components/app/PaymentDialog.jsx`, `ReceiptsPanel.jsx`, `FinanceCashflow.jsx`,
`FinanceReceivables.jsx`, `FinanceReconciliation.jsx`, `lib/financeLabels.js`, `lib/statusLabels.js`.
Dokumen: `docs/03_DATA_MODEL.md`, `memory/INVARIANTS.md`, `scripts/verify_data_integrity.py`, `deploy/backup.sh`.

**Inventaris yang dipakai:** `inventaris/write_sites.json` (semua situs tulis koleksi uang), `status_literals.json`,
`routes.json` (peran per route), `ringkasan.md` §2 (indeks unik bisnis) — dicek ulang manual.

**Pendekatan (disebut per temuan):**
P1 model vs jalur tulis · P2 jalur baca vs tulis · P3 integritas referensial · P4 isolasi peran/identitas/indeks
unik/idempotensi · P5 invarian keuangan · P6 kontrak frontend · P7 waktu & uang.

**Eksperimen:** `putaran1/a2/a2_pure_checks.py` (fungsi murni, tanpa DB) → keluaran `putaran1/a2/a2_pure_checks.out`.
Blok BUKTI di sana dirujuk sebagai `[skrip:<ID>]`.

**Batasan:** tidak ada uji runtime/konkurensi (sudut B). Temuan balapan (race) dibuktikan dari kode (tidak ada
CAS/indeks), bukan dari eksekusi paralel — ditandai "dugaan kuat" bila hasil akhirnya bergantung perilaku Mongo.
Mongo standalone tanpa transaksi (brief) → setiap invarian yang hanya dijaga kode aplikasi dianggap **tidak dijaga**.

---

## 2. Tabel ringkas temuan

| ID | Sev | Judul singkat | Pendekatan | Bukti utama |
|---|---|---|---|---|
| A2-01 | **Kritis** | Dasbor membocorkan booking terbaru (nama pelanggan, total, status bayar) ke sopir & marketing | P4,P6 | `backend/routers/dashboard.py:41,71-74,88` |
| A2-02 | Tinggi | Hold kedaluwarsa & batal-mandiri pelanggan membatalkan booking berbayar tanpa refund/denda/void | P3,P5 | `backend/services/notifications.py:238-264`, `backend/services/booking_public.py:452-466` |
| A2-03 | Tinggi | `POST /payments` menerima `type=refund/penalty` bernilai positif → "refund" MENAIKKAN terbayar & pendapatan | P1,P5 | `backend/services/refs.py:43`, `backend/routers/payments.py:67,82-83,124` |
| A2-04 | Tinggi | Laba-rugi basis campuran (kas vs akrual), tanpa pendapatan diterima di muka, tanpa jurnal & tutup buku | P5,P2 | `backend/services/finance.py:85-91`, `finance_automation.py:51-60` |
| A2-05 | Tinggi | Nomor invoice/kwitansi/counter tanpa indeks unik; tahun nomor = UTC; nomor bolong | P4,P7 | `backend/services/numbering.py:127-134,225-251`, `counters.py:18-26`, `server.py:214-240` |
| A2-06 | Tinggi | Sinkron massal memundurkan invoice lunas → invoice DP booking batal bisa terkirim lagi sebagai tagihan | P2,P5 | `finance_automation.py:144-149,193-212`, `invoices.py:257-269` |
| A2-07 | Tinggi | Sub-charter confirm/settle tanpa CAS → COGS & pelunasan mitra ganda; pelunasan mitra tak masuk arus kas | P3,P4,P5 | `backend/routers/subcharters.py:179-215` |
| A2-08 | Tinggi | Sisa denda pembatalan "ditagih" tetapi tak bisa dicatat (payment ke booking batal ditolak) & tak masuk piutang | P2,P5 | `booking_cancel.py:55-83`, `payments.py:41-42` |
| A2-09 | Tinggi | Tanpa pemisahan tugas: ops_admin buat pencairan atas nama sopir ke rekening bebas lalu membayarnya sendiri | P4 | `backend/routers/driver_fees.py:34-39,81-97,122-161` |
| A2-10 | Tinggi | Hapus permanen invoice void (yang pernah terkirim), pengeluaran, perawatan berbiaya → hanya snapshot audit | P3 | `invoices.py:319-328`, `expenses.py:104-119`, `maintenance.py:278-289` |
| A2-11 | Sedang | Tanggal kas/periode laporan = string UTC; dokumen = WIB | P7,P2 | `finance.py:85`, `finance_automation.py:219` `[skrip:WIB-1]` |
| A2-12 | Sedang | Pendapatan per unit/sopir = `trips.revenue` snapshot; tak ikut reprice; trip batal ikut dihitung | P2,P3 | `dispatch.py:255`, `bookings.py:659-661`, `analytics.py:199-215` |
| A2-13 | Sedang | Piutang memuat permintaan web `pending`/`hold`, tanpa write-off, aging pakai tanggal berangkat, dibatasi 1000 baris | P2,P5 | `finance.py:132-156` |
| A2-14 | Sedang | Tak ada jalur koreksi pembayaran, penyesuaian tagihan, kelebihan bayar, PPh 23 | P5,P1 | `routers/payments.py` (hanya GET/POST), `schemas.py:92-99` |
| A2-15 | Sedang | Refund dicatat sebagai kas keluar saat keputusan batal, tanpa status/bukti transfer | P3,P5 | `booking_cancel.py:32-50` |
| A2-16 | Sedang | Invoice tak ikut perubahan harga; void→draft dibuka ulang tanpa cek tumpang-tindih | P5,P3 | `invoices.py:32-33,285-289`, `bookings.py:634-651` `[skrip:INV-OVL]` |
| A2-17 | Sedang | DP 0% dibaca 30% di DP-gate pembayaran & auto-expire hold | P7 | `payments.py:133-135`, `notifications.py:242-244` `[skrip:DP-0]` |
| A2-18 | Sedang | Payroll: cek tumpang-tindih periode non-atomik; PATCH payout tanpa CAS & tanpa audit | P4,P5 | `routers/payroll.py:81-95,119-141` |
| A2-19 | Sedang | Field BI yatim `customers.total_trips` (selalu 0); status hold/pending hilang dari laporan | P1,P2 | `analytics.py:314`, `reports.py:14` |
| A2-20 | Sedang | Arus kas: "Saldo Akhir" = kumulatif 6 bulan mulai 0; kas keluar mitra salah tanggal; pelunasan mitra tak dibaca | P2,P6 | `finance_automation.py:228-259`, `FinanceCashflow.jsx:43` |
| A2-21 | Sedang | Pemotongan diam-diam (`to_list` 2000/5000, `$limit` 1000) di AR/rekonsiliasi/P&L | P7 | `finance.py:141`, `finance_automation.py:41,158-159` |
| A2-22 | Sedang | Tidak ada PPN/PPh/NPWP pelanggan/e-Faktur; meterai statis; landing menjanjikan "Faktur & PPN" | P1 | `doc_layout.py:46,74`, `landing_templates.py:224,243` |
| A2-23 | Sedang | Sopir bersaldo fee bisa dihapus → utang ke sopir yatim | P3 | `routers/drivers.py:168-186`, `driver_fees.py:110` |
| A2-24 | Rendah | Enum liar & drift dokumen (method `refund`, `ewallet`, `selesai`, `invoices.type`, HANDOFF hilang) | P1 | `booking_cancel.py:43`, `documents.py:18`, `docs/03_DATA_MODEL.md:59-62,159` |
| A2-25 | Rendah | Uang `float` di beberapa jalur tulis; pembulatan half-to-even | P7 | `subcharter.py:100`, `core_utils.py:36-44` `[skrip:ROUND]` |
| A2-26 | Rendah | Tanggal/periode input bebas; `period` langsung ke `$regex` | P7 | `schemas_ops.py:91`, `finance.py:85` |
| A2-27 | Rendah | Jendela crash & celah audit (inc-sebelum-insert, approve-sebelum-expense, index/audit gagal ditelan) | P5,P3 | `payments.py:58-101`, `server.py:308-309` |

---

## 3. Rincian temuan

### A2-01 — Dasbor membocorkan booking terbaru ke sopir & marketing · **Kritis** · P4, P6
**Status:** terbukti (kode backend + frontend).
**Bukti:**
- `backend/routers/dashboard.py:40-41` — `GET /api/dashboard` hanya `Depends(get_current_user)` (semua peran; dikonfirmasi `inventaris/routes.json`: roles `driver, marketing_admin, ops_admin, owner`).
- `backend/routers/dashboard.py:71-74` — `recent = db.bookings.find({}, {code, customer_name, vehicle_name, start_datetime, total_amount, payment_status, status}).sort(created_at).to_list(6)` tanpa `scope_bookings_query`.
- `backend/routers/dashboard.py:88` — `recent_bookings` masuk `base` untuk SEMUA peran; padahal `:90-93` sudah menyaring `total_revenue/outstanding_ar` hanya untuk owner/ops (bukti niat penyaringan).
- `frontend/src/features/app/Dashboard.jsx:65,140-147` — menampilkan `{b.code} · {b.customer_name}` dan `formatCurrency(b.total_amount)` tanpa cek peran.
- `backend/services/rbac_scope.py:3-10` menyatakan sopir yang melihat "nama pelanggan, nominal total & terbayar" semua booking adalah bug (INV-RBAC-05).
**Akibat:** sopir & admin marketing melihat nama pelanggan + nilai transaksi + status bayar booking yang bukan haknya (UU PDP: data pribadi + data keuangan pelanggan). Cakupan terbatas 6 booking terbaru, tetapi bergulir setiap ada booking baru — dalam sebulan sopir bisa melihat hampir semua booking.
**Perbaikan:** terapkan `scope_bookings_query` pada `recent`, dan proyeksikan `total_amount/payment_status` hanya untuk `is_manager(user)`. Tambah kasus ke `verify_rbac_runtime.py` (driver/marketing memanggil `/api/dashboard` → tak ada booking orang lain/nominal).

### A2-02 — Hold kedaluwarsa & batal-mandiri pelanggan membatalkan booking berbayar tanpa pembukuan · **Tinggi** · P3, P5
**Status:** terbukti (kode).
**Bukti:**
- Jalur resmi: `backend/routers/bookings.py:537-544` menolak bila `terbayar − refund > denda` ("uang tertahan tanpa dasar"), lalu `:571` memanggil `post_cancellation` (void invoice, refund negatif, invoice denda). `backend/routers/booking_lifecycle.py:123-125` menolak *reject* bila `paid_amount > 0`.
- Jalur 1 (scheduler): `backend/services/notifications.py:238-264` — hold lewat batas dengan `0 < paid < dp_amount` (mis. DP parsial yang sudah diverifikasi) → `$set status=cancelled` (`:262-264`). Tidak ada refund, tidak ada void invoice, tidak ada invoice denda, tidak ada `record()` audit.
- Jalur 2 (publik, bertoken): `backend/services/booking_public.py:452-466` (`cancel_public`) — hanya memeriksa status `hold/pending` dan bukti *pending*; tidak memeriksa `paid_amount`. `:374` `can_cancel` juga tak memperhitungkan uang yang sudah masuk.
**Akibat:** uang pelanggan tetap di `paid_amount` booking batal; masuk "pendapatan" (Σ payments) tanpa dasar denda; invoice DP tetap `sent/partial` (terbuka); booking batal dikecualikan dari piutang sehingga tak ada laporan yang menyorotnya. Sengketa pelanggan ("DP saya ke mana?") tanpa catatan.
**Perbaikan:** satu SSOT pembatalan: kedua jalur memanggil `post_cancellation` dengan kebijakan default (mis. refund penuh atau "menunggu keputusan refund"), atau menolak/menahan pembatalan bila `paid_amount > 0` (seperti `reject_booking`) dan membuat tugas ops. Tambah invarian: `status=cancelled ⇒ paid_amount ≤ cancellation_fee` (diperiksa `verify_data_integrity.py`).

### A2-03 — `POST /payments` menerima `type=refund/penalty` positif · **Tinggi** · P1, P5
**Status:** terbukti (kode) `[skrip:REF-1]`.
**Bukti:**
- `backend/services/refs.py:43` — `PAYMENT_TYPES = ("dp","settlement","refund","penalty")` dipakai validasi `backend/routers/payments.py:82-83`.
- `backend/schemas.py:288` — `amount: float = Field(gt=0)`; `payments.py:67` — `$inc paid_amount: +amount` tanpa melihat `type`.
- `payments.py:122-124` — WA ke pelanggan berlabel "pengembalian" untuk `type=refund`; `:132-136` refund positif bahkan bisa mempromosikan hold → confirmed.
- Pembanding: refund sah hanya dibuat `backend/services/booking_cancel.py:38-47` (amount NEGATIF, method `refund`).
- `backend/routers/invoices.py:342,359` mengecualikan refund dari kwitansi (`type=="refund"`) — refund positif ini tetap tampil di daftar kwitansi tetapi tak bisa diterbitkan.
**Akibat:** satu panggilan API (UI `PaymentDialog.jsx:16` hanya menawarkan dp/settlement, tetapi API & agen/integrasi bebas) mencatat "pengembalian" sebagai UANG MASUK: terbayar naik, pendapatan naik, pelanggan diberi tahu ada pengembalian. Invarian INV-2 tetap "hijau" karena Σ payments = paid → tidak terdeteksi. `penalty` positif hanya bisa dicatat sampai total booking (guard `:58-69`), jadi denda di atas harga sewa tak bisa dicatat sama sekali.
**Perbaikan:** `POST /payments` hanya menerima `dp|settlement`; refund lewat endpoint khusus yang memposting amount negatif + alasan + bukti; denda lewat penyesuaian tagihan (lihat A2-14).

### A2-04 — Laba-rugi basis campuran, tanpa jurnal & tutup buku (PSAK 72) · **Tinggi** · P5, P2
**Status:** terbukti (kode); dampak regulasi **perlu dikonfirmasi ke konsultan**.
**Bukti (basis per komponen):**
| Komponen | Kapan diakui | Bukti |
|---|---|---|
| Pendapatan | saat uang masuk (`payments.paid_at`), termasuk DP perjalanan bulan depan & refund negatif | `services/finance.py:85`, `finance_automation.py:51-55`, `reports.py:52`, `analytics.py:95` |
| Fee sopir | akrual saat trip selesai (`paid=False`) | `services/driver_fee_ledger.py:21-41` |
| Payroll | akrual saat payout disetujui | `services/payroll.py:147-162`, `routers/payroll.py:161` |
| Sewa mitra (COGS) | saat sub-charter DIKONFIRMASI (bisa jauh sebelum perjalanan) | `services/subcharter.py:89-108` |
| Perawatan | saat `done` (tanggal `completed_at` bebas) | `finance_automation.py:28-35,69-80` |
| Biaya manual | `created_at` (saat diketik, tidak ada tanggal transaksi) | `routers/expenses.py:48-58`, `finance.py:89` |
- Tidak ada koleksi jurnal/buku besar/akun (78 koleksi di `inventaris/ringkasan.md` §1; tidak ada `journal`, `ledger`, `accounts`, `periods`). Tidak ada konsep `period_close/locked`: `expenses` bisa diubah/dihapus kapan saja (`routers/expenses.py:68-119`), perawatan selesai bisa diubah biaya/dihapus (`routers/maintenance.py:206-242,278-289`), invoice void bisa dihapus (`invoices.py:319-328`).
- `per_unit` di P&L yang sama memakai basis berbeda lagi (trip selesai × `trips.revenue`, `finance_automation.py:85-104`) → Σ pendapatan per unit ≠ pendapatan header pada halaman yang sama.
**Akibat:** (1) laba bulan DP diterima terlalu tinggi, bulan perjalanan terlalu rendah; biaya sewa mitra bisa jatuh di bulan sebelum pendapatannya → laba per bulan menyesatkan. (2) Tidak ada neraca, kas/bank, utang/piutang sebagai akun → tidak bisa direkonsiliasi ke mutasi bank. (3) Laporan bulan yang sudah "ditutup" bisa berubah diam-diam. PSAK 72: DP = liabilitas kontrak; pendapatan sewa diakui sepanjang masa sewa/saat jasa selesai. Untuk PT wajib pembukuan (UU KUP) — basis kas murni umumnya tidak memadai (**perlu dikonfirmasi ke konsultan**).
**Perbaikan:** (a) jangka pendek: beri label jujur "Penerimaan kas" vs "Pendapatan diakui (trip selesai)"; hitung pendapatan akrual dari booking `completed` per `end_datetime` WIB + saldo "DP diterima di muka" (paid booking yang belum selesai). (b) Tambah `expense_date` dan kunci periode (`finance_periods{month, closed_at}`) yang menolak tulis/hapus bertanggal di periode tertutup. (c) Jangka menengah: jurnal double-entry minimal (kas/bank, piutang, pendapatan diterima di muka, pendapatan, beban, utang sopir/mitra) yang ditulis dari setiap event uang — atau ekspor terstruktur ke software akuntansi.

### A2-05 — Nomor dokumen keuangan tidak dijamin unik; tahun nomor UTC; nomor bolong · **Tinggi** · P4, P7
**Status:** indeks: terbukti; nomor ganda: **dugaan kuat** (bergantung balapan); tahun UTC: terbukti `[skrip:NUM-1]`.
**Bukti:**
- Tidak ada indeks unik `invoices.number`, `payments.receipt_no`, `counters.id` (`backend/server.py:214-240`; `inventaris/ringkasan.md` §2: invoices "tidak ada", counters "tidak ada", payments hanya `idempotency_key`). Dokumen menyatakan INV-8 "unik" (`docs/03_DATA_MODEL.md:164`) — dijaga hanya oleh pemeriksa pasca-kejadian `scripts/verify_data_integrity.py:220-227` yang tak ada di `scripts/gate.sh` (hanya `seed_reset.sh:29`).
- `backend/services/counters.py:18-26` — `find_one_and_update(upsert=True)` tanpa indeks unik `id`: dua permintaan pertama pada scope baru (tahun/bulan/hari baru) dapat menyisipkan dua dokumen counter → keduanya `seq=1`.
- `backend/services/numbering.py:239-243` — `start` diterapkan non-atomik (`next_seq` lalu `$set seq=start`). `:245-250` cek "nomor sudah dipakai" hanya melihat dokumen yang SUDAH tersimpan (balapan → keduanya lolos). Kunci invoice hanya per-booking (`invoices.py:107`), jadi dua booking berbeda bisa bersamaan.
- `numbering.py:127-134,141-143` & `:228` — periode reset & token YYYY/MM/DD dari `datetime.now(timezone.utc)` → invoice 1 Jan 2027 01:05 WIB = `INV-2026-0001` pada scope `invoice:2026`.
- Nomor bolong: kwitansi — nomor dibangkitkan (`invoices.py:363`) SEBELUM CAS (`:366`); yang kalah membuang nomor. Invoice draft/void dapat dihapus (`:319-328`).
**Akibat:** dua dokumen legal bernomor sama (bersyarat, tidak terdeteksi gate); nomor tahun salah pada jam awal tahun/bulan WIB; urutan bernomor bolong tanpa catatan pembatalan (pemeriksa/konsultan pajak biasanya meminta penjelasan).
**Perbaikan:** indeks unik `invoices.number`, `payments.receipt_no` (partial: string), `counters.id`; tangani `DuplicateKeyError` dengan ambil nomor berikutnya. Periode & token tanggal pakai `BUSINESS_TZ`. Kwitansi: CAS dulu (`receipt_no: "pending"`), baru bangkitkan nomor; jangan hapus invoice bernomor (void saja). Pindahkan `verify_data_integrity.py` ke gate.

### A2-06 — Sinkron massal memundurkan invoice lunas; invoice DP booking batal bisa ditagihkan lagi · **Tinggi** · P2, P5
**Status:** terbukti (kode) `[skrip:INV-SYNC]`.
**Bukti:**
- Dua sinkron dengan semantik berbeda: `backend/services/documents.py:321-332` hanya maju (tak pernah menurunkan `paid`); `backend/services/finance_automation.py:144-149` mengembalikan `"sent"` bila porsi bayar 0 walau status sekarang `paid`; dipakai `sync_invoice_statuses` `:193-212` (tombol "Selaraskan", `FinanceReconciliation.jsx:34`).
- Pembatalan hanya mem-void invoice TERBUKA (`booking_cancel.py:24-27`); invoice DP `paid` dibiarkan, lalu refund negatif menurunkan Σ payments (`:38-50`).
- Rekonsiliasi kemudian menandai invoice itu `belum` (mismatch) → pengguna menekan Selaraskan → status `paid → sent`.
- `backend/routers/invoices.py:257-269` — untuk booking batal, kirim-WA memilih invoice berstatus `OPEN_STATUS` terbaru → invoice DP yang "hidup lagi" terkirim sebagai tagihan ("Jatuh tempo …", `:218-230`).
**Akibat:** pelanggan yang sudah batal & direfund menerima tagihan DP; status invoice di laporan berubah tanpa uang bergerak; `invoices_unpaid` naik (`routers/finance.py:219`).
**Perbaikan:** satu fungsi sinkron (SSOT) yang tidak menyentuh invoice booking `cancelled` dan tidak menurunkan `paid` tanpa jejak; saat pembatalan, invoice `paid` milik booking batal diberi penanda `settled_then_refunded` (atau credit note) alih-alih dibiarkan ikut sinkron.

### A2-07 — Sub-charter: COGS & pelunasan mitra bisa ganda; pelunasan tak masuk arus kas · **Tinggi** · P3, P4, P5
**Status:** CAS hilang: terbukti; hasil ganda: dugaan kuat (perlu klik/permintaan paralel).
**Bukti:**
- `backend/routers/subcharters.py:179-197` — `confirm`: baca `status=="requested"` (`:185`), buat expense COGS (`:187`), lalu `update_one({"id"})` tanpa filter status (`:188-189`). Dua confirm paralel → 2 expense `sewa_mitra`, `expense_id` hanya menyimpan satu.
- Expense ganda yatim tak bisa dihapus manual karena `subcharter_id` termasuk `PROTECTED_KEYS` (`services/driver_fee_ledger.py:105-111`, `routers/expenses.py:110-112`); `cancel` hanya menghapus yang tercatat di `expense_id` (`services/subcharter.py:111-119`).
- `subcharters.py:200-215` — `settle`: cek status lalu `insert partner_settlements` sebesar `cost` penuh tanpa CAS dan tanpa memperhitungkan pelunasan parsial yang sudah dicatat via `routers/partners.py:112-134` (yang juga tak dibatasi sisa AP) → AP negatif (`services/subcharter.py:27-33`).
- Arus kas tidak membaca `partner_settlements` sama sekali (`finance_automation.py:216-274`); kas keluar mitra = expense `sewa_mitra` pada `created_at` (saat konfirmasi).
- `services/subcharter.py:100` — COGS `float(cost)` (bukan `money()`); `:95` memilih trip apa pun milik booking (bisa trip batal).
**Akibat:** beban sewa mitra ganda di P&L & laba trip; utang mitra salah; kas keluar dilaporkan di tanggal konfirmasi, bukan tanggal transfer.
**Perbaikan:** CAS `{"id", "status": "requested"}` sebelum membuat expense (pola `routers/payroll.py:158`); settle = CAS `confirmed→settled` + nominal = sisa AP; cap pelunasan manual ≤ sisa; arus kas membaca `partner_settlements.paid_at` (dan COGS tetap akrual di P&L).

### A2-08 — Sisa denda pembatalan "ditagih" tetapi tak bisa dicatat · **Tinggi** · P2, P5
**Status:** terbukti (kode) `[skrip:CFEE]`.
**Bukti:** `backend/services/booking_cancel.py:55-83` — bila uang tertahan < denda, invoice denda dibuat `partial/sent` (`:60-61`, komentar "sisa ditagih"). Tetapi `backend/routers/payments.py:41-42` menolak pembayaran untuk booking `cancelled`, dan `services/finance.py:136` mengecualikan booking batal dari piutang. `backend/routers/invoices.py:261-263` justru mendukung pengiriman invoice denda terbuka ke pelanggan via WA.
**Akibat:** sistem menagih pelanggan uang yang tidak bisa ia bukukan saat dibayar → kas diterima di luar buku, atau invoice denda terbuka selamanya (rekonsiliasi "sebagian/belum", `invoices_unpaid` tak pernah turun). Contoh umum: DP 300 rb, denda 500 rb, refund 0.
**Perbaikan:** izinkan pembayaran `type=penalty` untuk booking batal hingga sisa denda (guard terhadap `cancellation_fee − retained`), dan masukkan invoice denda terbuka ke piutang (AR berbasis invoice, bukan booking).

### A2-09 — Tanpa pemisahan tugas (ops_admin memegang seluruh siklus uang) · **Tinggi** · P4
**Status:** terbukti (kode).
**Bukti:**
- `backend/permissions_config.py:38` — `finance: {owner, ops_admin}`; `:19` `driver-workspace` juga memuat ops_admin.
- `backend/routers/driver_fees.py:34-39` — owner/ops boleh menunjuk `driver_id` lain; `:81-97` rekening tujuan (`bank_name/account_number/account_name`) diambil dari body bebas, bukan dari profil sopir; `:122-161` pembayar bisa orang yang sama dengan pengaju (`requested_by` tidak dibandingkan dengan `paid_by`).
- Pola sama: payroll generate→approve→pay oleh satu orang (`routers/payroll.py:69-187`, tanpa `approver ≠ creator`); catat pembayaran + terbitkan kwitansi; hapus pengeluaran (`expenses.py:104-119`); void lalu hapus invoice (`invoices.py:272-328`).
**Akibat:** satu akun ops dapat mengalihkan saldo fee sopir ke rekening sendiri (bukti transfer apa pun diterima sebagai gambar), atau menghapus jejak biaya. Hanya audit log yang merekam (detektif, bukan preventif).
**Perbaikan:** rekening pencairan wajib dari profil sopir (perubahan rekening butuh owner); `paid_by ≠ requested_by` dan `approver ≠ generator` untuk payroll; hapus/void dokumen bernomor hanya owner; notifikasi ke sopir saat pencairan atas namanya dibuat/dibayar.

### A2-10 — Hapus permanen catatan keuangan bernomor/bukti · **Tinggi** · P3
**Status:** terbukti (kode). Severity diturunkan dari Kritis karena audit log menyimpan snapshot `before`.
**Bukti:** `backend/routers/invoices.py:319-328` — invoice `void` (yang bisa berasal dari `sent`/`partial`, `:32-33`) dapat dihapus permanen; `routers/expenses.py:104-119` (pengeluaran manual), `routers/maintenance.py:278-289` (perawatan `done` berbiaya), `routers/payroll.py:190-201` (draft), `routers/subcharters.py:227-237`. Audit menyimpan snapshot terpotong per nilai 2000 karakter (`services/audit.py:26,79-80`); kegagalan audit ditelan (`:86-87`). Backup 14 hari (`deploy/backup.sh:10,38`).
**Akibat:** dokumen yang pernah dikirim ke pelanggan hilang dari modul Keuangan; laporan bulan lalu berubah; UU KUP mewajibkan simpan pembukuan & dokumen dasar 10 tahun (**perlu dikonfirmasi**).
**Perbaikan:** soft-delete (`deleted_at/deleted_by/reason`) + kecualikan dari laporan; dokumen bernomor tidak pernah dihapus (void saja); hapus biaya di periode tertutup ditolak (A2-04).

### A2-11 — Periode laporan & tanggal kas memakai string UTC · **Sedang** · P7, P2
**Status:** terbukti `[skrip:WIB-1]`.
**Bukti:** `paid_at`/`created_at` disimpan ISO UTC (`core_utils.py:32-33`). Periode dicocokkan dengan `$regex "^YYYY-MM"` atau `$substrBytes 0..7`: `services/finance.py:83-89`, `finance_automation.py:49-58,219,230,238`, `reports.py:48-50,63-68`, `routers/dashboard.py:60-62`, `payroll_report.py:29,69,92-97`, `driver_report.py:24-38`; rentang BI memakai tanggal UTC (`analytics.py:21-22,54-55`); payroll `_in_period` memakai `end_at[:10]` UTC (`services/payroll.py:55-61`). Sebaliknya dokumen mencetak WIB (`services/documents.py:31-44`) dan frontend memilih bulan dengan waktu lokal (`lib/financeLabels.js:11-19`).
**Akibat:** transaksi 00:00–06:59 WIB tanggal 1 masuk bulan sebelumnya: kwitansi bertanggal "1 Januari 2027" tercatat di P&L/arus kas Desember 2026; trip selesai pukul 05:00 WIB tanggal 1 masuk payroll bulan lalu.
**Perbaikan:** satu helper `business_month(iso)`/`period_bounds_wib(YYYY-MM)` → filter rentang `$gte/$lt` dengan batas WIB yang dikonversi ke UTC (sudah ada pola `services/geo.py`).

### A2-12 — Pendapatan per unit/sopir dari `trips.revenue` snapshot; trip batal ikut terhitung · **Sedang** · P2, P3
**Status:** terbukti.
**Bukti:** `trips.revenue` = total booking saat trip dibuat (`routers/dispatch.py:255`, `routers/driver.py:108` sebagai float). Jadwal ulang menghitung ulang harga tetapi hanya memperbarui `vehicle_id/dest_name` trip (`routers/bookings.py:634-651,659-661`). Pembaca: `analytics.fleet_roi` & `driver_performance` memfilter `created_at` tanpa status → trip `cancelled` ikut (`analytics.py:199-215,246-256`); `driver_report.py:36-46` menjumlah `revenue` semua status; `finance.profit_loss.by_trip` semua trip tanpa periode/status (`finance.py:103-119`); `payroll.commission_pct` memakai `trips.revenue` (`services/payroll.py:71-82`). Tiga definisi "pendapatan per unit" berbeda (P&L: completed+end_at; BI: created_at semua status; laporan sopir: bulan efektif semua status).
**Akibat:** ROI armada & peringkat sopir menggelembung oleh trip batal; komisi % sopir dihitung dari harga lama setelah reprice.
**Perbaikan:** satu fungsi "pendapatan trip diakui" (trip `completed`, nilai dari booking saat selesai); perbarui `trips.revenue` saat reprice/approve; semua laporan memakai fungsi itu.

### A2-13 — Piutang (AR) berbasis booking terlalu lebar · **Sedang** · P2, P5
**Status:** terbukti.
**Bukti:** `services/finance.py:132-156` — semua booking `status != cancelled` dengan `total > paid`: termasuk `pending` (permintaan web yang belum disetujui; `booking_public.py:180,202` menyimpan total) dan `hold`. Tidak ada write-off (booking `completed` belum lunas menumpuk selamanya). `$limit 1000` (`:141`) sebelum menjumlah `total_outstanding` → berbeda dari dasbor yang tanpa batas (`routers/dashboard.py:64-69`). Aging memakai `start_datetime`, bukan `invoices.due_at` (`analytics.py:293-308`); "overdue" = sudah lewat tanggal berangkat (`finance_automation.py:286-293`); `remind-all` mengirim WA tagihan ke semua item itu (`:329-336`) — termasuk permintaan `pending` yang tak pernah disetujui.
**Akibat:** piutang dilebih-lebihkan; pengingat tagihan terkirim ke calon pelanggan yang permintaannya tak pernah di-ACC.
**Perbaikan:** AR = booking `confirmed/ongoing/completed` (opsional `hold` terpisah sebagai "menunggu DP"); aging dari `due_at` invoice terbuka; mekanisme write-off ber-audit; total dihitung di pipeline tanpa `$limit`.

### A2-14 — Tidak ada jalur koreksi & penyesuaian tagihan · **Sedang** · P5, P1
**Status:** terbukti.
**Bukti:** `routers/payments.py` hanya `GET/POST` (`:24-35`) — tak ada void/koreksi pembayaran salah booking/salah nominal. Refund hanya sekali per booking dan hanya saat batal (`booking_cancel.py:34-37`). `BookingUpdate` sengaja tanpa harga (`schemas.py:92-99`) → tak ada cara menambah biaya (jam tambahan, BBM, kerusakan, denda keterlambatan) selain jadwal ulang. Guard `paid + amount ≤ total` (`payments.py:58-69`) membuat kelebihan bayar riil tak bisa dicatat. Tidak ada jenis "potongan PPh 23" → pelanggan korporat yang memotong 2% tak pernah "lunas".
**Akibat:** staf "memperbaiki" lewat jalur lain (batal + refund, edit DB langsung) yang merusak laporan; uang nyata ≠ catatan.
**Perbaikan:** endpoint reversal pembayaran (posting negatif berpasangan + alasan, owner), penyesuaian tagihan ber-audit (baris add-on/charge), jenis settlement non-kas (`withholding_pph23` dengan nomor bukti potong), kredit pelanggan untuk kelebihan bayar.

### A2-15 — Refund dicatat sebagai kas keluar tanpa status/bukti transfer · **Sedang** · P3, P5
**Status:** terbukti.
**Bukti:** `booking_cancel.py:38-50` — payment negatif `paid_at = ts` (saat pembatalan) tanpa rekening tujuan, bukti, status `pending/paid`. Pembanding: pencairan fee sopir wajib bukti & CAS (`driver_fees.py:122-152`).
**Akibat:** arus kas menunjukkan uang keluar sebelum benar-benar ditransfer; tak ada daftar "refund belum dibayar"; tak ada bukti bila pelanggan menyengketakan.
**Perbaikan:** `refunds{status: requested|paid, account, proof_url, paid_at}`; payment negatif diposting saat `paid`.

### A2-16 — Invoice tak ikut perubahan harga; invoice void dibuka ulang menumpuk · **Sedang** · P5, P3
**Status:** terbukti `[skrip:INV-OVL]`.
**Bukti:** jadwal ulang mengubah `total_amount` (`routers/bookings.py:634-651`) tetapi invoice menyimpan snapshot `subtotal/amount/items` (`invoices.py:96-99,149-157`). Invoice terbuka bernominal lama > sisa baru tak pernah tertutup dan memblokir invoice baru (`invoices.py:111-115,124-129`). `void → draft` (`invoices.py:32-33,285-289`) tanpa cek rentang `[paid_before, paid_before+amount]` yang sudah ditagih invoice lain → dua invoice `paid` atas uang yang sama setelah sinkron (`documents.py:310-332`); `total_invoiced` rekonsiliasi ganda (`finance_automation.py:186`).
**Perbaikan:** saat reprice, void otomatis invoice terbuka (atau terbitkan revisi); `void→draft` menolak bila rentang tumpang-tindih dengan invoice non-void lain.

### A2-17 — DP 0% dibaca 30% · **Sedang** · P7
**Status:** terbukti `[skrip:DP-0]`.
**Bukti:** `hold_fields` & `dp_amount_for` menyimpan DP 0 untuk 0% (`services/booking_flow.py:166-174`, `services/pricing.py:218-226`; `invoices.py:66` "0 = sah"). Tetapi `routers/payments.py:133-135` dan `services/notifications.py:242-244` memakai `float(dp_percent or 30)` bila `dp_amount <= 0`.
**Akibat:** konfigurasi DP 0% (mis. pelanggan korporat) tetap menahan konfirmasi sampai 30% dibayar, dan hold dibatalkan otomatis bila bayar < 30% (atau belum bayar).
**Perbaikan:** satu fungsi `dp_required(booking)` (None→default, 0→0) dipakai pembayaran, scheduler, frontend `lib/bookingRules.js`.

### A2-18 — Payroll: periode tumpang-tindih non-atomik; PATCH tanpa CAS/audit · **Sedang** · P4, P5
**Status:** terbukti (kode); payout ganda = dugaan kuat (paralel).
**Bukti:** `routers/payroll.py:81-95` dan `services/payroll.py:193-202` — cek tumpang-tindih lalu insert, tanpa kunci/indeks → generate paralel = 2 payout → 2 expense gaji saat disetujui. `routers/payroll.py:119-141` — `update_payout` membaca `draft` lalu `update_one({"id"})` tanpa filter status (approve di antara keduanya → total payout ≠ expense) dan TANPA `record()` audit. Periode hanya `min_length=8` (`schemas.py:780-781,786-787`); `commission_pct_revenue` tanpa batas atas (`schemas.py:763`).
**Perbaikan:** `named_lock("payroll:<driver>")` + CAS status pada PATCH + audit; validasi tanggal ISO & persen ≤ 100.

### A2-19 — Field BI yatim & status hilang dari laporan · **Sedang** · P1, P2
**Status:** terbukti.
**Bukti:** `customers.total_trips` hanya ditulis 0 saat dibuat (`routers/customers.py:49`, `services/identity.py:78`), tak pernah dinaikkan (grep seluruh backend). Pembaca: `analytics.retention` (`analytics.py:314` → "pelanggan kembali" & `repeat_rate` selalu 0), `reports.top_customers` (`reports.py:112-120`). `reports.BOOKING_STATUSES` tanpa `hold/pending` (`reports.py:14,85-89`) → jumlahnya hilang dari breakdown (juga dicatat `inventaris/ringkasan.md` §3). `channels_roi` memakai `leads.value` (estimasi) sebagai "revenue" ROAS (`analytics.py:161-162`).
**Perbaikan:** hitung `total_trips` dari booking `completed` (atau ganti pembaca dengan agregasi); lengkapi status; beri label "nilai estimasi lead" pada ROAS atau pakai booking terkait.

### A2-20 — Arus kas: "Saldo Akhir" bukan saldo kas · **Sedang** · P2, P6
**Status:** terbukti.
**Bukti:** `finance_automation.py:250-259` — `balance` mulai 0 pada awal jendela 6 bulan; ditampilkan "Saldo Akhir"/"Saldo" (`frontend/src/components/app/FinanceCashflow.jsx:33-43,77-85`) dan diproyeksikan (`:261-271`). Kas keluar: expense manual pada `created_at`, sewa mitra pada konfirmasi, pelunasan mitra tidak dibaca, refund pada keputusan batal (A2-07, A2-15).
**Akibat:** owner membaca angka yang terlihat seperti saldo bank tetapi bukan; proyeksi kas berdasar angka itu.
**Perbaikan:** ganti label "Net kumulatif 6 bulan"; untuk saldo nyata butuh akun kas/bank + saldo awal (A2-04).

### A2-21 — Pemotongan diam-diam pada agregasi · **Sedang** · P7
**Status:** terbukti (kode); dampak muncul setelah data tumbuh.
**Bukti:** `finance.py:141` (`$limit 1000` AR lalu dijumlah), `finance.py:105,109`, `finance_automation.py:41` (`_payments_by_booking` 5000 booking — booking ke-5001 dianggap belum bayar di rekonsiliasi), `:158-159` (invoice 2000, booking 5000), `:71,89,101,244`, `analytics.py:201,221`, `services/payroll.py:67`, `driver_fees.py:43-44`.
**Perbaikan:** agregasi tanpa batas di pipeline (`$group`) atau paginasi eksplisit + peringatan "data terpotong".

### A2-22 — Pajak & meterai belum dimodelkan · **Sedang** · P1 · **perlu dikonfirmasi ke konsultan**
**Bukti:** tidak ada PPN/PPh/NPWP pelanggan/e-Faktur di skema invoice (`routers/invoices.py:149-157`); hanya NPWP perusahaan di kop (`services/doc_layout.py:46`, `pdf_layout.py:89`). Meterai = opsi statis `show_materai: False` (`doc_layout.py:74`, `pdf_layout.py:255-256`), tidak terkait nominal (UU 10/2020: dokumen penerimaan uang > Rp5 juta). Template landing menjanjikan "Faktur & PPN" dan "faktur pajak resmi" (`services/landing_templates.py:224,243`).
**Akibat:** bila perusahaan PKP, invoice tidak memenuhi syarat faktur; kwitansi > Rp5 juta tanpa penanda meterai; janji pemasaran tak didukung sistem. Sewa kendaraan oleh pelanggan badan umumnya kena PPh 23 (lihat A2-14).
**Perbaikan:** konfirmasi status PKP & perlakuan PPN jasa sewa vs angkutan; tambah field pajak per invoice; tanda meterai otomatis bila nominal > Rp5 juta (atau e-Meterai).

### A2-23 — Sopir bersaldo fee bisa dihapus · **Sedang** · P3
**Bukti:** `routers/drivers.py:168-186` hanya menolak bila ada booking aktif; tidak memeriksa saldo fee (`earned − paid − requested`) atau pencairan `requested`. Setelah dihapus, `fee_balances` menampilkan "(sopir terhapus)" (`driver_fees.py:110`) dan akun sopir tak lagi bisa `resolve_driver` untuk mengajukan pencairan (`services/rbac_scope.py:24-33`).
**Perbaikan:** tolak hapus bila saldo ≠ 0 atau ada pencairan terbuka; gunakan nonaktif.

### A2-24 — Enum liar & drift dokumen · **Rendah** · P1
**Bukti:** `payments.method="refund"` (`booking_cancel.py:43`) di luar `PAYMENT_METHODS` (`refs.py:44`); `METHOD_LABEL` punya `ewallet` (tak sah) dan tak punya `other/refund` (`documents.py:18`); frontend hanya transfer/cash/qris (`PaymentDialog.jsx:15`). `payment_status="selesai"` ada di registri FE (`lib/statusLabels.js:43`) & `docs/03_DATA_MODEL.md:53,159` (INV-3 masih menyebut `selesai`) tetapi tak pernah ditulis (RC-02, `services/finance.py:14-26`). Docs `payments.method(transfer|tunai|kartu…)`, `invoices.type(booking|cancellation_fee)` (kode memakai `kind`, hanya invoice denda yang punya `type`) (`docs/03_DATA_MODEL.md:59,62`). `memory/HANDOFF_E21_REFUND.md` dirujuk (`schemas.py:144`, docs:53) tetapi tidak ada. Kategori biaya tak dikenal diubah diam-diam ke `other` (`expenses.py:47,88`). `exporter.invoice_pdf` mati dengan nama perusahaan keras (`exporter.py:26,51`). `_reminder_payload` mengambil nomor invoice apa pun termasuk void (`finance_automation.py:302`).

### A2-25 — Uang `float` & pembulatan half-to-even · **Rendah** · P7
**Bukti:** tulis tanpa `money()`: `subcharters.cost` (`routers/subcharters.py:104`), `partner_settlements.amount` (`partners.py` create; `subcharters.py:210`), expense COGS (`services/subcharter.py:100`), bonus/potongan payout (`routers/payroll.py:129-131`), `trips.revenue` (`routers/driver.py:108`), `quotations` convert `paid_amount: 0.0` (`routers/quotations.py:299`). `money()` dan `pricing._round` memakai `round()` Python (half-to-even): `money(2.5)=2`, `_round(1.502.500, 1000)=1.502.000` vs `_round(1.503.500)=1.504.000` `[skrip:ROUND]`; frontend `Math.round` half-up.

### A2-26 — Tanggal/periode input bebas · **Rendah** · P7
**Bukti:** `MaintenanceComplete.completed_at: Optional[str]` tanpa format/panjang (`schemas_ops.py:91`) → "16/12/2026" masuk bucket "16/12/2" dan hilang dari laporan; `SettlementCreate.paid_at` (`schemas_partner.py:59`), `InvoiceCreate/Update.due_at` (`schemas.py:513,522`) bebas. `period` query `profit_loss/pl_full` langsung ke `$regex` (`finance.py:85,89`; `finance_automation.py:52,58`) — `.*` = sepanjang masa, regex rusak → 500 (hanya `reports.summary` memvalidasi, `reports.py:12,48`).

### A2-27 — Jendela crash & celah audit · **Rendah** · P5, P3
**Bukti:** `payments.py:58-69` `$inc paid_amount` sebelum `insert` (`:90`); error selain duplikat → paid menggelembung tanpa baris payment sampai `recompute_booking_payment` saat trip selesai (`services/trips.py:237`). `routers/payroll.py:158-162` CAS approve lalu buat expense (crash → payout disetujui tanpa beban). Pembuatan indeks gagal ditelan (`server.py:308-309`) → idempotensi pembayaran bisa hilang diam-diam. Tanpa audit: auto-cancel hold (`notifications.py:262-264`), `update_payout`, sinkron status invoice (`documents.py:332`, `finance_automation.py:208`).

---

## 4. Penilaian terhadap standar

**PSAK 72 (pengakuan pendapatan):** sistem tidak punya konsep liabilitas kontrak/pendapatan diterima di muka; "pendapatan" = kas masuk. Denda pembatalan diakui implisit (sisa uang tertahan), invoice denda hanya "paper trail" (`booking_cancel.py:51-54`). → Laporan laba-rugi saat ini adalah **laporan penerimaan kas dikurangi campuran beban akrual & kas** (A2-04). Perlu dikonfirmasi ke konsultan.

**Jurnal/buku besar:** tidak ada. Dampak: tidak ada neraca, saldo kas/bank, rekonsiliasi bank, atau jejak debit-kredit; koreksi dilakukan dengan menghapus/mengubah baris (A2-10, A2-14). Untuk audit eksternal/pajak, data harus diekspor dan disusun ulang di luar sistem.

**Tutup buku/periode:** tidak ada (A2-04). **Retensi 10 tahun (UU KUP):** hapus permanen dimungkinkan (A2-10); audit log tanpa TTL (baik), backup 14 hari.

**Bea Meterai / PPN / PPh 23:** belum dimodelkan (A2-22, A2-14) — perlu dikonfirmasi ke konsultan.

---

## 5. Diperiksa & ternyata BAIK (atau terbantah)

- **Anti-overpay atomik** (RC-01): `find_one_and_update` dengan `$expr paid+amount ≤ total` (`payments.py:58-69`) — aman terhadap balapan antar-pembayaran.
- **Idempotensi pembayaran**: indeks unik parsial `idempotency_key` (`server.py:232-234`) + rollback `$inc` saat `DuplicateKeyError` (`payments.py:91-102`); verifikasi bukti memakai kunci `proof:{id}` (`booking_admin.py:98-104`); frontend membuat kunci per sesi dialog (`PaymentDialog.jsx:38-39`).
- **Pembatalan manual sekali-saja**: CAS status (`bookings.py:562-568`), refund idempotent per booking, invoice denda idempotent, aturan "uang tertahan ≤ denda" (`:541-544`), refund ≤ terbayar (`:537-538`).
- **Invoice**: mutex per booking + larangan invoice terbuka ganda (`invoices.py:107,111-129`), nominal ≤ sisa (`:133-139,295-298`), transisi manual terbatas & `paid` terkunci (`:32-33`), CAS status saat edit (`:308-310`), snapshot rekening bank per invoice.
- **Kwitansi**: satu nomor per pembayaran via CAS (`invoices.py:366`), refund tak berkwitansi (`:342,359`), angka kwitansi dibekukan per pembayaran (`documents.py:238-248`), terbilang benar untuk sampel uji `[skrip:TERBILANG]`, tanggal dokumen WIB (`documents.py:31-44`).
- **Fee sopir**: indeks unik `driver_fee_entries.trip_id` (`server.py:325-326`) → sekali per trip; pengajuan pencairan diserialkan (`driver_fees.py:77-78`); bayar/tolak CAS (`:149-152,176`); bukti transfer wajib; payroll tidak membayar ulang trip berfee (`services/payroll.py:107-115`); akrual fee + pelunasan FIFO tanpa expense ganda (`driver_fee_ledger.py`).
- **Payroll approve/pay** memakai CAS (`routers/payroll.py:158,179`).
- **Expense sistem** (payroll/fee/sewa mitra) tak bisa diubah/dihapus manual (`expenses.py:75-77,110-112`); FK `booking_id/trip_id` divalidasi (`:39-46,80-84`).
- **Promo**: konsumsi kuota atomik dengan guard `used_count < max_uses` (`promos.py:213-227`), dikembalikan saat batal/expire/tolak/promo gugur; tanggal promo WIB.
- **Mesin harga**: satu SSOT (`pricing.py`), hari = ceil & min 1, surcharge per hari kalender WIB, DP via `dp_amount_for` dengan pembulatan sama, jarak tidak memengaruhi total; Σ rincian = total pada uji `[skrip:PRICE]`. Jadwal ulang menolak harga baru < terbayar (`bookings.py:637-642`); reject booking berbayar ditolak (`booking_lifecycle.py:123-125`).
- **Hold kedaluwarsa** tidak membatalkan bila ada bukti transfer menunggu verifikasi (`notifications.py:248-260`).
- **RBAC endpoint keuangan**: semua route keuangan butuh section `finance`/`reports`/`partners` (owner/ops); konfigurasi dokumen/penomoran/rekening hanya owner (`routers/documents.py` SET); `/driver/fees` sopir hanya melihat miliknya (`driver_fees.py:34-39`). (Kebocoran hanya di Dasbor, A2-01.)
- **Model input**: `APIModel` menolak Infinity/NaN & |x| > 10^13 (`schemas.py:19-29`); nominal uang ber-`ge/gt` (INV-NUM-01).
- **Audit log** append-only, tanpa endpoint hapus, tanpa TTL.
- **Biaya perawatan** hanya diakui saat `done` (`finance_automation.py:33-35`), konsisten di P&L, laporan, BI.
- Dugaan awal "add-on dihitung dengan qty berbeda di total vs invoice" — **terbantah**: skema `AddOn` tak punya `qty` (`schemas.py:72-74`), jadi `qty` di `documents.py:131-132` selalu 1.

---

## 6. Titik sambung ke sudut lain (tidak dikerjakan di sini)

- **A1 (operasional):** pembatalan booking `ongoing` membatalkan trip `on_trip` (`services/trips.py:483-485`) → sopir yang sudah jalan tak mendapat fee; `named_lock` takeover setelah 20 dtk & release tanpa cek pemilik (`services/availability.py:28,41-45,52-57`) — berlaku juga untuk kunci invoice/pencairan.
- **C (booking multi-unit):** rombongan = N booking anak tanpa invoice/kwitansi gabungan, DP-gate per anak (`bookings.py:323-357`); AR/aging per anak.
- **B (empiris):** layak diuji paralel: confirm/settle sub-charter (A2-07), generate payroll (A2-18), counter scope baru & kwitansi (A2-05); serta skenario hold DP parsial → expire (A2-02).

---

## 7. Lampiran
- Skrip: `<folder-kerja-audit>/putaran1/a2/a2_pure_checks.py` (fungsi murni, tanpa DB).
- Keluaran: `<folder-kerja-audit>/putaran1/a2/a2_pure_checks.out`.
- Inventaris dipakai: `inventaris/write_sites.json`, `status_literals.json`, `routes.json`, `ringkasan.md`.
