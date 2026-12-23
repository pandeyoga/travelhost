# Audit modul keuangan & permintaan "DP ditahan sampai lunas" — 2026-12-23

Kode yang diuji: `main` @ f85af78 (sama dengan yang terpasang di VPS). Cara uji: database bersih, 9 booking dibuat
lewat API, tanggal bayar digeser ke November/Desember, lalu angka tiap layar dibandingkan dengan hitungan tangan.
Sepuluh tab Keuangan dibuka lewat browser. **Belum ada kode aplikasi yang diubah.**

## 1. Permintaan klien

DP yang masuk November untuk booking yang lunas Desember tidak dihitung sebagai pendapatan November. DP ditahan,
lalu seluruh nilai booking menjadi pendapatan pada bulan pelunasan.

Contoh: booking Rp 5.000.000, DP Rp 1.500.000 (20 Nov), pelunasan Rp 3.500.000 (10 Des).

| | November | Desember |
|---|---|---|
| Sekarang (uang dihitung saat diterima) | 1.500.000 | 3.500.000 |
| Permintaan klien (saat lunas) | 0, DP ditahan 1.500.000 | 5.000.000 |

Sistem belum bisa melakukannya. Pilihan yang ada: **Kas** (saat uang diterima) dan **Akrual** (saat booking ditandai
Selesai, pada bulan tanggal pulang). Tanggal lunas juga belum disimpan di booking.

### Rancangan yang diusulkan

- Aturan baru "saat lunas" menjadi angka utama di Laba-Rugi, kartu Keuangan, Beranda, Laporan, dan ekspor.
- **Arus Kas tidak berubah**: uang tetap tercatat pada tanggal diterima, supaya cocok dengan mutasi bank.
- Baris penghubung setiap bulan, supaya selisih kas dan pendapatan selalu bisa dijelaskan:
  `DP ditahan awal + uang diterima − jadi pendapatan − jadi utang refund = DP ditahan akhir`.
  Pada data uji: 5.500.000 + 12.300.000 − 16.200.000 − 600.000 = 1.000.000 (termasuk potongan PPh 23 Rp 40.000).
- Pengakuan disimpan sebagai catatan bertanggal, bukan dihitung ulang dari keadaan terakhir. Tanpa ini, biaya tambahan
  di Desember akan menghapus pendapatan booking yang sudah lunas di November.

| Keadaan | Aturan bawaan yang diusulkan |
|---|---|
| Biaya tambahan sesudah lunas | Pendapatan lama tetap; hanya tambahannya yang menunggu dibayar |
| Batal dengan denda | Denda yang ditahan menjadi pendapatan pada bulan pembatalan; sisanya utang refund |
| Pembayaran dibalik (salah catat) | Koreksi masuk bulan pembalikan; bulan lama tidak berubah |
| Grup multi-unit | Per unit, mengikuti status lunas tiap unit |
| Titipan / kredit pelanggan | Bukan pendapatan sampai dipakai untuk tagihan |

Catatan: standar akuntansi mengakui pendapatan jasa saat jasa diberikan, bukan saat lunas. Aturan klien cocok untuk
laporan manajemen. Untuk laporan resmi dan pajak, tampilan Akrual tetap disediakan (perlu dikonfirmasi ke konsultan).

### Perlu jawaban klien

1. Booking **lunas penuh di November tetapi berangkat Desember**: masuk November (bulan lunas) atau Desember (bulan
   berangkat)? Usulan: Desember, yaitu bulan yang lebih akhir antara lunas dan berangkat. Pesan pertama klien meminta
   uang mengikuti bulan keberangkatan.
2. **Biaya booking itu** (sewa mitra, BBM) ikut pindah ke bulan pendapatannya? Usulan: ya. Bila tidak, laba tetap
   selisih: biaya di November, pendapatannya di Desember.

## 2. Temuan audit

| ID | Tingkat | Temuan | Bukti | Lokasi |
|---|---|---|---|---|
| KU-01 | Tinggi | **Regresi dari perbaikan 20 Des (E4).** Booking batal dengan refund: Rekonsiliasi menandai invoice denda "lebih bayar". Sesudah tombol Selaraskan, denda yang belum lunas menjadi "lunas" dan piutangnya hilang | Bayar 1.000.000, denda 700.000, refund 600.000: sisa denda 300.000 hilang dari Piutang. Kode sebelum E4 pada kasus denda 400.000: selisih 0; sekarang: lebih 600.000 | `services/documents.py` `BASIS_MATCH`, `_basis_for`, `basis_map` |
| KU-02 | Tinggi | **Pemasukan berbeda antar layar** untuk bulan yang sama | Desember: Keuangan/Laporan 12.260.000, BI Cockpit 11.000.000, Beranda 11.700.000. November: Keuangan 9.500.000, BI 10.200.000. BI memakai batas hari UTC; BI & Beranda ikut menghitung potongan PPh 23 dan refund yang belum ditransfer | `services/analytics.py` `_kpis_for`; `routers/dashboard.py` |
| KU-03 | Tinggi | **Tanggal transfer dan tanggal biaya tidak bisa diisi**; selalu tanggal input. Tanggal yang dikirim lewat API diabaikan tanpa pesan | Transfer 30 Nov dan BBM 29 Nov yang dicatat 23 Des masuk Desember | `schemas.py` `PaymentCreate`, `ExpenseCreate`; `PaymentDialog.jsx`, `ExpenseFormDialog.jsx` |
| KU-04 | Tinggi | **Laba-Rugi per Unit dan ROI armada selalu 0** bila booking diselesaikan tanpa aplikasi sopir, karena pendapatan unit hanya dibaca dari trip | 6 booking selesai senilai 19.700.000: semua unit 0. Produksi memiliki 0 trip | `services/finance_automation.py` `pl_full`; `services/analytics.py` `fleet_roi` |
| KU-05 | Sedang | **Biaya jatuh di bulan yang berbeda dari kegiatannya**: sewa mitra saat dikonfirmasi, gaji saat disetujui | Sewa mitra untuk keberangkatan Desember masuk November; gaji periode November yang disetujui Desember masuk Desember | `services/subcharter.py`; `services/payroll.py` |
| KU-06 | Sedang | Memilih **Akrual tidak mengubah kartu di atas halaman dan ekspor** PDF/Excel selalu basis kas | Ekspor `basis=accrual` tetap 12.260.000 | `Finance.jsx`; `assemble_finance_report` |
| KU-07 | Sedang | **Daftar transaksi tidak mengikuti periode** dan angka Pemasukan tidak bisa dirinci per booking | Periode November dipilih, tab Pengeluaran dan Kwitansi tetap menampilkan Desember | `Finance.jsx`, `ReceiptsPanel.jsx` |
| KU-08 | Sedang | **Bulan lama masih bisa berubah**: biaya November bisa diedit atau dihapus kapan pun, tanpa kunci periode (keputusan K-05 yang masih terbuka) | Edit biaya November di Desember: laba November 8.200.000 menjadi 7.400.000 | `routers/expenses.py` |
| KU-09 | Sedang | **Tidak ada kategori biaya kantor** (sewa kantor, listrik, iklan, pajak, gaji admin); hanya bisa "Lainnya" | Kelima kategori ditolak (400) | `services/finance.py` `EXPENSE_CATEGORIES` |
| KU-10 | Rendah | Lebih bayar booking tunggal belum punya tombol di layar (hanya API) | Tidak ada pemakaian `accept_overpay` di frontend | `PaymentDialog.jsx` |
| KU-11 | Rendah | Pukul 00.00–07.00 WIB tanggal 1, Arus Kas dan proyeksi belum memuat bulan baru | Disimulasikan 1 Jan 2027 03.00 WIB: bulan terakhir masih 2026-12 | `services/analytics.py` `_month_keys` |
| KU-12 | Rendah | Periode hanya 6 bulan terakhir; tidak ada rekap tahunan | Pilihan: Juli–Desember 2026 | `financeLabels.js` `lastMonths` |
| KU-13 | Rendah | Daftar invoice, kwitansi, dan biaya berhenti di 300 baris tanpa pemberitahuan | Batas bawaan 300; layar tidak meminta halaman berikutnya | `routers/invoices.py`, `routers/expenses.py` |
| KU-14 | Rendah | Dialog hapus biaya menyebut "dihapus permanen", padahal diarsipkan | — | `Finance.jsx` |

**Ralat.** Catatan 16 dan 20 Desember menyebut pemasukan sudah satu definisi di semua layar. Itu benar untuk Keuangan,
Laporan, Arus Kas, Payroll, dan proyeksi, tetapi KPI BI Cockpit dan Beranda tidak ikut diperiksa (KU-02).

**Yang sudah benar.** Kas masuk di Keuangan, Laporan, Payroll, dan Arus Kas sama dengan hitungan tangan (November
9.500.000, Desember 12.260.000). Piutang, uang muka Akrual, dan pembayaran dini hari tanggal 1 juga benar. Sepuluh tab
Keuangan terbuka tanpa galat halaman atau server.

## 3. Data produksi

`produksi/kueri-pendapatan.py` (baca-saja) menampilkan pendapatan per bulan menurut tiga aturan, saldo DP ditahan, dan
jumlah kasus yang perlu keputusan. Diuji pada data di atas: cocok dengan hitungan tangan, isi database tidak berubah.
Yang terpenting untuk diperiksa: berapa booking yang dicatat susulan, karena pada booking itu tanggal bayar yang
tersimpan adalah tanggal input, bukan tanggal transfer (KU-03).

## 4. Urutan pengerjaan yang disarankan

1. KU-01 (perbaiki regresi) — terpisah dan cepat dipasang.
2. KU-03 (tanggal transfer & tanggal biaya) — tanpa ini, aturan "saat lunas" memakai tanggal yang salah.
3. Aturan "saat lunas" + saldo DP ditahan, sekaligus KU-02, KU-06, KU-07 (satu definisi, rincian per booking).
4. KU-04, KU-05, KU-09; lalu KU-08 bila pemilik setuju mengunci bulan yang sudah dilaporkan.
5. KU-10 sampai KU-14.
