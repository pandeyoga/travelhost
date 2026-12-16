# Audit Data RahazaTrans — Laporan Gabungan Putaran 1

| | |
|---|---|
| Tanggal | 2026-12-16 |
| Kode yang diaudit | snapshot baca-saja commit **9e4bb3d** (semua rujukan `berkas:baris` relatif terhadap root snapshot @ 9e4bb3d) |
| Sumber | laporan putaran 1 A1 (operasional & penjualan), A2 (keuangan), B (profil empiris), C (fitur rencana multi-unit), inventaris otomatis |
| Penyusun | subagen penggabung (membaca ulang kode untuk setiap temuan Kritis/Tinggi; tanpa DB) |
| Lokasi akhir | dirancang untuk `docs/audit/`; laporan rinci di `docs/audit/rincian/` (tautan di §11) |

Skema ID: **E-xx** temuan gabungan · **AM-x** akar masalah · **P0/P1/P2** peta jalan · **K-xx** keputusan pemilik ·
**C-xx** temuan fitur rencana (dipertahankan dari laporan C). Severity memakai rubrik brief (§2).

---

## 0. Ringkasan eksekutif (untuk pemilik)

**Apa yang diperiksa.** Cara aplikasi menyimpan, mengubah, dan membaca data: booking, perjalanan/GPS, armada,
pelanggan, pembayaran, invoice/kwitansi, biaya, fee sopir, payroll, otomasi WhatsApp, dan rencana fitur
"booking rombongan dalam satu transaksi". Empat pemeriksa bekerja terpisah, lalu laporan ini menyatukan,
membuang duplikat, dan memeriksa ulang sendiri setiap temuan berat langsung di kode.

**Gambaran besar.** Fondasinya kuat di beberapa titik penting: harga dihitung server, pembayaran tidak bisa melebihi
tagihan, armada tidak bisa dipesan dobel, klik ganda pembayaran tidak tercatat dua kali, fee sopir hanya sekali
per perjalanan. Masalah yang ditemukan berkumpul pada beberapa pola berulang:
(1) aturan "harus unik / tidak boleh dobel" hanya dijaga program, bukan database;
(2) uang yang sudah masuk bisa "menggantung" bila booking batal lewat jalur selain tombol Batalkan admin;
(3) "hari ini / bulan ini" dihitung dengan jam UTC, padahal bisnis memakai WIB;
(4) hak akses dipasang per halaman, sehingga ada pintu yang terlewat.

**Angka.** 107 temuan asal: 93 temuan tentang sistem sekarang digabung menjadi 68, ditambah 3 temuan baru penggabung → **71 temuan**: **Kritis 4 · Tinggi 19 · Sedang 30 · Rendah 18**.
Tiga dari empat Kritis sudah diperbaiki di repo kerja (perlu uji ulang). Fitur rombongan rencana: 1 Kritis +
6 Tinggi risiko desain (14 temuan khusus fitur rencana, §8).

**Yang paling perlu Anda ketahui:**
1. **Data terlihat oleh peran yang salah.** Admin marketing bisa membuka semua perjalanan (nama pelanggan,
   pendapatan, laba, GPS) dan foto bukti transfer pelanggan; sopir & marketing melihat booking terbaru di dasbor.
   Ketiganya sudah diperbaiki. **Temuan baru penggabung:** foto bukti transfer *pencairan fee sopir* (berisi
   rekening sopir) juga tersimpan di Media Library yang bisa dibuka admin marketing — belum diketahui apakah ikut
   diperbaiki (E-04).
2. **WhatsApp masuk tidak diproses otomatis.** Setelah pesan pertama, semua WA masuk tidak memicu penugasan agen
   & notifikasi (E-19). Instalasi baru hanya memasang 4 dari 24 aturan WA otomatis, jadi konfirmasi booking,
   tanda terima bayar, dan pengingat tagihan tidak terkirim (E-20).
3. **DP bisa menggantung.** Booking yang dibatalkan otomatis (batas DP lewat) atau oleh pelanggan sendiri tidak
   mencatat refund/denda walau pelanggan sudah membayar sebagian (E-05).
4. **Angka "terbayar" bisa salah.** Pembayaran yang ditolak sistem tetap menambah angka terbayar, dan
   "pengembalian" bisa tercatat sebagai uang masuk (hanya lewat API, bukan layar biasa) (E-06, E-07).
5. **Tombol "Selaraskan" di Rekonsiliasi** bisa menghidupkan lagi tagihan DP booking yang sudah batal & direfund,
   lalu tagihan itu bisa terkirim ke pelanggan (E-09).
6. **Jadwal bengkel yang diisi tanggal saja** tidak memblok hari terakhir maupun perawatan 1 hari → unit bisa
   terjual saat di bengkel (E-18).
7. **Laporan Laba-Rugi** sekarang = uang masuk dikurangi campuran biaya; bukan laba-rugi akuntansi (PSAK 72) —
   perlu dikonfirmasi ke konsultan (E-15).
8. **Fitur rombongan:** ide dasarnya (1 booking per unit + induk grup) benar, tetapi rumus "DP grup = 30% × total
   dibagi proporsional" akan membuat unit yang sudah dibayar dibatalkan otomatis. Pakai "jumlah DP per unit" (C-01).

**Yang diminta dari Anda:** 23 keputusan (§7). Paling mendesak: **K-01** (uang saat batal otomatis), **K-02**
(pemisahan tugas keuangan), **K-03** (basis laporan laba-rugi), **K-13** (aktifkan transaksi database).

**Langkah berikut:** P0 (§6) = 7 paket perbaikan kecil berdampak besar, termasuk uji ulang tiga perbaikan
Kritis. Fitur rombongan sebaiknya dibangun **setelah** P0 dan bagian P1 yang disebut di §8.4.

---

## 1. Cakupan, metode & batasan per laporan

| Laporan | Cakupan | Metode | Batasan utama |
|---|---|---|---|
| **A1** operasional & penjualan (35 temuan) | router & service booking, dispatch, trip, sopir, GPS, armada, perawatan, sub-charter, share-link, pelanggan, lead, penawaran, dasbor, WA masuk, otomasi | baca kode penuh + inventaris; 10 eksperimen fungsi murni `putaran1/a1/exp_pure.py` | tanpa DB; temuan balapan = dugaan (bukti kode); landing/iklan/media hanya sampel; keuangan inti diserahkan ke A2 |
| **A2** keuangan (27 temuan) | harga, promo, pembayaran, invoice, kwitansi, penomoran, pembatalan/refund/denda, biaya, fee sopir, payroll, sub-charter/mitra, laporan/BI/arus kas/rekonsiliasi | baca kode penuh + inventaris; skrip fungsi murni `putaran1/a2/a2_pure_checks.py` | tanpa DB & tanpa uji konkurensi; temuan regulasi (PSAK 72, UU KUP, PPN, meterai) **perlu dikonfirmasi ke konsultan** |
| **B** profil empiris (25 temuan) | boot nyata (install/restart/reseed), 101 panggilan API per peran, profil skema 53 koleksi berisi, cek lintas koleksi, validator bawaan, 6 eksperimen | DB lokal `audit_profil`/`audit_profil2` (sudah di-drop), skrip di `profil/` | data kecil (29 booking); hanya 1 balapan diuji; 25 koleksi tak terisi (dinilai dari kode saja); integrasi di-stub; batas WIB/UTC disimpulkan dari kode, tidak dengan memanipulasi jam; Mongo 8.0.4 lokal vs `mongo:7` produksi |
| **C** fitur rencana multi-unit (20 temuan) | rencana `FITUR_RENCANA.md` + implementasi rombongan E20 yang ada + modul keuangan yang akan jadi sumber datanya | baca kode + 2 eksperimen tanpa DB (`prototipe/alokasi_dp.py`, `prototipe/rekonsiliasi_grup.py`) | severity dinilai untuk "bila dibangun sesuai rencana"; angka Monte Carlo bergantung asumsi sebaran harga (contoh deterministik tidak) |
| **Inventaris** | 78 koleksi, 372 situs tulis, 467 route, 45 field status, job latar, indeks deklarasi vs aktual | AST + boot in-process (DB `audit_inventaris`, di-drop) | heuristik sintaktis (CAS, resolusi koleksi, deteksi scope baris); dipakai sebagai petunjuk, bukan bukti |
| **Penggabung** (laporan ini) | semua temuan; verifikasi ulang 23 temuan Kritis/Tinggi + 7 temuan Kritis/Tinggi fitur rencana | membaca kode snapshot sendiri; menjalankan ulang 4 skrip fungsi murni (A1, A2, 2× C) ke `putaran1/gabung/` — **keluaran identik** dengan aslinya | tidak memakai DB (eksperimen B tidak diulang); **tidak membaca repo kerja**, jadi perbaikan commit d5fd87e/95f5edc tidak diverifikasi di sini |

**Di luar temuan:** kalender multi-hari (filter beririsan) sudah dikerjakan di repo kerja di luar snapshot —
bukan temuan. Tiga temuan yang sudah diperbaiki tetap dicantumkan dengan status "diperbaiki".

**Catatan kebersihan snapshot:** snapshot sudah berisi 158 berkas `.pyc` dari pekerjaan sebelumnya; penggabung
menjalankan skrip dengan `python -I -B` dan jumlahnya tetap 158 (tidak ada yang ditambahkan).

---

## 2. Cara membaca register

**Rubrik severity (brief).** **Kritis:** uang hilang/ganda/salah catat tanpa terdeteksi; dokumen legal/pajak
salah; akses tanpa autentikasi ke data pribadi/keuangan, atau sopir/marketing ke data di luar haknya; penghapusan
catatan wajib simpan. **Tinggi:** sama tetapi bersyarat atau terdeteksi rekonsiliasi; korupsi data yang mengubah
laporan; eskalasi hak. **Sedang:** inkonsistensi yang bisa dikoreksi tanpa dampak eksternal; validasi lemah.
**Rendah:** kebersihan/teoretis.

**Kolom Verifikasi.**
- **terverifikasi** — penggabung membaca sendiri kode snapshot pada baris yang dikutip.
- **skrip (diulang)** — skrip fungsi murni yang bisa diulang, dijalankan ulang penggabung, hasil identik.
- **eksperimen B** — dibuktikan laporan B pada DB lokal (skrip `profil/`, tidak diulang penggabung).
- **dugaan** — jalur kode jelas tetapi akibatnya belum direproduksi (mis. balapan paralel).
- **menurut laporan asal** — temuan Sedang/Rendah yang tidak diverifikasi ulang penggabung (status bukti asal disebut).

**Kolom Status.** *terbuka* · *diperbaiki (commit …)* = menurut orkestrator, di repo kerja, belum diuji ulang di sini.

---

## 3. Register temuan gabungan

### 3.1 Jumlah

| Severity | Jumlah | ID |
|---|---|---|
| Kritis | 4 (3 diperbaiki) | E-01 … E-04 |
| Tinggi | 19 | E-05 … E-23 |
| Sedang | 30 | E-24 … E-53 |
| Rendah | 18 | E-54 … E-71 |
| **Total** | **71** | menampung 93 ID asal (A1 35, A2 27, B 25, C 6 yang "sudah ada" di kode) + 3 temuan baru penggabung (E-04, E-70, E-71); 14 temuan C lainnya di §8 |

### 3.2 Kritis & Tinggi (semua diverifikasi ulang)

| ID | Temuan | Sev | Asal | AM | Verifikasi | Status | Bukti utama @ 9e4bb3d |
|---|---|---|---|---|---|---|---|
| E-01 | Endpoint `/api/trips*` dan `/api/locations*` hanya cek login: marketing membaca semua trip (+`revenue`/`profit`, pelanggan, rute) & jejak GPS, dan bisa mengubah status trip (memicu selesai booking, akrual fee sopir, WA); sopir membaca posisi/jejak semua armada | Kritis | A1-01, B-24 | AM-4 | terverifikasi + eksperimen B (`probe_marketing_trip.json`) | **diperbaiki** (commit d5fd87e/95f5edc) | `backend/routers/trips.py:28-35,55-58,86-144`; `backend/routers/locations.py:30-53,86-109`; `backend/permissions_config.py:40,57` |
| E-02 | Bukti transfer pelanggan disimpan sebagai aset Media Library biasa: marketing (section `media`) bisa melihat/unduh/**ganti berkas**/hapus; disajikan publik `/api/public/media/{id}` dengan cache 1 tahun | Kritis | A1-02 | AM-4 | terverifikasi | **diperbaiki** (commit d5fd87e/95f5edc) | `backend/services/booking_public.py:398-432`; `backend/services/media_lib.py:273-297`; `backend/routers/media.py:159-314`; `backend/routers/public.py:628-660`; `backend/permissions_config.py:38,55` |
| E-03 | `GET /api/dashboard` mengirim 6 booking terbaru (kode, nama pelanggan, armada, total, status bayar) ke semua peran; `my_active_bookings` sopir = angka global | Kritis | A2-01, A1-08 (+A1-35) | AM-4 | terverifikasi | **diperbaiki** (commit d5fd87e/95f5edc) | `backend/routers/dashboard.py:40-99` (`recent` tanpa scope `:71-74`; `my_active_bookings` `:94-95`) |
| E-04 | **[baru, penggabung]** Bukti transfer **pencairan fee sopir** (rekening & nama sopir, nominal) didaftarkan ke Media Library akar (`source="withdrawal"`) → terlihat/diunduh/diganti/dihapus oleh `marketing_admin` dan tersaji di `/api/public/media`. Gambar dokumen (logo/tanda tangan/stempel, `source="documents"`) juga di sana; "ganti berkas" menghapus berkas lama (dampak ke PDF dokumen = dugaan) | Kritis | penggabung (perluasan A1-02) | AM-4 | terverifikasi (jalur kode); dampak PDF = dugaan | **terbuka** — periksa apakah perbaikan E-02 juga mencakup `withdrawal`/`documents` | `backend/routers/driver_fees.py:134-142`; `backend/routers/documents.py:294-303`; `backend/services/media_lib.py:273-286` (tanpa saring `source`), `:389-418` (`replace_file` menghapus berkas lama); `backend/permissions_config.py:55` |
| E-05 | Pembatalan tanpa pembukuan: hold kedaluwarsa (scheduler) dan batal-mandiri pelanggan membatalkan booking yang **sudah dibayar sebagian** — tanpa refund, denda, void invoice, maupun audit; jalur admin justru melarang "uang tertahan tanpa dasar" | Tinggi | A1-05, A2-02, C-02 | AM-6 | terverifikasi | terbuka | `backend/services/notifications.py:238-286` (`:262-264`); `backend/services/booking_public.py:452-476`, `:373-374`; pembanding `backend/routers/bookings.py:536-571`, `backend/routers/booking_lifecycle.py:123-127` |
| E-06 | `POST /payments` menaikkan `paid_amount` (`$inc`) **sebelum** memvalidasi `type`/`method`; nilai tak dikenal → HTTP 400 tetapi terbayar sudah naik, tanpa baris payment, tanpa kompensasi | Tinggi | B-01 (+bagian A2-27) | AM-3, AM-7 | terverifikasi + eksperimen B (E1: Rp2 jt "lunas", Σ payment Rp500 rb) | terbuka | `backend/routers/payments.py:58-70` (`$inc`), `:81-85` (`must_be_choice` → 400, `backend/services/refs.py:81-93`), `:91-102` (hanya `DuplicateKeyError` dikompensasi) |
| E-07 | `POST /payments` menerima `type=refund/penalty` bernilai positif: "refund" **menaikkan** terbayar & pendapatan, WA ke pelanggan berlabel "pengembalian", bahkan bisa mempromosikan hold→confirmed | Tinggi | A2-03 | AM-6, AM-7 | terverifikasi + skrip (diulang, REF-1) | terbuka | `backend/services/refs.py:43`; `backend/schemas.py:286-292`; `backend/routers/payments.py:58-87,118-147`; refund sah hanya `backend/services/booking_cancel.py:32-50` |
| E-08 | Sisa denda pembatalan "ditagih" lewat invoice denda `sent/partial`, tetapi pembayaran ke booking batal ditolak dan booking batal dikecualikan dari piutang → tagihan terbuka selamanya / uang diterima di luar buku | Tinggi | A2-08, B-12 | AM-6 | terverifikasi + eksperimen B (BK uji denda Rp500 rb → 400) + skrip (diulang, CFEE) | terbuka | `backend/services/booking_cancel.py:51-83`; `backend/routers/payments.py:41-42`; `backend/services/finance.py:132-136`; `backend/routers/invoices.py:258-269` |
| E-09 | Tombol "Selaraskan" (sinkron massal) **menurunkan** invoice lunas (`paid→sent`) bila porsi bayar 0: invoice DP booking yang batal & direfund hidup lagi lalu bisa terkirim WA sebagai tagihan | Tinggi | A2-06 (+eksperimen C-03) | AM-6 | terverifikasi + skrip (diulang: INV-SYNC; `rekonsiliasi_grup.py`) | terbuka | `backend/services/finance_automation.py:144-149,193-212`; `backend/services/booking_cancel.py:24-27`; `backend/services/documents.py:15,321-334`; `backend/routers/invoices.py:258-269` |
| E-10 | Sub-charter: `confirm`/`settle` cek-lalu-tulis tanpa CAS (COGS/pelunasan mitra ganda saat paralel); `settle` membukukan `cost` penuh tanpa memperhitungkan pelunasan parsial; pelunasan mitra tak dibaca arus kas; batal/jadwal ulang booking tidak menyentuh sub-charter | Tinggi | A1-07, A2-07 | AM-1, AM-2 | jalur kode terverifikasi; hasil ganda = **dugaan** (tidak dieksekusi paralel) | terbuka | `backend/routers/subcharters.py:178-223`; `backend/services/subcharter.py:89-120`; `backend/routers/partners.py:111-134`; tidak ada rujukan `subcharters` di `services/booking_cancel.py`, `services/trips.py`, `routers/bookings.py` |
| E-11 | `trips.revenue` = salinan total booking saat trip dibuat, tak pernah diperbarui (jadwal ulang berharga baru); trip `cancelled` ikut Fleet ROI/kinerja sopir/laporan sopir/P&L per trip; komisi % sopir memakai angka basi **bila komisi % diaktifkan** | Tinggi | A1-04, A2-12, C-16 | AM-8 | terverifikasi (dengan koreksi, §3.4) | terbuka | `backend/routers/dispatch.py:224-257`; `backend/routers/driver.py:104-112`; `backend/routers/bookings.py:628-661`; `backend/services/payroll.py:20-29,58-82`; `backend/services/analytics.py:197-214`; `backend/services/finance.py:103-119` |
| E-12 | Nomor bisnis & dokumen legal tanpa indeks unik: `bookings.code`, `invoices.number`, `payments.receipt_no`, `quotations.number`, `subcharters.code`, `counters.id`; counter `upsert` tanpa unik (dua dokumen counter pada scope baru), `start` diterapkan non-atomik; pemeriksa INV-8 hanya pasca-kejadian & di luar gate | Tinggi | A2-05 (unik), A1-12, B-13, C-19 | AM-1 | indeks absen: terverifikasi + eksperimen B (`index_information`); nomor ganda = **dugaan** | terbuka | `backend/server.py:213-309`; `backend/services/counters.py:18-26`; `backend/services/numbering.py:194-220` (`:208-212` start, `:214-219` cek terpakai) |
| E-13 | Hapus permanen catatan keuangan/bernomor: invoice `void`/`draft` bernomor (termasuk yang pernah terkirim), pengeluaran manual, perawatan `done` berbiaya, payroll draft, sub-charter → nomor bolong & laporan bulan lalu berubah; jejak hanya snapshot audit terpotong; backup 14 hari | Tinggi | A2-10, A1-09 (hapus), A2-05 (bolong), B-13 (bolong) | AM-6 | terverifikasi + eksperimen B (nomor invoice bolong setelah hapus draft) | terbuka | `backend/routers/invoices.py:32-33,319-328`; `backend/routers/expenses.py:102-119`; `backend/routers/maintenance.py:278-289` |
| E-14 | Penyelesaian perawatan tanpa penjaga status: `/complete` dari `cancelled` → `done`, `done` diulang menimpa `cost`/`completed_at` (biaya pindah bulan); audit "complete" tanpa nilai sebelum; PATCH langsung `done` melewati efek `/complete` | Tinggi | A1-09 (penyelesaian) | AM-2 | terverifikasi | terbuka | `backend/routers/maintenance.py:244-276` (update tanpa filter status `:262`; `record` tanpa `before` `:273-274`), PATCH `:206-243` |
| E-15 | Laba-rugi berbasis campuran: pendapatan = uang masuk (termasuk DP perjalanan bulan depan), sebagian biaya akrual; tanpa buku besar, tanpa pendapatan diterima di muka, tanpa tutup buku; P&L per unit memakai basis lain | Tinggi | A2-04 | AM-6 | terverifikasi (docstring menyatakan "revenue = Σ payments (cash-in)" → keputusan desain, bukan salah ketik); dampak regulasi **perlu dikonfirmasi ke konsultan** | terbuka (butuh K-03) | `backend/services/finance.py:78-91`; `backend/services/finance_automation.py:46-60,85-104` |
| E-16 | Tanpa pemisahan tugas: ops_admin dapat membuat pencairan atas nama sopir mana pun dengan **rekening yang diketik bebas**, lalu membayarnya sendiri; payroll generate→approve→pay satu orang; void+hapus invoice & hapus biaya oleh orang yang sama | Tinggi | A2-09 | AM-4 | terverifikasi | terbuka (butuh K-02) | `backend/routers/driver_fees.py:33-39,81-97,122-161`; `backend/permissions_config.py:38` |
| E-17 | Pemetaan akun→sopir jatuh ke telepon lalu **nama** (sopir bernama sama melihat/menjalankan trip sopir lain); `locations.py` memakai salinan `$or` sendiri tanpa jaga nilai kosong; `drivers.user_id` unik hanya di kode; hapus sopir tidak menonaktifkan akun | Tinggi | A1-03 (+A1-28, A2-23 sebagian) | AM-4, AM-1 | terverifikasi (bersyarat data) | terbuka (butuh K-09) | `backend/services/rbac_scope.py:24-33`; `backend/routers/locations.py:47-53` |
| E-18 | Jendela perawatan dari formulir = tanggal saja → server menafsirkan 00:00 **UTC** (07:00 WIB) dengan interval setengah-terbuka: hari terakhir, subuh hari pertama, dan perawatan 1 hari **tidak memblok** booking; format tak terbaca diam-diam tidak memblok | Tinggi | A1-06 (+B-19, C-18 terkait) | AM-5 | terverifikasi + skrip (diulang, E1: 3 dari 4 kasus tak bentrok) | terbuka | `frontend/src/components/app/MaintenanceFormDialog.jsx:62-69,128-132`; `backend/routers/maintenance.py:175`; `backend/services/geo.py:53-55`; `backend/services/availability.py:80-90,139-153` |
| E-19 | Event `wa.inbound` ke-2 dst. **selalu gagal disimpan**: `emit` menulis `dedupe_key: None` eksplisit, indeks `events.dedupe_key` unik+sparse tetap mengindeks null → otomasi routing agen, notifikasi, hook konversi iklan tidak jalan (senyap, hanya warning log); event tak pernah dipurge, jadi permanen | Tinggi | B-02 | AM-1, AM-7 | terverifikasi + eksperimen B (E2: 3 WA masuk → event/run/notif tetap 1) | terbuka | `backend/services/events.py:80-95`; `backend/server.py:253`; `backend/services/whatsapp.py:645-653` |
| E-20 | Instalasi produksi baru (tanpa seed demo) hanya memasang **4 dari 24** aturan otomasi; penanda menyimpan ke-24 nama sehingga restart tak pernah menambah: tak ada WA konfirmasi booking, tanda terima bayar, pengingat invoice lewat tempo, notifikasi lead | Tinggi | B-03 | AM-9 | terverifikasi + eksperimen B (`fresh_install_rules.json`) | terbuka | `backend/services/automation.py:347-392` (`:364-366`); `deploy/install_vps.sh:121-125`; `default_rules()` hanya dipakai seed & tombol reset (`backend/routers/automation.py:87`, `scripts/seed_data.py:917`) |
| E-21 | Instal dengan `SEED_DEMO=true`: `create_owner.py` lalu `seed_data.py` yang mengosongkan `users` & `settings` → akun owner asli terhapus, tersisa akun demo `@demo.local` berkata sandi yang tertulis di repo (lokasi: `scripts/seed_data.py:97`) | Tinggi | B-04 (+B-15) | AM-9 | terverifikasi + eksperimen B (E6) | terbuka | `deploy/install_vps.sh:121-125`; `scripts/seed_data.py:59-95` |
| E-22 | Konversi penawaran cek-lalu-tulis tanpa CAS: dua permintaan paralel **dengan armada berbeda** → 2 booking untuk 1 penawaran; `valid_until` tak ditegakkan (status `expired` tak pernah ditulis); `origin` kosong melewati validasi | Tinggi | B-05, A1-23 | AM-2 | terverifikasi + eksperimen B (E5: 200/200) — dengan koreksi pemicu (§3.4) | terbuka | `backend/routers/quotations.py:255-328` (cek `:261`, insert dalam kunci armada `:311-325`, tandai `converted` `:326-328`) |
| E-23 | Odometer awal dari sopir tidak dibandingkan dengan odometer armada dan bisa ditulis ulang; jarak = akhir − awal tanpa batas atas → uang jalan/km payroll dapat digelembungkan (bila tunjangan km aktif & trip tanpa fee) | Tinggi | B-08 | AM-7 | terverifikasi; penerimaan angka = eksperimen B (alur s2); dampak payroll = **dugaan** (logika, tidak dieksekusi) | terbuka | `backend/routers/driver.py:118-120`; `backend/services/trips.py:16-33,196-212,333-334`; `backend/services/payroll.py:100-123` |

### 3.3 Sedang & Rendah

Kolom "Verifikasi": selain yang ditandai, status bukti = **menurut laporan asal** (tidak diverifikasi ulang
penggabung).

| ID | Temuan | Sev | Asal | AM | Verifikasi / bukti asal | Bukti utama @ 9e4bb3d |
|---|---|---|---|---|---|---|
| E-24 | Dimensi sopir tidak diserialkan (`driver_lock` hanya di PATCH); rombongan tidak cek sopir antar-unit, cek sopir & perawatan di luar kunci; guardrail INV-RACE-01 hijau palsu | Sedang | A1-10, C-09 | AM-2 | rombongan: terverifikasi; balapan: dugaan | `backend/routers/bookings.py:290-331`; `scripts/guardrails/verify_reservation_locks.py:9-12` |
| E-25 | Semua `create_index` startup dalam satu `try`: satu gagal → semua indeks unik sesudahnya (dedupe event/otomasi, booking publik, landing) tidak dibuat, hanya warning | Sedang | A1-11, A2-27 (indeks) | AM-1, AM-3 | terverifikasi | `backend/server.py:213-309` |
| E-26 | Periode laporan, payroll & tahun/bulan penomoran dihitung dari potongan string **UTC**: transaksi 00:00–06:59 WIB tanggal 1 masuk bulan/tahun sebelumnya; invoice 1 Jan 01:05 WIB bernomor tahun lalu | Sedang | A2-11, B-18, A2-05 (tahun), A1-12 (tahun QUO), C-18 (penomoran) | AM-5 | skrip (diulang: WIB-1, NUM-1, A1-E9); kode terverifikasi `numbering.py:92-105` | `backend/services/finance.py:85`; `backend/services/finance_automation.py:51-58,219`; `backend/services/payroll.py:55-61`; `backend/services/numbering.py:92-105` |
| E-27 | "Hari ini" operasional = tanggal UTC: papan Dispatch, panel Perlu Perhatian, Ruang Kerja Driver, ringkasan sopir → jemputan subuh tampil di hari yang salah | Sedang | A1-13 | AM-5 | skrip (diulang: E2, E3, E8) | `backend/routers/dispatch.py:45-54`; `backend/services/attention.py:171`; `frontend/src/features/app/Dispatch.jsx:30`; `frontend/src/features/app/DriverWorkspace.jsx:105-112` |
| E-28 | Identitas pelanggan: booking publik di-dedupe via email tak terverifikasi (booking menempel ke pelanggan lain); normalisasi telepon `0062…`/`+62 0…` salah; email peka huruf besar; nomor tujuan WA berbeda per event | Sedang | A1-14, B-09 | AM-7 | skrip (diulang: E4) + eksperimen B (`checks_final.json`) | `backend/services/identity.py:20-90`; `backend/services/booking_public.py:175-204`; `backend/services/wa_payload.py:12-30` |
| E-29 | Percakapan WA terfragmentasi per format nomor (1 orang = 4 percakapan) | Sedang | B-10 | AM-7 | eksperimen B | `backend/services/whatsapp.py:342-386` |
| E-30 | Lookup publik kode+telepon membuat token untuk booking **apa pun** (termasuk ERP); kode berurutan; token tak kedaluwarsa dan ikut terkirim di `GET /api/bookings` (termasuk ke sopir) | Sedang | A1-15 | AM-4 | terbukti kode | `backend/routers/booking_public.py:228-239`; `backend/services/booking_public.py:507-514`; `backend/routers/bookings.py:74,81` |
| E-31 | Armada/sopir "macet" `on_trip`/`online` karena trip `standby` masa depan dihitung aktif saat membebaskan | Sedang | A1-16 | AM-8 | terbukti kode | `backend/services/trips.py:89,160-178,296-302,487-493` |
| E-32 | Sopir/armada di booking ≠ di trip (unassign, ganti pada booking selesai, assign ulang trip berjalan, jadwal ulang booking `ongoing`) | Sedang | A1-17 | AM-8 | terbukti kode | `backend/routers/bookings.py:417-438,598,659-661`; `backend/routers/dispatch.py:223-249` |
| E-33 | `customers.total_trips` tak pernah ditulis (KPI pelanggan kembali = 0); `hold/pending` hilang dari laporan per status; ROAS memakai nilai estimasi lead | Sedang | A1-18, A2-19, B-17 (laporan) | AM-8 | terbukti kode | `backend/services/analytics.py:161-162,314`; `backend/services/reports.py:14,85-89,112-120` |
| E-34 | Permintaan ulasan hanya memakai `contact_phone` → booking ERP/penawaran tak pernah dikirimi, baris tetap `sent` | Sedang | A1-19 | AM-8 | terbukti kode | `backend/services/reviews.py:79-106,196-199` |
| E-35 | DP 0% (sah di pengaturan) dibaca 30% oleh DP-gate pembayaran & penyapu hold → hold dibatalkan otomatis | Sedang | A1-20, A2-17 | AM-9 | skrip (diulang: A1-E6, DP-0); terverifikasi `notifications.py:242-244`, `payments.py:133-135` | `backend/routers/settings.py:59-64` |
| E-36 | Webhook WA Meta tanpa autentikasi bila `app_secret` kosong (bawaan) → lead palsu & auto-reply ke nomor sembarang | Sedang | A1-21 | AM-9 | terbukti kode (bersyarat konfigurasi) | `backend/routers/whatsapp.py:145-148`; `backend/services/whatsapp.py:39,671-674` |
| E-37 | Kirim kampanye WA tanpa CAS (blast ganda) & tanpa reaper `sending` | Sedang | A1-22 | AM-2 | dugaan (bukti kode) | `backend/services/campaigns.py:25-30,63-71` |
| E-38 | Piutang terlalu lebar: memuat `pending`/`hold`, tanpa write-off, aging dari tanggal berangkat, `$limit 1000` sebelum dijumlah, `remind-all` menagih permintaan yang belum di-ACC | Sedang | A2-13 | AM-6 | terbukti kode (terverifikasi `finance.py:132-156`) | `backend/services/finance_automation.py:286-336` |
| E-39 | Tidak ada jalur koreksi pembayaran, penyesuaian tagihan (biaya tambahan), kelebihan bayar, potongan PPh 23 | Sedang | A2-14 | AM-6 | terbukti kode | `backend/routers/payments.py:22-35`; `backend/schemas.py:92-99` |
| E-40 | Refund dicatat sebagai kas keluar saat keputusan batal, tanpa status transfer/rekening/bukti | Sedang | A2-15 | AM-6 | terverifikasi | `backend/services/booking_cancel.py:32-50` |
| E-41 | Invoice tidak ikut perubahan harga; `void→draft` dibuka ulang tanpa cek tumpang-tindih → dua invoice `paid` atas uang yang sama | Sedang | A2-16 | AM-6 | skrip (diulang: INV-OVL) | `backend/routers/invoices.py:32-33,104-139,285-289` |
| E-42 | Payroll: cek tumpang-tindih periode lalu insert tanpa kunci; PATCH payout tanpa CAS & tanpa audit; persen komisi tanpa batas atas | Sedang | A2-18 | AM-2 | terbukti kode | `backend/routers/payroll.py:81-95,119-141`; `backend/schemas.py:763` |
| E-43 | Arus kas: "Saldo Akhir" = kumulatif 6 bulan mulai 0 (bukan saldo bank); kas keluar mitra pada tanggal konfirmasi; pelunasan mitra tidak dibaca | Sedang | A2-20 | AM-6 | terbukti kode | `backend/services/finance_automation.py:216-271`; `frontend/src/components/app/FinanceCashflow.jsx:33-85` |
| E-44 | Pemotongan diam-diam (`to_list` 2000/5000, `$limit` 1000) pada AR/rekonsiliasi/P&L/BI | Sedang | A2-21 | AM-6 | terbukti kode | `backend/services/finance.py:141`; `backend/services/finance_automation.py:41,158-159` |
| E-45 | Tanggal/periode bisnis diterima sebagai teks bebas: `completed_at` servis "31/12/2026" membuat biaya Rp1,3 jt hilang dari P&L & arus kas; periode payroll non-ISO menghitung trip lintas tahun & memblok periode benar; `paid_at` mitra, `due_at` invoice, `period` langsung ke `$regex`; tanggal sub-charter string campur format | Sedang | B-06, B-07, A2-26, A2-18 (validasi), A1-31 (tanggal) | AM-7, AM-5 | eksperimen B (E3, E4) + skrip (diulang: A1-E10) | `backend/schemas_ops.py:90-94`; `backend/schemas.py:777-787`; `backend/services/finance_automation.py:24-30` |
| E-46 | Pajak & meterai tidak dimodelkan (PPN/PPh/NPWP pelanggan/e-Faktur; meterai = sakelar statis), padahal template landing menjanjikan "Faktur & PPN" — **perlu dikonfirmasi ke konsultan** | Sedang | A2-22 (+C-08) | AM-6 | terverifikasi (`doc_layout.py:74`, `landing_templates.py:224-243`) | `backend/routers/invoices.py:149-157` |
| E-47 | Hapus sopir = hard delete walau ada saldo fee/pencairan terbuka/riwayat; utang ke sopir yatim; akun login tetap aktif | Sedang | A2-23, A1-28 | AM-1 | terbukti kode | `backend/routers/drivers.py:168-187`; `backend/routers/driver_fees.py:110` |
| E-48 | Hapus customer meninggalkan rujukan menggantung di lead & penawaran | Sedang | B-11 | AM-1 | eksperimen B (`verify_schema` FAIL 2) | `backend/routers/customers.py:159-170` |
| E-49 | Nama denormalisasi basi setelah rename master (pelanggan/armada/sopir) tanpa kebijakan snapshot vs cache; sebaliknya master titik jemput/destinasi di-join lewat **nama** dan rename/merge menulis ulang booking historis | Sedang | B-14, A1-27 (rename), A1-29 | AM-8 | eksperimen B + terbukti kode | `backend/routers/pickup_points.py:97,128-131,213-215,250-256`; `backend/routers/vehicles.py:139` |
| E-50 | Kamus enum: koersi diam-diam (`stage "hot"→new`, kategori `BBM→other`), nilai liar (`payments.method="refund"`, `leads.source` bebas), tiga bentuk invoice dengan field pembeda berbeda | Sedang | B-17, A2-24 (enum) | AM-7 | eksperimen B | `backend/routers/leads.py:140`; `backend/routers/expenses.py:47`; `backend/services/booking_cancel.py:43` |
| E-51 | Servis selesai tidak memperbarui `last_service_odometer` → preventif langsung "overdue" | Sedang | B-21 | AM-8 | eksperimen B (E3) | `backend/routers/maintenance.py:264-270` |
| E-52 | *(sudah ada, rombongan E20)* BI/CRM/konversi iklan menghitung unit anak sebagai transaksi (1 rombongan 4 unit = "Champions"; nilai konversi = unit pertama) | Sedang | C-11 | AM-8 | terbukti kode | `backend/services/growth.py:140,155-161`; `backend/services/conversion_hooks.py:120-131` |
| E-53 | *(sudah ada)* Penawaran rombongan dikonversi menjadi 1 booking 1 armada bernilai seluruh penawaran | Sedang | C-15 | AM-8 | terverifikasi (`quotations.py:290-305`) | `backend/routers/quotations.py:290-305` |
| E-54 | Field & aktor pembatalan/persetujuan tidak seragam (4 jalur, 3 bentuk; aktor email vs user id); audit rombongan dicatat `entity_type=booking` dengan id grup | Rendah | A1-24, B-25, C-20 | AM-6 | terbukti kode + eksperimen B | `backend/routers/bookings.py:354-355,552-559`; `backend/routers/booking_admin.py:108,198` |
| E-55 | Trip ganda per booking mungkin (assign paralel beda armada / check-in tanpa kunci); tanpa unik parsial `trips.booking_id` | Rendah | A1-25 | AM-1 | dugaan | `backend/routers/dispatch.py:223-259`; `backend/routers/driver.py:93-112` |
| E-56 | Idempotensi WA masuk hanya di kode (tanpa unik `wa_message_id`; percakapan cari-lalu-buat) | Rendah | A1-26 | AM-1 | dugaan | `backend/services/whatsapp.py:362-386,553-555,638` |
| E-57 | Siklus hidup armada: `inactive/sold` walau ada booking mendatang; hapus menyisakan trip/perawatan/lokasi/sub-charter yatim; plat unik hanya kode & peka format | Rendah | A1-27 | AM-1 | terbukti kode | `backend/routers/vehicles.py:28-33,62-64,146-165,195-206` |
| E-58 | Validasi lemah: tanpa `max_length` di lead/perawatan; ubah `phone` lead tanpa `phone_normalized`; `assigned_to` boleh sopir; PATCH perawatan tanpa cek `workshop_id` | Rendah | A1-30 | AM-7 | terbukti kode | `backend/schemas.py:439,475`; `backend/routers/leads.py:142-144,202-213` |
| E-59 | Uang `float` di beberapa jalur tulis; add-on pecahan melanggar INV-1 (gate INV-11 tak memeriksa add-on); pembulatan half-to-even (BE) vs half-up (FE) | Rendah | A1-31 (uang), A2-25, B-16 | AM-7 | skrip (diulang: A1-E5, ROUND) + eksperimen B | `backend/schemas.py:74`; `backend/routers/bookings.py:42-56`; `backend/core_utils.py:36-44` |
| E-60 | Kunci dedupe event terlalu lebar (WA konfirmasi keberangkatan tak terkirim ulang setelah jadwal ulang) | Rendah | A1-32 | AM-2 | terbukti kode | `backend/routers/dispatch.py:292-293`; `backend/routers/bookings.py:677-678` |
| E-61 | Privasi/retensi: share jadwal default menampilkan nama pelanggan; `events.payload`, `messages`, `created_ip` tanpa retensi (UU PDP — perlu dikonfirmasi ke konsultan) | Rendah | A1-33 | AM-9 | terbukti kode | `backend/services/schedule_share.py:29`; `backend/services/events.py:89-95` |
| E-62 | Drift dokumen SSOT & registri status (`trips.status` tanpa `cancelled`, `selesai`, `invoices.type`, berkas HANDOFF yang dirujuk tidak ada, `snooze_until` tanpa pembaca) | Rendah | A1-34, A2-24 (dokumen) | AM-10 | terbukti kode | `docs/03_DATA_MODEL.md:30,53-62,159,175-188` |
| E-63 | FE Dasbor menampilkan KPI pendapatan/piutang ke marketing padahal tak dikirim backend (Rp0) — perlu dicek ulang setelah perbaikan E-03 | Rendah | A1-35 | AM-4 | terbukti kode | `frontend/src/features/app/Dashboard.jsx`; `backend/routers/dashboard.py:90-93` |
| E-64 | Jendela crash & celah audit: payroll approve-sebelum-expense; kegagalan audit ditelan; tanpa audit pada auto-cancel hold, `update_payout`, sinkron status invoice | Rendah | A2-27 (sisa) | AM-3 | terbukti kode | `backend/routers/payroll.py:158-162`; `backend/services/audit.py:86-87` |
| E-65 | Seed ulang tidak membersihkan data aktivitas (fee entry, pencairan, aset bukti) → yatim | Rendah | B-15 | AM-9 | eksperimen B | `scripts/seed_data.py:59-95` |
| E-66 | Waktu tanpa zona di API ditafsirkan UTC (`08:00` = 15:00 WIB); form rombongan memakai zona browser | Rendah | B-19, C-18 (form) | AM-5 | eksperimen B; terverifikasi `geo.py:53-55` | `backend/services/geo.py:53-55` |
| E-67 | Rute antar-jemput kedua tanpa kode → HTTP 500 (unik-sparse pada `""`) | Rendah | B-20 | AM-1 | eksperimen B | `backend/services/booking_public.py:67`; `backend/routers/transfer_routes.py:70-75` |
| E-68 | Pencairan fee parsial tidak menandai biaya akrual lunas (utang sopir terbaca penuh) | Rendah | B-22 | AM-6 | eksperimen B | `backend/services/driver_fee_ledger.py:52-70` |
| E-69 | Anomali seed ("data emas" gate) + gate buta: trip selesai untuk booking `confirmed`, invoice seed tak sesuai alokasi, percakapan tertaut pelanggan salah; gate tak memeriksa trip↔booking/alokasi invoice | Rendah | B-23 | AM-10 | eksperimen B | `scripts/seed_data.py:335-340,484-495,920-933` |
| E-70 | **[baru, penggabung]** Berkas media lokal (termasuk bukti transfer) berada di bawah mount statis tanpa auth `/api/uploads`; jalur memakai uuid4 (tidak dapat ditebak) dan `storage_path` tidak dikirim API → risiko hanya bila jalur bocor; relevan untuk kelengkapan perbaikan E-02/E-04 | Rendah | penggabung | AM-4 | terverifikasi (kode & compose); paparan = dugaan | `backend/server.py:186-191`; `backend/services/media_store.py:40,55,249-251`; `deploy/docker-compose.yml:28-29,41` |
| E-71 | **[baru, penggabung, dari inventaris]** Upsert tanpa indeks unik selain `counters` (E-12): `ga4_identities.identity_key` (indeks unik dideklarasikan tetapi `ensure_indexes` tidak pernah dipanggil saat startup), `geocode_cache.q`, `numbering_rules.key`, `user_onboarding.user_id` | Rendah | inventaris §1/§4 | AM-1 | terverifikasi (grep: tak ada pemanggil) | `backend/services/ga4.py:41-45` |

### 3.4 Catatan verifikasi ulang Kritis & Tinggi (apa yang dibaca, koreksi)

- **E-01** — dibaca `trips.py` seluruh endpoint: `_driver_scope` mengembalikan `None` untuk non-sopir, jadi
  marketing tanpa filter; `update_trip_status` hanya menolak sopir yang bukan pemilik. `locations.py`: `live` &
  `history` tanpa scope sama sekali. **Benar.**
- **E-02** — `attach_proof` mendaftarkan aset dengan `source="payment_proof"`; `list_assets` hanya menyaring
  `deleted`; semua endpoint media `Depends(MEDIA)` (section media memuat marketing); `public_media` menyajikan aset
  apa pun yang tidak terhapus dengan `max-age=31536000, immutable` bila `?v=` cocok. **Benar.**
- **E-03** — `recent` tanpa scope, `my_active_bookings = active_bookings`. Severity: A1 menurunkan ke Tinggi
  (6 baris, tanpa kontak); rubrik secara eksplisit menaruh "sopir/marketing ke data di luar haknya" di Kritis →
  **Kritis** (lihat §4).
- **E-04** — saat memverifikasi E-02, penggabung menelusuri semua pemanggil `register_asset`/`upload_bytes`:
  `driver_fees.pay_withdrawal` dan `documents` juga mendaftarkan ke Media Library tanpa penyaringan. Klaim A2 §5
  "kebocoran (keuangan) hanya di Dasbor" **terlalu luas** — ada jalur bocor lewat Media Library (route non-keuangan).
- **E-05** — penyapu: `paid < dp_amount` dan `proof_status != pending` → `cancelled` + `hold_expired_at` saja,
  tanpa `post_cancellation`/`record`. `cancel_public` hanya cek status & bukti pending. Catatan kecil: A1 menyebut
  `cancel_public` hanya menulis status+alasan; sebenarnya juga `cancelled_at`, `cancelled_by`, melepas promo,
  dan emit event — inti temuan tidak berubah.
- **E-06** — urutan di `create_payment`: `find_one_and_update($inc)` (`:58-70`) lalu dokumen dibangun dengan
  `must_be_choice` (`:81-85`) yang melempar 400. Hanya `DuplicateKeyError` yang mengembalikan `$inc`. Jalur UI
  aman: `PaymentProofsPanel.jsx:40` hanya mengirim `amount` (method default `transfer`) dan `PaymentDialog.jsx`
  hanya menawarkan nilai sah → pemicu = klien API/integrasi. **Benar, bersyarat** → Tinggi.
- **E-07** — `PAYMENT_TYPES` memuat `refund`/`penalty`, skema `amount gt=0`, `$inc` tanpa melihat `type`;
  DP-gate memakai `new_paid` apa pun jenisnya. `_issue_receipt` menolak `type=refund`. **Benar.**
- **E-08** — `fee_status` = `partial`/`sent` bila uang tertahan < denda; `create_payment` menolak booking
  `cancelled`; AR `status != cancelled`. **Benar.** (Keluaran skrip A2 menyebut `payments.py:197`; baris sebenarnya
  `:41-42`.)
- **E-09** — `post_cancellation` hanya mem-void `OPEN_STATUS = (draft, sent, partial)`; `_status_from_paid(…, 0,
  "paid")` = `"sent"` (dibuktikan dua skrip); `send_booking_invoice_wa` untuk booking batal memilih invoice
  `OPEN_STATUS` terbaru. **Benar.**
- **E-10** — `confirm`/`settle`: cek status di Python lalu `update_one({"id"})` tanpa filter status; `settle`
  menulis `amount = cost` penuh; `create_settlement` mitra tak dibatasi sisa AP. Hasil ganda butuh dua permintaan
  bersamaan → **dugaan**; ketiadaan propagasi dari batal/jadwal ulang terverifikasi (grep).
- **E-11** — benar, dengan **koreksi**: A1 menulis "komisi % sopir (bawaan memakai angka ini)". `revenue_base`
  bawaan memang `trip`, tetapi `enable_commission_pct` bawaan **False** (`payroll.py:20-29`) dan payroll hanya
  mengambil trip `completed` (`:64-67`). Jadi dampak uang **bersyarat**; dampak laporan (Fleet ROI/kinerja sopir
  menghitung trip batal, `analytics.py:197-214` tanpa filter status) **tidak bersyarat**.
- **E-12** — blok indeks startup tidak memuat indeks unik untuk nomor-nomor tersebut; `next_seq` `upsert=True`
  tanpa unik `id`. **Koreksi rujukan A2-05:** baris `numbering.py:127-134,225-251,239-243,245-250` tidak cocok
  dengan snapshot; yang benar `_period` `:96-105`, `generate` `:194-220` (start non-atomik `:208-212`, cek
  "sudah dipakai" `:214-219`). Isi temuan tetap benar.
- **E-13** — `delete_invoice` mengizinkan `draft`/`void`; `void` bisa berasal dari `sent`/`partial`
  (`MANUAL_TRANSITIONS`); `delete_expense` dan `delete_maintenance` tanpa cek periode/status. **Benar.**
- **E-14** — `complete_maintenance` tanpa filter status; `record(...action="complete")` tanpa `before`. **Benar.**
- **E-15** — benar; docstring `profit_loss` menyatakan basis kas secara sadar. Ini **kesenjangan desain/standar**
  (bukan bug kode) yang membutuhkan keputusan K-03.
- **E-16** — `_target_driver` mengizinkan owner/ops menunjuk sopir mana pun; rekening dari body; `pay_withdrawal`
  tidak membandingkan `paid_by` dengan `requested_by`. **Benar.**
- **E-17** — `resolve_driver`: `user_id` → telepon (bila ada) → nama. `locations.py:47-49` memakai `$or` dengan
  `user.get("phone")`/`user.get("name")` tanpa jaga kosong/None. **Benar, bersyarat data.**
- **E-18** — `parse_iso("2026-12-20")` → 00:00 UTC; `overlaps` setengah-terbuka; skrip E1 diulang: 3 dari 4 kasus
  tidak bentrok. **Benar.**
- **E-19** — `emit` selalu menyertakan `"dedupe_key": dedupe_key` (None bila tak diberi); `wa.inbound` dipanggil
  tanpa `dedupe_key`; indeks `events.dedupe_key unique, sparse` (sparse tetap mengindeks null eksplisit). Tidak ada
  purge koleksi `events` di kode aplikasi (grep). **Benar.**
- **E-20** — `mark is None` → `installed` = semua nama kecuali 4 di `SYNC_ADDED_RULES` → hanya 4 yang di-insert;
  penanda lalu menyimpan semuanya. **Benar.**
- **E-21** — `install_vps.sh` menjalankan `create_owner.py` lalu (bila `SEED_DEMO=true`) `seed_data.py`, yang
  `delete_many({})` atas `users` & `settings`. **Benar, bersyarat flag.**
- **E-22** — benar, dengan **koreksi pemicu**: ringkasan B menyebut "klik ganda". Klik ganda dengan armada yang
  sama ditolak — permintaan kedua menunggu `vehicle_lock`, lalu `find_conflicts` menemukan booking pertama
  (`confirmed`) → 400. Booking ganda terjadi bila dua permintaan bersamaan memilih **armada berbeda** (dua tab/dua
  admin) — persis skenario eksperimen B (V-01 & V-02).
- **E-23** — `odometer_start` disimpan mentah lewat `extra`; batas bawah akhir = `odometer_start`; tunjangan km
  `allowance_per_km × Σ distance_km` hanya bila `enable_allowance_km` (bawaan False) dan trip tanpa fee.
  **Benar, bersyarat**; ada titik kontrol manusia (approve payroll) tetapi tanpa peringatan deviasi.

---

## 4. Rekonsiliasi konflik antar-laporan

| # | Konflik | Laporan | Bukti yang dibaca | Resolusi |
|---|---|---|---|---|
| 1 | Severity kebocoran Dasbor | A1-08 Tinggi vs A2-01 Kritis | `dashboard.py:71-74,88,96-97` | **Kritis** (E-03): rubrik menaruh akses sopir/marketing di luar hak pada Kritis; jumlah baris kecil tidak mengubah kelas. |
| 2 | `$inc` sebelum validasi | A2-27 "jendela crash", Rendah vs B-01 Tinggi | `payments.py:58-87` | **Tinggi** (E-06): pemicunya bukan crash melainkan HTTP 400 biasa yang deterministik; B membuktikannya. Sisa A2-27 tetap Rendah (E-64). |
| 3 | Konversi penawaran ganda | A1-23 Sedang (dugaan) vs B-05 Tinggi (terbukti) | `quotations.py:255-328` | **Tinggi** (E-22) karena terbukti dan berdampak uang (bersyarat). Klaim "klik ganda" dikoreksi: perlu armada berbeda. |
| 4 | `trips.revenue` basi | A1-04 Tinggi vs A2-12 Sedang | `analytics.py:197-214`, `payroll.py:20-29` | **Tinggi** (E-11): mengubah laporan (Fleet ROI menghitung trip batal) = "korupsi data yang mengubah laporan". Klaim komisi "bawaan" dikoreksi menjadi bersyarat. |
| 5 | Penomoran | A1-12 Sedang, B-13 Sedang, A2-05 Tinggi | `server.py:213-309`, `numbering.py:92-105,194-220` | Dipecah: keunikan nomor dokumen legal → **E-12 Tinggi** (bersyarat balapan); tahun UTC → **E-26 Sedang** (kelompok WIB/UTC); nomor bolong → **E-13** (hapus permanen). |
| 6 | Tanggal teks bebas | A2-26 Rendah vs B-06/B-07 Sedang | eksperimen B E3/E4 | **Sedang** (E-45): akibat terukur (biaya hilang dari P&L; payroll lintas tahun). |
| 7 | Hapus sopir | A1-28 Rendah vs A2-23 Sedang | `drivers.py:168-187` | **Sedang** (E-47): ada utang ke sopir yang menjadi yatim. |
| 8 | Nama master | A1-29 Rendah vs B-14 Sedang | eksperimen B | **Sedang** (E-49), digabung dengan bagian rename A1-27. |
| 9 | A1-09 vs A2-10 (perawatan) | keduanya Tinggi, cakupan berbeda | `maintenance.py:244-289` | Dipecah: hapus permanen → E-13 (bersama invoice/biaya); penyelesaian tanpa CAS → E-14. |
| 10 | B-24 vs A1-01 | Kritis keduanya | `trips.py` | Satu temuan E-01. |
| 11 | C-02 vs A1-05/A2-02 | satu masalah | `notifications.py:238-286` | Satu temuan E-05; C-02 menambah konteks grup (§8). |
| 12 | C-09 vs A1-10; C-16 vs A1-04; C-20 vs A1-24/B-25 | duplikat "sudah ada" | — | Digabung ke E-24, E-11, E-54. |
| 13 | A2 §5 "RBAC keuangan: kebocoran hanya di Dasbor" | A2 | `driver_fees.py:134-142`, `media_lib.py:273-286` | **Terbantah sebagian**: ada E-04 (bukti pencairan fee sopir di Media Library). |
| 14 | Rujukan baris `numbering.py` | A2-05 | snapshot | Dikoreksi (lihat §3.4 E-12). |
| 15 | Rujukan `payments.py:197` di keluaran skrip A2 (CFEE) | A2 | snapshot | Baris sebenarnya `payments.py:41-42`. |
| 16 | "Kebaikan" yang tampak bertentangan | A1 §5 (INV-4 armada lengkap) vs E-24 (sopir) | `bookings.py:290-331` | Tidak bertentangan: armada dijaga, dimensi sopir tidak. |

Tidak ditemukan klaim yang perlu **diturunkan** menjadi dugaan selain yang memang sudah ditandai dugaan oleh
laporan asal (balapan E-10, E-12, E-37, E-55, E-56 dan dampak payroll E-23).

---

## 5. Akar masalah awal (AM-x)

| AM | Akar masalah | Bukti (inventaris & kode) | Temuan |
|---|---|---|---|
| **AM-1** | **Invarian tidak dijadikan constraint DB.** Keunikan & rujukan dijaga kode aplikasi atau pemeriksa pasca-kejadian. | 0 dari 78 koleksi punya validator; **49/78** koleksi tanpa indeks unik selain `_id`; nomor bisnis tanpa unik (inventaris §1–§2); 7 upsert tanpa unik; `verify_data_integrity.py` tidak di `gate.sh` | E-10, E-12, E-17, E-19, E-25, E-47, E-48, E-55, E-56, E-57, E-67, E-71 |
| **AM-2** | **Transisi status cek-lalu-tulis tanpa CAS**, dengan banyak penulis per field status. | 33 dari 45 field status punya >1 penulis (`bookings.status` 16); hanya 26,9% situs non-insert ber-CAS, 64,4% filter hanya `id` (inventaris §1, §3) | E-10, E-14, E-22, E-24, E-37, E-42, E-60 |
| **AM-3** | **Tanpa transaksi & tanpa kompensasi.** Mongo standalone; efek samping berurutan (`$inc` → validasi → insert → audit). | `deploy/` mongo:7 standalone; `payments.py:58-102`; loop insert rombongan `bookings.py:332-355`; blok indeks tunggal `server.py:213-309` | E-06, E-25, E-64, C-04 |
| **AM-4** | **Otorisasi per-route ad hoc + penyimpanan serba guna.** `require_section` ditambal per router; scope baris dipanggil per handler; Media Library menampung aset CMS sekaligus dokumen keuangan. | 23 route hanya login; hanya 5 handler memanggil `rbac_scope` (inventaris §1); komentar RBAC-SECT-01 `bookings.py:34-40`; `register_asset` dipakai bukti bayar, pencairan, dokumen | E-01, E-02, E-03, E-04, E-16, E-17, E-30, E-63, E-70 |
| **AM-5** | **Tanggal bisnis WIB tidak dimodelkan.** Penyimpanan UTC sudah benar, tetapi "hari/bulan/tahun" diturunkan dengan memotong string UTC; tanggal-saja/naif = UTC. | `geo.py:53-55`; `finance.py:85`; `numbering.py:92-105`; `dispatch.py:45-54`; pembanding yang benar `bookings.py:85-99` (kalender WIB) | E-18, E-26, E-27, E-45, E-66 |
| **AM-6** | **Keuangan tanpa buku besar, periode, dan alur reversal.** `paid_amount` adalah angka yang ditulis banyak jalur; refund/denda/void tersebar; ≥4 jalur pembatalan dengan kebijakan berbeda; koreksi = hapus/ubah baris. | tak ada koleksi jurnal/akun/periode (78 koleksi); `booking_cancel.post_cancellation` hanya dipanggil jalur admin | E-05, E-07, E-08, E-09, E-13, E-15, E-38, E-39, E-40, E-41, E-43, E-44, E-46, E-54, E-68 |
| **AM-7** | **Validasi format/enum di tepi lemah.** Tanggal & periode `str` bebas; enum dikoersi diam-diam; validasi setelah efek; normalisasi identitas parsial. | 90,5% dokumen tulis = dict tangan, hanya 2,4% dari model Pydantic (inventaris §1) | E-06, E-07, E-19, E-23, E-28, E-29, E-45, E-50, E-58, E-59 |
| **AM-8** | **Salinan/turunan disimpan tanpa kebijakan penyegaran** (snapshot vs cache tidak diputuskan; field turunan tanpa penulis). | `trips.revenue`, `customers.total_trips`, `*_name`, `group_size` | E-11, E-31, E-32, E-33, E-34, E-49, E-51, E-52, E-53, C-12 |
| **AM-9** | **Bawaan konfigurasi & deploy tidak aman/tidak lengkap.** Secret kosong = terbuka; seed destruktif; rule otomasi bergantung seed; angka 30 tertanam. | `install_vps.sh:121-125`; `whatsapp.py:39`; `automation.py:347-392` | E-20, E-21, E-35, E-36, E-61, E-65 |
| **AM-10** | **Pemeriksa & dokumen tidak mengikuti kode.** Gate memakai seed beranomali sebagai acuan, tak mencakup add-on, trip↔booking, alokasi invoice; dokumen SSOT drift. | `verify_data_integrity` PASS 36/36 pada seed beranomali (B §5) | E-62, E-69 (+ memperlambat deteksi E-06, E-12, E-59) |

---

## 6. Peta jalan

Prinsip: tiap paket = perubahan kode + **perbaikan data** + **tes yang harus ada** sebelum dianggap selesai.
Tes ditulis sebagai kebutuhan (audit ini tidak menjalankan test suite).

### P0 — segera (bahaya aktif atau perbaikan kecil berdampak besar)

| Paket | E | Perubahan | Perbaikan data | Verifikasi (tes wajib) |
|---|---|---|---|---|
| P0-1 Akses data | E-01, E-02, E-03 (uji ulang), **E-04**, E-63, E-70 | Pastikan perbaikan commit d5fd87e/95f5edc; keluarkan `withdrawal` & `documents` dari Media Library CMS (atau saring `source` di semua `/api/media*` dan `/api/public/media`); sajikan bukti lewat endpoint ber-section `finance`, `no-store` | Pindahkan/tandai aset `source in (payment_proof, withdrawal, documents)`; ganti URL/versi aset bukti (cache publik 1 tahun tidak bisa ditarik — anggap URL lama sudah terpapar); daftar aset bukti yang pernah di-*replace*/hapus (audit log `replaced_by`) untuk ditinjau | Uji RBAC runtime per peran (driver, marketing) untuk `/api/trips*`, `/api/locations*`, `/api/dashboard`, `/api/media*` (tak ada aset bukti), `/api/public/media/{id bukti}` → 404; tambahkan `trips.py`, `locations.py`, `dashboard.py`, `media.py` ke anchor INV-RBAC-02 |
| P0-2 Uang masuk | E-06, E-07 | Validasi `type/method` **sebelum** `$inc`; `POST /payments` hanya `dp/settlement`; kompensasi `$inc` pada semua error setelahnya | Daftar booking `paid_amount ≠ Σ payments` (INV-2) → tinjau lalu `recompute_booking_payment`; daftar payment `type in (refund, penalty)` dengan `amount > 0` → koreksi manual | Tes: `type` tak dikenal → 400 **dan** `paid_amount` tak berubah; `type=refund` → 400; INV-2 harian di scheduler/gate |
| P0-3 Batal dengan uang | E-05 | Penyapu hold & `cancel_public` menolak/menahan bila `paid_amount > 0` → antrean keputusan ops + alarm `attention` (sesuai K-01) | Daftar booking `cancelled` dengan `paid_amount > 0` tanpa refund & tanpa invoice denda → keputusan ops satu per satu | Tes: hold dengan DP parsial terverifikasi lewat batas → tetap `hold` + notifikasi; batal publik dengan `paid > 0` → ditolak; invarian baru INV-G9 "batal ⇒ paid ≤ denda + refund tercatat" |
| P0-4 Sinkron invoice | E-09 | Satu fungsi sinkron: tidak menurunkan `paid` tanpa jejak; tidak menyentuh invoice booking `cancelled` | Cari invoice booking batal yang `reconciled_at` diisi dan status turun dari `paid` → kembalikan/void dengan catatan | Tes: batal+refund lalu "Selaraskan" → invoice DP tidak berubah; `send-invoice-wa` booking batal → 404 bila hanya ada invoice lunas |
| P0-5 WA & otomasi | E-19, E-20 | Jangan tulis `dedupe_key` bila None **atau** indeks parsial `$type: string`; beri `wa.inbound` kunci `wa:in:{msg_id}`; pada DB tanpa rule & tanpa penanda pasang semua default | `$unset` `dedupe_key: null` di `events`; buat ulang indeks; instalasi produksi: bandingkan rule terpasang vs `default_rules()` → pasang yang hilang setelah persetujuan pemilik; percakapan tanpa agen → tinjau/penugasan ulang | Tes: 3 WA masuk → 3 event, 3 run; startup DB kosong → 24 rule; restart tidak menggandakan |
| P0-6 Instalasi aman | E-21 (+E-65) | Seed menolak jalan bila ada user non-demo/transaksi; urutan seed sebelum `create_owner`; jangan hapus `users` | — (cek instalasi yang pernah memakai `SEED_DEMO=true`: pastikan tak ada akun demo aktif di produksi) | Tes: seed pada DB berisi owner non-demo → keluar dengan error, data utuh |
| P0-7 Jendela bengkel | E-18 | Tanggal-saja → `start = 00:00 WIB`, `end = 00:00 WIB hari berikutnya` (inklusif); tolak format tak terbaca (400); simpan ISO UTC kanonik | Migrasi `maintenance_records.start_date/end_date` tanggal-saja ke batas WIB; lalu pindai booking aktif yang kini bentrok → daftar untuk ops | Tes: perawatan 1 hari memblok booking 08:00–17:00 WIB hari itu; hari terakhir memblok; `"20/12/2026"` → 400 |

### P1 — integritas & konsistensi (sebelum membangun fitur rombongan)

| Paket | E | Perubahan | Perbaikan data | Verifikasi |
|---|---|---|---|---|
| P1-1 Indeks & startup | E-25, E-12, E-71, E-55, E-56, E-67 | Satu `try` per indeks + log ERROR + health check "indeks unik wajib"; unik: `counters.id`, `bookings.code`, `invoices.number`, `payments.receipt_no` (parsial string), `quotations.number`, `subcharters.code`, `bookings.quotation_id` (parsial), `expenses.subcharter_id` (parsial), `partner_settlements.subcharter_id`, `trips.booking_id` (parsial, status aktif), `messages.wa_message_id`; panggil `ga4.ensure_indexes`; tangani `DuplicateKeyError` (ambil nomor berikutnya) | **Sebelum** membuat indeks: cari duplikat tiap kunci & selesaikan manual; jangan menomori ulang dokumen legal yang sudah terbit | Tes startup dengan data ganda → health merah, indeks lain tetap dibuat; tes paralel `asyncio.gather` counter scope baru → nomor berbeda |
| P1-2 CAS transisi | E-10, E-14, E-22, E-24, E-37, E-42 | `find_one_and_update` dengan filter status pada confirm/settle sub-charter, `/complete` perawatan, konversi penawaran (`accepted, booking_id null → converting`), kirim kampanye, PATCH payout; `driver_lock` urut setelah `vehicle_lock` di semua jalur tulis `driver_id`; perluas guardrail ke `services/` | Cari: sub-charter dengan >1 expense `sewa_mitra` atau Σ pelunasan > `cost`; penawaran dengan >1 booking; payout periode tumpang-tindih; sopir dengan dua booking beririsan | Tes paralel (2 permintaan serentak) per jalur → tepat 1 efek; guardrail memeriksa finder berada di dalam blok kunci |
| P1-3 Uang & dokumen | E-08, E-13, E-16, E-23, E-35, E-38, E-41, E-44 | Pembayaran `penalty` ke booking batal hingga sisa invoice denda; dokumen bernomor tidak bisa dihapus (void saja), soft-delete biaya; rekening pencairan dari profil sopir + `paid_by ≠ requested_by` (K-02); odometer awal ≥ odometer armada, sekali tulis, peringatan deviasi vs `est_distance_km`; satu fungsi `dp_required` (0 = 0); AR = booking `confirmed/ongoing/completed` + invoice denda terbuka, aging dari `due_at`, tanpa `$limit`; `void→draft` tolak bila rentang tumpang-tindih | Rekonstruksi nomor bolong dari audit log (snapshot terpotong) + backup yang masih ada; daftar pencairan yang rekeningnya ≠ profil sopir; daftar trip `distance_km` ≫ `est_distance_km` | Tes: bayar sisa denda → invoice denda `paid`, AR turun; DELETE invoice bernomor → 400; pencairan dengan `paid_by = requested_by` → 403; DP 0% → tidak dibatalkan penyapu |
| P1-4 Waktu WIB | E-26, E-27, E-45, E-66 | Satu helper `business_date`/`period_bounds_wib` dipakai laporan, payroll, penomoran, dispatch, attention, driver, FE; tipe `date`/`datetime` Pydantic untuk semua field tanggal input; tolak waktu tanpa zona (atau tafsirkan WIB secara eksplisit) | Data UTC tersimpan sudah benar (tak perlu migrasi); pindai string tanggal non-ISO (`maintenance.completed_at`, `vehicles.last_service_date`, periode payout, `partner_settlements.paid_at`, `invoices.due_at`, tanggal sub-charter, `leads.trip_date`) → normalisasi atau tandai; nomor dokumen lama **tidak** diubah (K-06) | Tes batas: transaksi 1 Jan 00:30 WIB masuk Januari & bernomor tahun baru; jemputan 05:00 WIB tampil di papan hari itu; `"31/12/2026"` → 400 |
| P1-5 Identitas & akses | E-17, E-28, E-29, E-30, E-36 | Hapus fallback nama/telepon (fail-closed) setelah semua akun sopir tertaut; unik parsial `drivers.user_id`; dedupe publik hanya via telepon ternormalisasi; normalisasi `00`/`+620`; email lowercase; `contact_phone_normalized` di percakapan; lookup publik dibatasi booking web + batas per kode (K-08); webhook Meta fail-closed tanpa secret | Tautkan `drivers.user_id` untuk semua akun peran driver; hitung ulang `phone_normalized`, lowercase email; daftar pelanggan/percakapan ganda → gabung manual | Tes: akun sopir tak tertaut melihat 0 trip; dua sopir bernama sama terisolasi; webhook tanpa secret → 401/403 |
| P1-6 Turunan basi | E-11, E-31, E-32, E-33 | Pendapatan trip diturunkan dari booking saat dibaca (atau diperbarui di layanan yang mengubah `total_amount`); laporan menyaring `status != cancelled`; pembebasan armada/sopir hanya hitung `to_pickup/on_trip`; satu SSOT penugasan booking↔trip; `total_trips` dari agregasi | Backfill `trips.revenue` untuk trip non-batal (atau hapus pembacaannya); backfill/hapus `customers.total_trips`; daftar booking yang sopirnya ≠ trip | Tes: jadwal ulang berharga baru → Fleet ROI & komisi ikut; trip batal tidak menambah ROI |

### P2 — desain keuangan, retensi & kebersihan (setelah keputusan K)

| Paket | E | Perubahan | Perbaikan data | Verifikasi |
|---|---|---|---|---|
| P2-1 Buku besar & periode | E-15, E-39, E-40, E-43, E-46, E-68 | Sesuai K-03/K-04: label jujur "Penerimaan kas" vs "Pendapatan diakui"; `expense_date`; kunci periode (`finance_periods`); jurnal minimal atau ekspor ke software akuntansi; reversal pembayaran berpasangan; siklus refund `requested→paid` dengan bukti; saldo kas nyata dengan saldo awal; field pajak per invoice & penanda meterai > Rp5 jt | Saldo awal kas/bank; tandai DP diterima di muka per tanggal cut-off | Tes: tulis/hapus bertanggal periode tertutup → ditolak; Σ debit = Σ kredit; laporan bulan tertutup tidak berubah |
| P2-2 Retensi & hapus | E-47, E-48, E-61, (E-13 kebijakan) | Soft-delete/arsip untuk sopir, pelanggan, armada yang dirujuk; retensi payload event/IP; default share jadwal tanpa nama (K-12); arsip offsite jangka panjang (K-05) | Pulihkan rujukan menggantung (lead/penawaran) → kosongkan atau tautkan ulang | `verify_schema` tanpa rujukan menggantung; tes hapus sopir bersaldo → 400 |
| P2-3 Kamus & dokumen | E-49, E-50, E-54, E-58, E-59, E-62 | Satu kamus enum SSOT (tolak, bukan koersi); satu field pembeda invoice; kebijakan snapshot vs cache per field (K-10); `origin_id/destination_id`; aktor = `user_id` + nama; `max_length`; uang int termasuk add-on; sinkronkan `docs/03_DATA_MODEL.md` | Migrasi enum liar, bentuk invoice lama, tipe uang float→int | Gate: INV-1 mencakup add-on; INV-11 memeriksa semua field uang; tes enum liar → 400 |
| P2-4 Kebersihan | E-34, E-51, E-57, E-60, E-64, E-65, E-69 | Ulasan memakai satu fungsi nomor kontak + status `skipped`; `last_service_odometer`; siklus armada; kunci dedupe dengan revisi; audit tidak ditelan; seed dibersihkan & gate ditambah cek trip↔booking/alokasi invoice | Perbaiki seed "data emas" | Gate PASS pada seed yang sudah diperbaiki **dan** FAIL pada kasus uji anomali |
| P2-5 Rombongan yang sudah ada | E-52, E-53 | Kunci transaksi `coalesce(group_id, id)` di RFM/KPI/konversi; konversi penawaran → grup | — | Lihat §8 |

---

## 7. Keputusan pemilik (K-xx)

| ID | Pertanyaan | Opsi | Rekomendasi | Terkait | Dibutuhkan untuk |
|---|---|---|---|---|---|
| K-01 | Apa yang terjadi bila booking hold lewat batas / dibatalkan pelanggan padahal **sudah ada uang masuk**? (termasuk K-C7 untuk grup) | (a) jangan batal otomatis → antrean keputusan ops; (b) batal + refund penuh otomatis (status "refund menunggu transfer"); (c) batal + uang jadi denda | **(a)**; untuk grup: semua unit batal bersama hanya bila belum ada uang | E-05, C-02 | P0-3 |
| K-02 | Pemisahan tugas keuangan | (a) tetap satu peran ops; (b) pembayar ≠ pengaju, rekening hanya dari profil sopir, ubah rekening oleh owner; (c) + persetujuan owner untuk nominal > ambang | **(b)**, (c) bila tim bertambah | E-16 | P1-3 |
| K-03 | Basis laporan laba-rugi | (a) tetap kas dengan label jujur; (b) tambah laporan akrual (trip selesai) + saldo DP diterima di muka; (c) jurnal double-entry penuh / ekspor ke software akuntansi | **(b) segera, (c) jangka menengah — konfirmasi akuntan (PSAK 72)** | E-15, E-43 | P2-1 |
| K-04 | Pajak: status PKP, PPN jasa sewa vs angkutan, PPh 23 korporat, (e-)Meterai > Rp5 jt (termasuk meterai kwitansi grup, K-C4) | — | **Konsultasi konsultan pajak**; sementara hapus janji "Faktur & PPN" di template landing bila belum didukung | E-46, E-39, C-08 | P2-1 |
| K-05 | Retensi & penghapusan dokumen/biaya | (a) seperti sekarang (hapus permanen, backup 14 hari); (b) void/soft-delete saja + arsip offsite ≥10 tahun | **(b)** — retensi UU KUP perlu dikonfirmasi ke konsultan | E-13, E-47, E-48 | P1-3, P2-2 |
| K-06 | Tanggal bisnis & nomor lama | (a) semua periode/penomoran WIB mulai sekarang, nomor lama tetap; (b) menomori ulang | **(a)** — jangan menomori ulang dokumen legal yang sudah terbit | E-26, E-27 | P1-4 |
| K-07 | Arti DP 0% | (a) booking langsung `confirmed`; (b) tetap `hold` tanpa syarat DP sampai disetujui | **(a)** | E-35 | P1-3 |
| K-08 | Lookup status booking publik (kode + telepon) | (a) seperti sekarang; (b) hanya booking web + batas per kode; (c) + OTP WA | **(b)**, (c) bila ada insiden | E-30 | P1-5 |
| K-09 | Pemetaan akun sopir | (a) pertahankan fallback telepon/nama; (b) fail-closed: akun harus ditautkan | **(b)** setelah ops menautkan semua akun | E-17 | P1-5 |
| K-10 | Nama di booking/invoice saat master diganti | (a) snapshot beku untuk dokumen legal, tampilan operasional join ke master; (b) semua snapshot; (c) semua cascade | **(a)** | E-49 | P2-3 |
| K-11 | Data demo di server produksi | (a) larang total; (b) hanya di DB kosong | **(a)** untuk produksi, (b) untuk demo/staging | E-21 | P0-6 |
| K-12 | Privasi: share jadwal default menampilkan nama pelanggan; retensi payload WA/event/IP | (a) seperti sekarang; (b) default tanpa nama + retensi N bulan | **(b)** — UU PDP perlu dikonfirmasi ke konsultan | E-61, E-36 | P2-2 |
| K-13 | Transaksi database (= K-C8) | (a) tetap standalone + pola saga/kompensasi; (b) replica set 1 node (membuka transaksi) | **(b)** sebelum P1-2/fitur rombongan; saga tetap untuk jejak | E-06, E-64, C-04 | P1, §8 |
| K-14 | DP grup (= K-C1) | (a) 30% × total grup; (b) Σ DP per unit | **(b)** | C-01 | §8 |
| K-15 | Membagi satu transfer ke unit (= K-C2) | (a) proporsional murni; (b) DP dulu, lalu proporsional sisa tagihan, sisa rupiah ke unit nomor terkecil | **(b)** | C-01 | §8 |
| K-16 | Satu invoice bernomor untuk grup (= K-C3) | (a) MVP: invoice per unit + ringkasan grup tanpa nomor; (b) invoice grup bernomor (P1 fitur) | **(a) lalu (b)** bersama perubahan 6 pembaca | C-03 | §8 |
| K-17 | Kwitansi per transfer atau per unit (= K-C4) | (a) per unit; (b) per transfer berisi rincian alokasi | **(b)**; meterai → K-04 | C-08 | §8 |
| K-18 | Uang unit yang batal di dalam grup (= K-C5) | (a) refund; (b) denda; (c) realokasi non-kas berpasangan ke unit lain | **(c) diizinkan**, (a)/(b) tetap tersedia | C-06 | §8 |
| K-19 | Harga paket saat batal sebagian (= K-C6) | (a) kurangi porsi dari pembagian awal; (b) hitung ulang tarif | **(a)**; harga baru = keputusan ops eksplisit | C-13 | §8 |
| K-20 | Batal sebagian lewat halaman publik (= K-C9) | (a) boleh; (b) tidak — publik hanya batal seluruh grup selama hold | **(b)** | C-07 | §8 |
| K-21 | WA ke pelanggan per unit atau per grup (= K-C10) | (a) per unit; (b) per grup (unit hanya ke sopir/internal) | **(b)** | C-10 | §8 |
| K-22 | Batas jumlah unit (= K-C11) | 2–30 / lain | **2–30**; >30 lewat penawaran khusus | C-17 | §8 |
| K-23 | Laporan "booking" per unit atau per transaksi (= K-C12) | (a) unit; (b) transaksi; (c) keduanya | **(c)**; RFM, konversi iklan, rata-rata nilai pakai transaksi | E-52, C-11 | P2-5, §8 |

K-C7 digabung ke K-01; K-C8 digabung ke K-13.

---

## 8. Fitur rencana: booking multi-unit "satu transaksi" (temuan C)

### 8.1 Ringkasan

Rencana (FITUR_RENCANA.md A1–A6) **tepat di sisi operasional**: tetap 1 booking per unit sehingga dispatch,
sopir, GPS, fee sopir, dan anti-bentrok armada tidak berubah. Risikonya ada di sisi **uang** (A3), karena seluruh
mesin keuangan berpikir per booking. Severity di bawah dinilai "bila dibangun sesuai rencana" (rubrik brief).
Temuan C yang sudah ada di kode sekarang dipindah ke register utama: C-02→E-05, C-09→E-24, C-11→E-52,
C-15→E-53, C-16→E-11, C-20→E-54.

### 8.2 Temuan fitur rencana

| ID | Temuan | Sev | Verifikasi | Bukti @ 9e4bb3d |
|---|---|---|---|---|
| C-01 | "DP grup = 30% × total grup, dibagi proporsional" bertabrakan dengan DP per unit yang dibulatkan & gerbang DP per unit → unit yang sudah dibayar tetap `hold` lalu **dibatalkan otomatis**. Contoh 5 × Rp1.105.000: DP anak Rp332.000 (Σ Rp1.660.000), DP grup rencana Rp1.658.000, alokasi Rp331.600/unit → 0 dari 5 lolos | **Kritis** | skrip (diulang, `alokasi_dp.py`, identik; contoh deterministik tidak bergantung asumsi) + kode terverifikasi | `backend/services/pricing.py:211-226`; `backend/routers/payments.py:132-147`; `backend/services/notifications.py:238-284` |
| C-03 | Invoice grup bertabrakan dengan semua pembaca invoice per `booking_id` (sinkron, rekonsiliasi, tombol Selaraskan, 409 tumpang-tindih, void saat batal, PDF) → invoice grup lunas turun ke `sent`, tagihan ganda unit vs grup | Tinggi | skrip (diulang, `rekonsiliasi_grup.py`, identik) + kode terverifikasi | `backend/services/finance_automation.py:38-43,144-213`; `backend/services/documents.py:310-334`; `backend/routers/invoices.py:104-117`; `backend/services/booking_cancel.py:24-27` |
| C-04 | Tanpa transaksi: buat grup, bayar grup (N baris), batal/jadwal ulang semua bisa berhenti di tengah; kode rombongan sekarang sudah begitu (loop insert, audit setelah loop); kunci basi 20 detik | Tinggi | terverifikasi (`bookings.py:323-355`) | `backend/routers/bookings.py:259,332-355`; `backend/services/availability.py:28-47` |
| C-05 | "Terbayar" grup harus berupa baris `payments` per anak; angka yang ditulis langsung **ditimpa** `recompute_booking_payment` saat trip selesai | Tinggi | terverifikasi | `backend/services/finance.py:41-52`; `backend/services/trips.py:232-237` |
| C-06 | Pembatalan sebagian / pemindahan uang antar-unit tak punya model (refund sekali per booking, kas keluar+masuk fiktif) | Tinggi | terverifikasi (`booking_cancel.py:32-36`) | `backend/routers/bookings.py:537-545`; `backend/services/refs.py:43` |
| C-07 | Status publik bertoken, unggah bukti, batal mandiri, verifikasi bukti semua per booking → bukti nominal grup tak bisa diverifikasi ke satu anak | Tinggi | terverifikasi (`booking_admin.py:88-96`, `booking_public.py:398-476`) | `backend/services/booking_public.py:329-494` |
| C-08 | Kwitansi per baris payment anak → 1 transfer jadi N kwitansi; meterai hanya sakelar statis (perlu dikonfirmasi ke konsultan) | Tinggi (bersyarat desain) | terverifikasi (`invoices.py:356-371`, `doc_layout.py:74`) | `backend/services/documents.py:238-262` |
| C-10 | WA berlipat per unit (konfirmasi, penugasan, H-1, selesai, ulasan, pembayaran) → grup 10 unit ≈ 60+ WA; risiko nomor diblokir | Sedang | menurut laporan asal | `backend/services/automation.py:274-332` |
| C-12 | Total/terbayar/status induk yang disimpan akan basi (16 penulis `bookings.status`) | Sedang | menurut laporan asal | `inventaris/write_sites.json`; `BookingListParts.jsx:48-53` |
| C-13 | "Ubah jadwal semua" memakai reschedule per anak dengan `reprice=True` bawaan → harga paket hilang, grup terbelah | Sedang | menurut laporan asal | `backend/schemas.py:111`; `backend/routers/bookings.py:634-647` |
| C-14 | Data rombongan lama tidak homogen (multi-leg, sebagian batal, `group_size` ≠ jumlah anak) → migrasi bukan sekadar membuat induk | Sedang | menurut laporan asal | `backend/schemas.py:121-139`; `backend/routers/bookings.py:257-259,336,348` |
| C-17 | Validasi grup lemah (min 1, tanpa batas atas; tanpa `hold_hours`; catatan disalin; rute disimpan sebagai nama) | Rendah | menurut laporan asal | `backend/schemas.py:139`; `GroupBookingDialog.jsx:142` |
| C-18 | Zona waktu form (browser) & `now` per anak; penomoran UTC | Rendah | sebagian terverifikasi (lihat E-26, E-66) | `GroupBookingDialog.jsx:16-20`; `backend/routers/bookings.py:336` |
| C-19 | Kode GRP sebaiknya lewat `counters` (tanpa reset) + indeks unik, bukan registri `numbering` | Rendah | menurut laporan asal | `backend/services/numbering.py:44-56,194-220` |

### 8.3 Desain yang direkomendasikan (ringkas; rinci di laporan C §4)

- **Tidak ada angka/status grup yang disimpan**: `derive_group(children)` sebagai fungsi murni; induk
  `booking_groups` hanya identitas & kebijakan (kode GRP, customer, mode harga, `dp_policy = sum_of_units`,
  `hold_expires_at` bersama, `creation_state`, `version`).
- **Pembayaran grup** = `group_payment_batches` (niat + alokasi disimpan sebelum diterapkan) → N baris
  `payments` lewat layanan `record_payment(notify=False)` dengan kunci idempoten `gpb:{batch}:{booking}`;
  alokasi "DP dulu, lalu largest-remainder berbobot sisa tagihan".
- **Saga** untuk buat/bayar/batal/hangus grup (atau transaksi bila K-13 = replica set); urutan kunci
  grup → armada (urut) → sopir (urut).
- **Invarian baru** INV-G1…G9 ke `scripts/verify_data_integrity.py` (G9 juga menutup E-05 untuk booking tunggal).

### 8.4 Prasyarat dari register utama sebelum fitur dibangun

| Prasyarat | Alasan |
|---|---|
| E-05 (P0-3) dan K-01 | penyapu hold akan membatalkan N unit sekaligus (C-01/C-02) |
| E-09 (P0-4) | sinkron invoice menurunkan invoice lunas (C-03 memakai mesin yang sama) |
| E-06/E-07 (P0-2) | alokasi batch memakai jalur pembayaran resmi |
| E-12 + E-25 (P1-1) | indeks unik `(group_id, group_index)`, kode GRP, idempotensi batch tidak boleh gagal diam-diam |
| E-24 (P1-2) | sopir sama di dua unit grup |
| K-13 | memilih transaksi vs saga |
| K-14 … K-23 | keputusan produk/keuangan fitur |

---

## 9. Matriks cakupan

**Legenda.** `E-xx` = temuan pada aspek ini · `✓A1/✓A2/✓B/✓C/✓G` = diperiksa oleh laporan tsb (G = penggabung),
tidak ada temuan · `✓inv` = inventaris menunjukkan pengaman (section/role) sesuai dan tidak ada temuan kontra ·
`→kol` = dinilai pada baris koleksi terkait (route tidak punya logika data sendiri untuk aspek ini) ·
`n/a` = tidak relevan (alasan dalam kurung) · `R2` = **belum dicakup**, dijadwalkan putaran 2.

**Alasan umum sel `R2`:** kolom *keamanan* = putaran 1 hanya menilai isolasi data (peran/publik); uji keamanan
(autentikasi, sesi, injeksi, brute-force token, unggahan, rate-limit) dijadwalkan putaran 2 keamanan. Kolom
*non-happy* = putaran 1 hanya menguji sedikit balapan/input salah (B: 6 eksperimen + 101 panggilan); jalur gagal
lain dijadwalkan putaran 2 non-happy. Domain CMS/iklan/landing berada di luar fokus data inti putaran 1 (A1 hanya
sampel skema & indeks).

### 9.1 Koleksi

| Baris | Fakta inventaris | model-vs-tulis | baca-vs-tulis | relasi | isolasi peran/publik | keamanan | non-happy |
|---|---|---|---|---|---|---|---|
| koleksi `bookings` | tulis 36, CAS 19/31, unik 2, dok 10 | E-54, E-59 | E-11, E-33, E-41 | E-32, E-49 | E-03, E-30 | E-30; lain R2 | E-05, E-06, E-12, E-24 |
| koleksi `payments` | tulis 3, CAS 1/1, unik 1, dok 4 | E-07, E-50 | E-15, E-26 | ✓B (tak ada payment yatim) | ✓A2 (section finance) | R2 | E-06; ✓B (idempotensi) |
| koleksi `invoices` | tulis 8, CAS 3/6, unik 0, dok 2 | E-50 (3 bentuk) | E-09, E-41 | E-13 | ✓A2 | R2 | E-12, E-13 |
| koleksi `expenses` | tulis 9, CAS 1/5, unik 0, dok 7 | E-50 (kategori dikoersi) | E-15, E-26, E-45 | E-10 | ✓A2 | R2 | E-10, E-13 |
| koleksi `driver_fee_entries` | tulis 3, CAS 0/2, unik 1, dok 0 | ✓A2 | E-68 | E-47, E-65 | ✓A2 (sopir hanya miliknya) | R2 | ✓A2/✓B (unik `trip_id`, fee sekali) |
| koleksi `driver_withdrawals` | tulis 3, CAS 2/2, unik 0, dok 0 | ✓A2 | E-68 | E-47 | E-16, E-04 | E-04 | ✓A2 (CAS bayar, kunci pengajuan) |
| koleksi `driver_payouts` | tulis 7, CAS 2/5, unik 0, dok 2 | E-45 (periode) | E-11, E-23 | ✓A2 | E-16 | R2 | E-42 |
| koleksi `quotations` | tulis 8, CAS 3/7, unik 0, dok 1 | E-22 (`origin` kosong, `expired` tak ditulis) | E-53 | E-48 | ✓inv (section quotations) | R2 | E-22 |
| koleksi `counters` | tulis 2, CAS 0/2, unik 0, dok 4 | ✓A2 (`$inc` atomik) | ✓A2 | n/a (tanpa rujukan) | n/a (internal, tak ada route) | n/a (internal) | E-12 |
| koleksi `payment_proofs` | tulis 3, CAS 0/2, unik 0, dok 1 | ✓A2 | C-07 (per booking) | E-65 | E-02 | E-02 | ✓B (verifikasi 2× = 1 bayar) |
| koleksi `partner_settlements` | tulis 2, CAS 0/0, unik 0, dok 0 | E-59 (float) | E-43 | E-10 | ✓A2 (section partners) | R2 | E-10 (kosong di uji B → kode saja) |
| koleksi `subcharters` | tulis 8, CAS 0/6, unik 0, dok 1 | E-45 (tanggal string) | E-10 | E-10 (tak ikut batal) | ✓A2 | R2 | E-10 |
| koleksi `trips` | tulis 14, CAS 6/12, unik 0, dok 4 | E-62 (`cancelled` di luar registri) | E-11, E-31 | E-32, E-55 | E-01 | E-01 | E-23, E-55 |
| koleksi `customers` | tulis 7, CAS 1/5, unik 1, dok 4 | E-28 | E-33 | E-48 | ✓inv (section customers) | R2 | ✓B (telepon ganda → 409) |
| koleksi `leads` | tulis 21, CAS 4/16, unik 1, dok 7 | E-50, E-58 | ✓A1 (INV-7 tahap) | E-48 | ✓inv (section crm); E-58 (`assigned_to` boleh sopir) | E-36 (lead palsu) | E-45 (`trip_date` 4 format) |
| koleksi `vehicles` | tulis 14, CAS 2/13, unik 0, dok 4 | E-57 | E-31, E-51 | E-49, E-57 | ✓inv (section vehicles) | R2 | E-57 (plat peka format) |
| koleksi `drivers` | tulis 8, CAS 0/7, unik 0, dok 2 | E-17 (`user_id` unik hanya kode) | E-31 | E-47 | E-17 | E-17 | E-24 |
| koleksi `maintenance_records` | tulis 7, CAS 0/4, unik 0, dok 3 | E-45, E-58 | E-18 | E-51 | ✓inv (MANAGER) | R2 | E-13, E-14 |
| koleksi `users` | tulis 5, CAS 0/3, unik 1, dok 4 | ✓B (email unik dinormalisasi) | R2 (akun = putaran 2) | E-47 (akun sopir tetap aktif) | ✓inv (route users owner-only) | R2 (auth/akun = putaran 2) | E-21 |
| koleksi `sessions` | tulis 3, CAS 0/2, unik 1, dok 0 | R2 (sesi = keamanan) | R2 | n/a | R2 | R2 | R2 |
| koleksi `settings` | tulis 14, CAS 12/14, unik 1, dok 11 | E-35 (DP 0–100) | E-20 (penanda rule) | n/a | ✓inv (section settings) | R2 | E-21 (dihapus seed) |
| koleksi `numbering_rules` | tulis 2, CAS 1/2, unik 0, dok 0 | ✓A2 (pola wajib `{SEQ}`) | E-26 | n/a | ✓A2 (owner) | R2 | E-12, E-71 (kosong di uji B) |
| koleksi `conversations` | tulis 14, CAS 1/11, unik 0, dok 7 | E-29 | E-62 (`snooze_until` tanpa pembaca) | E-69 | ✓inv (section crm) | R2 | E-56 |
| koleksi `messages` | tulis 8, CAS 2/4, unik 0, dok 12 | ✓B | ✓B | ✓B | ✓inv (section crm) | E-36 | E-56 |
| koleksi `notification_tasks` | tulis 4, CAS 1/3, unik 1, dok 6 | ✓B | ✓B | ✓B (0 rujukan polimorfik menggantung) | ✓G (`visibility_query` ada; isinya R2) | R2 | ✓B (tak ada null eksplisit pada indeks unik-sparse) |
| koleksi `events` | tulis 2, CAS 0/1, unik 1, dok 4 | E-19 | E-19 | ✓B | n/a (internal) | E-61 (PII tanpa retensi) | E-19, E-60 |
| koleksi `automation_rules` | tulis 8, CAS 0/5, unik 0, dok 24 | ✓B (0 duplikat `event_type,name`) | E-20 | n/a | ✓inv (section automation) | R2 | E-20 |
| koleksi `schedule_shares` | tulis 4, CAS 0/3, unik 1, dok 1 | ✓A1 | ✓A1 (batas WIB) | E-57 (`vehicle_ids` yatim) | ✓A1 (allowlist field); E-61 (default nama) | ✓A1 (token 24 B, revoke 410); lain R2 | R2 |
| koleksi `trip_shares` | tulis 4, CAS 0/3, unik 1, dok 1 | ✓A1 | ✓A1 | ✓A1 | ✓A1 | ✓A1 (token); lain R2 | R2 |
| koleksi `review_requests` | tulis 5, CAS 0/4, unik 1, dok 0 | ✓A1 | E-34 | ✓A1 | ✓A1 (token) | R2 | E-34 (status `sent` palsu) |
| koleksi `locations` | tulis 2, CAS 0/0, unik 0, dok 5 | ✓A1 (koordinat divalidasi, timestamp server) | ✓A1 | E-57 (yatim saat armada dihapus) | E-01 | E-01 | R2 |
| koleksi `media_assets` | tulis 8, CAS 2/7, unik 1, dok 0 | ✓A1 | ✓G | E-65 | E-02, E-04 | E-02, E-04, E-70 | R2 |
| koleksi `landing_pages` | tulis 6, CAS 0/4, unik 1, dok 1 | ✓A1 (slug unik) | R2 (CMS di luar fokus) | R2 | ✓inv (section landing) | R2 | E-25 |

### 9.2 Route

| Baris | Fakta inventaris | model-vs-tulis | baca-vs-tulis | relasi | isolasi peran/publik | keamanan | non-happy |
|---|---|---|---|---|---|---|---|
| route `addons` | 4 route, publik 0, mutasi 3 | R2 (koleksi `addons` kosong, tak dibaca A1/A2) | R2 | R2 | ✓inv (bookings/owner-ops) | R2 | R2 |
| route `ads` | 5 route, publik 0, mutasi 2 | R2 (iklan di luar fokus) | R2 | R2 | ✓inv (ads/owner-marketing) | R2 | R2 |
| route `ads_manage` | 13 route, publik 2, mutasi 10 | ✓A1 (unik `platform_leads.leadgen_id`) | R2 | R2 | ✓inv (webhook bertanda tangan) | R2 | E-25 |
| route `analytics` | 11 route, publik 0, mutasi 1 | n/a (baca) | E-11, E-33, E-52 | →kol | ✓inv (section analytics) | R2 | E-44 |
| route `audit_logs` | 1 route, publik 0, mutasi 0 | ✓A2 (append-only, tanpa TTL) | ✓A2 | E-54 | ✓inv (section audit) | R2 | E-64 |
| route `auth` | 3 route, publik 2, mutasi 2 | R2 (auth = putaran 2) | R2 | R2 | ✓inv (login publik + rate-limit) | R2 | R2 |
| route `automation` | 10 route, publik 0, mutasi 4 | ✓B | E-20 | n/a | ✓inv | R2 | E-19 |
| route `booking_admin` | 4 route, publik 0, mutasi 3 | ✓A2 (jalur pembayaran resmi) | ✓A2 | E-54 (aktor email) | ✓A2 (section finance) | R2 | ✓B (verifikasi idempoten) |
| route `booking_lifecycle` | 4 route, publik 0, mutasi 3 | ✓A1 (CAS approve/reject) | ✓A1 | E-54 | ✓inv (owner-ops) | R2 | E-24 |
| route `booking_public` | 9 route, publik 9, mutasi 7 | E-28, E-66 | E-35 | E-05 | E-02, E-30 | E-30; lain R2 | E-05; ✓B (idempotensi submit) |
| route `bookings` | 12 route, publik 0, mutasi 6 | E-59 | E-11, E-41 | E-32, E-49 | ✓A1 (RBAC-SECT-01 + scope sopir); E-30 (token di respons) | R2 | E-12, E-24 |
| route `broadcasts` | 5 route, publik 0, mutasi 4 | ✓A1 | R2 | R2 | ✓inv (crm) | R2 | ✓A1 (CAS + reaper) |
| route `campaigns` | 13 route, publik 0, mutasi 9 | ✓A1 | R2 | R2 | ✓inv (crm) | R2 | E-37 |
| route `content` | 21 route, publik 0, mutasi 13 | R2 (CMS) | R2 | R2 | ✓inv (cms) | R2 | R2 |
| route `customers` | 5 route, publik 0, mutasi 3 | E-28 | E-33 | E-48 | ✓inv (customers) | R2 | ✓B (409) |
| route `dashboard` | 1 route, publik 0, mutasi 0 | n/a (baca) | E-26, E-63 | n/a | E-03 | E-03 | n/a (baca saja) |
| route `departures` | 1 route, publik 0, mutasi 0 | n/a (baca) | ✓A1 (kalender WIB) | n/a | ✓inv (calendar) | R2 | n/a |
| route `dispatch` | 7 route, publik 0, mutasi 5 | ✓A1 | E-11, E-27 | E-32, E-55 | ✓inv (owner-ops) | R2 | E-24, E-55 |
| route `documents` | 16 route, publik 0, mutasi 10 | ✓A2 | E-26 | E-49 (render ulang dari nama) | ✓A2 (konfigurasi owner); E-04 (gambar dokumen, dugaan) | E-04 | E-12 |
| route `driver` | 8 route, publik 0, mutasi 5 | E-23 | E-27 | E-32 | ✓A1 (scope sopir); E-17 | E-17 | E-55 |
| route `driver_fees` | 6 route, publik 0, mutasi 3 | ✓A2 | E-68 | E-47 | E-16 | E-04 | ✓A2 (CAS bayar) |
| route `drivers` | 7 route, publik 0, mutasi 3 | E-17 | E-31 | E-47 | ✓A1 (scope) | R2 | R2 (status sopir ditulis 6 jalur; tak diuji paralel) |
| route `expenses` | 4 route, publik 0, mutasi 3 | E-50 | E-15, E-26 | ✓A2 (FK divalidasi) | ✓A2 | R2 | E-13 |
| route `finance` | 11 route, publik 0, mutasi 3 | n/a (baca + sinkron) | E-15, E-38, E-43, E-44 | E-09 | ✓A2 | R2 | E-45 (`period` → `$regex`) |
| route `framework` | 4 route, publik 4, mutasi 0 | n/a (OpenAPI/docs bawaan) | n/a | n/a | n/a | R2 (paparan skema publik) | n/a |
| route `gps` | 6 route, publik 1, mutasi 3 | ✓A1 | ✓A1 | ✓A1 | ✓inv (gps) | ✓A1 (webhook fail-closed); lain R2 | R2 |
| route `growth` | 11 route, publik 0, mutasi 5 | R2 | E-52 | R2 | ✓inv (crm) | R2 | R2 |
| route `inbox` | 11 route, publik 0, mutasi 8 | E-29 | E-62 | E-69 | ✓inv (crm) | R2 | E-56 |
| route `invoices` | 14 route, publik 0, mutasi 7 | E-50 | E-09, E-41 | E-13 | ✓A2 | R2 | E-12, E-13 |
| route `landing` | 16 route, publik 0, mutasi 8 | ✓A1 (slug unik) | R2 | R2 | ✓inv (landing) | R2 | E-25 |
| route `leads` | 14 route, publik 0, mutasi 8 | E-50, E-58 | ✓A1 | E-48 | ✓inv (crm) | R2 | E-45 |
| route `locations` | 3 route, publik 0, mutasi 1 | ✓A1 | ✓A1 | E-57 | E-01 | E-01 | R2 |
| route `maintenance` | 10 route, publik 0, mutasi 5 | E-45, E-58 | E-18 | E-51 | ✓inv (maintenance/owner-ops) | R2 | E-13, E-14 |
| route `marketing` | 9 route, publik 1, mutasi 6 | R2 (iklan/tracking di luar fokus) | R2 | R2 | ✓inv (tracking-config bertanda) | R2 | R2 |
| route `media` | 17 route, publik 0, mutasi 11 | ✓A1 | ✓G | E-65 | E-02, E-04 | E-02, E-04, E-70 | R2 |
| route `notifications` | 6 route, publik 0, mutasi 4 | ✓B | ✓B | ✓B | ✓G (`visibility_query`; isinya R2) | R2 | ✓B |
| route `onboarding` | 4 route, publik 0, mutasi 3 | R2 (preferensi UI, tak diaudit) | R2 | n/a | ✓inv (per-user) | R2 | n/a |
| route `partners` | 7 route, publik 0, mutasi 4 | E-59 | E-43 | E-10 | ✓A2 (section partners) | R2 | E-10 (pelunasan tak dibatasi sisa) |
| route `payments` | 2 route, publik 0, mutasi 1 | E-07 | E-15 | ✓B | ✓A2 | R2 | E-06 |
| route `payroll` | 12 route, publik 0, mutasi 7 | E-45 | E-11, E-23, E-26 | ✓A2 | E-16 | R2 | E-42 |
| route `pickup_points` | 15 route, publik 0, mutasi 9 | ✓A1 | E-49 | E-49 | ✓inv | R2 | R2 |
| route `pricing` | 4 route, publik 0, mutasi 2 | ✓A2 (SSOT harga) | ✓A2 | n/a | ✓inv (login saja; tarif bukan data rahasia) | R2 | ✓A2 (Σ rincian = total) |
| route `public` | 29 route, publik 29, mutasi 9 | E-28 | E-35 | ✓A1 | E-02 (media publik), E-61 | E-70; lain R2 (rate-limit/anti-bot) | ✓B (idempotensi); lain R2 |
| route `quotations` | 10 route, publik 0, mutasi 7 | E-22 | E-53 | E-48 | ✓inv (quotations) | R2 | E-22 |
| route `reports` | 8 route, publik 0, mutasi 0 | n/a (baca) | E-11, E-26, E-33 | n/a | ✓inv (reports) | R2 | E-44 |
| route `reviews` | 6 route, publik 0, mutasi 2 | ✓A1 | E-34 | ✓A1 | ✓A1 (token) | R2 | E-34 |
| route `seo` | 2 route, publik 2, mutasi 0 | n/a (sitemap/robots) | n/a | n/a | ✓inv (publik baca) | R2 | n/a |
| route `server` | 1 route, publik 1, mutasi 0 | n/a (health) | n/a | n/a | n/a | R2 | n/a |
| route `service_types` | 4 route, publik 0, mutasi 3 | ✓A1 | ✓A1 | n/a | ✓inv | R2 | R2 |
| route `settings` | 2 route, publik 0, mutasi 1 | E-35 | E-20 | n/a | ✓inv (settings) | R2 | R2 |
| route `shares` | 10 route, publik 2, mutasi 6 | ✓A1 | ✓A1 | E-57 | ✓A1 (allowlist); E-61 | ✓A1 (token, 410); lain R2 | R2 |
| route `site_pages` | 6 route, publik 1, mutasi 2 | R2 (CMS) | R2 | R2 | ✓inv (cms) | R2 | R2 |
| route `static-mount` | 1 route, publik 1, mutasi 0 | n/a (berkas statis) | n/a | n/a | E-70 | E-70 | n/a |
| route `subcharters` | 9 route, publik 0, mutasi 6 | E-45, E-59 | E-10 | E-10 | ✓A2 (section partners) | R2 | E-10 |
| route `transfer_routes` | 4 route, publik 0, mutasi 3 | E-67 | ✓B | ✓B | ✓inv (settings) | R2 | E-67 |
| route `trips` | 5 route, publik 0, mutasi 1 | E-62 | E-11 | E-32 | E-01 | E-01 | E-55 |
| route `users` | 5 route, publik 0, mutasi 3 | R2 (manajemen akun = keamanan) | n/a | E-47 | ✓inv (owner) | R2 | R2 |
| route `vehicles` | 7 route, publik 0, mutasi 3 | E-57 | E-31 | E-49, E-57 | ✓inv (vehicles) | R2 | E-57 |
| route `whatsapp` | 13 route, publik 3, mutasi 8 | E-29 | E-19 | ✓A1 | E-36 | E-36; ✓A1 (OpenWA fail-closed) | E-19, E-56 |
| route `workshops` | 4 route, publik 0, mutasi 3 | ✓A1 | ✓A1 | ✓A1 (`must_exist`) | ✓inv | R2 | R2 |

---

## 10. Diperiksa & ternyata baik (gabungan)

- **Harga**: satu SSOT (`services/pricing.py`), dihitung server; Σ rincian = total (skrip A2 PRICE, diulang).
- **Anti-bayar-lebih atomik** (`payments.py:58-70`) dan **idempotensi pembayaran** (indeks unik parsial
  `idempotency_key` + rollback pada duplikat) — terbukti B (retry → 1 pembayaran; verifikasi bukti 2× → 1).
- **Anti-bentrok armada (INV-4)** di semua jalur tulis booking aktif, di dalam `vehicle_lock`.
- **Pembatalan admin**: CAS status, refund idempoten, invoice denda idempoten, "uang tertahan ≤ denda".
- **Invoice**: mutex per booking, larangan invoice terbuka ganda, `paid` terkunci; **kwitansi** satu nomor per
  pembayaran (CAS), refund tak berkwitansi, terbilang benar (skrip TERBILANG), tanggal dokumen WIB.
- **Fee sopir**: unik per trip, pencairan diserialkan, bayar/tolak CAS, payroll tidak membayar ulang trip berfee.
- **Promo**: kuota atomik & dikembalikan saat batal/expire.
- **Token publik** (status booking, share trip/jadwal, ulasan): 24 byte acak, allowlist field, `no-store`.
- **Kalender** memakai batas hari WIB; **penyimpanan waktu** seragam ISO UTC `+00:00` (B).
- **Migrasi startup idempoten** (restart/reseed tanpa duplikat; backfill fee idempoten) dan **impor konten** 2× idempoten (B).
- **Webhook** OpenWA & GPS fail-closed tanpa kunci.
- **Terbantah:** "add-on dihitung qty berbeda di total vs invoice" (skema tanpa `qty`); `update_driver` menulis
  `account_password` (dibuang di `drivers.py:140-141`); "odometer akhir < awal diterima" (ditolak pemanggil; E7).

---

## 11. Tautan laporan rinci & lampiran

Laporan rinci (akan ditaruh di `docs/audit/rincian/`):
- [A1 — Operasional & penjualan](rincian/A1-operasional.md)
- [A2 — Keuangan](rincian/A2-keuangan.md)
- [B — Profil empiris](rincian/B-profil-empiris.md)
- [C — Fitur rencana multi-unit](rincian/C-fitur-rencana.md)
- [Inventaris — ringkasan](rincian/inventaris-ringkasan.md)

Peta ID asal → E (untuk penelusuran):
- **A1:** 01→E-01 · 02→E-02 · 03→E-17 · 04→E-11 · 05→E-05 · 06→E-18 · 07→E-10 · 08→E-03 · 09→E-13+E-14 ·
  10→E-24 · 11→E-25 · 12→E-12+E-26 · 13→E-27 · 14→E-28 · 15→E-30 · 16→E-31 · 17→E-32 · 18→E-33 · 19→E-34 ·
  20→E-35 · 21→E-36 · 22→E-37 · 23→E-22 · 24→E-54 · 25→E-55 · 26→E-56 · 27→E-57+E-49 · 28→E-47 · 29→E-49 ·
  30→E-58 · 31→E-59+E-45 · 32→E-60 · 33→E-61 · 34→E-62 · 35→E-63
- **A2:** 01→E-03 · 02→E-05 · 03→E-07 · 04→E-15 · 05→E-12+E-26+E-13 · 06→E-09 · 07→E-10 · 08→E-08 · 09→E-16 ·
  10→E-13 · 11→E-26 · 12→E-11 · 13→E-38 · 14→E-39 · 15→E-40 · 16→E-41 · 17→E-35 · 18→E-42+E-45 · 19→E-33 ·
  20→E-43 · 21→E-44 · 22→E-46 · 23→E-47 · 24→E-50+E-62 · 25→E-59 · 26→E-45 · 27→E-64+E-06+E-25
- **B:** 01→E-06 · 02→E-19 · 03→E-20 · 04→E-21 · 05→E-22 · 06→E-45 · 07→E-45 · 08→E-23 · 09→E-28 · 10→E-29 ·
  11→E-48 · 12→E-08 · 13→E-12+E-13 · 14→E-49 · 15→E-65 · 16→E-59 · 17→E-50+E-33 · 18→E-26 · 19→E-66 · 20→E-67 ·
  21→E-51 · 22→E-68 · 23→E-69 · 24→E-01 · 25→E-54
- **C (sudah ada):** 02→E-05 · 09→E-24 · 11→E-52 · 15→E-53 · 16→E-11 · 20→E-54; C lain di §8.

Lampiran kerja (tidak ikut repo; di folder kerja audit): skrip & keluaran asli `putaran1/a1/`, `putaran1/a2/`,
`prototipe/`, `profil/` (+`profil/out/`), inventaris mesin-terbaca `inventaris/*.json`; keluaran ulang penggabung
`putaran1/gabung/rerun_*.out` (identik dengan aslinya).

---

## 12. Catatan untuk putaran 2

1. **Uji ulang perbaikan** E-01/E-02/E-03 di repo kerja (commit d5fd87e, 95f5edc) dengan tes runtime per peran;
   pastikan cakupan meliputi E-04 (`source=withdrawal/documents`) dan mount statis E-70.
2. **Eksperimen paralel** untuk temuan yang masih dugaan: E-10 (confirm/settle sub-charter), E-12 (counter scope
   baru, kwitansi), E-37 (kampanye), E-42 (payroll), E-55 (trip ganda), E-56 (WA masuk ganda), E-24 (sopir).
3. **Batas WIB/UTC** direproduksi dengan jam yang dimanipulasi (B hanya menyimpulkan dari kode).
4. **Keamanan** (kolom R2 di matriks): autentikasi & sesi, isi `visibility_query` notifikasi, brute-force lookup
   publik (E-30), rate-limit endpoint publik, paparan OpenAPI publik, unggahan berkas.
5. **Koleksi tak terisi** di uji B (25, termasuk `partner_settlements`, `numbering_rules`, layout dokumen) perlu
   data uji agar dapat diprofil.
