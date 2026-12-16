# A1 — Audit statis data domain OPERASIONAL & PENJUALAN (putaran 1)

Snapshot kode: `src/` @ **9e4bb3d** (baca-saja). Tanggal: 2026-12-16. Auditor: subagen A1.
Semua rujukan `berkas:baris` relatif terhadap root snapshot. Tidak ada nilai rahasia yang dikutip.

---

## 0. Ringkasan untuk pemilik (bahasa awam)

1. **Dua pintu data terbuka untuk peran yang salah (Kritis).** Admin Marketing bisa membaca *semua*
   perjalanan (nama pelanggan, rute, pendapatan, laba) beserta jejak GPS, dan bahkan bisa
   "menyelesaikan" perjalanan orang lain (memicu fee sopir & WA ke pelanggan). Admin Marketing juga
   bisa melihat, mengunduh, mengganti, dan menghapus **foto bukti transfer pelanggan** karena foto itu
   disimpan di Media Library yang sama dengan foto website.
2. **Angka pendapatan per perjalanan bisa basi (Tinggi).** Saat harga booking berubah setelah sopir
   ditugaskan (jadwal ulang), angka di perjalanan tidak ikut berubah. Komisi % sopir (bawaan memakai
   angka ini) dan laporan Fleet ROI jadi salah — Fleet ROI juga ikut menghitung perjalanan yang dibatalkan.
3. **Uang DP yang kurang bisa "menggantung" (Tinggi).** Bila pelanggan baru membayar sebagian DP lalu
   booking dibatalkan oleh pelanggan sendiri atau kedaluwarsa otomatis, uang itu tidak dicatat sebagai
   refund maupun denda.
4. **Jadwal bengkel dari formulir tidak benar-benar mengunci armada (Tinggi).** Formulir mengirim
   tanggal saja; server menafsirkannya jam 07.00 WIB. Hari terakhir perawatan dan perawatan 1 hari
   **tidak memblok** booking — armada bisa dijual padahal sedang di bengkel.
5. **Banyak "hari ini" dihitung memakai jam UTC (Sedang).** Papan Dispatch "Hari Ini", panel "Perlu
   Perhatian", dan Ruang Kerja Driver menaruh keberangkatan pukul 00.00–06.59 WIB di hari yang salah —
   padahal jemputan subuh/bandara justru umum.
6. Sisanya: kunci anti-dobel yang hanya dijaga kode aplikasi (nomor booking/penawaran, konfirmasi
   sub-charter, kirim kampanye WA), salinan nama/angka yang basi, dan kebersihan skema.

Jumlah temuan: **Kritis 2 · Tinggi 7 · Sedang 14 · Rendah 12** (total 35).

---

## 1. Metode & cakupan

### 1.1 Sumber
- Kode backend (`backend/routers`, `backend/services`, `schemas*.py`, `server.py`, `permissions_config.py`,
  `dependencies.py`, `core_utils.py`), frontend (`frontend/src`, spot-check), dokumen SSOT
  (`docs/03_DATA_MODEL.md`, `docs/05_NAVIGATION_MAP.md`, `memory/INVARIANTS.md`), guardrail
  (`scripts/guardrails/verify_reservation_locks.py`, `verify_rbac_guards.py`, `scripts/verify_data_integrity.py`).
- Inventaris: `inventaris/write_sites.json`, `status_literals.json` (dari awal), lalu `routes.json`,
  `collections.json` (indeks aktual setelah seed+startup) saat tersedia di tengah pekerjaan.
  Hasil skrip inventaris hanya dipakai sebagai petunjuk; setiap temuan dikonfirmasi dengan membaca kode.
  Contoh koreksi: `write_sites.json` mencatat `update_driver` menulis `account_password`, padahal
  `routers/drivers.py:140-141` membuangnya → **bukan** temuan.
- **Tanpa DB** (sesuai brief A1). Eksperimen hanya atas fungsi murni: `putaran1/a1/exp_pure.py`
  (keluaran `putaran1/a1/exp_pure.out`), dijalankan dengan
  `python -I exp_pure.py`. Fungsi yang bergantung pada
  modul ber-DB diambil lewat AST (mis. `_day_range` dari `routers/dispatch.py`) tanpa mengimpor router.
- Akibatnya, temuan **balapan (race)** berlabel *dugaan (bukti kode)*: jalur kodenya jelas tanpa CAS/kunci,
  tetapi interleaving belum direproduksi.

### 1.2 Berkas yang dibaca penuh
`routers/`: bookings, booking_admin, booking_lifecycle, booking_public, dispatch, driver, drivers, trips,
locations, gps, vehicles, maintenance, subcharters, shares, customers, leads, quotations, dashboard,
notifications (sebagian), whatsapp (webhook), inbox (sebagian), reviews (sebagian), pickup_points (rename/merge),
payments (`create_payment`, sebagai titik sambung).
`services/`: availability, booking_flow, booking_public, booking_search, booking_cancel (awal), trips,
schedule_share, share_links, identity, counters, quotations, events, automation (inti), whatsapp (inbound),
subcharter, notifications.scan, geofence, geo, rbac_scope, wa_payload, attention (sebagian), reviews (sebagian),
campaigns (sebagian), payroll (`_revenue_for`), analytics (`fleet_roi`, `retention`), driver_report (agregasi).
**Sampel/sekilas saja:** landing/ads/media (sebatas skema, indeks, dan jalur bukti bayar), broadcasts,
sequences, growth, hold_report, calendar_export, openwa. **Tidak dibaca:** sisi dokumen/keuangan (A2).

### 1.3 Pendekatan (kode dipakai di tabel)
P1 model vs jalur tulis · P2 jalur baca vs tulis · P3 integritas referensial/denormalisasi · P4 isolasi
peran/publik & identitas · P5 invarian sebagai skema · P6 kontrak frontend · P7 waktu & uang.

### 1.4 Di luar cakupan
Keuangan inti (A2), profil empiris (B), fitur multi-unit rencana (C). Kalender multi-hari (sudah dikerjakan
di luar snapshot) tidak dilaporkan. Titik sambung disebut dari sisi operasional saja.

---

## 2. Tabel ringkas temuan

| ID | Judul singkat | Sev | Pendekatan | Status bukti |
|---|---|---|---|---|
| A1-01 | `/api/trips*` & `/api/locations*` hanya cek login: marketing baca semua trip+GPS & ubah status trip; sopir baca posisi semua armada | **Kritis** | P4,P6 | terbukti kode + routes.json |
| A1-02 | Bukti transfer pelanggan di Media Library bersama: marketing lihat/unduh/ganti/hapus; disajikan publik cache 1 th | **Kritis** | P4,P3 | terbukti kode |
| A1-03 | Pemetaan akun→sopir fallback telepon/NAMA; `locations` pakai `$or` tanpa jaga telepon kosong | Tinggi | P4 | terbukti kode (bersyarat) |
| A1-04 | `trips.revenue` = salinan total booking saat assign, tak pernah diperbarui; dipakai komisi % payroll & Fleet ROI (termasuk trip batal) | Tinggi | P2,P3 | terbukti kode |
| A1-05 | Batal oleh pelanggan & hold kedaluwarsa melewati pembukuan pembatalan (DP kurang menggantung, tagihan tak di-void) | Tinggi | P3,P5,P1 | terbukti kode |
| A1-06 | Jendela perawatan tanggal-saja = 00:00 UTC → hari terakhir/perawatan 1 hari tidak memblok booking (INV-21) | Tinggi | P7,P5,P6 | eksperimen E1 |
| A1-07 | Sub-charter: konfirmasi/pelunasan tanpa CAS (COGS/pelunasan ganda); batal/jadwal ulang booking tak menyentuh sub-charter | Tinggi | P5,P3 | race: dugaan; propagasi: terbukti |
| A1-08 | `/api/dashboard` kirim 6 booking terbaru (pelanggan, total) ke semua peran; "my_active_bookings" sopir = angka global | Tinggi | P4,P2 | terbukti kode |
| A1-09 | Catatan perawatan berbiaya bisa dihapus permanen; "selesai" bisa diulang/menimpa biaya; batal→selesai | Tinggi | P3,P5 | terbukti kode |
| A1-10 | Dimensi sopir tidak diserialkan (driver_lock hanya di PATCH); guardrail menerima vehicle_lock; rombongan tak cek sopir antar-unit | Sedang | P5 | dugaan (bukti kode) |
| A1-11 | Pembuatan indeks startup "semua-atau-tidak": satu gagal → indeks unik sesudahnya tidak dibuat (hanya warning) | Sedang | P5 | terbukti kode |
| A1-12 | INV-8 hanya dijaga kode: tanpa unique `bookings.code`/`quotations.number`/`subcharters.code`/`counters.id` | Sedang | P4,P5,P7 | indeks: terbukti; race: dugaan |
| A1-13 | "Hari ini" dihitung UTC: Dispatch (FE+BE), Perlu Perhatian, Ruang Kerja Driver, ringkasan driver | Sedang | P7,P6 | eksperimen E2,E3,E8 |
| A1-14 | Dedupe pelanggan publik via email tak terverifikasi; WA ke telepon master, bukan pemesan; batal publik tanpa nomor | Sedang | P4,P2 | terbukti kode |
| A1-15 | Lookup publik kode+telepon membuka status SEMUA booking (incl. ERP); kode berurutan; token tak kedaluwarsa & bocor ke sopir | Sedang | P4 | terbukti kode |
| A1-16 | Armada/sopir "macet" on_trip/online karena trip `standby` masa depan dihitung aktif | Sedang | P5,P2 | terbukti kode |
| A1-17 | Sopir di booking ≠ trip: unassign/ganti pada booking selesai, assign ulang trip berjalan, jadwal ulang booking `ongoing` | Sedang | P3,P5 | terbukti kode |
| A1-18 | `customers.total_trips` tak pernah ditulis → KPI pelanggan kembali = 0, kolom Total Trip = 0 | Sedang | P2,P6 | terbukti kode |
| A1-19 | Permintaan ulasan hanya pakai `contact_phone` → booking ERP/penawaran tak pernah dikirimi; tetap berstatus `sent` | Sedang | P2 | terbukti kode |
| A1-20 | DP 0% (sah di setting) → scheduler/payments pakai fallback 30% → hold dibatalkan otomatis | Sedang | P2,P5 | eksperimen E6 |
| A1-21 | Webhook WA Meta tanpa autentikasi saat `app_secret` kosong (bawaan) | Sedang | P4 | terbukti kode (bersyarat) |
| A1-22 | Kirim kampanye WA tanpa CAS (blast ganda) & tanpa reaper `sending` | Sedang | P5 | dugaan (bukti kode) |
| A1-23 | Konversi penawaran tidak atomik (2 booking dari 1 penawaran); `valid_until` tak ditegakkan, `expired` tak pernah ditulis | Sedang | P5,P1 | dugaan (bukti kode) |
| A1-24 | Field & aktor pembatalan tidak seragam (4 jalur, 3 bentuk) | Rendah | P1,P2 | terbukti kode |
| A1-25 | Trip ganda per booking mungkin (tanpa unique; assign paralel beda armada / checkin) | Rendah | P5 | dugaan |
| A1-26 | Idempotensi WA masuk hanya kode (tanpa unique `wa_message_id`, percakapan per nomor) | Rendah | P5 | dugaan |
| A1-27 | Armada: inactive/sold walau ada booking mendatang; hapus menyisakan yatim; plat unik hanya kode & peka format | Rendah | P3,P4 | terbukti kode |
| A1-28 | Hapus sopir = hard delete walau ada fee/payout; akun login tetap aktif | Rendah | P3 | terbukti kode |
| A1-29 | Rename/merge master titik jemput/destinasi = join lewat NAMA; menulis ulang booking historis; trips tidak ikut | Rendah | P3 | terbukti kode |
| A1-30 | Validasi lemah (INV-STR-01/INV-REF-01) di lead/maintenance; lead `phone` diubah tanpa `phone_normalized` | Rendah | P1 | terbukti kode |
| A1-31 | Uang/waktu kecil: add-on pecahan memecah INV-1; float di denda/refund/revenue; tanggal sub-charter string campur format | Rendah | P7 | eksperimen E5,E10 |
| A1-32 | Kunci dedupe event terlalu lebar (WA konfirmasi keberangkatan tak terkirim ulang setelah jadwal ulang) | Rendah | P5 | terbukti kode |
| A1-33 | Privasi/retensi: share jadwal default tampilkan nama pelanggan; payload event/IP disimpan tanpa retensi | Rendah | P4 | terbukti kode |
| A1-34 | Drift dokumen `03_DATA_MODEL.md` & registri status | Rendah | P1 | terbukti kode |
| A1-35 | FE Dashboard marketing tampilkan KPI pendapatan/AR yang tak dikirim backend | Rendah | P6 | terbukti kode |

---

## 3. Rincian temuan

### A1-01 — Endpoint trip & lokasi GPS hanya mengecek "sudah login" (Kritis · P4, P6)
**Bukti**
- `backend/routers/trips.py:59,88,97,124,130` — semua endpoint `/api/trips*` memakai `Depends(get_current_user)`,
  tanpa `require_section`. Satu-satunya pembatasan adalah `_driver_scope` (`:28-35`) yang **hanya** berlaku
  untuk peran `driver`; peran lain (termasuk `marketing_admin`) mendapat `scope=None` → tanpa filter.
- `GET /api/trips` (`:55-83`) mengembalikan dokumen trip penuh (termasuk `revenue`, `profit`, `driver_fee_*`)
  + `customer_name`, `origin`, `destination`, `booking_code`. `GET /trips/{id}/track` (`:86-92`) = seluruh jejak GPS.
- `POST /api/trips/{id}/status` (`:129-144`): non-sopir tidak dicek kepemilikan → `apply_trip_status`
  (`services/trips.py:307-340`) → transisi maju standby→to_pickup→on_trip→completed →
  `finalize_trip_completion` (`services/trips.py:181-304`): booking `completed`, **akrual fee sopir**
  (`driver_fee_entries` + expense, `:266-290`), event `trip.completed` (WA) + permintaan ulasan.
- `backend/routers/locations.py:30,87,99` — `POST /locations`, `GET /locations/live`, `GET /locations/history`
  juga hanya login. POST oleh non-sopir dengan `trip_id` memicu geofence (`:68-72` → `apply_geofence`) →
  status trip & WA "sopir tiba". `history` menerima `vehicle_id`/`trip_id` apa saja tanpa cek kepemilikan,
  sehingga **sopir** pun bisa membaca jejak armada/sopir lain.
- `permissions_config.py:40,57` — section `gps`/`dispatch` tidak memuat `marketing_admin`;
  `docs/05_NAVIGATION_MAP.md` matriks §3: GPS ❌ untuk marketing, sopir hanya "kirim lokasi/check-in".
- Inventaris `inventaris/routes.json`: 8 rute ini berlabel `auth: login` (semua peran).
- Komentar `RBAC-SECT-01` di `routers/bookings.py:34-40` menunjukkan kelas bug ini sudah ditambal untuk
  bookings/vehicles/drivers/gps/maintenance, tetapi **tidak** untuk `trips.py`/`locations.py`.
  Guardrail INV-RBAC-02 memakai daftar anchor router sensitif yang tidak memuat keduanya.

**Akibat:** marketing (tanpa hak operasional/keuangan) membaca data pribadi pelanggan + nilai bisnis per
trip + lokasi real-time sopir (data pribadi — UU PDP, perlu dikonfirmasi ke konsultan), dan dapat memicu
transaksi biaya (fee sopir) serta pesan WA ke pelanggan. Sopir dapat memantau lokasi semua armada.

**Perbaikan:** pasang `require_section("gps")`/`"dispatch"` (baca) dan `require_role("owner","ops_admin")`
untuk `POST /trips/{id}/status` non-sopir; pada `/locations/history` & `/live` terapkan scope sopir
(hanya trip/armada miliknya) atau keluarkan sopir dari baca live. Tambahkan `trips.py`, `locations.py`,
`dashboard.py` ke anchor INV-RBAC-02.

### A1-02 — Bukti transfer pelanggan bocor ke Media Library bersama (Kritis · P4, P3)
**Bukti**
- `backend/services/booking_public.py:425-432` — `attach_proof` menyimpan foto bukti transfer sebagai aset
  Media Library biasa (`register_asset`, folder "Bukti Pembayaran", `source="payment_proof"`).
- `backend/services/media_lib.py:273-280` — `list_assets` tidak menyaring `source`; `routers/media.py:159-172`
  (daftar), `:273-295` (unduh), `:297-314` (**ganti berkas**, id & URL tetap), `:250-260` (hapus lunak)
  semuanya hanya `Depends(MEDIA)`.
- `permissions_config.py:55` — section `media` = {owner, ops_admin, **marketing_admin**}; section `finance`
  (`:38`, tempat antrean verifikasi `routers/booking_admin.py:33`) tidak memuat marketing.
- `backend/routers/public.py:629-660` — `/api/public/media/{id}` menyajikan aset apa pun yang tidak dihapus
  tanpa login, header `Cache-Control: public, max-age=31536000, immutable` bila `?v=` cocok
  (`payment_proofs.media_url` memang berisi `?v=` — `booking_public.py:432`).

**Akibat:** marketing melihat data keuangan pelanggan (nama pengirim, bank, nominal). Lebih berat: berkas
bukti dapat **diganti** sebelum ops memverifikasi (ops melihat gambar pengganti lewat URL yang sama) atau
dihapus (bukti hilang dari antrean). Bukti bayar adalah catatan pembukuan (retensi UU KUP 10 tahun —
perlu dikonfirmasi ke konsultan). Titik sambung A2 (verifikasi pembayaran).

**Perbaikan:** simpan bukti di penyimpanan terpisah (bukan Media Library CMS) atau saring
`source="payment_proof"` dari semua endpoint `/api/media*` dan dari `/api/public/media`; sajikan bukti
lewat endpoint ber-auth section `finance` (+ token publik khusus pemesan), cache `private, no-store`,
dan larang replace/delete untuk aset bukti.

### A1-03 — Pemetaan akun sopir jatuh ke telepon lalu NAMA (Tinggi · P4)
**Bukti**
- `backend/services/rbac_scope.py:24-33` — `resolve_driver`: `user_id` → bila tak ada, `drivers.phone == user.phone`
  (tanpa normalisasi) → bila tak ada, `drivers.name == user.name`. Dipakai oleh `scope_bookings_query`,
  `can_view_booking`, `routers/trips.py:_driver_scope`, `routers/driver.py:_resolve_driver`.
- `backend/routers/locations.py:47-49` — salinan berbeda: `{"$or": [{"user_id"}, {"phone": user.phone}, {"name"}]}`
  **tanpa** jaga telepon kosong; user tanpa telepon (`""`) cocok dengan sopir mana pun ber-`phone:""`
  (bawaan `routers/drivers.py:95` `body.phone or ""`).
- `drivers.user_id` unik hanya dijaga kode (`routers/drivers.py:51-53`); tidak ada indeks
  (`inventaris/collections.json`: drivers tanpa indeks unik).
- Penghapusan sopir (`routers/drivers.py:168-187`) tidak menonaktifkan akun login-nya → akun itu jatuh ke
  fallback telepon/nama.

**Akibat (bersyarat):** akun sopir yang belum tertaut, atau sopir dengan nama pasaran yang sama ("Agus",
"Budi"), melihat booking/trip sopir lain (nama & telepon pelanggan, nominal) dan dapat check-in/checkout
trip itu (memindahkan fee). Pada `locations`, akun sopir dapat tertolak untuk trip miliknya sendiri atau
diizinkan mengirim lokasi atas trip orang lain.

**Perbaikan:** hapus fallback nama/telepon (fail-closed bila `user_id` tak tertaut), satukan `locations.py`
ke `resolve_driver`, indeks unik parsial `drivers.user_id`, nonaktifkan akun saat sopir dihapus.

### A1-04 — `trips.revenue` salinan basi yang dipakai uang & laporan (Tinggi · P2, P3)
**Bukti**
- Penulis: hanya saat trip lahir — `backend/routers/dispatch.py:255` (`money(bk.total_amount)`) dan
  `backend/routers/driver.py:108` (`float(...)`). Assign ulang (`dispatch.py:248-249`) tidak menyegarkan.
- Harga booking berubah setelahnya: jadwal ulang dengan `reprice` (`routers/bookings.py:633-649`); sinkron
  trip hanya `vehicle_id`/`dest_name` (`:659-661`). `write_sites.json`: tak ada penulis `trips.revenue` lain.
- Pembaca: `services/payroll.py:71-82` — komisi % sopir memakai `trip.revenue` bila `revenue_base="trip"`,
  yang **bawaan** (`payroll.py:24,48-49`); `services/analytics.py:197-214` Fleet ROI menjumlah `revenue`
  semua trip **tanpa filter status** (trip `cancelled` dari `release_booking_resources`, `services/trips.py:483-485`,
  ikut terhitung); `services/trips.py:61-85` statistik sopir/armada; `services/finance.py:66-74` INV-5 profit trip.

**Akibat:** komisi sopir dan Fleet ROI/profit per trip salah setelah jadwal ulang berharga baru; trip batal
menggelembungkan pendapatan armada. Korupsi data yang mengubah laporan + uang (titik sambung A2/payroll).

**Perbaikan:** jangan simpan salinan — hitung pendapatan trip dari booking saat dibaca, atau perbarui
`trips.revenue` + `recompute_trip_profit` di setiap jalur yang mengubah `total_amount`; saring
`status != cancelled` di Fleet ROI/statistik.

### A1-05 — Pembatalan pelanggan & hold kedaluwarsa melewati pembukuan pembatalan (Tinggi · P3, P5, P1)
**Bukti**
- Jalur admin yang benar: `routers/bookings.py:536-571` (refund ≤ terbayar, uang tertahan harus = denda,
  lalu `services/booking_cancel.post_cancellation`: void tagihan terbuka, refund negatif, invoice denda).
- Jalur pelanggan: `services/booking_public.py:452-476` `cancel_public` — hanya `status=cancelled` +
  `cancel_reason`; diizinkan walau `paid_amount > 0` (`status_payload` `:374` `can_cancel` hanya mensyaratkan
  status hold/pending & tak ada bukti pending). Tidak memanggil `post_cancellation`.
- Jalur scheduler: `services/notifications.py:238-286` — hold lewat batas dengan `paid < dp_amount`
  (mis. DP kurang yang **sudah diverifikasi**, `proof_status="verified"`) dibatalkan (`:262-264`) tanpa refund,
  tanpa void tagihan, tanpa `cancelled_at`/alasan.
- `routers/booking_lifecycle.py:125-127` membuktikan aturan bisnisnya: "Pesanan sudah menerima pembayaran —
  gunakan Batalkan (dengan denda/refund) agar uangnya tercatat" — aturan ini tidak diterapkan di dua jalur di atas.

**Akibat:** uang pelanggan yang sudah masuk tidak berstatus refund maupun denda; piutang/tagihan terbuka
tetap tampil; terdeteksi hanya lewat rekonsiliasi. Titik sambung A2 (refund/denda/invoice).

**Perbaikan:** tolak `cancel_public` & auto-expire bila `paid_amount > 0` (alihkan ke antrean ops), atau
panggil `post_cancellation` dengan kebijakan default yang eksplisit; samakan field pembatalan (lihat A1-24).

### A1-06 — Jendela perawatan "tanggal saja" tidak memblok hari yang dimaksud (Tinggi · P7, P5, P6)
**Bukti**
- FE mengirim `start_date`/`end_date` dari `<Input type="date">` = `YYYY-MM-DD`
  (`frontend/src/components/app/MaintenanceFormDialog.jsx:62,69,128,132`; validasi FE membolehkan end = start).
- BE menyimpan string mentah (`routers/maintenance.py:175`), `services/geo.parse_iso` menafsirkan tanggal
  naif sebagai **00:00 UTC = 07:00 WIB** (`geo.py:53-55`), `services/availability.overlaps` (`:80-90`) memakai
  interval setengah-terbuka. String tak terbaca → `overlaps=False` diam-diam (`:88-89`).
- Eksperimen E1 (`putaran1/a1/exp_pure.out`): perawatan 20–20 Des vs booking 20 Des 08:00–17:00 WIB → **tidak
  bentrok**; perawatan 20–21 Des vs booking 21 Des 09:00 WIB → tidak bentrok; vs booking 20 Des 05:00 WIB →
  tidak bentrok; kontrol 20 Des 10:00 → bentrok. `"20/12/2026"` → tidak pernah memblok.
- Dampak ke semua pembaca jendela: `find_maintenance_conflicts` (create/confirm/approve/reschedule/dispatch),
  `booking_search.busy_map` (katalog publik), `attention` (panel risiko), dan arah balik
  `_assert_no_departure_clash` (`routers/maintenance.py:70-84`).

**Akibat:** INV-21 bolong: unit bisa dijual/di-dispatch pada hari terakhir perawatan, subuh hari pertama,
atau seluruh hari untuk perawatan 1 hari → pelanggan terkonfirmasi tanpa unit (dampak eksternal).

**Perbaikan:** normalisasi di server: tanggal-saja → `start = 00:00 WIB`, `end = 00:00 WIB hari berikutnya`
(inklusif), tolak format tak terbaca (400), simpan ISO UTC kanonik; migrasi data lama.

### A1-07 — Sub-charter: transisi tanpa CAS dan tidak ikut siklus booking (Tinggi · P5, P3)
**Bukti**
- Konfirmasi: `routers/subcharters.py:178-196` — cek `status != requested` lalu `book_cogs_expense`
  (`services/subcharter.py:96-117`, insert `expenses` tanpa kunci idempoten) lalu `update_one({"id"})` tanpa
  filter status. Pelunasan: `routers/subcharters.py:199-223` — pola sama, insert `partner_settlements` sebesar
  `cost`. Tidak ada unique index pada `expenses.subcharter_id`/`partner_settlements.subcharter_id`
  (`collections.json`).
- Pembatalan booking: `services/trips.py:476-493` (`release_booking_resources`) dan
  `services/booking_cancel.py` tidak menyentuh `subcharters`; jadwal ulang `routers/bookings.py:590-679`
  tidak memperbarui `subcharters.start_datetime/end_datetime`. Pembuatan sub-charter tidak mengecek status
  booking (`routers/subcharters.py:76-79`).

**Akibat:** klik ganda/permintaan paralel → COGS ganda (P&L) atau pelunasan ganda ke mitra (AP negatif) —
*dugaan, bukti kode*. Booking batal tetap menanggung COGS & utang ke mitra; tanggal sub-charter basi
membuat anti-overlap unit mitra (`services/subcharter.py:50-63`) memakai jendela lama.

**Perbaikan:** `find_one_and_update({"id", "status": "requested"})` sebelum membukukan; unique index parsial
pada `expenses.subcharter_id` dan `partner_settlements.subcharter_id`; hook pada cancel/reschedule booking
(minimal peringatan + blok bila sub-charter aktif).

### A1-08 — Dashboard membagikan booking terbaru ke semua peran (Tinggi · P4, P2)
**Bukti:** `backend/routers/dashboard.py:40-41` hanya `get_current_user`; `:71-74` `recent_bookings` = 6 booking
terbaru tanpa scope (kode, `customer_name`, `vehicle_name`, `start_datetime`, `total_amount`,
`payment_status`); `:94-95` sopir diberi `my_active_bookings = active_bookings` (hitungan **global**).
FE merender `recent_bookings` untuk semua peran (`frontend/src/features/app/Dashboard.jsx:65`).
**Akibat:** sopir & marketing melihat nama pelanggan dan nilai booking orang lain (diturunkan ke Tinggi dari
Kritis karena terbatas 6 baris tanpa kontak). Angka "booking aktif saya" sopir menyesatkan.
**Perbaikan:** scope `recent_bookings` dengan `scope_bookings_query` (sopir) dan sembunyikan untuk marketing;
hitung `my_active_bookings` dengan filter `driver_id`.

### A1-09 — Catatan perawatan berbiaya: hapus permanen & penyelesaian tanpa penjaga (Tinggi · P3, P5)
**Bukti:** `routers/maintenance.py:278-289` `delete_one` tanpa cek status/biaya (biaya perawatan masuk P&L/arus
kas bila `status=done`, `docs/03_DATA_MODEL.md:69`). `:244-262` `/complete` tanpa cek status asal →
`cancelled`→`done` dan `done` diulang menimpa `cost`/`completed_at`. `PATCH` dapat langsung `status=done`
(`:212-216`) tanpa efek `/complete` (tanpa `completed_at`, tanpa `last_service_date`).
**Akibat:** biaya yang sudah diakui bisa hilang/berubah tanpa jejak di laporan (jejak hanya di audit_log
`before`). Titik sambung A2 (biaya).
**Perbaikan:** larang hapus untuk `done` (pakai `cancelled`/koreksi), CAS status pada `/complete`
(`scheduled|in_progress → done`), satukan jalur ke `done`.

### A1-10 — Dimensi sopir tidak diserialkan (Sedang · P5)
**Bukti:** cek bentrok sopir berada di luar `driver_lock` di `routers/bookings.py:196-200` (create),
`:293-296` (rombongan), `routers/booking_lifecycle.py:93-97` (approve, di dalam vehicle_lock armada lain),
`routers/quotations.py:320-324`, `routers/dispatch.py:212-216`, `routers/bookings.py:621-626` (reschedule).
Hanya PATCH (`routers/bookings.py:418`) memakai `driver_lock`. Guardrail `scripts/guardrails/verify_reservation_locks.py:9-11`
menerima `vehicle_lock` **atau** `driver_lock` untuk cek sopir — padahal kunci armada X tidak menyerialkan sopir
yang sama di armada Y. Rombongan: cek antar-unit hanya armada (`routers/bookings.py:313-317`), tidak sopir;
perawatan tidak dicek ulang di dalam kunci (`:326-331`).
**Akibat (dugaan):** dua penugasan paralel menaruh satu sopir di dua keberangkatan beririsan; rombongan dapat
memakai satu sopir untuk dua unit sekaligus. Terdeteksi panel "Perlu Perhatian" (`services/attention.py`).
**Perbaikan:** pegang `driver_lock` (urut setelah `vehicle_lock`) di semua jalur yang menulis `driver_id`;
perketat guardrail; cek sopir & perawatan antar-unit di rombongan.

### A1-11 — Indeks startup "semua-atau-tidak" (Sedang · P5)
**Bukti:** `backend/server.py:213-309` — seluruh `create_index` dalam satu `try`, `except` hanya
`logger.warning("index init skip")`. Bila satu gagal (mis. `customers.phone_normalized` unik `:249-251` pada
data lama ganda, atau konflik opsi saat definisi indeks berubah antar-versi), **semua** indeks sesudahnya
tidak dibuat: `events.dedupe_key` unik, `automation_runs.dedupe_key` unik, indeks leads, `landing_pages.slug`
unik, `leads.lp_dedupe_key` unik, `booking_public.ensure_indexes` (`public_token`/`public_idempotency_key` unik),
review/content.
**Akibat:** jaminan idempotensi tingkat DB (anti booking publik ganda, anti WA/event ganda) hilang diam-diam;
hanya cek di kode yang tersisa (rentan balapan).
**Perbaikan:** satu `try` per indeks, log ERROR + metrik/health check bila indeks unik gagal.

### A1-12 — Penomoran (INV-8) hanya dijaga kode aplikasi (Sedang · P4, P5, P7)
**Bukti:** indeks aktual (`inventaris/collections.json`): `bookings` hanya unik `public_token` &
`public_idempotency_key`; `quotations`, `subcharters`, `counters` tanpa indeks unik. `services/counters.py:18-26`
memakai `find_one_and_update({"id": scope}, $inc, upsert=True)` — tanpa unique index pada `counters.id`, dua
upsert paralel pertama untuk satu scope dapat membuat dua dokumen counter (perilaku upsert MongoDB) → nomor
ganda (*dugaan*). Scope per tahun (`quotation:{year}`, `services/quotations.py:22-26`) mengulang jendela ini
setiap tahun; tahun diambil dari **UTC** (E9: 1 Jan 03:00 WIB → `QUO-2026-`). Pembaca mengandalkan keunikan:
`routers/booking_public.py:246,263,286` dan `services/booking_public.find_by_code_phone` `find_one({"code"})`.
`scripts/verify_data_integrity.py` (INV-8) hanya memeriksa setelah kejadian dan tidak mencakup penawaran/sub-charter.
**Perbaikan:** unique index `counters.id`, `bookings.code`, `quotations.number`, `subcharters.code`; tahun
penomoran dari tanggal bisnis WIB.

### A1-13 — "Hari ini" operasional memakai tanggal UTC (Sedang · P7, P6)
**Bukti & eksperimen**
- Dispatch: FE `frontend/src/features/app/Dispatch.jsx:30` `utcDate()` (bawaan "Hari Ini" = tanggal UTC) +
  BE `backend/routers/dispatch.py:45-54` `_day_range` hari UTC. E2: jemputan 20 Des 05:00 WIB tidak tampil di
  papan 20 Des, tetapi di papan 19 Des. Antara 00:00–06:59 WIB, "Hari Ini" bahkan menunjuk kemarin.
- Panel "Perlu Perhatian": `services/attention.py:171` `start_datetime[:10]` (UTC). E3: berangkat 1 Des 05:00 WIB
  hilang dari Desember (kalender `period_bounds` WIB menampilkannya → dua layar tidak sepakat).
- Ruang Kerja Driver: `frontend/src/features/app/DriverWorkspace.jsx:105-112` (`toISOString().slice(0,10)`);
  E8: tugas besok 05:00 WIB masuk "Hari ini". `routers/driver.py:203-209` ringkasan "today" juga UTC.
- Pembanding yang sudah benar: `routers/bookings.py:85-99` (kalender, WIB via `schedule_share.period_bounds`).
**Akibat:** ops dapat melewatkan jemputan subuh/bandara di papan hari itu; sopir salah prioritas.
**Perbaikan:** satu helper "hari bisnis WIB" (`services/geo.business_date` + batas UTC dari
`schedule_share._day_start_utc`) untuk dispatch, attention, driver summary, FE.

### A1-14 — Identitas pelanggan publik & nomor tujuan WA (Sedang · P4, P2)
**Bukti:** `services/booking_public.py:175-177` → `services/identity.ensure_customer` (`identity.py:54-72`) →
`find_customer_by_identity` (`:36-51`) mencocokkan **email** (tak terverifikasi, peka huruf besar) bila telepon
tak cocok. Booking menempel ke pelanggan lain, `customer_name` = nama pelanggan lama (`booking_public.py:204`).
Nomor tujuan WA berbeda per event: `booking_flow.py:239` (konfirmasi: telepon **master** dulu),
`services/wa_payload.py:12-16,30` (semua `trip.*`: hanya telepon master), `routers/booking_admin.py:211`
(hold_created: `contact_phone`), `services/booking_public.py:469-473` (`booking.cancelled` publik: **tanpa** phone →
otomasi melewati WA, `services/automation.py:84-86`). E4: `normalize_phone("0062 812…")` → `+62062812…` (salah).
**Akibat:** pemesan asing yang (salah) mengetik email orang lain membuat pihak ketiga menerima rincian
perjalanan & tautan status (berisi token) — paparan data pribadi; Customer 360 & LTV tercemar; pesan pemesan
terbelah ke dua nomor.
**Perbaikan:** dedupe publik hanya via telepon ter-normalisasi (email = petunjuk, bukan kunci); satu fungsi
"nomor kontak booking" (prioritas `contact_phone` untuk booking web); normalisasi awalan `00`.

### A1-15 — Permukaan status booking publik (Sedang · P4)
**Bukti:** `routers/booking_public.py:228-239` lookup kode+telepon (12/menit/IP) membuat token untuk booking
**apa pun**, termasuk booking ERP (`services/booking_public.py:507-514` `ensure_token`); kode berurutan
`BK-0001…` (`services/counters.py:29-31`) — penyerang yang tahu nomor korban cukup menebak kode.
`status_payload` (`:329-390`) memuat nama, rute, nominal, pembayaran, URL bukti. Token tak pernah kedaluwarsa
atau dirotasi, dan dikembalikan apa adanya di `GET /api/bookings` (`routers/bookings.py:74,81`) termasuk ke
sopir — sopir dapat membatalkan booking `hold` yang ditugaskan padanya via `POST /public/booking/{code}/cancel`.
Hal baik: token 24 byte acak (`booking_flow.py:154-156`), dibandingkan sebelum data diberikan.
**Perbaikan:** batasi lookup ke booking `source` web, tambahkan OTP WA atau batas per-kode; kedaluwarsakan
token N hari setelah selesai; jangan kirim `public_token`/`created_ip` di API ERP kecuali ke ops.

### A1-16 — Status armada/sopir macet karena trip `standby` masa depan (Sedang · P5, P2)
**Bukti:** `services/trips.py:89` `_ACTIVE_TRIP_STATUSES` memuat `standby`; `release_vehicle` (`:160-178`) dan
pembebasan sopir (`:296-302`, `:487-493`) hanya membebaskan bila tak ada trip aktif lain **termasuk standby**.
Padahal armada baru `on_trip` saat berangkat (`dispatch.py:260-261`, `trips.py:153-157`).
**Akibat:** setelah trip A selesai, unit yang sudah ditugaskan untuk trip B minggu depan tetap `on_trip`
hingga B selesai; status sopir tetap `online`. Layar armada/GPS & utilisasi salah.
**Perbaikan:** saat membebaskan, hitung hanya `to_pickup|on_trip`.

### A1-17 — Sopir/armada di booking dan di trip bisa berbeda (Sedang · P3, P5)
**Bukti:** `routers/bookings.py:436-438` (PATCH `driver_id=""`) mengosongkan sopir booking tanpa menyentuh trip
→ sopir lama tetap melihat & menjalankan trip (fee tetap ke dia). `:417` cabang khusus hanya untuk booking
belum selesai; pada booking `completed`/`cancelled` sopir bisa diganti bebas (`:434-435`) sementara trip &
`driver_fee_entries` tetap sopir lama. Dispatch assign ulang (`routers/dispatch.py:223-249`) mengubah
sopir/armada trip berstatus `on_trip` tanpa penjaga (bandingkan `services/trips.py:418-419` yang menolak).
Jadwal ulang mengizinkan booking `ongoing` (`routers/bookings.py:598`) dan hanya menyinkronkan trip
`standby|to_pickup` (`:659-661`).
**Perbaikan:** satu SSOT penugasan (booking & trip ditulis bersama), larang perubahan pada `completed/cancelled`
dan pada trip `on_trip`, larang jadwal ulang `ongoing` kecuali perpanjangan.

### A1-18 — `customers.total_trips` field yatim (Sedang · P2, P6)
**Bukti:** penulis hanya pembuatan (= 0): `services/identity.py:78`, `routers/customers.py:49`; tidak ada
`$inc`/recompute di mana pun (grep backend). Pembaca: `services/analytics.py:314` (pelanggan kembali =
`total_trips >= 2`), `services/reports.py:114-118` (top customer), `services/exporter.py:305`,
FE `frontend/src/features/app/Customers.jsx:48`, `Reports.jsx:238`.
**Akibat:** KPI retensi "pelanggan kembali" selalu 0 untuk pelanggan dari aplikasi; kolom Total Trip 0.
**Perbaikan:** hitung dari bookings `completed` saat dibaca, atau tulis di `finalize_trip_completion`/
`complete_booking` (idempoten), plus backfill.

### A1-19 — Permintaan ulasan tidak terkirim untuk booking non-web (Sedang · P2)
**Bukti:** `services/reviews.py:79` `phone = booking.contact_phone or booking.phone`; booking ERP/rombongan/
penawaran tidak menulis `contact_phone` (`routers/bookings.py:224-234,339-350`, `routers/quotations.py:294-307`).
`send_request` (`:98-106`) → `skipped "nomor kosong"`, baris tetap `status="sent"` (`:81`).
`scan_due` (`:196-199`) mengurutkan `id` acak dan hanya 200 baris.
**Akibat:** funnel ulasan (CMS-07) diam-diam mati untuk mayoritas booking; laporan mengira terkirim.
**Perbaikan:** ambil telepon dari pelanggan (fungsi nomor-kontak tunggal, lihat A1-14); status `skipped`
bila tak terkirim; scan berdasarkan `end_datetime` + kursor.

### A1-20 — DP 0% bertabrakan dengan fallback 30% (Sedang · P2, P5)
**Bukti:** setting mengizinkan 0–100 (`routers/settings.py:59-64`); `booking_flow.hold_fields` → `dp_amount=0`;
halaman publik `dp_required = status=="hold" and dp_amount>0` (`services/booking_public.py:343`) → "tanpa DP".
Scheduler `services/notifications.py:242-244` dan promosi `routers/payments.py:132-135` memakai
`dp_percent or 30` → E6: DP wajib dianggap Rp600.000 dari Rp2.000.000.
**Akibat:** pada konfigurasi DP 0%, setiap hold web otomatis dibatalkan setelah `hold_hours` dan tak pernah
terkonfirmasi kecuali dibayar ≥30%.
**Perbaikan:** DP 0% → booking langsung `confirmed` (bukan hold), hapus angka 30 tertanam.

### A1-21 — Webhook WA Meta tanpa autentikasi bila `app_secret` kosong (Sedang · P4)
**Bukti:** `routers/whatsapp.py:147-148` hanya memverifikasi tanda tangan bila `app_secret` terisi;
`services/whatsapp.py:671-674` mengembalikan `True` bila secret kosong; bawaan config `app_secret=""`
(`services/whatsapp.py:39`). Inbound memicu lead baru, auto-reply, event (`whatsapp.py:539-668`).
**Akibat:** saat provider `meta_cloud` tanpa secret, siapa pun dapat menyuntik pesan masuk → lead palsu &
balasan otomatis WA ke nomor sembarang (biaya & risiko blokir nomor). Bersyarat konfigurasi.
**Perbaikan:** fail-closed: tolak webhook publik bila `app_secret` kosong; peringatan di panel Integrasi.

### A1-22 — Kampanye WA bisa terkirim dua kali (Sedang · P5)
**Bukti:** `services/campaigns.py:25-30` cek `status in (sending, sent)` dari snapshot lalu `update_one({"id"})`
tanpa filter status; dipanggil manual (`routers/campaigns.py:185-191`) dan oleh scheduler
(`services/campaigns.py:63-71`). Tidak ada reaper `sending` untuk kampanye (bandingkan broadcasts yang ber-CAS,
`routers/broadcasts.py:154-171`); `campaign_recipients` tanpa indeks unik (`collections.json`).
**Akibat (dugaan):** klik ganda atau klik bersamaan dengan jadwal → blast ganda (biaya per pesan, risiko blokir);
kampanye terputus saat restart macet `sending` selamanya.
**Perbaikan:** `find_one_and_update({"id", "status": {"$in": ["draft","scheduled"]}}, {"$set": {"status": "sending"}})`;
unique `(campaign_id, target_id)`; reaper.

### A1-23 — Konversi penawaran tidak atomik & masa berlaku diabaikan (Sedang · P5, P1)
**Bukti:** `routers/quotations.py:263-266` cek `booking_id` kosong → insert booking (`:325`) → baru tandai
`converted` (`:326-328`) tanpa filter. Kunci hanya per armada → dua konversi paralel dengan armada berbeda =
dua booking dari satu penawaran (INV-19, *dugaan*). `accept`/`convert` (`:247-266`) tidak mengecek
`valid_until`; registri `QUO_STATUS` memuat `expired` (`services/quotations.py:15`) tetapi tidak ada penulis
(`status_literals.json`: `registry_never_written_literal=['expired']`). Booking hasil konversi memakai
`quo.get("origin")` yang tidak pernah ditulis (`:297`) → `origin=""` melewati validasi master INV-REF-02.
**Perbaikan:** CAS `{"id", "status":"accepted", "booking_id": None} → converting` sebelum insert; job/guard
kedaluwarsa; minta titik jemput saat konversi.

### A1-24 — Field & aktor pembatalan tidak seragam (Rendah · P1, P2)
**Bukti:** admin `routers/bookings.py:552-559` (`cancellation_reason`, `cancelled_by`=user id); tolak
`routers/booking_lifecycle.py:132-135` (+`rejected_at`); pelanggan `services/booking_public.py:460-464`
(`cancel_reason`, `cancelled_by="pelanggan"`); scheduler `services/notifications.py:262-264` (hanya
`hold_expired_at`, tanpa `cancelled_at`). Persetujuan/verifikasi menyimpan **email** sebagai aktor
(`routers/booking_lifecycle.py:100`, `routers/booking_admin.py:108,198`). Alasan pembatalan tidak dirender di
ERP (grep FE: hanya `features/public/BookingStatus.jsx:92`).
**Perbaikan:** satu helper `mark_cancelled(by, reason, kind)`; aktor selalu `user_id` + snapshot nama.

### A1-25 — Trip ganda per booking (Rendah · P5, dugaan)
`routers/dispatch.py:223-259`: `_trip_for` lalu insert, hanya di bawah kunci armada **yang dipilih** → dua assign
paralel dengan armada berbeda dapat membuat dua trip. `routers/driver.py:93-112` checkin via `booking_id` membuat
trip tanpa kunci. Tidak ada indeks unik parsial `trips.booking_id` untuk status aktif (`collections.json`).
`services/subcharter.py:102` lalu memilih trip sembarang. **Perbaikan:** unique parsial
`{booking_id}` untuk status ≠ cancelled; kunci per booking.

### A1-26 — Idempotensi WhatsApp masuk hanya di kode (Rendah · P5, dugaan)
`services/whatsapp.py:553-555` cek `wa_message_id` lalu baru insert di `:638`; `ensure_conversation`
(`:362-386`) cari-lalu-buat. Tidak ada indeks unik `messages.wa_message_id`/`(channel, contact_phone)`
(`server.py:244,258`). Pengiriman ulang webhook yang bersamaan → pesan/lead/auto-reply ganda.
**Perbaikan:** unique parsial `(wa_message_id, direction)`; upsert percakapan pada kunci telepon ter-normalisasi.

### A1-27 — Siklus hidup armada (Rendah · P3, P4)
`routers/vehicles.py:158-165` boleh `inactive`/`sold` walau ada booking `confirmed` mendatang (tak dicek);
`:195-206` hapus hanya dijaga `bookings` → `trips`, `maintenance_records`, `subcharters`, `locations`,
`schedule_shares.vehicle_ids` yatim; plat unik hanya cek kode, peka spasi/huruf (`:62-64,146-150`), tanpa indeks;
kode armada manual tak dicek duplikat (`:79`), `_next_code` scan-lalu-tulis (`:28-33`). Rename armada tidak
memperbarui `bookings.vehicle_name` (snapshot; sama untuk sopir & pelanggan — wajar sebagai snapshot, tapi tidak
terdokumentasi kapan basi).

### A1-28 — Hapus sopir (Rendah · P3)
`routers/drivers.py:168-187` hard delete bila tak ada booking aktif — `trips`, `driver_fee_entries`,
`driver_payouts`, `driver_withdrawals` (titik sambung A2) tetap merujuk `driver_id` yang hilang; akun login
(`users`, role driver) tetap aktif → lihat A1-03. **Perbaikan:** nonaktifkan (soft) alih-alih hapus.

### A1-29 — Master titik jemput/destinasi di-join lewat nama (Rendah · P3)
`routers/pickup_points.py:97` dan `:213-215` (rename) serta merge `:128-131`, `:250-256` menulis ulang
`bookings.origin/destination` (juga yang sudah `completed`), `leads`, `quotations` dengan kecocokan string
persis; `trips.dest_name`/geocode tidak ikut. Riwayat dokumen bisa berubah setelah terbit (render ulang dokumen
— titik sambung A2). **Perbaikan:** simpan `origin_id`/`destination_id` + snapshot nama; rename hanya mengubah master.

### A1-30 — Validasi lemah (Rendah · P1)
`schemas.py:439` `LeadCreate.customer_name`, `:475` `LeadActivityCreate.text`, `schemas_ops.py:63,69`
(`description`, `workshop`) tanpa `max_length` (bertentangan INV-STR-01). `routers/leads.py:202-213` mengubah
`phone` tanpa menghitung ulang `phone_normalized` (Contact 360 `routers/customers.py:81-83` & inbound WA memakai
kunci itu). `assigned_to` lead hanya dicek "user ada" (`leads.py:142-144,207`) — boleh sopir. PATCH perawatan
tidak memvalidasi `workshop_id` (`routers/maintenance.py:212`, bandingkan create `:167`). `LeadCreate.source`
bebas (tanpa enum).

### A1-31 — Uang & waktu kecil (Rendah · P7)
E5: `AddOn.amount: float` (`schemas.py:74`) + `total = money(base + Σ)` (`routers/bookings.py:215,308`) →
add-on 0,4+0,4 membuat INV-1 gagal. `cancellation_fee`/`refund_amount` disimpan float (`routers/bookings.py:555-556`);
`trips.revenue` float pada checkin (`routers/driver.py:108`); `paid_amount: 0.0`/`base_price` float pada konversi
(`routers/quotations.py:293-299`) — model menyatakan int-rupiah. E10: tanggal sub-charter disimpan string mentah
(`routers/subcharters.py:92-97,146-149`), perbandingan string `"…+00:00" < "….000Z"` untuk instans yang sama → batas
anti-overlap (`services/subcharter.py:57-58`) tidak tepat bila format bercampur.

### A1-32 — Kunci dedupe event terlalu lebar (Rendah · P5)
`routers/dispatch.py:292-293` `booking.departure_confirmed:{booking_id}` → konfirmasi keberangkatan ulang
setelah jadwal ulang tidak mengirim WA; `routers/bookings.py:677-678` `booking.rescheduled:{id}:{start}` →
jadwal ulang kembali ke jam semula tidak terkirim. **Perbaikan:** sertakan `start_datetime`/revisi pada kunci.

### A1-33 — Privasi & retensi (Rendah · P4; hal hukum perlu dikonfirmasi ke konsultan)
`services/schedule_share.py:29` default visibilitas `customer=True` pada tautan publik yang boleh tanpa batas
waktu (`routers/shares.py:165-166`); `events.payload` (nama, telepon) dan `messages` disimpan tanpa TTL
(`services/events.py:89-95`); `bookings.created_ip` (`services/booking_public.py:221`) dikembalikan API ERP.
UU PDP 27/2022: minimisasi & retensi.

### A1-34 — Drift dokumen & registri (Rendah · P1)
`docs/03_DATA_MODEL.md:55` `trips.status` tanpa `cancelled` (ditulis `services/trips.py:485`,
`notifications.py:270`); `:30` `users.role` tanpa `marketing_admin`; blok INV tergandakan `:175-188`;
INV-10 dokumen memuat `driver_name`, skrip tidak (`scripts/verify_data_integrity.py:229-235`);
`drivers.status` registri `on_trip/resting` tak pernah ditulis literal (`status_literals.json`); `bookings.status`
`draft` di FE (`frontend/src/lib/statusLabels.js:7`) tak pernah ditulis; `conversations.snooze_until` ditulis
(`routers/inbox.py:124-125`) tanpa pembaca/job (percakapan "ditunda" tak pernah dibuka kembali otomatis);
`lead.quotation_amount` tak diperbarui saat penawaran dibuat.

### A1-35 — FE Dashboard marketing (Rendah · P6)
`frontend/src/features/app/Dashboard.jsx` merender KPI "Pemasukan Bulan Ini" & "Piutang" untuk `role !== "driver"`
(termasuk marketing), tetapi backend hanya mengirimnya untuk owner/ops (`routers/dashboard.py:90-93`) → tampil Rp0.

---

## 4. Titik sambung ke sudut lain
- **A2:** A1-02 (bukti bayar), A1-04 (komisi payroll/Fleet ROI), A1-05 (refund/denda/void), A1-07 (COGS/AP mitra),
  A1-09 (biaya perawatan), A1-28 (fee/payout sopir yatim), A1-29 (render ulang dokumen).
- **B (empiris):** layak diukur di data seed/produksi: jumlah trip `revenue` ≠ total booking (A1-04), booking batal
  dengan `paid_amount>0` tanpa refund (A1-05), jendela perawatan tanggal-saja (A1-06), unit `on_trip` tanpa trip
  berjalan (A1-16), `customers.total_trips` (A1-18), review request `send_status=skipped` (A1-19).
- **C (multi-unit):** A1-10 (sopir antar-unit rombongan) dan A1-25 (trip per booking) relevan sebagai fondasi.

---

## 5. Hal yang diperiksa & ternyata baik
- **INV-4 armada**: semua jalur tulis booking aktif (create, rombongan, confirm, approve, approve-hold, reschedule,
  convert, dispatch, publik hold) mengecek bentrok + perawatan di dalam `vehicle_lock`
  (`routers/bookings.py:239-248`, `booking_admin.py:183-199`, `booking_public.py:242-248`, dst.).
- **CAS transisi status**: cancel/reject/approve/confirm/complete/hold-expiry/transisi trip memakai filter status
  (`write_sites.json` kolom `cas`; mis. `routers/bookings.py:562-568`, `services/trips.py:221,335`).
- **Booking publik**: harga dihitung ulang di server, promo dikonsumsi atomik + dilepas saat gagal,
  idempotency-key unik (`services/booking_public.py:121-124,236-262`); booking `request_only` tidak mengunci unit.
- **Token publik**: status booking (24 B), share trip/jadwal (24 B, unik, revoke/410), review/preview — tidak
  dapat ditebak; payload jadwal publik lewat allowlist tanpa nominal/kontak pelanggan
  (`services/schedule_share.py:133-156`), `no-store` + `noindex` (`routers/shares.py:194-199`); batas periode WIB.
- **Scope sopir** untuk bookings/drivers/trips/driver-workspace (bila pemetaan benar) dan penyembunyian
  `revenue/profit` dari sopir (`routers/trips.py:25,46-47`).
- **Penyelesaian trip SSOT**: odometer akhir < awal ditolak (`services/trips.py:203-210`; E7 hanya menunjukkan
  `compute_distance` murni yang memang dijaga pemanggil), odometer armada `$max`, fee sekali per trip (unique
  `driver_fee_entries.trip_id`, `server.py:325-328`).
- **Hold kedaluwarsa** tidak membatalkan booking yang buktinya sedang diverifikasi (`notifications.py:246-261`);
  admin cancel/reject menolak bila ada bukti pending; reject menolak bila sudah ada pembayaran.
- **Identitas pelanggan**: unique parsial `customers.phone_normalized` + penanganan `DuplicateKeyError`
  (`identity.py:81-90`, `routers/customers.py:52-60,148-152`).
- **INV-7** tahap lead dijaga di create & endpoint stage; `LeadUpdate` tidak memuat `stage`.
- **Webhook**: OpenWA fail-closed tanpa key (`routers/whatsapp.py:195-203`), GPS fail-closed tanpa secret
  (`routers/gps.py:45-52`), webhook publik ditolak bila provider bukan Meta (`routers/whatsapp.py:145-146`).
- **Status armada** `on_trip/maintenance` tidak bisa diset dari master (`routers/vehicles.py:159-162`);
  hapus armada/pelanggan/sopir dijaga booking aktif.
- **Skema iklan/landing**: unique `landing_pages.slug`, `leads.lp_dedupe_key`, `platform_leads.leadgen_id`,
  `conversion_events(provider,event_key)`, `ad_touches.click_id` (sparse) — idempotensi tingkat DB ada
  (dengan catatan A1-11).
- **Kalender** (bulan/rentang) sudah memakai batas hari WIB (`routers/bookings.py:85-99`).

---

## 6. Lampiran — eksperimen
`putaran1/a1/exp_pure.py` (fungsi murni, tanpa DB/jaringan). Ringkasan keluaran (`exp_pure.out`):
E1 jendela perawatan tanggal-saja tidak memblok 3 dari 4 kasus · E2 dispatch: jemput 05:00 WIB tampil di papan
hari sebelumnya · E3 attention: 1 Des 05:00 WIB hilang dari Desember · E4 `0062…` salah normalisasi ·
E5 INV-1 gagal dengan add-on pecahan · E6 DP 0% → scheduler menuntut 30% · E7 `compute_distance` (dijaga
pemanggil — bukan temuan) · E8 tugas besok subuh masuk "Hari ini" · E9 nomor penawaran tahun UTC ·
E10 perbandingan string tanggal campuran.
