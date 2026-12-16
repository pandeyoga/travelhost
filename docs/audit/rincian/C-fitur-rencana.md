# Audit C — Skema data fitur rencana: Booking multi-unit "satu transaksi"

- **Putaran 1, sudut C (fitur rencana).** Snapshot kode baca-saja `src/` @ **9e4bb3d**. Tanggal 2026-12-16.
- **Yang diaudit:** rencana di `FITUR_RENCANA.md` (A1–A6 + keputusan default) dan "prototipe"-nya, yaitu
  implementasi rombongan E20 yang sudah ada (`POST /api/bookings/group`, `GroupBookingDialog.jsx`, badge
  "Grup i/n"), lalu dicocokkan dengan modul yang kelak menjadi sumber datanya (pembayaran, invoice/kwitansi,
  pembatalan/refund, hold/DP + sweeper, status publik bertoken, otomasi WA, dispatch/trip, laporan/BI).
- **Ukuran severity:** dinilai untuk **saat fitur dibangun sungguhan sesuai rencana**, memakai rubrik di
  `BRIEF_UMUM.md`. Temuan yang sudah ada di kode sekarang ditandai *(sudah ada)*.
- **Metode:** baca kode + 2 eksperimen yang bisa diulang atas **fungsi murni/asli** snapshot tanpa MongoDB
  (DB tiruan di memori untuk rekonsiliasi). Skrip & keluaran mentah:
  `<folder-kerja-audit>/prototipe/alokasi_dp.py` (+`.out`) dan
  `<folder-kerja-audit>/prototipe/rekonsiliasi_grup.py` (+`.out`).
  Tidak ada DB yang dibuat/diubah; bytecode dimatikan agar snapshot tidak tersentuh.

---

## Ringkasan untuk pemilik

1. **Ide dasarnya benar**: tetap 1 booking per unit (dispatch, sopir, GPS, fee sopir, anti-bentrok tidak
   berubah) + satu "induk" grup. Bagian operasional rencana aman. Yang berisiko adalah bagian **uang**
   (A3) karena seluruh mesin keuangan sekarang berpikir "per booking".
2. **Bahaya terbesar (Kritis):** rencana "DP grup = 30% × total grup, dibagi PROPORSIONAL ke unit" bertabrakan
   dengan aturan DP yang sudah ada (DP tiap unit dibulatkan ke Rp1.000 dan diperiksa PER UNIT). Contoh nyata:
   5 unit @ Rp1.105.000 → DP per unit Rp332.000 (Σ Rp1.660.000), tetapi DP grup rencana Rp1.658.000;
   dibagi rata tiap unit dapat Rp331.600 < Rp332.000 → **tidak satu pun unit terkonfirmasi**, dan saat batas
   waktu lewat sistem **membatalkan otomatis kelima unit** padahal pelanggan sudah membayar DP yang ditagih.
   Simulasi 20.000 grup: ~99% grup punya ≥1 unit yang gagal dengan pembagian proporsional. Perbaikannya
   sederhana (DP grup = jumlah DP per unit, alokasi "DP dulu") — lihat C-01.
3. **Satu invoice grup** tidak bisa sekadar "ditambahkan": rekonsiliasi & sinkron status invoice membaca
   pembayaran per booking. Eksperimen menunjukkan invoice grup yang sudah lunas **diturunkan lagi ke
   "terkirim"** oleh tombol "Sinkronkan" di menu Rekonsiliasi, lalu bisa ikut ditagih WA "lewat tempo" (C-03).
4. **Tidak ada transaksi database** (Mongo standalone). Membuat grup, mencatat 1 pembayaran yang dipecah ke N
   unit, membatalkan grup, menjadwal ulang semua unit — semuanya bisa berhenti di tengah dan meninggalkan
   grup setengah jadi. Perlu pola "catat niat dulu, lalu selesaikan/ulang" atau mengaktifkan replica set 1 node
   (keputusan K-C8).
5. **Pembatalan sebagian** (1 dari 5 unit batal, DP-nya dipindah ke unit lain) belum punya model data. Dengan
   aturan sekarang ops terpaksa mencatat refund + pembayaran baru yang tidak pernah terjadi di bank → arus
   kas & rekonsiliasi bank kotor (C-06).
6. **Pelanggan akan dibanjiri WA** (per unit: konfirmasi, sopir ditugaskan, H-1, selesai, minta ulasan,
   pembayaran) dan **laporan CRM/iklan menghitung tiap unit sebagai transaksi** (1 rombongan 6 unit = pelanggan
   "Champions"). Perlu lapisan "sadar grup" (C-10, C-11).
7. Ada **bug di kode rombongan sekarang** yang perlu ditutup sebelum dibangun ulang: sopir yang sama bisa
   dipasang di dua unit grup pada jam yang sama, dan cek sopir/perawatan dilakukan di luar kunci (C-09).

**Hitungan severity:** Kritis **1** · Tinggi **7** · Sedang **8** · Rendah **4** (total 20 temuan C-xx),
ditambah 9 hal yang diperiksa dan **tidak** bermasalah (§3).

---

## 1. Peta entitas: sekarang → target

| Entitas | Sekarang @ 9e4bb3d | Peran di fitur | Status di rencana target |
|---|---|---|---|
| `bookings` (anak) | 1 dok per unit; `group_id` (`grp_`+16 hex), `group_size`, `group_index` hanya **ditulis**, tidak pernah dibaca backend (satu-satunya rujukan: `backend/routers/bookings.py:318,349,354,363 @ 9e4bb3d`); tanpa indeks `group_id` | unit operasional (dispatch, sopir, GPS, fee, bentrok) | **Dipakai ulang**, diperluas: indeks `(group_id, group_index)` unik-parsial; `group_size` dibekukan sebagai warisan (bukan sumber) |
| `booking_groups` | tidak ada | induk transaksi: kode GRP, customer, mode harga, kebijakan DP, batas hold bersama, catatan, token publik | **Baru** (MVP). Hanya field identitas/kebijakan; angka & status **diturunkan** dari anak (§4.3) |
| `payments` | per booking (`PaymentCreate.booking_id` wajib); `idempotency_key` unik-parsial (`backend/server.py:229-234`) | alokasi pembayaran grup ke anak | **Dipakai ulang**: 1 baris per alokasi anak + `group_id`, `group_payment_id`; kunci idempoten `gpb:{batch}:{booking}` |
| `group_payment_batches` | tidak ada | "1 transfer pelanggan" = niat + rencana alokasi + kwitansi | **Baru** (MVP untuk alokasi, P1 untuk kwitansi) |
| `invoices` | `booking_id` wajib (`backend/schemas.py:507-508`); semua pembaca kunci per booking | 1 invoice grup berisi baris per unit | **Diperluas** (P1): `scope: booking|group`, `group_id`, `booking_ids[]`; 6 pembaca wajib diubah serentak (C-03) |
| `payment_proofs` | per booking (`backend/services/booking_public.py:399-449`) | bukti transfer DP grup | **Diperluas** (P1): `group_id` |
| `counters` | scope `booking` → BK-0001 | kode GRP | **Dipakai ulang**: scope `booking_group` → GRP-0001 |
| `numbering_rules` / `services/numbering` | registri dokumen keuangan (invoice, DP, pelunasan, kwitansi), reset per periode UTC | nomor invoice/kwitansi grup | Dipakai ulang untuk invoice/kwitansi grup; **bukan** untuk kode GRP (C-19) |
| `events` / `automation_runs` | `ref_type=booking`, dedupe per booking | notifikasi grup | Diperluas: `ref_type=booking_group`, dedupe `…:group:{id}`, peredam per anak (C-10) |
| `trips`, `driver_fee_entries`, `locations` | per booking/trip | tidak berubah | Tidak berubah (lihat §3); kecuali `trips.revenue` basi (C-16) |
| `audit_logs` | grup dicatat `entity_type="booking"`, `entity_id=grp_…` (`backend/routers/bookings.py:354-355`) | jejak grup | `entity_type="booking_group"` (C-20) |
| `quotations` | konversi → 1 booking (`backend/routers/quotations.py:290-305`) | penawaran rombongan | P2: konversi → grup (C-15) |
| `customers` | tidak berubah | pemilik grup | Invarian `child.customer_id == group.customer_id` |

---

## 2. Temuan

Tanda: **[B1]** = konsistensi internal model rombongan/rencana; **[B2]** = kecocokan dengan sistem yang ada.

### C-01 · Kritis · [B1][B2] DP grup "30% × total, dibagi proporsional" membuat unit yang sudah dibayar dibatalkan otomatis

**Bukti**
- DP per unit disimpan saat dibuat, dibulatkan `rounding` (default Rp1.000) memakai `round()` Python
  (half-to-even): `backend/services/pricing.py:211-226 @ 9e4bb3d`, dipanggil per anak di
  `backend/services/booking_flow.py:159-174` dan `backend/routers/bookings.py:332-338`.
- Gerbang DP **per booking**: anak naik `hold → confirmed` hanya bila `paid_amount >= dp_amount` anak itu
  (`backend/routers/payments.py:132-147`).
- Penyapu kedaluwarsa **per booking**: `hold` lewat batas dan `paid < dp_amount` → `cancelled`
  (`backend/services/notifications.py:238-284`).
- Eksperimen `prototipe/alokasi_dp.py` (fungsi asli `dp_amount_for`, `hold_fields`, `money`):
  - 5 unit @ Rp1.105.000: DP anak Rp332.000 (Σ Rp1.660.000); DP grup rencana Rp1.658.000; alokasi
    proporsional Rp331.600/unit → **0 dari 5** lolos gerbang DP.
  - Monte Carlo 20.000 grup (2–30 unit, tarif bawaan, 30% harga nego, add-on): DP grup rencana < Σ DP anak
    pada 84,0% (kurang maks Rp8.000 — angka ini bergantung sebaran harga); bayar DP grup rencana + alokasi
    proporsional → ada unit gagal pada **98,7%**; bahkan bayar tepat Σ DP anak tetapi dibagi proporsional →
    99,0%; dengan alokasi "DP dulu" → **0%**.
  - `money(2.5) = 2`, `money(0.5) = 0` (pembulatan bankir) — alokasi proporsional "polos" per anak membuat
    Σ alokasi ≠ uang masuk pada 61,2% kasus (selisih ±Rp1–2).

**Akibat** (bila dibangun sesuai A3): pelanggan mentransfer DP persis sesuai tagihan grup, tetapi sebagian
atau seluruh unit tetap `hold`; saat batas waktu lewat unit dibatalkan otomatis dan armadanya dilepas untuk
dijual lagi, uang DP tetap tercatat di booking batal tanpa refund/denda (lihat C-02). Tidak ada alarm yang
mendeteksi (`backend/services/attention.py` tidak punya kelas "batal tetapi ada uang"). Ini masuk
"uang salah catat tanpa terdeteksi" + dampak eksternal langsung.

**Perbaikan/desain**
- **DP grup := Σ `dp_amount` anak** (setiap anak tetap dibulatkan seperti sekarang). Tampilkan Σ ini di
  form, invoice DP grup, dan WA. Jangan menghitung ulang 30% × total grup.
- **Alokasi deterministik "DP dulu"**: penuhi kekurangan DP tiap anak `hold` berurutan `group_index`, sisa
  dibagi largest-remainder berbobot **sisa tagihan** tiap anak (bukan total awal), dibatasi sisa tagihan
  (lihat §4.4). Σ alokasi selalu = uang masuk.
- Atau (alternatif setara): pindahkan gerbang DP & penyapu ke **level grup** (Σ paid anak ≥ Σ dp anak →
  semua anak `confirmed` bersama). Keduanya harus konsisten; rekomendasi: alokasi "DP dulu" (tanpa ubah
  gerbang per anak) + penyapu sadar grup.

### C-02 · Tinggi · [B2] *(sudah ada)* Penyapu hold membatalkan booking yang sudah dibayar sebagian tanpa pembukuan

**Bukti:** penyapu hanya men-set `status=cancelled`, melepas promo, membatalkan trip, membuat notifikasi dan
event (`backend/services/notifications.py:238-284`). Ia **tidak** memanggil `post_cancellation`
(`backend/services/booking_cancel.py:18-83`): invoice terbuka tidak di-void, uang parsial tidak di-refund
dan tidak dijadikan denda. Pembatalan manual justru melarang "uang tertahan tanpa dasar"
(`backend/routers/bookings.py:537-545`). Invoice DP yang tetap `sent` ikut antrean WA "lewat tempo"
(`backend/services/notifications.py:180-203`).

**Akibat:** untuk booking tunggal ini terjadi hanya bila DP parsial; untuk grup (C-01, atau 1 bukti transfer
grup yang dicatat ke satu unit — C-07) menjadi **sistemik**: N unit batal, uang tertahan tanpa catatan,
pelanggan terus ditagih invoice DP unit yang sudah dibatalkan sistem.

**Perbaikan:** penyapu memakai satu layanan pembatalan (yang sama dengan admin) dengan kebijakan eksplisit:
`paid > 0` → **jangan batalkan otomatis**, masukkan antrean keputusan ops (refund/denda) + alarm
`attention`; untuk grup, evaluasi per grup dan batalkan semua anak dalam satu operasi (saga, C-04). Tambah
invarian INV-G9 (§4.6).

### C-03 · Tinggi · [B2] Invoice grup bertabrakan dengan seluruh mesin invoice per booking

**Bukti** (semua kunci per `booking_id`):
- Sinkron status setelah pembayaran: hanya invoice ber-`booking_id` anak itu
  (`backend/services/documents.py:321-330`), cakupan = rentang `[paid_before, paid_before+amount]` atas
  `paid_amount` **satu** booking (`backend/services/documents.py:310-318`).
- Rekonsiliasi & tombol Sinkron: Σ pembayaran dikelompokkan per `booking_id`
  (`backend/services/finance_automation.py:38-43,152-213`); `_status_from_paid(amount, 0, 'paid') == 'sent'`
  (`:144-149`) → **menurunkan** invoice lunas.
- Aturan 409 "tagihan terbuka tumpang-tindih": mutex & query per booking
  (`backend/routers/invoices.py:104-117`).
- Void saat batal: `update_many({"booking_id": …})` (`backend/services/booking_cancel.py:24-27`).
- PDF invoice membaca **satu** booking (`backend/services/documents.py:205-235`).
- Eksperimen `prototipe/rekonsiliasi_grup.py` (fungsi asli di atas DB tiruan; 2 anak @ Rp1 jt, satu
  transfer Rp2 jt sudah dialokasikan):
  - Bentuk A (invoice grup tanpa `booking_id`): rekonsiliasi `paid=0, 'belum', diff=-2.000.000`; Sinkron
    mengubah `paid → sent`; sinkron per anak tidak pernah menyentuhnya.
  - Bentuk B (jalan pintas `booking_id` = anak pertama): rekonsiliasi `'sebagian'`, Sinkron `paid →
    partial`; pembayaran anak ke-2 tidak memengaruhi invoice; pembatalan anak pertama akan me-void invoice
    seluruh grup; anak ke-2 masih bisa diterbitkan invoice sendiri → **tagihan ganda** (kelas bug yang dulu
    ditutup aturan 409).

**Akibat:** laporan rekonsiliasi salah, invoice lunas kembali "terkirim" dan bisa memicu WA "lewat tempo"
ke pelanggan yang sudah bayar; tagihan ganda unit vs grup.

**Perbaikan/desain (P1, dalam satu rilis):** `invoices.scope ∈ {booking, group}` + `group_id` +
`booking_ids[]`; cakupan invoice grup dihitung dari Σ `paid_amount` anak; **eksklusivitas level**: selama
grup punya invoice grup terbuka, anak tidak boleh punya invoice non-denda terbuka, dan sebaliknya; kunci
invoice untuk booking ber-`group_id` = `invoice:group:{gid}` (bukan per booking) agar tidak ada balapan
antar-level; ubah 6 pembaca: `sync_invoice_status`, `reconciliation`, `sync_invoice_statuses`,
`_open_unpaid`, `post_cancellation`, `invoice_pdf` (+ caption WA `_invoice_caption`,
`send_booking_invoice_wa`, daftar `has_invoice` di `GET /bookings`). Pembatalan sebagian → **void + terbit
ulang** invoice grup (nomor baru; yang lama tetap tersimpan — perhatikan `DELETE /invoices` mengizinkan
hapus invoice void, `backend/routers/invoices.py:320-327`, itu harus ditutup untuk dokumen bernomor yang
pernah terkirim; terkait A2).

### C-04 · Tinggi · [B1][B2] Tanpa transaksi multi-dokumen, operasi grup bisa berhenti setengah jalan

**Bukti**
- Docstring menjanjikan "Semua-atau-tidak" (`backend/routers/bookings.py:259`), tetapi anak di-insert satu
  per satu dalam loop (`:332-353`); audit dicatat **setelah** loop (`:354-355`). Kegagalan di tengah
  (Mongo restart, `deploy/update.sh` me-restart kontainer, error jaringan) meninggalkan k<n anak dengan
  `group_size=n`, tanpa audit dan tanpa WA. Topologi: `mongo:7` standalone (brief).
- Rencana menambah operasi multi-dokumen lain: 1 pembayaran → N baris `payments` + N `$inc` + N
  promosi DP; batal grup → N pembatalan + void invoice grup; ubah jadwal semua → N reschedule; hangus → N.
- Kunci mutex dianggap basi setelah 20 detik dan bisa direbut (`backend/services/availability.py:28-47`);
  operasi grup 30 unit yang lambat bisa kehilangan eksklusivitas di tengah jalan.

**Akibat:** total grup ≠ Σ anak, sebagian uang teralokasi, sebagian unit batal/terjadwal ulang. Bila
induk menyimpan angka (rencana A2 "total, terbayar"), angka induk langsung salah.

**Perbaikan:** pola saga dengan dokumen niat: (1) tulis `booking_groups{creation_state:"creating"}` /
`group_payment_batches{state:"planned", allocations:[…]}` **sebelum** efek; (2) terapkan efek dengan kunci
idempoten per anak; (3) tandai selesai; (4) penjaga (startup + scheduler) menyelesaikan atau membatalkan
yang macet > X menit. Indeks unik `(group_id, group_index)` mencegah anak ganda saat ulang. Alternatif lebih
bersih: jadikan Mongo **replica set 1 node** agar `session.with_transaction` tersedia (keputusan K-C8).
Kunci grup `group:{gid}` diambil pertama, lalu kunci armada urut, lalu kunci sopir urut; perpanjang/heartbeat
masa basi untuk kunci grup.

### C-05 · Tinggi · [B2] "Terbayar" grup wajib berupa baris `payments` per anak; nilai yang ditulis langsung akan ditimpa

**Bukti:** INV-2 `paid_amount == Σ payments[booking]` (`docs/03_DATA_MODEL.md:158`); penyelesaian trip
memanggil `recompute_booking_payment` yang **menimpa** `paid_amount` dari Σ `payments` per booking
(`backend/services/finance.py:41-52`, dipanggil `backend/services/trips.py:237`); pemeriksa integritas
`scripts/verify_data_integrity.py:111-119`. Rencana A2 menyimpan "terbayar" di `booking_groups`.

**Akibat:** bila alokasi hanya menulis `paid_amount` anak (atau hanya angka di induk), saat trip selesai
paid anak kembali 0 → muncul piutang palsu → pengingat AR WA ke pelanggan yang sudah lunas; angka
"terbayar" induk menyimpang dari Σ anak tanpa ada yang menyelaraskan.

**Perbaikan:** satu pembayaran grup = `group_payment_batches` (niat) + **N baris `payments`** lewat jalur
pembayaran resmi yang direfaktor menjadi layanan (`record_payment(..., notify=False)`), masing-masing
`idempotency_key = gpb:{batch_id}:{booking_id}`, `group_payment_id`, `group_id`, `paid_at` = waktu batch
(sama untuk semua alokasi). "Terbayar grup" **tidak disimpan**, diturunkan = Σ `paid_amount` anak.

### C-06 · Tinggi · [B2] Pembatalan sebagian / pemindahan uang antar-unit tidak punya model

**Bukti:** aturan batal per booking: refund ≤ terbayar dan (terbayar − refund) ≤ denda
(`backend/routers/bookings.py:537-545`); refund hanya **sekali per booking** dan diposting sebagai
`payments` negatif (`backend/services/booking_cancel.py:28-50`); arus kas & P&L menjumlah `payments` per
bulan apa adanya (`backend/services/finance_automation.py:216-240`, `:46-56`); jenis pembayaran hanya
`dp|settlement|refund|penalty` (`backend/services/refs.py:43`).

**Akibat:** skenario umum "1 dari 5 unit batal, DP-nya dipakai untuk 4 unit lain" hanya bisa dicatat
sebagai refund (kas keluar) + pembayaran baru (kas masuk) yang tidak pernah terjadi di rekening → kas kotor
& mutasi bank tidak cocok (terlihat saat rekonsiliasi bank), kwitansi baru tanpa uang masuk. Sebaliknya bila
ops memilih "denda", pelanggan dirugikan.

**Perbaikan:** jenis pembayaran **`realokasi`** (metode `internal`) yang selalu berpasangan (−x di anak batal,
+x di anak lain, satu `group_payment_id`, Σ=0), dikecualikan dari arus kas, P&L kas, kwitansi, dan WA;
hanya boleh di dalam satu grup. Aturan "uang tertahan ≤ denda" diperiksa **setelah** realokasi.
Keputusan K-C5.

### C-07 · Tinggi · [B2] Status publik bertoken & bukti transfer bekerja per booking, bukan per grup

**Bukti**
- Halaman status, unggah bukti, batal mandiri semuanya per booking: `status_payload`
  (`backend/services/booking_public.py:329-386`), `attach_proof` (`:399-449`), `cancel_public`
  (`:452-474`, tanpa void invoice/lepas trip), pencarian kode+telepon per kode BK (`:477-494`).
- Verifikasi bukti mencatat pembayaran ke **booking bukti itu** dan menolak nominal > sisa booking itu
  (`backend/routers/booking_admin.py:82-104`).
- Penyapu memeriksa `proof_status` per anak (`backend/services/notifications.py:248-260`).
- Rombongan ERP sekarang tidak membuat token dan tidak mengirim WA instruksi DP (`FITUR_RENCANA.md`;
  `backend/routers/bookings.py:356-363`).

**Akibat** (A6 "satu instruksi DP per grup"): bila WA menautkan halaman anak pertama, pelanggan melihat DP 1
unit, mengunggah bukti nominal grup ke anak itu → ops tidak bisa memverifikasi (nominal > sisa anak) atau
mencatat semuanya ke satu anak → anak lain hangus (C-01/C-02). Pelanggan bisa membatalkan **satu** unit
lewat halaman publik tanpa penyesuaian tagihan grup.

**Perbaikan (P1):** `booking_groups.public_token` (unik-parsial), halaman status grup (allowlist field:
kode GRP, daftar unit tanpa telepon sopir, Σ total/terbayar/DP, batas waktu), bukti transfer `group_id`
yang saat diverifikasi menjadi `group_payment_batches`; `proof_status` grup dipantulkan ke penyapu; halaman
anak menampilkan "bagian dari GRP-…" dan menonaktifkan unggah/batal; pencarian kode menerima kode GRP.
Endpoint publik baru wajib masuk allowlist INV-AUTH-01 dan pengujian token 404/410.

### C-08 · Tinggi (bersyarat desain; perlu dikonfirmasi ke konsultan) · [B2] Kwitansi per pembayaran anak & bea meterai

**Bukti:** kwitansi = nomor yang ditempel pada **satu** dokumen `payments` (`backend/routers/invoices.py:356-375`);
isi kwitansi menghitung Σ terbayar **booking itu** (`backend/services/documents.py:238-262`); meterai hanya
sakelar tata letak manual (`backend/services/doc_layout.py:74`, `backend/services/pdf_layout.py:255-256`).

**Akibat:** satu transfer grup Rp6,6 jt menjadi N kwitansi (mis. 5 × Rp1,3 jt) yang tidak cocok dengan
mutasi bank dan menghabiskan N nomor; dokumen penerimaan > Rp5 jt seharusnya bermeterai (UU 10/2020) —
memecah satu penerimaan menjadi beberapa kwitansi di bawah ambang bisa dipersoalkan (**perlu dikonfirmasi ke
konsultan**). Grup jauh lebih sering melewati ambang dibanding booking tunggal.

**Perbaikan:** kwitansi di level `group_payment_batches` (nomor `receipt`, `_TAKEN_IN` diperluas ke koleksi
batch), isi: total transfer + rincian alokasi per unit; penanda meterai otomatis bila nominal > Rp5 jt.
Kwitansi per baris alokasi anak dinonaktifkan untuk pembayaran yang berasal dari batch.

### C-09 · Sedang · [B1] *(sudah ada)* Sopir sama di dua unit grup tidak dicegah; cek sopir & perawatan di luar kunci; guardrail hijau palsu

**Bukti:** cek bentrok antar-unit hanya membandingkan `vehicle_id` (`backend/routers/bookings.py:312-317`);
cek sopir hanya terhadap DB, sebelum kunci (`:293-296`); di dalam kunci hanya `find_conflicts` armada yang
diulang — perawatan (INV-21) dan sopir (RC-07) tidak (`:323-331`); tidak ada `driver_lock`. Guardrail
INV-RACE-01 memeriksa keberadaan string `vehicle_lock(` di **fungsi**, bukan di wilayah kode, dan hanya
memindai `routers/` (`scripts/guardrails/verify_reservation_locks.py:9-12,73-93`) → tetap hijau.

**Akibat:** satu sopir terpasang di dua armada pada jam yang sama; jendela TOCTOU dengan
`POST /api/maintenance` dan penugasan sopir paralel. Layanan grup baru di `services/` akan lolos dari guard.

**Perbaikan:** cek sopir antar-unit dalam grup; ambil `driver_lock` urut untuk semua sopir grup setelah
kunci armada; ulang cek perawatan & sopir di dalam kunci; perluas guard ke `services/` dan periksa bahwa
pemanggilan finder berada di dalam blok `async with … lock`.

### C-10 · Sedang · [B2] Notifikasi WA berlipat per unit

**Bukti** (dedupe per booking): konfirmasi DP-gate per anak (`backend/routers/payments.py:147`),
`payment.recorded` per pembayaran (`:118-131`), `trip.assigned` (`backend/routers/dispatch.py:272`), H-1
(`backend/services/notifications.py:170-177`), `trip.completed` + permintaan ulasan
(`backend/services/trips.py:252,262`), `invoice.overdue` (`backend/services/notifications.py:198-203`),
`booking.hold_expired` (`:279-284`), pengingat AR per booking
(`backend/services/finance_automation.py:312-336`). Aturan bawaan mengirim WA untuk semua event itu
(`backend/services/automation.py:274-332`).

**Akibat:** grup 10 unit ≈ 60+ WA ke satu nomor pelanggan (OpenWA tidak resmi → risiko nomor diblokir,
mengganggu seluruh bisnis); bila alokasi pembayaran memakai jalur resmi apa adanya → N "Pembayaran Rp…
diterima" untuk satu transfer dengan nominal aneh.

**Perbaikan:** lapisan notifikasi sadar grup: untuk anak ber-`group_id`, event pelanggan di-emit sekali per
grup (`ref_type=booking_group`, dedupe `…:group:{gid}[:{tanggal}]`) dengan ringkasan unit; event internal
(notifikasi ops, WA sopir) tetap per unit. `record_payment(notify=False)` untuk alokasi batch.

### C-11 · Sedang · [B2] *(sudah ada)* BI/CRM/konversi iklan menghitung unit anak sebagai transaksi

**Bukti:** RFM `frequency = len(bookings)` (`backend/services/growth.py:155-161`), "Champions" bila r≥4 &
f≥4 (`:140`) → satu rombongan 4+ unit langsung Champions; KPI `bookings` & `avg_booking_value` per dokumen
booking (`backend/services/analytics.py:97,111`); konversi iklan `booking.confirmed` bernilai
`total_amount` booking di DB (`backend/services/conversion_hooks.py:120-131`) — untuk WA grup non-DP payload
`total_amount` grup diabaikan → nilai konversi = **unit pertama saja** (`backend/routers/bookings.py:360-363`);
untuk grup DP → N konversi terpisah.

**Akibat:** segmen CRM, kampanye winback, ROAS/CPA iklan dan rata-rata nilai transaksi salah (bukan uang,
tetapi keputusan pemasaran).

**Perbaikan:** kunci transaksi = `coalesce(group_id, id)`; RFM & KPI "transaksi" vs "unit" dipisah;
konversi `booking.confirmed` sekali per grup dengan nilai Σ total anak.

### C-12 · Sedang · [B1] Nilai turunan grup disimpan → basi

**Bukti:** `group_size`/`group_index` statis sejak dibuat (`backend/routers/bookings.py:349`); badge
"Grup i/n" tetap "2/5" walau unit batal (`frontend/src/components/app/bookings/BookingListParts.jsx:48-53`).
Inventaris tulis (`inventaris/write_sites.json`) mencatat **16** titik tulis `bookings.status` (create
tunggal/grup/publik ×2/konversi penawaran, approve, approve-hold, reject, confirm, cancel admin, cancel
publik, DP-gate, penyapu, mulai trip, selesai trip, complete manual) dan 10 titik tulis
`paid_amount/total_amount` (+ reschedule reprice dinamis `backend/routers/bookings.py:634-647`). Rencana A2
menyimpan `total`, `terbayar`, `status turunan` di induk.

**Akibat:** setiap titik tulis yang lupa memanggil penyegar membuat induk menyimpang; di daftar A5 dan
halaman publik pelanggan melihat angka salah.

**Perbaikan:** induk **tidak menyimpan** total/terbayar/status. Satu fungsi murni
`derive_group(children)` (status, jumlah unit aktif, Σ total aktif, Σ terbayar, Σ denda tertahan, sisa) dipakai
semua tampilan, diambil dengan agregasi `$match group_id` (indeks). Bila kelak perlu cache untuk daftar,
satu-satunya penulis = `recompute_group(gid)` + verifier yang membandingkan cache vs turunan.

### C-13 · Sedang · [B2] "Ubah jadwal semua" & harga paket memakai reschedule per anak

**Bukti:** `BookingReschedule.reprice` default `True` (`backend/schemas.py:111`) → harga dihitung ulang dari
tarif (`backend/routers/bookings.py:634-647`), ditolak bila harga baru < terbayar; kunci & validasi per anak;
satu WA `booking.rescheduled` per anak (dedupe per booking).

**Akibat:** menjadwal ulang grup ber-"harga paket" menghapus harga nego; sebagian unit bisa pindah dan
sebagian ditolak (grup terbelah dua tanggal); N WA.

**Perbaikan:** endpoint jadwal ulang grup all-or-nothing (kunci grup + semua armada + sopir, validasi semua,
baru tulis; saga C-04); default `reprice=False` untuk `pricing_mode=package`; satu WA grup.

### C-14 · Sedang · [B1] Data rombongan lama (E20) tidak homogen — migrasi bukan sekadar "buat induk"

**Bukti:** E20 juga dipakai untuk **multi-leg** (armada sama, beberapa segmen) (`backend/schemas.py:121-139`,
`backend/routers/bookings.py:257-259`); anak bisa sebagian batal/selesai; `group_size` bisa ≠ jumlah anak
(C-04); hold per anak dengan `hold_expires_at` berbeda (dihitung `now` masing-masing, `:336`); audit grup
tercatat dengan id `grp_` sebagai booking (`:354-355`); catatan grup disalin ke `notes` tiap anak (`:348`).

**Akibat:** label "GRP-0007 · 5 unit" salah untuk multi-leg; migrasi naif memberi total/status induk
keliru atau menimpa kode BK.

**Perbaikan:** migrasi idempoten (upsert per `group_id`), kode GRP dibagikan urut `created_at` lewat counter,
`kind ∈ {multi_unit, multi_leg, mixed}` dihitung dari data, tanpa mengubah kode BK/angka anak, tanpa
menyalin angka (diturunkan), laporan selisih `group_size` vs jumlah anak untuk ditinjau ops.

### C-15 · Sedang · [B2] *(sudah ada)* Penawaran rombongan dikonversi menjadi satu booking satu armada

**Bukti:** `convert_quotation` membuat 1 booking dengan `total_amount = quotation.total` pada satu
`vehicle_id` (`backend/routers/quotations.py:290-305`).

**Akibat:** penawaran "5 Hiace" menjadi 1 booking 1 armada bernilai 5 unit → fleet ROI, AR per unit, fee dan
jadwal salah; tidak ada jalur ke grup.

**Perbaikan:** P2 — konversi penawaran → grup (pilih N armada, harga paket = total penawaran dibagi
largest-remainder).

### C-16 · Sedang · [B2] *(sudah ada)* `trips.revenue` snapshot saat assign tidak ikut perubahan harga anak

**Bukti:** `revenue = booking.total_amount` saat trip dibuat (`backend/routers/dispatch.py:255`);
reschedule yang reprice hanya memperbarui `vehicle_id/dest_name` trip (`backend/routers/bookings.py:659-661`).

**Akibat:** pembagian ulang harga paket / pembatalan sebagian / reprice membuat laba per trip & fleet ROI
salah.

**Perbaikan:** turunkan revenue trip dari booking saat laporan, atau perbarui trip aktif di layanan yang
sama yang mengubah `total_amount`.

### C-17 · Rendah · [B1] Validasi skema grup lemah

**Bukti:** `units` minimal 1, tanpa batas atas (`backend/schemas.py:139`) dan UI mengizinkan 1 unit
(`frontend/src/components/app/GroupBookingDialog.jsx:142`) — rencana 2–30; tidak ada `hold_hours` untuk grup
(selalu `approval_hold_hours`, `backend/routers/bookings.py:337`); catatan grup disalin ke tiap anak
(`:348`); destinasi/titik jemput disimpan sebagai **nama** kanonik (`backend/services/refs.py:137-152`) dan
penggabungan master mengalir berdasarkan nama hanya ke `bookings/leads/quotations`
(`backend/routers/pickup_points.py:250`) — `booking_groups` dengan "rute bersama" akan terlewat.

**Perbaikan:** `units: Field(min_length=2, max_length=30)`; `hold_hours` grup; catatan di induk; induk
menyimpan `destination_slug`/id selain nama snapshot, atau tidak menyimpan rute sama sekali (rute tetap
per anak).

### C-18 · Rendah · [B1] Tanggal/zona waktu

**Bukti:** form mengubah `datetime-local` dengan zona **browser** (`GroupBookingDialog.jsx:16-20`); backend
menganggap ISO tanpa offset = UTC (`backend/services/geo.py:53-54`); batas hold per anak dihitung dengan
`now` masing-masing (`backend/routers/bookings.py:336`, tanpa `now=`); penomoran reset tahunan/bulanan
memakai UTC (`backend/services/numbering.py:92-103`) → invoice grup terbit 1 Jan 00.00–06.59 WIB bernomor
tahun lalu (terkait A2).

**Perbaikan:** API grup menolak ISO tanpa offset (atau menganggapnya WIB secara eksplisit); satu `now` per
operasi grup; `hold_expires_at` induk = anak; periode penomoran dihitung dalam WIB (A2).

### C-19 · Rendah · [B1] Pembangkitan kode GRP & keunikan

**Bukti:** rencana menyebut "services/numbering atau counters". `numbering` adalah registri dokumen keuangan
dengan reset periode & pemeriksaan `_TAKEN_IN` ke koleksi keuangan (`backend/services/numbering.py:44-56,194-226`).
Tidak ada indeks unik pada `bookings.code`, `invoices.number`, `payments.receipt_no` (INV-8 hanya dijaga
counter atomik; hasil grep `create_index` di `backend/`).

**Perbaikan:** `GRP-{seq:04d}` via `counters.next_seq(db, "booking_group")` (tanpa reset), indeks unik
`booking_groups.code`; id internal tetap `grp_`+hex (sudah cukup acak, `backend/core_utils.py:28-29`).

### C-20 · Rendah · [B1] *(sudah ada)* Jejak audit grup tercatat sebagai booking dengan id grup

**Bukti:** `record(..., entity_type="booking", entity_id=group_id)` (`backend/routers/bookings.py:354-355`).

**Akibat:** riwayat audit per booking tidak memuat pembuatan grup; id `grp_` muncul sebagai "booking" yang
tidak ada.

**Perbaikan:** `entity_type="booking_group"` + catat juga per anak (`action="create", group_id=…`).

---

## 3. Diperiksa dan TIDAK bermasalah (terbantah / sudah benar)

1. **Bentrok armada dalam grup & dengan booking lain** sudah dijaga: cek antar-unit (`bookings.py:312-317`)
   + kunci semua armada **berurutan** (anti-deadlock) + cek ulang di dalam kunci (`:323-331`).
2. **Tidak ada inversi urutan kunci**: hanya jalur grup yang memegang banyak kunci armada; PATCH sopir hanya
   `driver_lock`. (Rekomendasi urutan kunci grup → armada → sopir di §4.5 menjaga ini.)
3. **Rujukan kepemilikan pakai id**: customer, armada, sopir divalidasi via `id` (`bookings.py:263-275`);
   `customer_id` anak tidak bisa diubah lewat PATCH (`BookingUpdate` tanpa field itu, `schemas.py:92-98`).
4. **Harga dihitung server** bila `base_price ≤ 0` dan INV-1 (`total = base + Σ add-on`) terjaga per anak
   (`bookings.py:297-308`); `AddOn.amount ≥ 0`, angka dibatasi `MAX_NUMBER` (`schemas.py:16-30,72-74`).
5. **Uang anak disimpan integer** (`money()`), `paid_amount: 0` int (`bookings.py:344`).
6. **Anti-lebih-bayar per anak** atomik `$expr` + kunci idempoten unik-parsial sudah ada
   (`payments.py:58-70`, `server.py:229-234`) — fondasi yang tepat untuk alokasi batch idempoten.
7. **Dispatch, fee sopir per trip, GPS, kalender** tidak perlu berubah karena tetap 1 booking per unit
   (fee unik per trip: indeks `driver_fee_entries.trip_id`, `server.py:324-327`).
8. **AR/piutang** per booking (`finance.py:132-156`) tetap benar selama alokasi berwujud baris `payments` anak
   (C-05) dan induk tidak ikut dijumlah.
9. **Status ditentukan server**, bukan klien: klien hanya mengirim `require_dp`; status `hold/confirmed`,
   DP%, batas waktu dihitung server (`bookings.py:332-338`).

---

## 4. Skema target bertahap

### 4.1 Koleksi & field

**MVP** (input satu kali + pembayaran grup yang aman):

```text
booking_groups {
  id: "grp_<hex16>"            # sama format dgn sekarang → data E20 lama tinggal di-upsert
  code: "GRP-0001"             # counters scope "booking_group", unik, tak pernah reset
  customer_id                  # WAJIB == customer_id semua anak (INV-G1)
  kind: multi_unit|multi_leg|mixed            # enum, divalidasi must_be_choice
  pricing_mode: per_unit|package
  package_total: int|null      # hanya mode package; dibagi largest-remainder ke base_price anak
  require_dp: bool
  dp_policy: "sum_of_units"    # DP grup = Σ dp_amount anak (C-01)
  hold_expires_at: ISO+00:00|null             # SAMA dengan semua anak yg hold (INV-G6)
  note: str(≤1000)
  creation_state: creating|active|failed      # saga (C-04)
  created_by, created_at (UTC ISO), updated_at
  version: int                 # CAS utk operasi grup
  legacy: bool                 # hasil migrasi E20
}
bookings (anak) + { group_id, group_index }   # group_size dibekukan (warisan, bukan sumber)
group_payment_batches {
  id: "gpb_<hex16>", group_id, amount:int>0, type: dp|settlement|realokasi,
  method, paid_at (satu nilai utk semua alokasi), idempotency_key (unik-parsial),
  allocations: [{booking_id, amount:int, payment_id|null}],   # dihitung SEKALI, disimpan sebelum diterapkan
  state: planned|applied|failed, recorded_by, created_at
}
payments (anak) + { group_id, group_payment_id }   # idempotency_key = "gpb:{batch}:{booking}"
```

**P1:** `invoices.scope/group_id/booking_ids[]`; `group_payment_batches.receipt_no/receipt_issued_*`,
`stamp_duty_required`; `booking_groups.public_token`; `payment_proofs.group_id`; `payments.type=realokasi`
+ `method=internal`; event `ref_type=booking_group`.
**P2:** `quotations → booking_groups` (konversi), `booking_groups.pricing_history[]` untuk pembagian ulang
paket, pilihan "ambil N unit tipe X".

### 4.2 Indeks

```text
booking_groups: {code:1} unik · {customer_id:1, created_at:-1} · {public_token:1} unik-parsial (string)
                {creation_state:1, created_at:1} parsial creation_state="creating"  # penjaga saga
bookings:       {group_id:1, group_index:1} unik-parsial (group_id string) · {group_id:1, status:1}
group_payment_batches: {idempotency_key:1} unik-parsial · {group_id:1, created_at:-1}
                       {state:1, created_at:1} parsial state="planned"              # penjaga saga
payments:       {group_payment_id:1} sparse   (idempotency_key unik-parsial SUDAH ada)
invoices (P1):  {group_id:1, status:1} sparse · {booking_ids:1} (multikey)
```

### 4.3 Siapa penulis tunggal status grup

- **Tidak ada status grup yang disimpan.** Status, unit aktif, Σ total, Σ terbayar, Σ denda tertahan, sisa,
  DP terpenuhi → `derive_group(children)` (fungsi murni, satu berkas `services/booking_groups.py`), dipakai
  daftar A5, detail A4, halaman publik, WA, invoice.
  Aturan: semua anak `cancelled` → `cancelled`; ada anak `hold` → `hold`; semua anak non-batal `completed`
  → `completed`; ada `ongoing` → `ongoing`; selain itu `confirmed`. `payment_status` grup =
  `derive_payment_status(Σ paid anak non-batal, Σ total anak non-batal)`.
- Field induk yang disimpan hanya identitas/kebijakan dan **ditulis oleh satu layanan**
  (`booking_groups.create/update_policy/extend_hold`) dengan CAS `version`.
- Status **anak** tetap ditulis oleh jalur yang ada; jalur grup (batal grup, hangus grup, jadwal ulang grup,
  pembayaran grup) memanggil layanan per anak yang sama, bukan menulis `bookings.status` sendiri.

### 4.4 Aturan alokasi pembayaran grup → anak (deterministik & idempoten)

```text
alokasi(amount, anak non-batal urut group_index):
  sisa_i  = total_i − paid_i                    # bobot = SISA, bukan total awal
  tolak bila amount > Σ sisa_i                  # lebih bayar → bukan alokasi (keputusan ops)
  1) DP dulu: utk anak status hold: ambil min(max(dp_i − paid_i, 0), uang tersisa) berurutan
  2) sisa uang: largest remainder berbobot (sisa_i − alokasi_i), pecahan dihitung integer
     (amount*w // W, sisa rupiah ke remainder terbesar, seri → group_index terkecil)
  3) setiap alokasi_i ≤ sisa_i ; Σ alokasi = amount (selalu)
idempotensi:
  - batch dibuat dgn idempotency_key klien (unik) → klik ganda = batch yang sama
  - allocations DISIMPAN di batch (state=planned) sebelum diterapkan; ulang = pakai daftar tersimpan
  - tiap baris payments: idempotency_key "gpb:{batch}:{booking}" → unik → tak bisa ganda
  - selesai → state=applied; penjaga menerapkan ulang batch "planned" yg tertinggal
```
Implementasi acuan + uji idempotensi: `prototipe/alokasi_dp.py` fungsi `dp_first` & `largest_remainder`.

### 4.5 Alur saga (Mongo standalone) & urutan kunci

| Operasi | Urutan | Pemulihan |
|---|---|---|
| Buat grup | kunci `group:new:{customer}` → tulis induk `creating` → kunci armada urut → kunci sopir urut → cek ulang armada+perawatan+sopir (+ sopir antar-unit) → insert anak (indeks unik `group_id+group_index`) → induk `active` → 1 event | `creating` > 5 menit: batalkan anak yg sempat masuk (alasan "pembuatan grup gagal"), induk `failed` |
| Bayar grup | kunci `group:{gid}` → batch `planned` + allocations → `record_payment` per anak (notify=False) → promosi DP anak (tanpa WA) → batch `applied` → 1 WA pembayaran + 1 WA konfirmasi bila DP grup terpenuhi | batch `planned` diulang dgn kunci idempoten yang sama |
| Batal grup/sebagian | kunci `group:{gid}` → per anak: layanan pembatalan resmi (void, refund/denda/realokasi) → void+terbit ulang invoice grup | penanda `cancel_requested` per anak; penjaga melanjutkan |
| Hangus DP | penyapu per **grup**: Σ paid vs Σ dp; paid=0 → batal semua via layanan resmi; paid>0 → antrean keputusan ops (C-02) | idempoten via filter status `hold` |

Jika K-C8 = replica set 1 node: operasi di atas dibungkus `with_transaction`; dokumen niat tetap berguna
sebagai jejak audit.

### 4.6 Invarian (tambahkan ke `scripts/verify_data_integrity.py`)

| ID | Invarian |
|---|---|
| INV-G1 | `child.group_id ∈ booking_groups.id` dan `child.customer_id == group.customer_id`; grup `active` punya ≥2 anak |
| INV-G2 | `(group_id, group_index)` unik |
| INV-G3 | Σ `allocations.amount` == `batch.amount`; tiap alokasi ⇔ tepat satu `payments` dgn `idempotency_key=gpb:{batch}:{booking}` dan nominal sama; batch `applied` tidak punya `payment_id` kosong |
| INV-G4 | Σ total grup (turunan) == Σ `total_amount` anak non-batal; anak batal → total grup turun; invoice grup terbuka: `amount ≤` sisa turunan saat terbit |
| INV-G5 | tidak ada batch baru untuk grup yang semua anaknya batal; tidak ada alokasi ke anak batal (selain `realokasi` negatif) |
| INV-G6 | semua anak `hold` dalam grup memiliki `hold_expires_at == group.hold_expires_at` |
| INV-G7 | eksklusivitas invoice: anak dari grup yg punya invoice grup terbuka tidak punya invoice non-denda terbuka (dan sebaliknya) |
| INV-G8 | pasangan `realokasi` per `group_payment_id` berjumlah 0 dan tidak muncul di arus kas/kwitansi |
| INV-G9 | booking `cancelled` dengan `paid_amount > 0` wajib punya refund dan/atau invoice denda yang menjelaskannya (juga utk booking tunggal; menutup C-02) |

### 4.7 Daftar ubah per modul (agar tidak ada "dua dunia")

- `routers/payments.py` → ekstrak `services/payments.record_payment(..., notify, paid_at, group_payment_id)`;
  router & verifikasi bukti memanggilnya.
- `services/notifications.py` penyapu → sadar grup + layanan pembatalan resmi (C-01, C-02).
- `services/documents.py`, `routers/invoices.py`, `services/finance_automation.py`,
  `services/booking_cancel.py` → `scope=group` (C-03).
- `services/booking_public.py`, `routers/booking_admin.py` → token & bukti grup (C-07).
- `services/automation.py`/`events.py` + emit di `payments`, `dispatch`, `trips`, `notifications` → peredam
  per anak bila `group_id` (C-10).
- `services/growth.py`, `services/analytics.py`, `services/conversion_hooks.py` → kunci transaksi (C-11).
- `scripts/guardrails/verify_reservation_locks.py` → pindai `services/` + periksa wilayah kunci (C-09).

---

## 5. Keputusan pemilik (dengan rekomendasi)

| ID | Pertanyaan | Rekomendasi |
|---|---|---|
| K-C1 | DP grup = 30% × total grup **atau** Σ DP per unit? | **Σ DP per unit** (selisih hanya ribuan rupiah, tetapi satu-satunya yang konsisten dgn invoice DP & gerbang DP per unit) |
| K-C2 | Cara membagi 1 transfer ke unit | **DP dulu, lalu proporsional sisa tagihan; sisa rupiah ke unit nomor terkecil** (bukan proporsional murni) |
| K-C3 | Satu invoice bernomor untuk grup? | Ya, tetapi **P1** bersama perubahan 6 pembaca (C-03). MVP: invoice per unit dibuat massal + "Ringkasan Tagihan Grup" (PDF tanpa nomor) untuk WA |
| K-C4 | Kwitansi per transfer atau per unit? | **Per transfer** (batch), rincian alokasi di dalamnya; meterai otomatis > Rp5 jt — konfirmasi konsultan |
| K-C5 | Uang unit yang batal: refund, denda, atau dipindah ke unit lain? | Izinkan **realokasi** di dalam grup yang sama sebagai jenis non-kas berpasangan; refund/denda tetap tersedia |
| K-C6 | Harga paket saat batal sebagian | Unit batal mengurangi total sebesar **porsinya** dari pembagian awal (bukan hitung ulang tarif); harga baru = keputusan ops eksplisit |
| K-C7 | DP grup lewat batas | Semua unit batal bersama **hanya bila belum ada uang**; bila ada uang parsial → antrean keputusan ops, bukan batal diam-diam |
| K-C8 | Transaksi database | Aktifkan **replica set 1 node** di `deploy/` (perubahan kecil, membuka transaksi) sebelum P1; MVP tetap pakai saga |
| K-C9 | Pelanggan boleh batal sebagian lewat halaman publik? | **Tidak**; publik hanya batal seluruh grup selama `hold` tanpa bukti tertunda; sebagian lewat admin |
| K-C10 | WA ke pelanggan per unit atau per grup? | **Per grup** untuk konfirmasi, DP, pembayaran, penugasan, H-1, selesai/ulasan; per unit hanya ke sopir/internal |
| K-C11 | Batas jumlah unit | **2–30**; >30 lewat penawaran khusus |
| K-C12 | Laporan "booking" dihitung per unit atau per transaksi? | Tampilkan **keduanya**; RFM, konversi iklan, rata-rata nilai pakai **transaksi** |

---

## 6. Lampiran — cara mengulang eksperimen

```bash
cd <folder-kerja-audit>/prototipe
python -I alokasi_dp.py        # C-01 (fungsi murni)
python -I rekonsiliasi_grup.py # C-03 (fungsi asli, DB tiruan di memori)
```
Keluaran tersimpan di `alokasi_dp.out` dan `rekonsiliasi_grup.out` di folder yang sama. Keduanya tidak
membuka koneksi MongoDB dan tidak menulis ke snapshot (`sys.dont_write_bytecode=True`). Angka Monte Carlo
memakai seed tetap `20261216`; persentase bergantung pada sebaran harga yang diasumsikan (dicatat di skrip),
sedangkan contoh deterministik 5 × Rp1.105.000 tidak bergantung asumsi.
