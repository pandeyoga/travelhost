# Verifikasi adversarial: temuan Kritis/Tinggi R1, R2, R5 (Prompt 11)

| | |
|---|---|
| Tanggal | 2026-12-16 |
| Peran | Verifikator adversarial. Tujuannya membantah temuan, bukan mengonfirmasinya. |
| Lingkup | Semua temuan **Kritis/Tinggi** di `putaran2/R1-akar-standar.md`, `putaran2/R2-relasi-siklus-hidup.md`, `putaran2/R5-fitur-ideal.md`, yaitu **R1-08, R2-01, R2-03, R5-01, R5-02, R5-03, R5-04, R5-05** (8 temuan). **R5-06** (Sedang) ikut diverifikasi karena disebut eksplisit dalam penugasan, tetapi tidak dihitung dalam angka lingkup. |
| Kode untuk vonis | snapshot `src/` @ **9e4bb3d**. Rujukan `berkas:baris` relatif terhadap root snapshot. |
| Kode setelah perbaikan | snapshot `src_fix/` @ **4a23ca7** (baca-saja). Kolom "Status di 4a23ca7" diisi dari kode **dan** dari eksperimen ulang yang sama terhadap 4a23ca7. |
| DB | `audit_verifikasi_v3` di `mongodb://127.0.0.1:27017`. Di-drop di akhir setiap skrip, dan pemeriksaan akhir memastikan DB itu tidak ada lagi. DB lain tidak disentuh. |
| Keselamatan | Snapshot tidak berubah: 0 berkas lebih baru dari penanda awal di `src/` dan `src_fix/`, jumlah `.pyc` tetap 158/0. Run dilakukan dengan `python -I -B`. `UPLOAD_DIR` diarahkan ke folder scratch (sudah dihapus). `OPENWA_MODE=external` ke port tertutup, provider WA = mock. Kata sandi demo dibaca dari seed dan keluaran seed dibuang, jadi tidak ada rahasia di keluaran. Test suite aplikasi tidak dijalankan. |
| Skrip & keluaran mentah | `verifikasi/v3/` (lihat Lampiran A) |

---

## 1. Ringkasan

**Vonis untuk 8 temuan dalam lingkup:**

| Vonis | Jumlah | ID |
|---|---|---|
| DIKONFIRMASI | 4 | R1-08, R5-01, R5-03, R5-05 |
| DIPERSEMPIT | 4 | R2-01, R2-03, R5-02, R5-04 |
| DIBANTAH | 0 | — |
| TIDAK BISA DIVERIFIKASI | 0 (bagian hukum/pajak R5-04/R5-05 = "perlu konsultan") | — |
| *(di luar lingkup)* | | R5-06 **DIKONFIRMASI** (mekanisme) |

**Tidak ada temuan yang terbantah.** Semua klaim tentang kode yang ada terbukti benar di 9e4bb3d, sebagian besar dengan eksperimen end-to-end melalui API asli. Bantahan yang berhasil hanya **mempersempit syarat**:

- **R2-01**: hanya berlaku bila invoice DP sudah berstatus `sent` (atau `partial`) sebelum booking dibatalkan lewat tolak, pelanggan, atau penyapu. Invoice `draft` tidak dipindai. Pengecualian: admin kemudian menekan "Kirim invoice WA" pada booking batal itu. Tombol itu memilih invoice terbuka tersebut dan mengubahnya menjadi `sent`.
- **R2-03**: hanya pada **mode alur `ops_approval`** (bukan bawaan). Pada mode bawaan `hold_dp`, booking `pending` selalu `request_only` dengan total 0, sehingga pembayaran ke booking itu ditolak 400 dan jalur ini mustahil. Varian balapan approve ∥ bayar terbukti, dan **masih terjadi di 4a23ca7**.
- **R5-02**: perilaku "3 dari 5 unit naik" hanya terjadi bila uang grup dialokasikan DP-dulu secara berurutan. Kode sekarang tidak punya alokasi grup. Angka 89,4% adalah artefak distribusi seragam (secara analitik ≈ 1 − E[1/n] = 0,897), bukan frekuensi nyata. Pada distribusi yang lebih realistis angkanya justru lebih tinggi (94,7–100%), jadi klaim kualitatifnya tetap kuat.
- **R5-04**: kata "selamanya" terlalu luas. Admin bisa mencatat potongan PPh 23 sebagai "pembayaran" metode `other` sehingga booking menjadi lunas. Namun jalan pintas itu menggelembungkan kas, karena cashflow menjumlah semua `payments` tanpa memandang metode. Masalahnya juga tidak khusus grup: booking tunggal korporat sudah terkena hari ini.

**Usulan kalibrasi severity:**

| ID | Dari → Ke | Alasan singkat |
|---|---|---|
| R5-01 | Kritis → **Tinggi** | Risiko desain hipotetis (fitur belum ada) dan bersyarat: proses mati di tengah penerapan lalu diulang. Rubrik: "sama tetapi bersyarat" = Tinggi. |
| R5-02 | Tinggi → **Sedang** | Dampak uangnya adalah E-05 (sudah dihitung terpisah dan dimitigasi di 4a23ca7). Sisanya dampak operasional (sebagian unit grup hangus), tanpa salah catat uang. |
| R5-05 | Tinggi → **Sedang** | Eksposur per dokumen Rp10.000 + sanksi 100% lewat pemeteraian kemudian. Terutang oleh penerima dokumen (Psl 9(1), sebagaimana R5 sendiri tulis). Angka buku tidak berubah. Tetap perlu konsultan. |
| R5-06 *(luar lingkup)* | Sedang → **Rendah** (untuk kode sekarang) | Semua bagian kritis `named_lock` hanya berisi operasi DB (tanpa I/O jaringan). Pemicu > 20 dtk = dugaan. Selaras dengan R1-16 (mekanisme sama, Rendah). |
| R1-08, R2-01, R2-03, R5-03, R5-04 | tetap | Sesuai rubrik (bersyarat → Tinggi). |

**Status di 4a23ca7 (8 dalam lingkup):** **1 DIPERBAIKI** (R2-01, diverifikasi dengan eksperimen yang sama), **1 SEBAGIAN** (R2-03: jalur berurutan ditolak, balapan masih menghasilkan `paid > total`), **6 BELUM** (R1-08; R5-01..R5-05 karena fitur grup belum dibangun. R5-02 dan R5-03 hanya mendapat mitigasi parsial). R5-06 di luar lingkup: SEBAGIAN.

**Angka R1 dihitung ulang:** `kuant.py -v` dan `schema_types.py -v` menghasilkan keluaran **identik byte demi byte** dengan keluaran asli R1. R1-08 sendiri tidak memakai angka kuantifikasi.

---

## 2. Tabel vonis

| ID | Vonis | Bukti (9e4bb3d + eksperimen) | Syarat | Usulan severity | Status di 4a23ca7 |
|---|---|---|---|---|---|
| **R1-08** Backup/pemulihan | **DIKONFIRMASI** | `deploy/backup.sh:9-10` (folder lokal `deploy/backups`, `KEEP_DAYS=14`), `:36` (`mongodump --db` tanpa `--oplog`), `:37` (tar unggahan `2>/dev/null \|\| true`), `:38` (retensi); `deploy/update.sh:21` (`\|\| echo "PERINGATAN… (lanjut)"`); `deploy/docker-compose.yml:3,5` (`mongo:7` tanpa `--replSet`, `--logpath /dev/null`); `deploy/install_vps.sh:127-129` (cron 02:00 lokal). Tidak ada salinan offsite/rclone/s3 di repo; `.gitignore:87` mengecualikan `deploy/backups/`. Eksperimen `r1_08_sim.sh` (docker palsu): tar unggahan gagal → `exit=0`, berkas `.uploads.tar.gz` **0 byte**, tetap tercetak "Backup: …". mongodump gagal → tersisa arsip 0 byte, hanya tercatat di log cron. Pola `update.sh` → lanjut `git reset --hard` + rebuild | Kehilangan TOTAL hanya bila tidak ada cadangan di luar repo (snapshot penyedia VPS/salinan manual; **tidak bisa diverifikasi dari repo**). Aspek "bukan satu titik waktu" kecil: pukul 02:00 hanya penulis scheduler yang aktif | **Tinggi** (tetap; bersyarat kejadian infrastruktur, catatan wajib simpan) | **BELUM**: `deploy/backup.sh` identik byte-per-byte; `deploy/update.sh:23` masih `\|\| echo "PERINGATAN… (lanjut)"`; `deploy/docker-compose.yml:5` masih `/dev/null` |
| **R2-01** Invoice tidak ikut batal (3 dari 4 jalur) | **DIPERSEMPIT** | Void hanya di `backend/services/booking_cancel.py:24-27` (jalur admin). Tolak `backend/routers/booking_lifecycle.py:117-150`, pelanggan `backend/services/booking_public.py:452-474`, penyapu `backend/services/notifications.py:262-279` tanpa sentuhan invoice/sub-charter. Pemindai `:179-182` hanya memfilter status invoice. Rule bawaan aktif `backend/services/automation.py:253,329-332`. Kadens WA hari ke-1/3/7/14 lalu tiap 14 hari tanpa batas `notifications.py:59-62`. **Eksperimen `exp_r2.py src`:** A penyapu, B tolak (ops_admin), C batal pelanggan (token publik) → invoice DP tetap `sent`, 1 event `invoice.overdue`, rule "Tagih invoice lewat tempo" `success`, 1 pesan WA "Mohon segera melakukan pelunasan" per kasus (total 3). D kontrol batal admin → `void`. "Kirim invoice WA" untuk booking batal → 200 dengan nomor invoice DP yang sama | Invoice DP harus **sudah `sent`/`partial`** saat batal. Invoice `draft` tidak dipindai (kasus E: 0 event), kecuali kemudian dikirim lewat "Kirim invoice WA" (`backend/routers/invoices.py:257-269`; tombolnya tampil karena `has_invoice` = invoice terbuka, `backend/routers/bookings.py:79-81`). Invoice tidak pernah dibuat otomatis (hanya `POST /invoices`, `invoices.py:102-158`, status awal `draft`). Jalur tolak mensyaratkan `paid = 0` (`booking_lifecycle.py:125-127`). Bagian sub-charter terkonfirmasi statis (tak ada penulis `subcharters` di jalur batal mana pun) | **Tinggi** (tetap; dokumen tagihan salah terkirim ke luar, berulang tanpa batas, bersyarat) | **DIPERBAIKI**: `src_fix/backend/services/booking_cancel.py:17-54` (`apply_cancel_effects`: void invoice, sub-charter `requested`→batal, `confirmed/settled`→tugas ops, cabut tautan lacak) dipanggil di `booking_lifecycle.py:149-150`, `booking_public.py:494-498`, `notifications.py:303-308`, `booking_cancel.py:64`. Pemindai menyaring booking batal di `notifications.py:190-195`. **Eksperimen ulang `exp_r2.py fix`:** A/B/C/E → `void`, 0 event, 0 WA; kirim WA → 404 |
| **R2-03** Approve tidak menjaga `paid ≤ total` | **DIPERSEMPIT** | Bayar ke `pending` diizinkan `backend/routers/payments.py:41-42,58-69`. Approve tanpa penjaga `booking_lifecycle.py:69-82,98-103`. Approve-hold `booking_admin.py:170-177,193-199` (juga tidak memperbarui `payment_status`). Pembanding reschedule `bookings.py:637-642`. **Eksperimen `exp_r2.py src`** (mode diubah owner ke `ops_approval`): web booking `pending` total Rp3.450.000; ops mencatat DP Rp1.725.000 (marketing → 403); booking pending **muncul di Piutang** sehingga tombol "Bayar" tersedia. Approve harga manual Rp862.500 → 200, `paid 1.725.000 > total 862.500`, `lunas`, **hilang dari Piutang**. Approve-hold ke unit termurah → `paid 2.655.000 > total 1.950.000`, `payment_status` tetap `dp`. Balapan approve ∥ bayar → `paid 2.360.000 > total 737.500`, `belum_bayar` | Hanya **mode `ops_approval`** (bawaan `hold_dp`, `backend/services/booking_flow.py:51`). Pada `hold_dp`, `pending` = `request_only` total 0 (`booking_public.py:181-189`) → bayar 400 "sisa Rp 0" (kasus R2-03/4). Pembayaran harus dicatat **sebelum** persetujuan (UI daftar booking/kalender menyembunyikan "Bayar" untuk `pending`, `frontend/src/lib/bookingRules.js:28-29`, tetapi Piutang tidak, `FinanceReceivables.jsx:96`). Ditambah penurunan harga atau unit lebih murah | **Tinggi** (tetap; kelebihan bayar tanpa kewajiban refund, keluar dari AR; bersyarat) | **SEBAGIAN**: penjaga berurutan `src_fix/backend/routers/booking_lifecycle.py:83-88`, `src_fix/backend/routers/booking_admin.py:189-193` (eksperimen: keduanya 400). **Balapan tetap**: `paid` dibaca sebelum kunci armada, dan CAS `{"status":"pending"}` tanpa syarat `paid_amount`. Eksperimen `fix` R2-03/3 → `paid 2.360.000 > total 737.500`, `belum_bayar` |
| **R5-01** Alokasi grup naif (rencana tak disimpan) | **DIKONFIRMASI** (sebagai risiko desain) | `saga_sim.py` diulang: hasil identik (selain stempel waktu). **Variasi `exp_r5_01.py`** (3.000 skenario acak × setiap titik mati): V1 (pola R5) lebih-catat pada **87,4%** titik mati, maks +Rp22,9 jt. V3 (ditambah penjaga `paid+amount ≤ total` seperti `payments.py:58-69`) 87,3%: penjaga per unit **tidak** menahan. V2 (kunci tunggal per transfer) kurang-catat 100%. Contoh R5 (+Rp239.000 hanya di 1 dari 4 titik mati) justru **mengecilkan** risiko. Premis kode benar: idempotensi = lookup kunci global (`payments.py:49-53`), tanpa saga/outbox | Fitur belum dibangun. Berlaku bila implementasi menghitung ulang rencana saat diulang **dan** proses mati di tengah penerapan. Varian apa pun tanpa rencana tersimpan menghasilkan Σ ≠ uang masuk tanpa error | **Tinggi** (turun dari Kritis: hipotetis + bersyarat proses mati lalu diulang) | **BELUM** (tidak ada kode grup-bayar; tetap wajib masuk spek) |
| **R5-02** Gerbang DP per unit memecah grup | **DIPERSEMPIT** | Gerbang per booking `payments.py:130-147`, penyapu per booking `notifications.py:238-284`: premis benar. Grup E20 membuat unit `hold` per booking (`bookings.py:333-337`). 89,4% direproduksi (89,6%). **Analitik** 1 − E[1/n], n∈[2,30] = **0,897**. Distribusi lain: 50% ΣDP → 97,1%; "1 unit DP pas" → 100%; acak 10–90% dibulatkan 100 rb → 94,7% (`exp_r5_01.out`) | Hanya bila uang grup dialokasikan **DP-dulu berurutan** (desain R5). Kode sekarang tanpa alokasi grup (admin membagi manual). Angka % adalah artefak distribusi, bukan frekuensi lapangan | **Sedang** (turun: tanpa salah catat uang. Aspek uang = E-05, dihitung terpisah) | **BELUM** (gerbang per unit tetap `src_fix/backend/routers/payments.py:153-168`). Mitigasi parsial: penyapu tidak lagi membatalkan hold ber-uang `src_fix/backend/services/notifications.py:279-298` |
| **R5-03** Uang yang tidak muat ditolak | **DIKONFIRMASI** | Lebih bayar ditolak sebelum `insert` `payments.py:70-77`. Bayar ke booking batal ditolak `:40-42`. Tidak ada koleksi/field titipan, pemasukan lain, atau rekonsiliasi bank (rekonsiliasi hanya invoice↔payments `services/finance_automation.py:152-155`). Eksperimen R2-03/4: 400 tanpa catatan. Penyapu memakai batas hold bawaan 2 jam (`booking_flow.py:52`), jadi transfer terlambat ke hold yang sudah hangus realistis | Penolakan **terlihat** oleh admin saat mencatat (400 + sisa tagihan), tetapi tidak meninggalkan jejak. Deteksi berikutnya bergantung pada rekonsiliasi bank di luar aplikasi | **Tinggi** (tetap; bersyarat) | **BELUM**: 4a23ca7 hanya membuka pelunasan **sisa denda** untuk booking batal (`src_fix/backend/routers/payments.py:53-63`). Lebih bayar & transfer terlambat tetap ditolak |
| **R5-04** PPh 23 tidak dimodelkan | **DIPERSEMPIT** | `services/refs.py:43-44` (jenis tanpa potongan; metode punya `other`). `CUSTOMER_TYPES` tanpa NPWP/penanda pemotong (`refs.py:42`). Pemindai lewat tempo mencakup invoice `partial` (`notifications.py:181`) → WA penagihan 2% otomatis. Cashflow menjumlah **semua** `payments` tanpa filter metode (`services/finance_automation.py:217-220`) | "Selamanya" hanya bila admin tidak memakai jalan pintas. Jalan pintasnya (catat 2% sebagai bayar metode `other`) membuat kas tergelembung. Tidak khusus grup. Aspek pajak (objek/tarif/kredit pajak) **perlu dikonfirmasi ke konsultan** | **Tinggi** (tetap, bersyarat pelanggan pemotong; laporan AR/kas salah) | **BELUM** (tak ada `withholding`/PPh di `src_fix`) |
| **R5-05** Meterai kwitansi/invoice > Rp5 jt | **DIKONFIRMASI** (premis kode) | Kwitansi per baris `payments` `backend/routers/invoices.py:356-375`. Meterai hanya sakelar tata letak global `services/doc_layout.py:74`, `services/pdf_layout.py:255-256`. Status "Lunas" tercetak `services/documents.py:224,235`. Tidak ada field meterai per dokumen | "Memecah satu penerimaan" baru terjadi pada grup. Hari ini hal itu terjadi bila admin mencatat transfer grup E20 per unit. Interpretasi hukum **perlu konsultan** | **Sedang** (turun: Rp10.000/dokumen + sanksi 100% pemeteraian kemudian; terutang oleh penerima, Psl 9(1); angka buku tidak salah) | **BELUM** (sama di `src_fix`) |
| *R5-06 (luar lingkup, Sedang)* `named_lock` tanpa pemilik | **DIKONFIRMASI** (mekanisme, MongoDB **nyata**) | `services/availability.py:28,33-55`. TTL 60 dtk `server.py:226-228`. **`exp_r5_06.py src`**: A "lambat" 25 dtk → B mengambil alih (A & B tumpang tindih). A melepas → dok kunci 0 → **C masuk seketika** saat B masih di dalam. Semua isi `named_lock`/`vehicle_lock` hanya operasi DB (`invoices.py:107`, `driver_fees.py:77`, `dispatch.py:199`, `bookings.py:239,325`) | Pemicu = bagian kritis > 20 dtk (macet event-loop/DB) = **dugaan** | **Rendah** untuk kode sekarang (selaras R1-16); tetap masukan desain grup | **SEBAGIAN**: pelepasan berpemilik `src_fix/backend/services/availability.py:34-61` (eksperimen `fix`: C menunggu). Ambil alih setelah 20 dtk **tetap** membuat A ∥ B (tanpa token pagar/heartbeat) |

---

## 3. Rincian per temuan: apa yang dicoba untuk membantah

### R1-08: Pemulihan data (Tinggi): DIKONFIRMASI

Upaya bantahan dan hasilnya:

1. **Penahan di lapisan lain?** Saya mencari salinan offsite di `deploy/`, `docs/`, dan `.gitignore` (rclone/rsync/s3/scp/restic/borg). Hasilnya 0. Satu-satunya jadwal adalah cron lokal 02:00 (`deploy/install_vps.sh:127-129`), dan README hanya menyebut perintah lokal (`deploy/README.md:50-55`). Snapshot penyedia VPS mungkin ada di luar repo, tetapi tidak bisa diverifikasi. Karena itu dampak "seluruh catatan hilang" saya tulis sebagai syarat, bukan sebagai bantahan.
2. **"Tanpa `--oplog`" berlebihan?** Sebagian. Pada standalone (`docker-compose.yml:3,5`, tanpa `--replSet`), `--oplog` memang mustahil. Dump tetap tidak satu titik waktu, tetapi pukul 02:00 penulis utamanya hanya scheduler (notifikasi, penyapu hold), dan aplikasi memang tanpa transaksi multi-dokumen. Risiko inkonsistensi kecil dibanding risiko satu-disk dan tanpa uji pulih.
3. **"`update.sh` lanjut walau backup gagal"** terbukti. Eksperimen kasus 3 di `r1_08_sim.out`: `set -euo pipefail` tidak menghentikan proses karena `|| echo`.
4. **Bukti tambahan yang memperkuat:** kegagalan tar unggahan (bukti transfer) **disenyapkan** (`backup.sh:37`). Eksperimen kasus 1: `exit=0`, berkas 0 byte, pesan "Backup: …" tetap tercetak. Dump yang gagal meninggalkan arsip 0 byte yang ikut dihitung retensi (kasus 2). Retensi `-mtime +14` menyimpan ±15 arsip harian (kasus 4).
5. **Log mongod ke `/dev/null`**: benar (`docker-compose.yml:5`). Ini aspek diagnostik, bukan kehilangan data.

Severity tetap Tinggi: penghapusan catatan wajib simpan bersyarat kejadian infrastruktur.

### R2-01: Invoice tidak ikut batal (Tinggi): DIPERSEMPIT

- **Mencari jalur yang membuat kondisi mustahil.** (a) Invoice tidak pernah otomatis: satu-satunya pembuat adalah `POST /invoices` dengan status awal `draft` (`invoices.py:102-158`; juga `booking_cancel.py:83` untuk denda). Jadi skenarionya butuh admin **menerbitkan dan mengirim** invoice DP untuk booking hold/pending. (b) Pemindai hanya memindai `sent/unpaid/partial` (`notifications.py:180-181`). Kasus E (invoice `draft`, booking hangus) menghasilkan 0 event. (c) Jalur tolak menolak bila `paid > 0` (`booking_lifecycle.py:125-127`), sehingga invoicenya `sent`, bukan `partial`. (d) Saya mencari penahan di lapisan otomasi/WA: `process_event` tidak memeriksa status booking, `send_wa` hanya memeriksa opt-out. Tidak ada penahan.
- **Menjalankan ulang dengan peran & urutan berbeda:** tolak oleh **ops_admin**, batal oleh **pelanggan** lewat token publik (booking dibuat lewat jalur publik), dan hangus oleh **penyapu**. Ketiganya menghasilkan WA penagihan untuk pesanan batal. Kontrol batal admin → `void`.
- **Fakta tambahan dari kode:** kadens pengingat berlanjut setiap 14 hari tanpa batas (`notifications.py:59-62`), jadi penagihan untuk pesanan batal tidak pernah berhenti sendiri.
- **Syarat penyempit:** invoice DP berstatus `sent`/`partial` sebelum batal, atau dikirim setelahnya lewat "Kirim invoice WA" (eksperimen A: 200, invoice DP yang sama).
- Status 4a23ca7: **DIPERBAIKI**, dibuktikan dengan skrip yang sama (`exp_r2_fix.out`).

### R2-03: Persetujuan tidak menjaga `paid ≤ total` (Tinggi): DIPERSEMPIT

- **Mencari kemustahilan:** booking `pending` dengan total > 0 **hanya** lahir dari web booking pada mode `ops_approval` (`booking_public.py:181-189`). ERP tidak pernah membuat `pending` (`bookings.py:217-221`), dan konversi penawaran langsung `confirmed` (`quotations.py:303`). Pada mode bawaan `hold_dp` (`booking_flow.py:51`), `pending` = `request_only` dengan total 0, sehingga **pembayaran mustahil** (400; kasus R2-03/4). Inilah penyempit utamanya.
- **Penahan frontend?** `canPay` menyembunyikan "Bayar" untuk `pending` di daftar booking/kalender (`bookingRules.js:28-29`). Tetapi halaman **Piutang** menampilkan tombol Bayar untuk semua baris AR (`FinanceReceivables.jsx:96`), dan AR memuat booking `pending` (`services/finance.py:132-139`; eksperimen: `in_ar: true`). Penahan frontend tidak lengkap, dan backend tidak menahan.
- **Variasi peran:** marketing → 403 (benar dibatasi), ops_admin → 200 untuk bayar maupun approve-hold.
- **Variasi urutan (balapan):** kunci armada ditahan manual agar selanya deterministik. Approve sudah membaca `paid=0`, pembayaran 0,8T masuk, lalu approve menetapkan total T/4. Hasilnya `paid > total` dengan `payment_status=belum_bayar`. **Ini terjadi baik di 9e4bb3d maupun 4a23ca7.** Di produksi, selanya hanya beberapa milidetik kecuali kunci armada sedang dipegang permintaan lain. Peluangnya rendah tetapi nyata. Catatan: pengaman reschedule pembanding (`bookings.py:637-642`) juga membaca `paid` di luar CAS. Lihat sampingan S-3.
- Severity tetap Tinggi (bersyarat). Status 4a23ca7: **SEBAGIAN**.

### R5-01: Rencana alokasi grup tidak disimpan (Kritis): DIKONFIRMASI sebagai risiko desain, usul Tinggi

- **Premis kode:** benar. Idempotensi pembayaran sekarang berupa lookup kunci global (`payments.py:49-53`), dan Mongo standalone tidak punya saga/outbox. Penjaga `$expr` per booking hanya membatasi baris per unit, bukan Σ per transfer (V3 tetap 87,3% lebih-catat).
- **Upaya bantahan:** "angka +Rp239.000 hanya satu titik mati yang kebetulan". Memang di kasus R5 hanya 1 dari 4 titik yang meleset. Tetapi pada 3.000 skenario acak, 87,4% titik mati menghasilkan lebih-catat (maks +Rp22,9 jt), dan varian naif lain (kunci tunggal) selalu kurang-catat. **Kesimpulan R5 lebih kuat dari contohnya.**
- **Severity:** fitur belum dibangun, dan kerusakan butuh proses mati di tengah penerapan lalu diulang. Menurut rubrik itu berarti "bersyarat" → Tinggi (risiko desain), bukan Kritis. Bila konsolidasi tetap ingin Kritis, beri label "hipotetis/bila dibangun naif" agar tidak dihitung setara cacat kode yang hidup.

### R5-02: Gerbang DP per unit (Tinggi): DIPERSEMPIT, usul Sedang

- Premis kode (gerbang dan penyapu per booking) benar. Namun hasil "grup terbelah" berasal dari **algoritma alokasi DP-dulu milik desain R5**. Kode sekarang tidak membagi uang grup. Pada E20, admin membagi pembayaran manual per unit, sehingga terbelah atau tidaknya bergantung pada keputusan admin.
- **Angka 89,4%:** dibuktikan sebagai artefak. Untuk nominal seragam, P(terbelah) ≈ 1 − DP₁/ΣDP ≈ 1 − 1/n, dan rata-rata atas n∈[2,30] = 0,897. Angka ini bukan frekuensi perilaku pelanggan. Distribusi lain menghasilkan 94,7–100%, jadi arah klaim tetap benar.
- **Dampak uang:** di 9e4bb3d, unit yang menerima DP sebagian lalu hangus menyimpan uang tanpa refund/denda. Itu **E-05**, temuan yang sudah dihitung, dan di 4a23ca7 penyapu tidak lagi membatalkan hold ber-uang (`src_fix/.../notifications.py:279-298`). Sisa dampak R5-02 adalah operasional (unit tanpa uang hangus, pelanggan menerima WA hangus untuk sebagian grup). Karena itu usul **Sedang**.

### R5-03: Uang yang tidak muat ditolak (Tinggi): DIKONFIRMASI

- Saya mencari tempat lain untuk mencatat uang (koleksi pemasukan lain/titipan/jurnal, rekonsiliasi bank). Tidak ada. `expenses` hanya untuk uang keluar, dan rekonsiliasi hanya invoice↔payments. Tidak ada jalan pintas.
- Penyempit kecil: penolakan **terlihat** oleh admin (400 menyebut sisa), jadi bukan "diam". Yang hilang adalah jejaknya. Severity tetap Tinggi (bersyarat; terdeteksi hanya oleh rekonsiliasi bank di luar aplikasi).
- Kondisi pemicu di kode bawaan cukup realistis: hold hangus setelah 2 jam (`booking_flow.py:52`), lalu transfer pelanggan yang datang terlambat ditolak.

### R5-04: PPh 23 (Tinggi bersyarat): DIPERSEMPIT

- Jalan pintas ditemukan: `PAYMENT_METHODS` berisi `other` (`refs.py:44`), jadi potongan 2% dapat dicatat sebagai "pembayaran" dan booking menjadi lunas. Klaim "selamanya" karena itu terlalu luas. Namun jalan pintas ini mencatat kas fiktif karena cashflow tidak memfilter metode (`finance_automation.py:217-220`), sehingga laporan tetap salah, hanya di tempat lain. Bukti potong (kredit pajak) juga tetap tidak terlacak.
- Masalah ini tidak khusus grup: setiap booking korporat pemotong sudah terkena hari ini.
- Severity Tinggi bersyarat dipertahankan. Aspek pajak perlu dikonfirmasi ke konsultan.

### R5-05: Meterai (Tinggi bersyarat): DIKONFIRMASI (premis), usul Sedang

- Premis kode benar: tidak ada penanda meterai per dokumen, hanya sakelar tata letak global (bawaan `False`), dan "Lunas" tercetak di invoice.
- Alasan menurunkan severity: bea meterai adalah pajak atas dokumen sebesar Rp10.000. Kekurangannya dapat dibereskan lewat **pemeteraian kemudian** dengan sanksi administratif 100% (DDTCNews; perlu dikonfirmasi). Menurut Psl 9(1) yang dikutip R5 sendiri, bea terutang oleh **penerima** dokumen. Angka pembukuan tidak salah. Ini lebih dekat ke "validasi/kelengkapan dokumen" daripada "dokumen pajak salah".
- Risiko "memecah penerimaan untuk menghindari meterai" tetap valid sebagai masukan desain (kwitansi per transfer).

### R5-06 (luar lingkup): `named_lock` tanpa pemilik: DIKONFIRMASI mekanisme, usul Rendah

- Diulang dengan **MongoDB nyata** (bukan DB tiruan R5) dan fungsi asli. Hasil 9e4bb3d: A ∥ B (ambil alih setelah 20 dtk), lalu A menghapus kunci B, lalu C masuk saat B masih di dalam. Urutan terbalik (B selesai lebih dulu) tetap memperlihatkan A ∥ B.
- **Pemicu:** saya memeriksa semua pemakai kunci. Isi bagian kritisnya hanya operasi DB, tanpa WA/HTTP/PDF. Bagian kritis > 20 dtk butuh macetnya event-loop/DB (mis. tugas sinkron berat di worker tunggal). Itu dugaan, sesuai label R5 sendiri. R1-16 menilai mekanisme yang sama Rendah, jadi severity kedua laporan sebaiknya diseragamkan.
- 4a23ca7: C tertahan (pelepasan berpemilik), tetapi A ∥ B tetap terjadi → SEBAGIAN.

---

## 4. Hitung ulang angka & eksperimen asli

| Skrip asli | Hasil ulang | Catatan |
|---|---|---|
| `putaran2/r1/kuant.py -v` | identik (`v3/rerun_kuant.out`) | angka Q6–Q9 R1 terkonfirmasi |
| `putaran2/r1/schema_types.py -v` | identik (`v3/rerun_schema_types.out`) | "≈55/55 tanggal" = 62 cocok-nama − 7 positif palsu (sesuai catatan R1) |
| `putaran2/r2/exp_r2_pure.py` | identik (`v3/rerun_exp_r2_pure.out`) | R2-E1 hanya mereplikasi predikat. Diganti/ditambah eksperimen API end-to-end `exp_r2.py` |
| `putaran2/r5/alokasi_ideal.py` | identik (`v3/rerun_alokasi_ideal.out`) | 89,4% direproduksi |
| `putaran2/r5/saga_sim.py` | identik kecuali stempel waktu (`v3/rerun_saga_sim.out`) | bagian A memakai DB tiruan; diulang dengan Mongo nyata di `exp_r5_06.py` |

---

## 5. Temuan sampingan (tanpa severity; bukan temuan baru resmi)

- **S-1** Halaman Piutang menawarkan "Bayar" untuk booking `pending`/`hold` (`frontend/src/components/app/FinanceReceivables.jsx:96`), padahal aturan FE lain menyembunyikannya untuk `pending` (`frontend/src/lib/bookingRules.js:28-29`). Ini dua aturan berbeda untuk aksi yang sama. AR juga memuat permintaan yang belum disetujui (`backend/services/finance.py:132-139`).
- **S-2** `approve-hold` @9e4bb3d tidak menurunkan ulang `payment_status` setelah harga ulang (`booking_admin.py:193-199`). Hasil eksperimen: `paid > total` tetapi status tetap `dp`.
- **S-3** Pengaman `paid ≤ total` pada reschedule (`bookings.py:637-642`) dan pada approve/approve-hold di 4a23ca7 sama-sama membaca `paid` sebelum kunci/CAS, sehingga punya pola TOCTOU yang sama dengan R2-03/3.
- **S-4** `backup.sh` meninggalkan arsip 0 byte saat `mongodump` gagal, dan arsip itu ikut terhitung dalam retensi 14 hari (`r1_08_sim.out` kasus 2). Tanpa uji pulih, "backup" kosong bisa tidak ketahuan.
- **S-5** Severity tidak konsisten antarlaporan untuk mekanisme yang sama: R1-16 (Rendah) vs R5-06 (Sedang).
- **S-6** Di server lokal juga ada DB `audit_verifikasi_v1` milik verifikator lain. Tidak disentuh.

---

## Lampiran A: Skrip & keluaran (`verifikasi/v3/`)

| Berkas | Isi |
|---|---|
| `vboot.py` | boot in-process, repo dapat dipilih (`src`/`fix`), DB `audit_verifikasi_v3`, pengaman tulis/WA |
| `exp_r2.py` → `exp_r2_src.out`, `exp_r2_fix.out` (+`.err` log httpx) | R2-01 kasus A–E, R2-03 kasus 1–4 (termasuk balapan), dijalankan terhadap 9e4bb3d dan 4a23ca7 |
| `exp_r5_06.py` → `exp_r5_06.out` | mutex asli di MongoDB nyata, dua urutan, kedua snapshot |
| `exp_r5_01.py` → `exp_r5_01.out` | sensitivitas pola naif (V1/V2/V3) + distribusi R5-02 + analitik |
| `r1_08_sim.sh` → `r1_08_sim.out` | `backup.sh`/`update.sh` dengan docker palsu (folder kerja sudah dihapus) |
| `rerun_*.out` | keluaran ulang skrip asli R1/R2/R5 |

Cara menjalankan: `python -I -B <skrip> [src|fix]` dari folder `v3/`. Skrip DB men-drop `audit_verifikasi_v3` di blok `finally`.

## Lampiran B: Sumber web (baca-saja)

- DDTCNews: UU Bea Meterai merombak definisi pemeteraian kemudian (sanksi 100%): https://news.ddtc.co.id/berita/nasional/25243/uu-bea-meterai-rombak-definisi-pemeteraian-kemudian (sekunder, **perlu dikonfirmasi**)
- Teks UU 10/2020 (JDIH Setkab): https://jdih.setkab.go.id/PUUdoc/176264/UU_Nomor_10_Tahun_2020.pdf (tidak dibaca penuh di sesi ini)
