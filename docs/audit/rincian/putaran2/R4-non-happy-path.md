# R4 — Perilaku RahazaTrans di Jalur Tidak Bahagia (bukti empiris)

| | |
|---|---|
| Tanggal | 2026-12-16 |
| Kode yang diuji | snapshot baca-saja commit **9e4bb3d**. Semua rujukan `berkas:baris` relatif terhadap root snapshot @ 9e4bb3d |
| Sudut | R4 (putaran 2): konkurensi, retry/redelivery, gagal di tengah alur, scheduler paralel, nilai batas, rantai pembalikan, impor/ekspor, deteksi |
| DB | `audit_nonhappy` di `mongodb://127.0.0.1:27017` (seed demo). DB dihapus di akhir setiap putaran; sudah dipastikan tidak tersisa |
| Skrip & keluaran mentah | `<folder-kerja-audit>/nonhappy/` (`run_all.py`, `exp_*.py`, `out/results.json`) |
| Skema ID | **R4-xx** = mode kegagalan (tabel FMEA). **X/W/F/S/B/R/I/D-nn** = eksperimen. Tautan ke temuan putaran 1 memakai **E-xx** |

---

## 0. Ringkasan untuk pemilik

**Apa yang dilakukan.** Aplikasi dijalankan sungguhan di dalam proses, dengan seed demo dan endpoint API asli.
Lalu dibuat keadaan yang terjadi di dunia nyata tetapi jarang diuji: klik ganda, dua admin menekan tombol
bersamaan, WhatsApp atau Meta mengirim ulang pesan, server mati di tengah proses, penjadwal berjalan dua kali,
transaksi lewat tengah malam tanggal 1, angka aneh, dan pembatalan setelah uang masuk. Di akhir, semua pemeriksa
bawaan aplikasi dijalankan pada database yang sudah "dirusak" untuk melihat apa yang tertangkap.

**Angka.** Ada **62 eksperimen**, masing-masing bisa diulang:

| Hasil | Jumlah | Arti |
|---|---|---|
| Terbukti | 38 | Masalahnya benar-benar terjadi |
| Sebagian | 7 | Kontrol bekerja, tetapi meninggalkan efek samping |
| Kontrol bekerja | 14 | Penjaga yang ada terbukti efektif |
| Terbantah | 2 | Dugaan tidak terbukti |
| Info | 1 | Pengukuran deteksi |

Hasilnya dirangkum menjadi **32 mode kegagalan (R4-01 … R4-32)**.

**Lima risiko teratas menurut RPN (keparahan × kemungkinan × sulit terdeteksi):**

1. **R4-04 (RPN 405).** Pelanggan mengunggah bukti transfer dua kali, lalu admin memverifikasi keduanya.
   Akibatnya satu transfer tercatat sebagai dua pembayaran DP. Tidak ada pemeriksa yang menangkapnya.
2. **R4-02 (RPN 360).** Booking yang sudah dibayar sebagian dibatalkan oleh penyapu hold atau oleh pelanggan
   sendiri. Uangnya "menggantung" tanpa refund, denda, audit, atau catatan piutang. E-05 terbukti empiris.
3. **R4-06 (RPN 324).** Klik ganda "Konfirmasi" atau "Lunasi" sub-charter mencatat biaya sewa mitra 5× dan
   pelunasan mitra 5×. Untuk satu order Rp2,5 jt tercatat pelunasan Rp12,5 jt. Selain itu, tombol "Batalkan"
   yang menjawab sukses bisa tertimpa. E-10 terbukti.
4. **R4-28 (RPN 324).** Setelah jadwal ulang, total booking berubah (contoh Rp1,95 jt → Rp8,4 jt), tetapi
   pendapatan trip tetap angka lama. Laba trip dan Fleet ROI menjadi salah. E-11 terbukti.
5. **R4-21 (RPN 315).** "Hari/bulan/tahun" dihitung dengan jam UTC:
   - invoice 1 Jan pukul 00:30 WIB bernomor tahun lalu;
   - pembayaran 1 Des pukul 00:30 WIB masuk laba-rugi November;
   - trip yang selesai 1 Mei pukul 00:30 WIB masuk payroll April.

   E-26 terbukti.

**Penjaga yang ternyata bekerja baik:**
- Satu armada tidak bisa dipesan dua kali lewat kanal mana pun.
- Pembayaran paralel tidak bisa melebihi tagihan.
- Invoice paralel untuk satu booking ditolak.
- Batal paralel hanya me-refund sekali.
- Checkout paralel hanya mengkredit fee sekali.
- Approve/tolak paralel hanya punya satu pemenang.
- Kirim ulang WA gagal tidak ganda.
- Lead Ads yang dikirim ulang tidak ganda.
- Pengajuan pencairan tidak bisa melebihi saldo.

Detail ada di §6.

**Pola akar yang sama di hampir semua kegagalan:**
1. **Tanpa transaksi dan tanpa kompensasi.** Proses dengan banyak langkah tulis bisa berhenti di tengah. Retry
   lalu menganggap pekerjaan "sudah selesai" dan keluar lebih awal.
2. **Cek-lalu-tulis tanpa syarat di filter tulis.** Status atau uang yang dibaca di awal tidak dicek ulang saat
   menulis.
3. **Kunci unik yang seharusnya dijaga database hanya dijaga kode program.** Contohnya nomor counter, id pesan
   WA, dan id bukti transfer.
4. **Pemeriksa bawaan dibangun untuk "data emas" seed, bukan untuk kerusakan ini.** Dari 18 kelas kerusakan
   yang diukur, hanya 5 yang tertangkap jelas dan 2 tertangkap sebagian; 11 sama sekali tidak tertangkap (§8).

**Keputusan yang paling mendesak:** K-13 dari putaran 1, yaitu mengaktifkan replica set satu node agar
transaksi tersedia. Sebagian besar perbaikan di laporan ini menjadi jauh lebih sederhana bila K-13 disetujui.

---

## 1. Metode, lingkungan, dan batasan

- **Boot.** `nh_common.app()` menghapus lalu mengisi ulang `audit_nonhappy`, menjalankan startup asli (indeks,
  sinkron aturan otomasi, backfill), dan memanggil endpoint lewat `httpx.ASGITransport`. Agar hasil
  deterministik, loop scheduler latar dimatikan. Eksperimen scheduler memanggil fungsi aslinya secara langsung.
- **Tanpa jaringan keluar.** Geocoder dan OSRM diarahkan ke `127.0.0.1:9`, provider WA memakai `mock`, dan
  pengirim konversi iklan diganti pengirim palsu. `OPENWA_API_KEY` diisi nilai acak per proses dan tidak
  dicatat.
- **Konkurensi.**
  - `asyncio.gather` mengirim N permintaan serentak.
  - **motor 3.3.1 menjalankan operasi pymongo di thread pool**, sehingga operasi Mongo benar-benar bersamaan di
    server. Produksi memakai `uvicorn --workers 1` dengan model yang sama (satu event loop ditambah thread pool
    motor), jadi pengujian in-process **mewakili** konkurensi produksi.
  - Batasannya: tanpa latensi jaringan, jeda antarpermintaan nyaris nol. Klik ganda manusia biasanya berjarak
    100–300 ms, sehingga balapan dengan jendela beberapa milidetik lebih jarang terjadi di produksi.
    Sebaliknya, retry jaringan dan dua admin bisa tumpang tindih penuh.
  - Hasil "aman" yang bergantung waktu ditandai dengan jelas (X09, X10).
- **Interleaving deterministik (`PauseDB`).** Proksi DB menjalankan aksi lain tepat sebelum operasi Mongo
  tertentu, misalnya "setelah `$inc` pembayaran, sebelum `insert` baris pembayaran, jalankan checkout trip".
  Cara ini membuktikan bahwa urutan berbahaya *mungkin* terjadi, bukan seberapa sering.
- **Gagal di tengah.** Satu fungsi di alur multi-tulis di-monkeypatch agar melempar error setelah tulis pertama,
  lalu dipulihkan di `finally`. Ini setara dengan proses mati karena deploy (`deploy/update.sh` = `git reset` +
  rebuild), OOM, atau bug di langkah berikutnya.
- **Variasi antarputaran.** Suite penuh dijalankan 3× dan modul uang 2× tambahan. Angka yang berubah antarputaran
  disebut sebagai rentang. Contoh: X20 = 2–4 dari 8 percobaan.
- **Tidak diuji:**
  - sidecar OpenWA asli dan semantik retry-nya;
  - webhook Meta asli, karena butuh `fetch_lead` ke Graph API;
  - transaksi Mongo, karena tidak ada di topologi produksi;
  - perbaikan di repo kerja setelah snapshot (B-01/A2-03, E-19, E-20, E-21, E-01..E-03). Snapshot yang diuji,
    jadi W02 mengonfirmasi E-19 *di snapshot*.
- **Keselamatan.** Repo hanya dibaca. Hanya DB milik R4 yang disentuh, dan sudah dihapus. Tidak ada pytest/gate.
  Tidak ada nilai rahasia di keluaran (sudah diperiksa dengan grep).

---

## 2. Tabel FMEA

Skala 1–10:
- **S** = keparahan, mengikuti rubrik brief;
- **O** = kemungkinan di produksi (1 worker, scheduler 120 dtk, klik ganda nyata, retry WA/Meta);
- **D** = sulit dideteksi (10 = tidak ada pemeriksa sama sekali).

RPN = S×O×D. Baris diurutkan dari RPN tertinggi.

| ID | Mode kegagalan (bukti) | Sebab teknis | Akibat | S | O | D | RPN | Sev | Kontrol sekarang | Kontrol ideal |
|---|---|---|---|---|---|---|---|---|---|---|
| R4-04 | Bukti transfer diunggah 2× → 2 bukti pending → diverifikasi keduanya → DP tercatat 2× (X23) | Server tidak memeriksa bukti `pending` yang sudah ada; kunci idempoten per **bukti** (`proof:{id}`), bukan per transfer | Terbayar menggelembung (Rp1,35 jt untuk satu transfer Rp675 rb); pelanggan bisa dianggap lunas | 9 | 5 | 9 | **405** | Kritis | UI menyembunyikan form (`can_upload_proof`); guard overpay hanya terhadap total | Unik parsial `payment_proofs(booking_id)` saat `status=pending` + hash berkas; verifikasi memakai referensi transfer; antrean menandai bukti kembar |
| R4-02 | Hold kedaluwarsa / batal oleh pelanggan setelah bayar sebagian → `cancelled` dengan uang, tanpa refund/denda/audit/piutang (R01, R02, S01) | CAS penyapu & `cancel_public` hanya memeriksa status/proof pending, tidak `paid_amount` | Uang pelanggan tak tercatat nasibnya; pembayaran lanjutan ditolak (400) | 9 | 5 | 8 | **360** | Kritis | Daftar laporan "hold hangus" (tanpa penanda uang) | Filter tulis `paid_amount: {$lte: 0}`; selain itu → antrean keputusan ops (K-01) + alarm |
| R4-06 | Sub-charter confirm/settle ×5 → 5 expense COGS & 5 pelunasan mitra; confirm∥cancel → "batal" sukses tapi akhir `confirmed` (X12) | Cek status di Python lalu `update_one({"id"})` tanpa syarat status | Biaya & kas keluar ke mitra ganda (Rp12,5 jt untuk Rp2,5 jt); pembatalan hilang | 9 | 4 | 9 | **324** | Kritis | Tidak ada | `find_one_and_update` dgn `status` di filter; unik `expenses.subcharter_id` (parsial), `partner_settlements.subcharter_id` |
| R4-28 | Jadwal ulang berharga baru → `trips.revenue` tetap lama (R08) | Pendapatan trip disalin saat assign, tidak pernah diperbarui | Laba trip, Fleet ROI, komisi % salah | 6 | 6 | 9 | **324** | Tinggi | INV-5 memakai revenue basi → lolos | Turunkan dari booking saat dibaca, atau perbarui di layanan yang mengubah total |
| R4-21 | Tanggal bisnis UTC: nomor invoice 1 Jan 00:30 WIB = tahun lalu; laba-rugi & payroll menggeser transaksi 00:00–06:59 WIB tgl 1 ke bulan sebelumnya (B01–B03) | `strftime`/awalan string pada jam UTC | Dokumen legal bernomor tahun salah; laporan bulanan salah | 7 | 5 | 9 | **315** | Tinggi | Tidak ada | Satu helper `business_date()` (BUSINESS_TZ sudah ada di `services/geo.py`) untuk periode & penomoran |
| R4-05 | Idempotensi pembayaran lemah: tanpa kunci → 10 catatan; header `Idempotency-Key` diabaikan; kunci global (balasan untuk booking lain); payload beda tak dicek; dialog dibuka ulang = kunci baru (X01, X03, X04, W05) | Kunci hanya di body; indeks unik global tanpa sidik permintaan; UI membuat kunci per buka dialog | Pembayaran ganda; booking B dijawab "200" dengan pembayaran A (B tetap belum bayar) | 8 | 4 | 9 | **288** | Tinggi | Unik parsial `payments.idempotency_key` + kompensasi `$inc` | Header IETF `Idempotency-Key`, lingkup (user, endpoint, booking), sidik → 422/409; UI menyimpan kunci per niat bayar |
| R4-01 | Bayar ∥ batal admin → batal dengan uang Rp600 rb tanpa refund/denda (X20: 2–4 dari 8) | `cancel_booking` memvalidasi `paid` dari snapshot, CAS tanpa `paid_amount` | Aturan "uang tertahan harus berdasar" dilanggar tanpa jejak | 9 | 3 | 9 | **243** | Kritis | Validasi snapshot; CAS status | CAS dengan `paid_amount` snapshot (atau `version`) → 409; atau transaksi |
| R4-19 | Submit publik kunci sama ×10 → 1 booking tetapi 9 respons 400 "unit dipesan orang lain"; form permintaan tanpa kunci ×5 → 5 booking; event hilang setelah crash (W04, F08) | Cek kunci di luar kunci armada; `assert_free` menolak duplikat sendiri | Pemesan mengira gagal → memesan unit lain (hold ganda); permintaan ganda | 5 | 5 | 8 | **200** | Sedang | Unik `public_idempotency_key` | Cek ulang kunci di dalam kunci armada → kembalikan booking yang ada; kunci di form permintaan |
| R4-32 | Bayar pencairan ×5 → 5 aset bukti transfer berisi rekening sopir, 1 terpakai (X13) | Unggah & daftar aset sebelum CAS | Data rekening tersebar & yatim di Media Library (E-04) | 5 | 4 | 9 | **180** | Sedang | CAS bayar sekali | Klaim CAS dulu, unggah sesudahnya; aset bukti di penyimpanan keuangan terpisah |
| R4-10 | Konversi penawaran ×4 armada berbeda → 4 booking untuk 1 penawaran (X16) | Cek `booking_id` lalu insert dalam kunci **armada**; tanda `converted` tanpa CAS | Omzet & pesanan tercatat 4× | 7 | 3 | 8 | **168** | Tinggi | Kunci armada (sama armada → 1) | CAS `accepted→converting` + unik parsial `bookings.quotation_id` |
| R4-23 | Telepon `0062…`, `+62 0…`, digit lebar-penuh → pelanggan baru (4 dari 8 varian) (B06) | `normalize_phone` tanpa NFKC & tanpa aturan `00`/`+620` | Pelanggan/percakapan ganda, unik tak berlaku (nilai kosong) | 4 | 6 | 7 | **168** | Sedang | Unik parsial `phone_normalized` (bekerja utk format umum & paralel) | NFKC + aturan `00`/`+62 0` + tolak hasil kosong |
| R4-24 | Batal admin saat trip `on_trip` → trip `cancelled`, armada `available`, checkout sopir 400, fee 0 (R03) | `cancel_booking` hanya melarang `completed`; pelepasan membatalkan trip berjalan | Kerja sopir tak terbayar; unit di jalan tampak bebas & bisa dijual | 7 | 3 | 8 | **168** | Tinggi | Tidak ada | Larang batal saat trip berjalan atau alur "selesai paksa" dengan fee proporsional |
| R4-26 | Refund penuh → "Selaraskan" → invoice DP `paid→sent` → "Kirim invoice WA" ke booking batal terkirim (R06) | Sinkron massal menurunkan status; pemilih invoice untuk booking batal memakai OPEN_STATUS | Pelanggan yang sudah direfund ditagih lagi | 7 | 4 | 6 | **168** | Tinggi | Rekonsiliasi menandai `belum` (tanpa konteks batal) | Sinkron tidak pernah menurunkan `paid` & mengabaikan booking batal |
| R4-11 | Batal dgn denda+refund: crash setelah refund → invoice denda tak pernah dibuat, trip/armada tak dilepas, WA batal tak terkirim; retry cancel = "sudah batal" (F02) | `post_cancellation` berurutan, retry keluar awal | Rp300 rb tertahan tanpa dokumen; armada macet | 8 | 2 | 9 | **144** | Tinggi | CAS sekali | Transaksi, atau dokumen niat batal + langkah idempoten yang dilanjutkan saat retry |
| R4-20 | Scheduler paralel: 1 dari 3 scan berhenti `DuplicateKeyError`; outbox konversi: 167/167 event terkirim 2×; kampanye WA: 22 kiriman untuk 11 pelanggan (S01, S03, S04) | `_upsert` cari-lalu-insert; `dispatch_one` & `send_campaign` tanpa klaim | Blast WA ganda (risiko nomor diblokir); konversi iklan ganda | 6 | 3 | 8 | **144** | Sedang | Dedupe event & notifikasi; CAS kirim-ulang WA | Lease "leader" scheduler; klaim CAS `pending→sending`/`scheduled→sending` |
| R4-22 | Validasi tepi: periode payroll `2027-02-30` diterima; odometer 5 → 9.000.000 diterima (jarak 8.999.995 km, odometer armada ikut) (B03, B04) | Tanggal sebagai `str`; odometer hanya `ge=0` | Payroll/uang jalan/km & preventif salah | 6 | 3 | 8 | **144** | Sedang | Batas uang (≤ 10 M) & tipe numerik bekerja | Tipe `date`; odometer ≥ odometer armada & batas deviasi vs estimasi |
| R4-12 | Checkout: crash setelah trip `completed` → booking `ongoing`, fee sopir 0 permanen; retry keluar awal; "Selesaikan booking" tetap tanpa fee (F04) | `finalize_trip_completion` keluar awal bila trip sudah completed | Upah sopir hilang tanpa jejak | 8 | 2 | 8 | **128** | Tinggi | Indeks unik fee per trip (mencegah ganda, bukan hilang) | Langkah idempoten per efek (booking, armada, fee) yang selalu dijalankan, atau transaksi |
| R4-08 | Nomor kembar: upsert counter scope baru → dokumen counter ganda (10/30 scope) & nilai kembar; kwitansi kembar 2 dari 10; `start` non-atomik → nomor invoice kembar (X07, X07b, X10, X10b) | Tanpa unik `counters.id`; `start` diterapkan cek-lalu-set; tanpa unik nomor dokumen | Dua dokumen legal bernomor sama; nomor bolong | 7 | 3 | 6 | **126** | Tinggi | INV-8 (manual) hanya `invoices.number` & `bookings.code` | Unik `counters.id` + inisialisasi `$setOnInsert`; unik `invoices.number`, `payments.receipt_no` (parsial) |
| R4-07 | Generate payroll ×5 → 5 payout periode sama; tiap payout bisa disetujui → 5 expense Rp15 jt untuk gaji Rp3 jt (X14) | Cek tumpang-tindih lalu insert tanpa kunci | Biaya gaji & potensi transfer ganda | 7 | 3 | 6 | **126** | Tinggi | Approve CAS (sekali per payout) | `named_lock(driver)` + unik (driver, period_start, period_end) |
| R4-03 | Pembayaran ∥ checkout: recompute `paid_amount` menimpa reservasi `$inc` → paid 0 padahal Σ Rp600 rb; bayar Rp1 jt lagi diterima → Σ Rp1,6 jt > total Rp1 jt (X22) | `finalize_trip_completion` → `recompute_booking_payment` di tengah pembayaran | Lebih bayar & status lunas palsu | 8 | 3 | 5 | **120** | Tinggi | INV-2 menangkap (manual, di luar gate) | Jangan menulis ulang paid di jalur trip; atau transaksi/CAS |
| R4-18 | Webhook OpenWA yang sama ×5 bersamaan → 5 pesan, 5 lead, 1–4 percakapan, 1–4 auto-reply (W01) | Dedupe cari-lalu-tulis pada `wa_message_id` tanpa unik; percakapan cari-lalu-buat | Lead ganda, balasan otomatis ganda | 5 | 3 | 8 | **120** | Sedang | Dedupe berurutan bekerja | Unik parsial `messages.wa_message_id` + insert-dulu sebelum efek |
| R4-25 | Invoice dibayar sebagian → void → invoice baru → buka ulang yang lama → 2 invoice `paid` (Rp1,6 jt) untuk uang Rp1 jt (R05) | `void→draft` tanpa cek tumpang-tindih | Dokumen tagihan lunas ganda | 6 | 2 | 9 | **108** | Sedang | 409 tagihan terbuka hanya saat create | Tolak buka ulang bila rentang tertutup invoice lain |
| R4-30 | Ekspor Excel: nama pelanggan `=HYPERLINK(...)` tersimpan sebagai rumus (`data_type='f'`) (I02) | openpyxl menulis string berawalan `=` sebagai rumus | Injeksi formula pada staf yang membuka ekspor | 6 | 2 | 9 | **108** | Sedang | Tidak ada | Escape awalan `= + - @ \t \r` (OWASP); serahkan ke R3 |
| R4-17 | Lead Ads: crash setelah `platform_leads` tersimpan → redelivery dianggap duplikat → lead CRM 0 (F07) | Penanda dedupe ditulis sebelum efek | Lead iklan berbayar hilang | 6 | 2 | 8 | **96** | Sedang | Unik `leadgen_id` (mencegah ganda) | Status `received→processed`; dedupe hanya pada `processed`; penyapu memproses ulang |
| R4-27 | Hapus sopir dengan saldo Rp70 rb & pengajuan Rp50 rb terbuka → 200; saldo tampil "(sopir terhapus)" (R07) | Penjaga hanya booking aktif | Utang ke sopir yatim | 6 | 3 | 5 | **90** | Sedang | verify_schema menangkap FK trip | Soft-delete; larang bila saldo ≠ 0 atau ada pengajuan |
| R4-15 | Rombongan: crash setelah anak ke-2 → 500, 2 anak `confirmed` memblok armada, tanpa audit; retry 400 "bentrok" (F01) | Loop insert tanpa transaksi | Grup setengah jadi; admin harus membersihkan manual | 5 | 2 | 7 | **70** | Sedang | Validasi sebelum insert | Transaksi, atau insert dengan `creation_state=pending` lalu finalisasi/rollback |
| R4-16 | Pencairan: crash setelah CAS `paid` → akrual fee tetap "belum lunas"; restart/backfill tak memperbaiki (F03) | `settle` terpisah dari CAS; backfill hanya entri tanpa `expensed_by` | Utang sopir di laporan terlalu besar | 4 | 2 | 8 | **64** | Sedang | Pulih saat pencairan berikutnya dibayar | Settle FIFO idempoten di job harian / di dalam transaksi |
| R4-09 | Sopir sama ke 2 booking bertumpuk: create paralel 3/3, dispatch paralel 1–5 dari 5 pasang (X15) | Cek bentrok sopir di bawah kunci **armada** | Satu sopir dijanjikan ke 2 tempat | 5 | 4 | 3 | **60** | Sedang | Panel "Perlu Perhatian" menandai `driver_conflict` | `driver_lock` diambil (urut setelah `vehicle_lock`) di semua jalur tulis `driver_id` |
| R4-14 | Pembayaran DP: crash setelah insert → booking tetap `hold` selamanya; retry kunci sama mengembalikan yang lama; penyapu melewatinya (F06) | Promosi & audit setelah insert, retry = replay | Pesanan lunas DP tak pernah `confirmed`/masuk dispatch | 6 | 2 | 4 | **48** | Sedang | Panel `hold_expired` menandai | Promosi di jalur idempoten (replay juga mengevaluasi DP-gate) |
| R4-13 | Approve payroll: crash setelah CAS → `approved` tanpa expense; retry 409; bayar tetap jalan (F05) | Expense dibuat setelah CAS | Gaji keluar tanpa biaya di laba-rugi | 6 | 2 | 3 | **36** | Sedang | INV-24 menangkap | Transaksi atau expense dibuat ulang saat approve/pay bila hilang |
| R4-31 | Impor konten 2× bersamaan → 13–15 foto ganda; unggah bukti pertama bersamaan → folder "Bukti Pembayaran" ganda atau HTTP 500 (I01, X23-dingin) | Cari-lalu-buat tanpa unik | Kotor; satu unggahan pelanggan gagal 500 | 2 | 2 | 7 | **28** | Rendah | Impor ulang berurutan idempoten | Unik `import_key`, unik (parent_id, name) folder, tangani `DuplicateKeyError` |
| R4-29 | Hapus pelanggan ∥ buat booking → booking yatim (X25) | Cek anak lalu hapus tanpa kunci | FK menggantung | 4 | 1 | 3 | **12** | Rendah | INV-25 & verify_schema menangkap | Soft-delete / kunci per pelanggan |

---

## 3. Tautan ke putaran 1: yang terbukti dan yang terbantah

| Temuan putaran 1 | Status sebelumnya | Hasil R4 |
|---|---|---|
| E-05 batal tanpa pembukuan | terverifikasi kode | **TERBUKTI** empiris (R01 penyapu, R02 batal publik, S01). Ditambah pemicu baru: bayar ∥ batal admin (X20, R4-01). Usul severity naik ke Kritis karena tidak ada pemeriksa yang menangkap (D01) |
| E-09 "Selaraskan" menghidupkan invoice | skrip | **TERBUKTI** ujung ke ujung, termasuk WA tagihan terkirim ke booking batal (R06) |
| E-10 sub-charter tanpa CAS | dugaan | **TERBUKTI**: 5× COGS, 5× pelunasan, ditambah *lost update* batal (X12) |
| E-11 `trips.revenue` basi | terverifikasi | **TERBUKTI** (R08) |
| E-12 nomor tanpa unik | dugaan | **TERBUKTI**: dokumen counter ganda, kwitansi kembar, invoice kembar via `start` (X07b, X10, X10b). Jalur HTTP invoice DP pada scope baru tidak menghasilkan kembar dalam 3×10 percobaan (X09, bergantung waktu) |
| E-19 `wa.inbound` hilang | eksperimen B | **TERBUKTI ulang di snapshot** (W02: 3 pesan → 0 event baru). Menurut orkestrator sudah diperbaiki di repo kerja |
| E-22 konversi penawaran ganda | eksperimen B | **TERBUKTI** dengan 4 armada berbeda → 4 booking. Koreksi pemicu dikonfirmasi: armada sama diserialkan (X16) |
| E-23 odometer | bersyarat | **TERBUKTI** bagian penerimaan angka: 9.000.000 diterima, jarak 8.999.995 km, odometer armada ikut (B04). Dampak payroll/km tidak dijalankan |
| E-24 sopir tak diserialkan | dugaan | **TERBUKTI** untuk create (3/3) dan dispatch (X15) |
| E-26 periode/penomoran UTC | skrip | **TERBUKTI** lewat API (B01–B03) |
| E-28 identitas | skrip + B | **TERBUKTI** untuk `0062…`, `+62 0…`, dan digit lebar-penuh. Format umum dan paralel **terlindungi** (B06) |
| E-37 kampanye tanpa CAS | dugaan | **TERBUKTI**: 22 kiriman untuk 11 pelanggan (S04) |
| E-41 void→draft | skrip | **TERBUKTI** (R05) |
| E-42 payroll tanpa kunci | terbukti kode | **TERBUKTI**: 5 payout, 5 expense (X14) |
| E-45 tanggal teks bebas | eksperimen B | **TERBUKTI** untuk periode `2027-02-30` (B03) |
| E-47 hapus sopir | terbukti kode | **TERBUKTI** (R07) |
| E-48 FK menggantung | eksperimen B | Varian baru **TERBUKTI**: hapus ∥ create (X25) |
| E-56 idempotensi WA | dugaan | **TERBUKTI** untuk pengiriman bersamaan. Pengiriman berurutan aman (W01) |
| E-64 jendela crash | terbukti kode | **TERBUKTI** dan diperluas ke 6 alur (F01–F06) |
| E-68 pencairan parsial | eksperimen B | Varian crash **TERBUKTI** (F03) |
| E-04 bukti pencairan di Media Library | terverifikasi | Diperparah: aset yatim per klik ganda (X13) |
| Ringkasan putaran 1 §0: "klik ganda pembayaran tidak tercatat dua kali" | klaim | **TERBANTAH sebagian.** Benar hanya bila kunci sama. Tanpa kunci, kunci baru (dialog dibuka ulang), atau header standar, pembayaran tercatat ganda (X01, X03, W05) |
| Ringkasan §0: "armada tidak bisa dipesan dobel" | klaim | **TERKONFIRMASI** (X24 tiga kanal, X16 armada sama) |
| Ringkasan §0: "fee sopir hanya sekali per perjalanan" | klaim | **TERKONFIRMASI** untuk "tidak ganda" (X19), tetapi fee bisa **nol/hilang** (F04, R03) |
| Dugaan R4: penyapu hold membatalkan booking yang DP-nya masuk bersamaan | dugaan baru | **TERBANTAH** di dua jendela (X21, X21b). CAS status ditambah promosi hold→confirmed melindungi, dan penyapu membaca `paid_amount` yang sudah naik oleh `$inc` |
| E-55 trip ganda per booking | dugaan | **Tidak diuji**, tetap dugaan |

---

## 4. Detail eksperimen

Format setiap eksperimen: hipotesis → setup → aksi → hasil → vonis. Bukti kode @ 9e4bb3d. Nilai mentah ada di
`nonhappy/out/results.json`.

### 4.1 Konkurensi dan klik ganda — alur uang

**X01 — POST /payments ×10 tanpa `idempotency_key`** (R4-05)
- **Hipotesis:** tanpa kunci, setiap permintaan tercatat.
- **Setup:** booking Rp5 jt.
- **Aksi:** `gather` 10× Rp300 rb.
- **Hasil:** 10× HTTP 200, 10 baris pembayaran, paid Rp3 jt, INV-2 konsisten.
- **Vonis: TERBUKTI.** Pemicunya klien API/integrasi atau UI yang membuka dialog ulang (lihat W05). Bukti:
  `backend/routers/payments.py:49-53` (dedupe hanya bila ada kunci).

**X02 — kunci sama ×10.**
- **Hasil:** 1 baris, paid Rp300 rb. Kompensasi `DuplicateKeyError` bekerja.
- **Vonis: KONTROL BEKERJA.** Bukti: `payments.py:89-102`, `server.py:232-234`.

**X03 — header `Idempotency-Key` ×5.**
- **Hasil:** 5 pembayaran.
- **Vonis: TERBUKTI.** Header standar diabaikan.

**X04 — lingkup kunci** (R4-05)
- **Aksi:** kunci K dipakai untuk booking A (Rp500 rb), lalu untuk booking B (Rp700 rb), lalu A lagi dengan
  Rp900 rb.
- **Hasil:**
  - permintaan untuk B dijawab **HTTP 200 dengan dokumen pembayaran milik A**, dan B tetap "belum bayar";
  - retry A dengan nominal berbeda dijawab nominal lama tanpa peringatan.
- **Vonis: TERBUKTI.** Bukti: `payments.py:50-53` (cari kunci global, tidak membandingkan `booking_id`/nominal).

**X06 — overpay paralel:** 10× Rp300 rb pada total Rp1 jt.
- **Hasil:** Σ ≤ total.
- **Vonis: KONTROL BEKERJA** (`payments.py:58-69`, `$expr` atomik).

**X07 dan X07b — counter dan kwitansi** (R4-08)
- X07: 10 permintaan kwitansi untuk satu pembayaran → satu nomor tersimpan (CAS `invoices.py:366` bekerja).
  Pada scope baru, salah satu putaran menghasilkan **2 dokumen counter ber-id sama** (seq 9 dan 1). Counter
  naik 10 untuk 1 nomor, jadi nomor bolong.
- X07b: `services.counters.next_seq` dipanggil 20× paralel × 30 scope baru → **10/30 scope punya dokumen counter
  ganda dan nilai urut kembar** (contoh: nilai `[1,1,2,…,19]`). 10 kwitansi paralel pada scope baru → **2 nomor
  KWX kembar**.
- **Vonis: TERBUKTI.** Bukti: `backend/services/counters.py:18-26` (`upsert=True` tanpa indeks unik `counters.id`,
  lihat daftar indeks `server.py:213-307`).

**X08 — POST /invoices ×10 untuk satu booking.**
- **Hasil:** 1 dibuat, 9 dijawab 409.
- **Vonis: KONTROL BEKERJA** (`invoices.py:102-129`).

**X09 — invoice DP pada scope counter baru, 10 booking paralel × 3.**
- **Hasil:** tidak ada nomor kembar.
- **Vonis: TERBANTAH untuk jalur ini.** Await sebelum `generate` memencarkan waktu. Balapan counter yang sama
  terbukti di X07/X07b.

**X10 dan X10b — nilai `start` non-atomik** (R4-08)
- Aturan `invoice_settlement` diberi `start=700`, lalu 8 invoice paralel × 3 percobaan → **3 nomor
  `PL0-2026-0700` kembar dalam 1/3 percobaan**. Pada putaran lain 0/1 percobaan.
- Pemanggilan langsung `numbering.generate` ×12 → **5 kembar** (`PLX-2026-0900` ×4), konsisten di setiap
  putaran.
- **Vonis: TERBUKTI.** Bukti: `backend/services/numbering.py:207-212` (`if n < start: set seq=start`) dan
  `:214-219` (cek "sudah dipakai" sebelum insert, sehingga tidak melindungi permintaan yang bersamaan).

**X11 — kode booking (20 paralel) dan nomor penawaran (10 paralel) pada counter yang sudah ada.**
- **Hasil:** tidak ada yang kembar.
- **Vonis: KONTROL BEKERJA**, selama dokumen counter sudah ada.

**X12 — sub-charter** (R4-06)
- confirm ×5 → 5 expense `sewa_mitra`.
- settle ×5 → 5 `partner_settlements` (Rp12,5 jt untuk biaya Rp2,5 jt).
- confirm ∥ cancel → keduanya 200, status akhir `confirmed` dengan 1 expense. Pembatalan yang dilaporkan
  sukses hilang.
- **Vonis: TERBUKTI.** Bukti: `backend/routers/subcharters.py:178-196` (confirm), `:199-223` (settle),
  `:240-256` (cancel); semuanya `update_one({"id"})` tanpa syarat status. Juga
  `backend/services/subcharter.py:89-108`.

**X13 — pencairan fee** (R4-32)
- Ajukan ×10 @Rp50 rb dengan saldo Rp150 rb → 3 diterima (kunci per sopir bekerja).
- Bayar ×5 → 1 sukses, **5 aset bukti transfer** tersimpan.
- **Vonis: SEBAGIAN.** Bukti: `backend/routers/driver_fees.py:131-142` (unggah dan daftar aset) terjadi sebelum
  CAS `:149-152`.

**X14 — payroll** (R4-07)
- generate ×5 → **5 payout periode 2027-03**.
- approve ×5 pada satu payout → 1 expense (CAS bekerja).
- Setiap payout ganda bisa disetujui sendiri, hasilnya 5 expense **Rp15 jt untuk gaji Rp3 jt**.
- **Vonis: TERBUKTI.** Bukti: `backend/routers/payroll.py:79-91`.

**X15 — sopir dobel** (R4-09)
- Create booking paralel dengan `driver_id` sama dan armada berbeda → 3/3 tersimpan.
- Dispatch paralel → pada putaran terakhir 5/5 pasangan sama-sama 200 (putaran lain 1/5).
- Sekuensial ditolak 400.
- **Vonis: TERBUKTI.** Bukti: `backend/routers/bookings.py:195-200` (cek sopir di luar kunci), `:239-248` (kunci
  armada saja); `backend/routers/dispatch.py:199-216` (cek sopir di bawah `vehicle_lock`).

**X16 — konversi penawaran** (R4-10)
- 4 armada berbeda → **4 booking untuk 1 penawaran**.
- Armada sama → 1 booking.
- **Vonis: TERBUKTI.** Bukti: `backend/routers/quotations.py:263-265` (cek), `:311-325` (insert di kunci armada),
  `:326-328` (tanda `converted` tanpa CAS).

**X17 — approve ×4 (armada berbeda) ∥ reject.**
- **Hasil:** satu pemenang.
- **Vonis: KONTROL BEKERJA** (`booking_lifecycle.py:103-105`, `:132-137`).

**X18 — batal ×5 dengan refund dan denda.**
- **Hasil:** 1 refund, 1 invoice denda.
- **Vonis: KONTROL BEKERJA** (`bookings.py:562-571`).

**X19 — checkout ×5.**
- **Hasil:** 1 fee, 1 akrual.
- **Vonis: KONTROL BEKERJA** (`server.py:324-328`, `services/trips.py:284-290`).

**X20 — bayar ∥ batal admin** (R4-01)
- **Aksi:** 8 percobaan `gather(POST /payments Rp600 rb, POST /cancel denda 0 refund 0)`.
- **Hasil:** **2–4 dari 8** berakhir `cancelled` dengan paid Rp600 rb tanpa refund/denda.
- **Vonis: TERBUKTI.** Bukti: `backend/routers/bookings.py:536-544` (validasi dari `paid` snapshot),
  `:562-563` (CAS tanpa `paid_amount`). Pola yang sama ada di `reject_booking`
  (`backend/routers/booking_lifecycle.py:125-135`), dibuktikan dari kode, tidak dieksekusi.

**X21 dan X21b — penyapu hold ∥ DP penuh**, dengan PauseDB di dua jendela.
- **Hasil:** booking akhir `confirmed`, tidak dibatalkan.
- **Vonis: TERBANTAH.** CAS `status: hold` (`notifications.py:262-264`) gagal karena promosi
  (`payments.py:137-141`). Bila penyapu berjalan setelah `$inc`, ia membaca paid yang sudah naik
  (`notifications.py:245-247`).

**X22 — pembayaran ∥ trip selesai** (R4-03, PauseDB)
- **Hasil:** setelah balapan, `paid_amount`=0 padahal Σ=Rp600 rb. Pembayaran Rp1 jt berikutnya diterima,
  sehingga **Σ Rp1,6 jt > total Rp1 jt**, berstatus "lunas".
- **Vonis: TERBUKTI.** Bukti: `backend/services/trips.py:232-237` → `backend/services/finance.py:41-52` (menimpa
  paid dari Σ yang tertinggal). Komentar `payments.py:103-106` sudah mengakui risikonya untuk jalur pembayaran,
  tetapi tidak untuk jalur trip.

**X23 — bukti transfer ganda** (R4-04)
- Fase dingin (folder bukti belum ada): dua unggahan bersamaan menghasilkan **folder "Bukti Pembayaran" ganda**
  (putaran terakhir) atau **satu unggahan HTTP 500** (putaran sebelumnya).
- Fase hangat: 2 bukti pending → keduanya diverifikasi → **2 pembayaran, Rp1,35 jt untuk satu transfer
  Rp675 rb**.
- **Vonis: TERBUKTI.** Bukti: `backend/routers/booking_public.py:255-279` (tanpa cek bukti pending),
  `backend/services/booking_public.py:399-449`, `backend/routers/booking_admin.py:104`
  (`idempotency_key=f"proof:{proof_id}"`), `backend/services/booking_public.py:388-396` dan
  `backend/services/media_lib.py:191-207` (folder cari-lalu-buat).

**X24 — armada dan jam sama lewat tiga kanal bersamaan** (manual, rombongan, publik).
- **Hasil:** 1 reservasi aktif.
- **Vonis: KONTROL BEKERJA.**

**X25 — hapus pelanggan ∥ buat booking.**
- **Hasil:** booking merujuk pelanggan yang sudah dihapus.
- **Vonis: TERBUKTI** (R4-29). Bukti: `backend/routers/customers.py:159-170`.

### 4.2 Retry dan redelivery

**W01 — webhook OpenWA** (R4-18)
- Berurutan 2× → 1 pesan (kontrol bekerja).
- Bersamaan 5× (id sama) → **5 pesan masuk, 5 lead**, 1–4 percakapan, 1–4 auto-reply. Angka percakapan dan
  balasan berubah antarputaran.
- **Vonis: TERBUKTI.** Bukti: `backend/services/whatsapp.py:553-555` (cek id pesan), `:362-386` (percakapan
  cari-lalu-buat), `:576-612` (lead), `:638` (insert pesan di akhir).
- Semantik retry OpenWA belum diverifikasi.
- Meta mengulang hingga 36 jam (Graph webhooks) atau hingga 7 hari (WhatsApp Cloud API, lihat §7). Jadi
  redelivery memang terjadi.

**W02 — simulate-inbound 3 pesan.**
- **Hasil:** 3 pesan tersimpan, **0 event `wa.inbound` baru** (warning E11000 dedupe_key null).
- **Vonis: TERBUKTI (E-19 di snapshot).**

**W03 — Lead Ads `leadgen_id` sama, 5× bersamaan ditambah 1× ulang.**
- **Hasil:** 1 platform lead, 1 lead CRM.
- **Vonis: KONTROL BEKERJA** (`backend/services/lead_ads.py:35-36`, `:155-159`).

**W04 — submit publik** (R4-19)
- Kunci sama ×10 → 1 booking, tetapi **9 respons 400 "Unit ini baru saja dipesan orang lain"**.
- Form permintaan tanpa kunci ×5 → 5 booking pending (pelanggan tetap 1).
- **Vonis: SEBAGIAN.** Bukti: `backend/services/booking_public.py:121-125` (cek kunci di luar kunci armada),
  `:242-248` (`assert_free` menolak booking milik pemesan sendiri sebelum `DuplicateKeyError` sempat terjadi,
  `:253-259`).

**W05 — retry setelah "timeout".**
- Kunci sama → 1 pembayaran.
- Kunci baru (dialog dibuka lagi, `frontend/src/components/app/PaymentDialog.jsx:38-39`) → 2 pembayaran,
  Rp1,8 jt untuk satu transfer Rp900 rb.
- **Vonis: SEBAGIAN** (R4-05).

### 4.3 Gagal di tengah alur (monkeypatch satu fungsi melempar error)

**F01 — rombongan 3 unit, crash setelah anak ke-2** (R4-15)
- **Hasil:** HTTP 500, 2 anak `confirmed` dengan `group_size=3`, audit 0. Retry dijawab 400 "Unit #1 … bentrok
  booking aktif".
- Bukti: `backend/routers/bookings.py:323-355`.

**F02 — batal dengan denda Rp300 rb dan refund Rp500 rb, crash sebelum invoice denda** (R4-11)
- **Hasil:** HTTP 500; status `cancelled`, refund tercatat, paid Rp300 rb, **invoice denda 0**.
- Trip tetap `standby` dan armada/sopir tidak dilepas.
- Event `booking.cancelled` 0.
- Retry cancel dijawab 200 tanpa melengkapi langkah yang hilang.
- Bukti: `backend/services/booking_cancel.py:17-83` (berurutan); `backend/routers/bookings.py:524-525` (retry
  keluar awal), `:571-575` (pelepasan dan audit setelah pembukuan).

**F03 — bayar pencairan, crash setelah CAS** (R4-16)
- **Hasil:** status `paid`, akrual fee **Rp100 rb tetap "belum lunas"**, audit 0, retry 400. `backfill()` (saat
  restart) tidak memperbaiki.
- Bukti: `backend/routers/driver_fees.py:149-156`; `backend/services/driver_fee_ledger.py:76` (backfill hanya
  sopir dengan entri tanpa `expensed_by`).

**F04 — checkout, crash setelah trip `completed`** (R4-12)
- **Hasil:** booking `ongoing`, fee 0. Retry checkout 200 tanpa efek. "Selesaikan booking" oleh ops menutup
  booking, tetapi **fee tetap 0, sehingga upah Rp250 rb hilang**.
- Bukti: `backend/services/trips.py:198-199` (keluar awal), `:221` (CAS), `:229` (langkah yang gagal),
  `:268-290` (fee); `backend/routers/booking_lifecycle.py:167-169` (ops hanya mencari trip non-completed).

**F05 — approve payroll, crash setelah CAS** (R4-13)
- **Hasil:** `approved` tanpa expense, retry 400, bayar 200 → payout `paid` Rp2 jt dengan **0 expense**.
- Bukti: `backend/routers/payroll.py:158-162`.

**F06 — catat DP pada booking hold, crash setelah insert** (R4-14)
- **Hasil:** paid Rp600 rb tetapi booking tetap `hold`. Audit 0, event 0. Penyapu melewatinya selamanya.
- Bukti: `backend/routers/payments.py:111-147`; `backend/services/notifications.py:246-247`.

**F07 — Lead Ads, crash saat membuat lead CRM** (R4-17)
- **Hasil:** retry dijawab "duplicate", lead CRM 0.
- Bukti: `backend/services/lead_ads.py:155-159` (penanda) sebelum `:166-178` (efek).

**F08 — submit publik, crash setelah insert.**
- **Hasil:** retry dengan kunci sama mengembalikan `duplicate=true` dan booking tetap 1. Event
  `booking.requested` 0, jadi notifikasi ops/WA hilang.
- **Vonis: SEBAGIAN** (`backend/services/booking_public.py:265-276`).

### 4.4 Scheduler dan penyapu berjalan bersamaan

**S01 — `scan` ×2 ditambah `POST /notifications/scan` bersamaan**
- **Hasil:** 1 dari 3 berhenti dengan `DuplicateKeyError`. Notifikasi dan event tidak ganda. Hold dibatalkan
  sekali. Hold yang sudah dibayar Rp100 rb ikut dibatalkan tanpa refund (E-05).
- **Vonis: SEBAGIAN** (R4-20/R4-02). Bukti: `backend/services/notifications.py:36-47` (cari-lalu-insert,
  exception keluar dari scan); `backend/server.py:357-364` (loop menangkap exception, sehingga sisa langkah
  scan itu terlewat sampai 120 dtk berikutnya).

**S02 — `retry_failed` ×2.**
- **Hasil:** setiap pesan dikirim ulang sekali.
- **Vonis: KONTROL BEKERJA** (`backend/services/whatsapp.py:503-506`).

**S03 — outbox konversi `dispatch_pending` ×2** dengan pengirim palsu
- **Hasil:** **167 dari 167 event terkirim 2×**.
- **Vonis: TERBUKTI.** Bukti: `backend/services/conversions.py:309-340` dan `:354-363` (tanpa klaim
  pending→sending).
- Konteks penyedia: Meta men-dedupe pasangan browser/server berdasarkan `event_id` dalam 48 jam. Dokumentasinya
  menyatakan dua event server beruntun yang identik (jalur fbp/external_id) *tidak* dibuang. Pemicu di produksi:
  tombol dispatch manual (`backend/routers/marketing.py:220`) bersamaan dengan loop.

**S04 — kampanye terjadwal: `process_scheduled` ×2 ditambah tombol "Kirim"**
- **Hasil:** **22 kiriman untuk 11 pelanggan** (tombol dijawab 400 karena status `sending`).
- **Vonis: TERBUKTI (E-37).** Bukti: `backend/services/campaigns.py:25-30`, `:63-72`.

### 4.5 Nilai batas

**B01 — nomor invoice (jam disimulasikan).**
- 31 Des 23:30 WIB → `INV-2026-0005`.
- **1 Jan 00:30 WIB → `INV-2026-0006`**.
- 1 Jan 07:30 WIB → `INV-2027-0001`.
- **Vonis: TERBUKTI** (R4-21, `backend/services/numbering.py:96-105`, `:197`).

**B02 — laba-rugi.**
- Pembayaran 30 Nov 23:30 WIB (Rp1 jt) dan **1 Des 00:30 WIB (Rp2 jt)** → November +Rp3 jt, Desember +Rp0.
- **Vonis: TERBUKTI** (`backend/services/finance.py:85`).

**B03 — payroll.**
- Trip selesai 1 Mei 00:30 WIB → dihitung di payroll **April** (komisi Rp50 rb), Mei 0.
- Periode `2027-02-30` diterima 200.
- **Vonis: TERBUKTI** (`backend/services/payroll.py:55-61`; `backend/schemas.py:777-781`;
  `backend/routers/payroll.py:74`).

**B04 — nilai ekstrem**
- Pembayaran 0, negatif, 1e30, NaN, dan Inf → 422; 0,4 → 400.
- Harga 9e15, 1e19, dan 1e300 → 422 (batas Rp10 M).
- Add-on negatif → 422.
- Penawaran bersih negatif → 400.
- **Odometer 5 → 9.000.000 diterima**: jarak 8.999.995 km, odometer armada menjadi 9.000.000.
- **Vonis: SEBAGIAN** (R4-22). Bukti: `backend/services/trips.py:202-219`, `backend/routers/driver.py:120`,
  `backend/schemas.py:159-160`.

**B05 — pembulatan DP dan batas.**
- Total Rp1.105.000, DP Rp332.000. Bayar DP−1 → tetap hold. +1 → confirmed.
- Invoice melebihi sisa → 400. Kelebihan 1 rupiah → 400.
- **Vonis: KONTROL BEKERJA.**

**B06 — telepon.**
- `+62 812…`, `62812…`, spasi tepi, dan tanda hubung unicode → dikenali (409).
- **`0062 …` (→ `+6206281…`), `+62 0812…` (→ `+62081…`), dan digit lebar-penuh (→ normalisasi kosong)** →
  menjadi pelanggan baru.
- 5 pembuatan paralel nomor sama → 1 pelanggan (kontrol bekerja).
- **Vonis: TERBUKTI** (R4-23, `backend/services/identity.py:20-33`).

### 4.6 Rantai pembalikan

**R01 — hold kedaluwarsa setelah bayar Rp250 rb.**
- **Hasil:** `cancelled`, paid Rp250 rb, audit 0, tidak ada di piutang, bayar lanjutan 400.
- **Vonis: TERBUKTI** (R4-02, `backend/services/notifications.py:238-286`).

**R02 — pelanggan membatalkan sendiri setelah bukti Rp200 rb diverifikasi** (DP belum penuh, jadi masih hold).
- **Hasil:** batal 200, paid Rp200 rb tanpa refund.
- **Vonis: TERBUKTI** (R4-02, `backend/services/booking_public.py:452-474`).

**R03 — batal admin saat trip `on_trip`.**
- **Hasil:** trip `cancelled`, armada `available`, checkout sopir 400 "Trip sudah dibatalkan", fee 0.
- **Vonis: TERBUKTI** (R4-24, `backend/routers/bookings.py:522-525`, `backend/services/trips.py:476-493`).

**R04 — batalkan booking selesai; void invoice lunas.**
- **Hasil:** keduanya 400.
- **Vonis: KONTROL BEKERJA** (`bookings.py:522-523`, `invoices.py:32-33`).

**R05 — void, invoice baru, buka ulang.**
- **Hasil:** dua invoice `paid` (Rp1 jt + Rp600 rb) untuk uang Rp1 jt.
- **Vonis: TERBUKTI** (R4-25, `backend/routers/invoices.py:285-289`).

**R06 — refund lalu Selaraskan.**
- **Hasil:** invoice DP `paid` → (batal) `paid` → (Selaraskan) **`sent`**. "Kirim invoice WA" untuk booking batal
  dijawab 200 dengan status `sent` (WA mock terkirim).
- **Vonis: TERBUKTI** (R4-26). Bukti: `backend/services/finance_automation.py:144-149`, `:193-212`;
  `backend/routers/invoices.py:257-269`; `backend/services/booking_cancel.py:24-27`.

**R07 — hapus master**
- Pelanggan dan armada ber-booking → 400 (kontrol bekerja).
- Sopir dengan saldo Rp70 rb dan pengajuan Rp50 rb → **200**. Saldo tampil "(sopir terhapus)" dan 1 trip
  merujuk sopir yang hilang.
- **Vonis: TERBUKTI** (R4-27, `backend/routers/drivers.py:168-187`).

**R08 — jadwal ulang 1 → 4 hari (harga otomatis) setelah DP.**
- **Hasil:** total Rp1,95 jt → Rp8,4 jt, `trips.revenue` tetap Rp1,95 jt. Jadwal ulang yang menurunkan harga di
  bawah terbayar → 400 (kontrol bekerja).
- **Vonis: TERBUKTI** (R4-28, `backend/routers/dispatch.py:255`, `backend/routers/bookings.py:659-663`).

### 4.7 Impor dan ekspor

**I01 — impor konten** (skrip `scripts/import_content.py` dipanggil in-process)
- Satu foto dihapus dari salinan konten → `SystemExit` dengan data parsial (tanpa rollback). Impor ulang
  berurutan melanjutkan dengan benar (idempoten).
- Dua impor bersamaan → **13–15 foto ganda** (`import_key` sama).
- **Vonis: TERBUKTI, Rendah** (R4-31, `scripts/import_content.py:229-257`, cari-lalu-insert).

**I02 — ekspor kalender Excel**
- Nama `=HYPERLINK("http://contoh.invalid","klik")` tersimpan sebagai **rumus** (`data_type='f'`).
- Unicode (`Śiti Ñúñez 😀 خالد`) bolak-balik utuh.
- **Vonis: TERBUKTI** (R4-30, `backend/services/calendar_export.py:90`). Area keamanan, diteruskan ke R3.

**I03 — aksi massal konten dengan 1 id palsu.**
- **Hasil:** 2 berhasil, 1 dilaporkan gagal per item.
- **Vonis: KONTROL BEKERJA.**
- Round-trip impor-ekspor data keuangan: **tidak ada** fitur impor data transaksi, jadi tidak diuji.

---

## 5. Akar masalah: teknis → desain → proses

| Kluster | Mode | Teknis | Desain | Proses |
|---|---|---|---|---|
| **A. Uang ditulis banyak jalur tanpa invarian di titik tulis** | R4-01, 02, 03, 04, 05 | `paid_amount` disimpan & ditulis 3 cara (`$inc`, recompute, kompensasi); filter tulis batal/penyapu tidak memuat uang; kunci idempoten global & tanpa sidik | Tidak ada buku besar pembayaran sebagai SSOT dengan aturan "batal hanya bila uang sudah punya nasib"; keputusan K-01 belum diambil (AM-6) | Uji hanya jalur bahagia & paralel identik; klaim "anti klik ganda" tidak menguji kunci baru/header |
| **B. Transisi status cek-lalu-tulis** | R4-06, 07, 09, 10, 20 | `find_one` lalu `update_one({"id"})`; kunci menurut dimensi yang salah (armada, bukan sopir/penawaran/periode) | 33/45 field status ber-penulis banyak (inventaris); tidak ada pola tunggal "transisi = CAS + efek idempoten" (AM-2) | Guardrail INV-RACE hanya memeriksa sebagian jalur (`scripts/guardrails/verify_reservation_locks.py:9-12`) |
| **C. Keunikan dijaga kode, bukan DB** | R4-08, 18, 29, 31, (04) | Upsert/insert tanpa indeks unik (`counters.id`, `messages.wa_message_id`, folder, `import_key`, bukti per booking) | AM-1; penomoran dokumen legal tanpa batasan unik di DB | INV-8 hanya pasca-kejadian & di luar gate |
| **D. Multi-langkah tanpa transaksi/kompensasi & retry semu** | R4-11 … 17, 19 | Efek berurutan; retry keluar awal karena langkah PERTAMA sudah terjadi (status/penanda dedupe ditulis lebih dulu) | Mongo standalone (tanpa transaksi, `deploy/`), tanpa pola saga/outbox; idempotensi = "kembalikan yang lama" bukan "lanjutkan sampai selesai" (AM-3) | Deploy `update.sh` memutus permintaan berjalan; tak ada uji injeksi kegagalan |
| **E. Waktu bisnis & validasi tepi** | R4-21, 22, 23 | Potongan string UTC; `str` untuk tanggal; odometer tanpa batas relatif; normalisasi tanpa NFKC | AM-5, AM-7 | — |
| **F. Pembalikan tidak dimodelkan** | R4-24 … 28 | Batal boleh saat trip berjalan; void→draft bebas; sinkron menurunkan `paid`; hapus keras; salinan revenue | Tidak ada model reversal (jurnal pembalik) & kebijakan snapshot vs cache (AM-6, AM-8) | Keputusan K-01/K-05/K-10 tertunda |
| **G. Deteksi tidak mengikuti kerusakan** | semua | Pemeriksa hanya INV-1..26 di data seed; INV-26 berisik (13 positif palsu trip `standby`) | AM-10 | Pemeriksa tidak dijadwalkan; tak ada alarm |

---

## 6. Kontrol yang ternyata bekerja (dipertahankan)

**Uang dan dokumen**
- Guard overpay atomik `$expr` (X06, B05).
- Kunci idempoten pembayaran yang sama ditambah kompensasi `DuplicateKeyError` (X02, W05).
- Mutex dan 409 invoice per booking (X08).
- CAS satu nomor kwitansi per pembayaran (X07).
- Approve/pay payroll CAS (X14, F05 retry).
- Batal ber-CAS: refund dan denda sekali (X18).
- Penjaga status: booking selesai tidak bisa dibatalkan, invoice lunas tidak bisa di-void (R04).
- Validasi nominal ekstrem dan batas Rp10 M (B04).

**Reservasi dan operasional**
- `vehicle_lock` di semua kanal reservasi (X24, X16 armada sama, X11).
- Indeks unik fee per trip (X19).
- CAS approve/reject permintaan publik (X17).
- Mutex saldo pencairan dan CAS bayar/tolak (X13).

**Webhook dan scheduler**
- Unik `leadgen_id` Lead Ads (W03).
- Unik `public_idempotency_key`, sehingga retry submit publik setelah crash aman (F08).
- Dedupe WA berurutan (W01).
- Dedupe `dedupe_key` event dan notifikasi (S01).
- CAS kirim-ulang WA (S02).
- Penyapu hold tidak membatalkan booking yang DP-nya masuk bersamaan (X21, X21b).

**Lain-lain**
- Unik parsial `phone_normalized` untuk format umum dan paralel (B06).
- Penjaga hapus pelanggan/armada ber-booking (R07).
- Laporan gagal per item pada aksi massal konten (I03).
- Impor konten berurutan idempoten (I01).

---

## 7. Kontrol ideal & perbaikan konkret

Status URL:
- **[v]** = isinya diverifikasi saat audit lewat pengambilan halaman;
- **[s]** = diringkas dari hasil pencarian;
- **[bv]** = URL belum diverifikasi.

### 7.1 Fondasi (berlaku untuk banyak mode)

1. **Aktifkan transaksi (K-13).**
   - Transaksi multi-dokumen dan *retryable writes* hanya tersedia di replica set atau sharded cluster, dan
     "Not supported on standalone instances".
     [v] https://www.mongodb.com/docs/manual/core/transactions/ ,
     [v] https://www.mongodb.com/docs/manual/core/retryable-writes/ ,
     [bv] https://www.mongodb.com/docs/manual/tutorial/convert-standalone-to-replica-set/
   - Replica set 1 node di `mongo:7` (`--replSet rs0` + `rs.initiate()`) cukup.
   - Bungkus F01, F02, F04, F05, F06, X22, R4-01 dalam `async with await client.start_session() as s:
     async with s.start_transaction():`.
2. **Indeks unik sebagai sumber keunikan.** Dokumentasi MongoDB: "To avoid multiple upserts, ensure that the
   filter field(s) are uniquely indexed" — [v]
   https://www.mongodb.com/docs/manual/reference/method/db.collection.findOneAndUpdate/ ; indeks parsial [bv]
   https://www.mongodb.com/docs/manual/core/index-partial/
   - Wajib:
     - `counters.id`;
     - `invoices.number`;
     - `payments.receipt_no` (parsial string);
     - `quotations.number`, `subcharters.code`, `bookings.code`;
     - `messages.wa_message_id` (parsial string, `direction=in`);
     - `bookings.quotation_id` (parsial);
     - `expenses.subcharter_id` (parsial, `category=sewa_mitra`);
     - `partner_settlements.subcharter_id`;
     - `driver_payouts (driver_id, period_start, period_end)`;
     - `payment_proofs` unik parsial `(booking_id)` dengan `status=pending`;
     - `media_folders (parent_id, name)`;
     - `media_assets.import_key` (parsial).
   - Sebelum membuat indeks, cari dan bereskan duplikat yang sudah ada (jangan menomori ulang dokumen legal yang
     sudah terbit, K-06).
   - Satu `try` per indeks, ditambah health check (E-25).
3. **Transisi = CAS ditambah efek idempoten.** Pola optimistic concurrency, [bv]
   https://martinfowler.com/eaaCatalog/optimisticOfflineLock.html : `find_one_and_update({"id", "status": from,
   ...syarat uang/versi}, {"$set": {"status": to}, "$inc": {"version": 1}})`. Bila gagal → 409, lalu efek hanya
   dijalankan oleh pemenang.
4. **Saga/outbox untuk alur multi-langkah bila transaksi belum tersedia.**
   - Outbox: pesan disimpan dalam transaksi yang sama dengan data bisnis, relay bisa mengirim lebih dari sekali,
     sehingga konsumen harus idempoten. [v] https://microservices.io/patterns/data/transactional-outbox.html ;
     saga [bv] https://microservices.io/patterns/data/saga.html
   - Penerapan: dokumen "niat" (`cancellations`, `checkouts`, `group_creations`) dengan flag langkah. Retry
     **melanjutkan** langkah yang belum selesai, tidak keluar awal.

### 7.2 Per mode (perbaikan konkret)

**R4-04 bukti ganda**
- Tolak unggah bila ada bukti `pending`. Simpan `sha256` berkas dan tolak hash yang sama per booking.
- Di antrean verifikasi, tampilkan "kemungkinan duplikat" (nominal dan waktu berdekatan).
- Kunci idempoten verifikasi memakai referensi transfer bank bila ada.

**R4-02 dan R4-01 batal dengan uang**
- `notifications.py:262-264` dan `booking_public.py:460-464` diberi filter tambahan `"paid_amount": {"$lte": 0}`.
  Bila gagal, buat tugas ops "hold hangus dengan uang" (K-01).
- `cancel_booking`: filter CAS memuat `paid_amount` snapshot; bila berbeda → 409 "pembayaran baru masuk, muat
  ulang".
- Hal yang sama berlaku untuk `reject_booking`.

**R4-03 recompute** — hapus `recompute_booking_payment` dari `finalize_trip_completion`
(`services/trips.py:237`) dan dari `complete_booking`. Derivasi `payment_status` cukup dari `paid_amount` yang
ada. Alternatif bila K-13 disetujui: recompute di dalam transaksi bersama pembayaran.

**R4-05 idempotensi**
- Terima header `Idempotency-Key`. IETF menyarankan 422 untuk kunci sama dengan payload berbeda dan 409 untuk
  permintaan berkunci sama yang masih diproses ([v]
  https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/ ). Stripe: kunci dibandingkan
  dengan parameter asli dan error bila berbeda, kunci dihapus setelah ≥24 jam ([v]
  https://docs.stripe.com/api/idempotent_requests ).
- Simpan `(key, user_id, route, sidik payload, respons)`.
- UI: kunci dibuat per niat bayar (disimpan di state formulir sampai sukses), bukan per buka dialog.

**R4-06, 07, 10** — CAS status untuk sub-charter confirm/settle/cancel, `named_lock(f"payout:{driver}")` ditambah
indeks unik periode, dan CAS `accepted→converting` untuk konversi penawaran.

**R4-08 penomoran**
- `next_seq` dijalankan di atas indeks unik `counters.id`. Tangani `DuplicateKeyError` pada upsert dengan retry
  sekali; MongoDB mengulang upsert yang bentrok indeks unik secara otomatis pada kondisi tertentu ([bv]
  https://www.mongodb.com/docs/manual/reference/method/db.collection.update/#upsert-with-unique-index ).
- `start` diterapkan saat pembuatan dokumen counter (`update_one({"id"}, {"$setOnInsert": {"seq": start-1}},
  upsert=True)` sebelum `$inc`).
- Nomor yang terpakai tetapi tidak jadi dicatat sebagai `void_numbers` (jejak, bukan bolong).

**R4-09** — `driver_lock` diambil setelah `vehicle_lock` di create, group, dispatch, convert, approve, dan
reschedule.

**R4-11 … 17** — pakai transaksi (pilihan utama), atau:
- `finalize_trip_completion` menjalankan langkah 2–5 secara idempoten walau trip sudah `completed` (fee
  dilindungi indeks unik; booking/armada/sopir di-set idempoten);
- `cancel_booking` melanjutkan `post_cancellation` bila booking `cancelled` tetapi `cancellation_posted_at`
  kosong;
- `approve_payout` membuat expense bila `expense_id` kosong (juga saat retry);
- pembayaran: replay idempoten menjalankan ulang DP-gate dan audit bila belum ada;
- Lead Ads: `platform_leads.status=received → processed`, dedupe hanya pada `processed`, dan penyapu memproses
  `received` lama.

**R4-18 webhook**
- Insert pesan masuk lebih dulu dengan indeks unik `wa_message_id`; `DuplicateKeyError` berarti duplikat, lalu
  efek dijalankan.
- Percakapan memakai upsert dengan unik `(channel, contact_phone_normalized)`.
- Simpan payload mentah. Meta mengulang hingga 36 jam dan meminta server men-dedupe ([v]
  https://developers.facebook.com/docs/graph-api/webhooks/getting-started ). WhatsApp Cloud API: retry dengan
  frekuensi menurun hingga 7 hari dan bisa duplikat ([s]
  https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview ), jadi simpan
  kunci dedupe ≥7 hari.
- Semantik retry OpenWA: belum diverifikasi.

**R4-19** — ulangi pencarian `public_idempotency_key` di dalam `vehicle_lock` sebelum `assert_free`. Tambahkan
kunci idempoten di form permintaan (`/api/public/booking`).

**R4-20 scheduler**
- `_upsert` → `update_one({"dedupe_key"}, {"$setOnInsert": doc}, upsert=True)`, tanpa exception.
- Lease leader: `named_lock("scheduler", lease 110 dtk)` di awal loop dan di endpoint manual.
- Outbox dan kampanye: klaim `find_one_and_update(status=pending → sending, claimed_at)` ditambah reaper.
- Konversi: kirim `event_id` stabil. Meta men-dedupe `event_id`+`event_name` browser↔server dalam 48 jam, tetapi
  dua event server identik beruntun tidak dibuang menurut halaman yang sama ([v]
  https://developers.facebook.com/docs/marketing-api/conversions-api/deduplicate-pixel-and-server-events/ ).
  Google Ads memakai `order_id` ([bv]
  https://developers.google.com/google-ads/api/docs/conversions/upload-clicks ).

**R4-21** — `business_period(dt)` dengan `BUSINESS_TZ` (`backend/services/geo.py`) dipakai di
`numbering._period`, `finance.profit_loss`, `finance_automation`, dan `payroll._in_period`. Simpan
`business_date` saat tulis. Nomor lama tidak diubah (K-06).

**R4-22** — `period_start/end: date` di Pydantic. Odometer awal ≥ odometer armada, akhir ≤ awal + batas (mis.
3× `est_distance_km` + 500), di luar batas perlu persetujuan.

**R4-23** — `unicodedata.normalize("NFKC")`, buang awalan `00` → `+`, dan `+62 0…` → `+62…`. Hasil kosong ditolak
untuk WA.

**R4-24 … 28 pembalikan**
- Larang batal saat trip `on_trip` (atau buat alur "selesai lebih awal" yang menutup trip dan fee).
- `void→draft` ditolak bila rentang tertutup invoice lain.
- Sinkron tidak menurunkan `paid` dan melewati booking batal.
- `send-invoice-wa` untuk booking batal hanya invoice `cancellation_fee`.
- Sopir di-soft-delete dan ditolak bila saldo ≠ 0.
- `trips.revenue` diturunkan dari booking.
- Praktik akuntansi: koreksi dengan **entri pembalik** dan void bernomor, bukan menghapus/menimpa ([bv]
  https://www.accountingtools.com/articles/reversing-entry ). Kepatuhan PSAK/UU KUP perlu dikonfirmasi ke
  konsultan.

**R4-30** — escape sel yang diawali `=`, `+`, `-`, `@`, tab, CR, LF, dan varian lebar-penuh. OWASP mencatat
tidak ada satu sanitasi yang cocok untuk semua aplikasi spreadsheet ([v]
https://community.owasp.org/attacks/CSV_Injection ). Di openpyxl, set `cell.data_type = "s"` atau beri awalan
`'`.

**R4-32** — klaim CAS sebelum unggah. Bukti keuangan disimpan di penyimpanan bersection `finance`, bukan Media
Library (E-04).

### 7.3 Deteksi (proses)

Jadwalkan pemeriksa harian (bukan hanya di gate) yang memeriksa:
1. booking `cancelled` dengan `Σpayments ≠ 0` tanpa refund atau invoice denda yang menutup;
2. bukti/pembayaran kembar (nominal sama ±24 jam per booking);
3. `bookings.quotation_id` ganda;
4. expense/pelunasan per `subcharter_id` > 1 atau Σ pelunasan > cost;
5. payout tumpang-tindih;
6. nomor dokumen kembar lintas `invoices` dan `payments.receipt_no`;
7. `trips.revenue ≠ bookings.total_amount` untuk trip non-batal;
8. trip `completed` dengan booking ≠ `completed` atau tanpa `driver_fee_entries` bila ber-fee;
9. hold dengan `paid ≥ dp`;
10. `group_size ≠` jumlah anak.

Perbaiki juga INV-26 agar trip `standby` dengan armada `available` tidak dianggap pelanggaran.

---

## 8. Deteksi: apa yang tertangkap pemeriksa bawaan

Pemeriksa dijalankan setelah semua kerusakan, di DB yang sama:
- `verify_data_integrity.layer_invariants` (fungsi, daftar pelanggaran ditangkap penuh);
- `verify_schema.run`;
- `finance_automation.reconciliation`;
- `attention.departure_attention` (rentang −2 … +1500 hari);
- `GET /reports/hold-expired`.

**Hasil pemeriksa:**
- `verify_data_integrity` FAIL:
  - INV-2 (1 booking);
  - INV-8 (`invoices.number`, dari X10);
  - INV-24 (1 payout `no-expense`);
  - INV-25 (1 `bk->cust`);
  - INV-26 (13, **semuanya trip `standby` normal**, positif palsu).
- `verify_schema` FAIL 3 (FK pelanggan dan sopir menggantung).
- Rekonsiliasi: 62 dari 66 invoice "tidak cocok" (sebagian besar invoice uji belum dibayar), sehingga sinyalnya
  tenggelam.
- Perlu Perhatian: `driver_conflict` 15, `hold_expired` 1, `no_driver` 126.

| Kerusakan (eksperimen) | Nilai | INV-2 | INV-24/25 / verify_schema | Rekonsiliasi | Perlu Perhatian | Laporan hold | Tertangkap? |
|---|---|---|---|---|---|---|---|
| Batal ∥ bayar, uang tanpa refund (X20) | 3 booking × Rp600 rb | – | – | – | – | – | **Tidak** |
| Batal otomatis/publik dengan uang (S01, R01, R02) | Rp100 rb, Rp250 rb, Rp200 rb | – | – | – | – | 2 tercantum, tanpa penanda uang | **Praktis tidak** |
| Σbayar > total karena recompute (X22) | Σ Rp1,6 jt / total Rp1 jt | **Ya** | – | – | – | – | Ya (bila dijalankan manual) |
| DP ganda dari bukti ganda (X23) | Rp675 rb ekstra | – | – | – | hanya `no_driver` | – | **Tidak** |
| Rombongan setengah jadi (F01) | 2 dari 3 anak | – | – | – | hanya `no_driver` | – | **Tidak** |
| Batal tanpa invoice denda (F02) | Rp300 rb | – | – | – | – | – | **Tidak** |
| Trip selesai, booking ongoing, fee hilang (F04) | Rp250 rb fee | – | – | – | – | – | **Tidak** (setelah ops menutup booking) |
| Hold dengan DP cukup tidak pernah confirmed (F06) | Rp600 rb | – | – | – | **`hold_expired`** | – | Ya (tanpa menyebut uangnya) |
| Dua invoice lunas atas uang sama (R05) | Rp1,6 jt vs Rp1 jt | – | – | – | – | – | **Tidak** |
| Invoice DP hidup lagi (R06) | Rp600 rb | – | – | `belum` | – | – | Sebagian (tanpa konteks batal) |
| `trips.revenue` basi (R08) | Rp1,95 jt vs Rp8,4 jt | – | – | – | – | – | **Tidak** |
| Booking yatim (X25) | 1 | – | **INV-25, verify_schema** | – | – | – | Ya |
| Sopir dobel (X15) | 3 booking | – | – | – | **`driver_conflict`** | – | Ya |
| 4 booking dari 1 penawaran (X16) | 4 × Rp2,5 jt | – | – | – | hanya `no_driver` | – | **Tidak** |
| Payout ganda (X14) | 5 payout, Rp15 jt expense | – | INV-24 lolos | – | – | – | **Tidak** |
| COGS/pelunasan mitra ganda (X12) | 5 + 5, Rp12,5 jt | – | – | – | – | – | **Tidak** |
| Payout dibayar tanpa expense (F05) | Rp2 jt | – | **INV-24** | – | – | – | Ya |
| Sopir dihapus dengan saldo (R07) | Rp70 rb + Rp50 rb | – | **verify_schema** (FK trip); INV-25 tidak memeriksa `trips.driver_id` | – | – | – | Sebagian |

**Kesimpulan deteksi:** dari 18 kelas kerusakan yang diukur, hanya 5 yang tertangkap jelas: INV-2 untuk X22,
INV-25/verify_schema untuk X25, Perlu Perhatian untuk X15 dan F06, serta INV-24 untuk F05. Dua tertangkap
sebagian (R06, R07) dan 11 sama sekali tidak tertangkap. Kerusakan
paling mahal tidak memicu satu pemeriksa pun: uang di booking batal, DP ganda, COGS mitra ganda, payout ganda,
dan konversi ganda. Tidak ada pemeriksa yang dijadwalkan; semuanya manual atau berada di luar gate.

---

## 9. Tidak diuji dan dugaan tersisa

- **E-55 (trip ganda per booking lewat assign paralel beda armada atau check-in tanpa kunci):** tidak diuji,
  tetap dugaan.
- **Takeover kunci basi.** `_LOCK_STALE_SECONDS=20` dan `_release_lock` menghapus berdasarkan `_id` saja, tanpa
  token pemilik (`backend/services/availability.py:28`, `:43-44`, `:52-56`). Bila pemegang kunci lebih lama dari
  20 dtk (DB tersendat), dua pemegang bisa masuk dan pelepasan bisa menghapus kunci milik pihak lain. Ini
  **dugaan**, tidak diuji.
- **Semantik retry sidecar OpenWA:** tidak diketahui. Meta Cloud dan Lead Ads asli tidak diuji karena butuh
  Graph API.
- **Dampak payroll tunjangan/km dari odometer palsu (E-23):** tidak dijalankan.
- **Frekuensi nyata balapan** dengan latensi jaringan dan klik manusia: O pada FMEA adalah taksiran. PauseDB
  hanya membuktikan kemungkinan.

---

## 10. Cara mengulang

```bash
cd <folder-kerja-audit>/nonhappy
# semua modul (≈25 dtk), DB audit_nonhappy di-drop otomatis di akhir:
python -I -B run_all.py
# modul tertentu, simpan DB untuk diperiksa manual:
python -I -B run_all.py exp_money exp_crash --keep
# lalu WAJIB: python -c "import sys; sys.path.insert(0,'.'); import nh_common; nh_common.drop_db()"
```

Isi folder:
- `nh_common.py`: boot, env tanpa jaringan, `PauseDB`.
- `nh_ctx.py`: helper slot waktu, armada/sopir baru, dan pembayaran.
- `exp_money.py` (X01–X25), `exp_retry.py` (W01–W05), `exp_crash.py` (F01–F08), `exp_sched.py` (S01–S04),
  `exp_bound.py` (B01–B06), `exp_reversal.py` (R01–R08), `exp_import.py` (I01–I03), `exp_detect.py` (D01).

Keluaran:
- `out/results.json`: per eksperimen hypothesis, setup, action, observed, verdict, status.
- `out/ids.json`: id kerusakan untuk §8.
- `out/warnings.json`: log WARNING aplikasi.

Catatan reproduksi:
- Eksperimen yang bergantung waktu bervariasi antarputaran: X07, X10, X15, X20, X23-dingin, dan W01. Bandingkan
  rentangnya, bukan angka tunggal.
- Eksperimen PauseDB (X21, X21b, X22) dan monkeypatch (F01–F08, B01–B02) deterministik.
- Seed mencetak kata sandi demo; stdout seed dibuang oleh `nh_common.quiet_seed`.
