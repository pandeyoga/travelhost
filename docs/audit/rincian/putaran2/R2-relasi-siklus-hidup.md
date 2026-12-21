# R2 — Relasi antar-data & siklus hidup (mesin status) — Audit Data RahazaTrans Putaran 2

| | |
|---|---|
| Tanggal | 2026-12-16 |
| Kode | snapshot baca-saja **@ 9e4bb3d** (`<folder-kerja-audit>/src`); semua rujukan `berkas:baris` relatif root snapshot |
| Sudut | R2 — model ER **aktual** (dari kode, bukan niat), mesin status aktual, model ideal, invarian lintas entitas |
| Bukan cakupan | R1 akar/standar integritas, R3 keamanan, R4 eksperimen non-happy, R5 desain ideal multi-unit |
| Metode | baca kode penuh jalur tulis domain inti; matriks penulis status dari inventaris AST (`putaran2/r2/status_writers.py` → `status_writers.out`); 6 eksperimen fungsi murni tanpa DB (`putaran2/r2/exp_r2_pure.py` → `exp_r2_pure.out`, dijalankan `python -I -B`, jumlah `.pyc` di snapshot tetap 158); riset web baca-saja (§7) |
| DB | tidak dipakai (tidak ada DB dibuat/dibaca) |
| Sudah diperbaiki setelah snapshot (dicatat, tidak dinilai ulang) | E-01/E-02/E-03 akses; B-01/A2-03 (E-06/E-07) validasi pembayaran; E-19 dedupe null; E-20 rule otomasi; E-21 seed/owner; kalender multi-hari |

Skema ID: **R2-xx** cacat · **I-xx** invarian · **AR2-x** akar khusus sudut ini (dipetakan ke AM-x putaran 1).

---

## 0. Ringkasan untuk pemilik

**Pertanyaan R2:** apakah data yang saling terkait (booking ↔ trip ↔ pembayaran ↔ invoice ↔ fee sopir ↔ sub-charter …)
tetap konsisten sepanjang "umur" sebuah pesanan — dari permintaan sampai lunas/batal?

**Kabar baik.** Perubahan status booking dan trip sudah dijaga dengan baik: semua 11 jalur yang *mengubah* status booking
memakai "cek-dan-ubah atomik" (CAS), sehingga booking yang sudah batal **tidak bisa hidup lagi** lewat status. Trip hanya
bisa maju, fee sopir dijamin sekali per trip oleh indeks unik database, pencairan & payroll memakai CAS.

**Masalahnya ada di "anak-anak" pesanan.** Aturan "kalau booking batal, apa yang terjadi pada invoice, sub-charter,
bukti transfer, trip yang sedang jalan" ditulis ulang di tiap tombol/jalur, dan hanya jalur **Batalkan oleh admin** yang
lengkap. Akibat paling nyata:

1. **Pelanggan bisa ditagih untuk pesanan yang sudah batal** (R2-01, Tinggi). Booking "Menunggu DP" yang dibatalkan otomatis
   (batas DP lewat), ditolak, atau dibatalkan pelanggan **tidak membatalkan invoice DP-nya**. Invoice DP jatuh tempo 3 hari,
   hold hangus 24 jam → hari ke-4 sistem mengirim WA "invoice … telah jatuh tempo. Mohon segera melakukan pelunasan".
2. **Uang lebih bayar bisa tercatat tanpa kewajiban mengembalikan** (R2-03, Tinggi bersyarat): pesanan yang sudah dibayar saat
   masih "Menunggu Persetujuan" lalu disetujui dengan harga lebih murah → terbayar > total, status "Lunas", selisih hilang dari radar.
3. **Satu kolom menyimpan banyak arti**: "status pembayaran" booking batal tampil "DP"/"Denda ditahan" padahal tidak ada
   denda yang dicatat (R2-08); "status armada" mencampur *dijual/nonaktif* dengan *sedang jalan/di bengkel* sehingga
   pesanan baru bisa dibuat untuk unit yang sudah dijual (R2-06).
4. **Unit mitra punya dua buku jadwal terpisah** (booking & sub-charter) dan sub-charter bisa dibuat/dikonfirmasi untuk booking
   yang sudah batal → biaya sewa mitra (COGS) atas pesanan batal (R2-05).
5. **Membatalkan pesanan yang sedang berjalan ikut membatalkan trip di jalan** (R2-07): armada "dibebaskan" padahal masih membawa
   penumpang, fee sopir tidak terkredit, kilometer tidak tercatat.

**Angka:** 18 cacat R2 — **Tinggi 2 · Sedang 11 · Rendah 5** (Kritis 0). 20 invarian lintas entitas didaftar (§5); hanya 2 yang
(sebagian) ditegakkan database, 10 dijaga kode aplikasi saja (kebanyakan parsial), 8 tidak ditegakkan sama sekali.

**Rekomendasi inti (untuk engineer):** jadikan **Booking agregat** dengan **satu layanan penulis** untuk setiap transisi
(setujui/batal/hangus/selesai) yang menjalankan semua efek ke anak (invoice, trip, sub-charter, bukti, promo) dalam satu
"saga" ber-jejak; simpan **buku besar uang per booking** (penerimaan/refund/denda/penyesuaian, append-only) sebagai sumber
`paid_amount` dan alokasi invoice; pisahkan status operasional dari status keuangan; tambah **buku reservasi sumber daya**
tunggal (armada sendiri + unit mitra + sopir) dengan indeks unik; rekonsiliasi harian atas invarian I-01…I-20.

---

## 1. Model ER AKTUAL (dari kode)

### 1.1 Diagram (inti; label = cara relasi benar-benar dijaga)

```mermaid
erDiagram
  CUSTOMER ||--o{ BOOKING : "customer_id; dicek saat tulis; hapus customer DIBLOK bila ada booking"
  LEAD }o--o| CUSTOMER : "converted_/linked_customer_id; hapus customer TIDAK cek -> yatim"
  LEAD ||--o{ QUOTATION : "lead_id opsional; hapus lead TIDAK cek -> yatim"
  QUOTATION |o--o| BOOKING : "quotation.booking_id + booking.quotation_id; tanpa unik"
  VEHICLE |o--o{ BOOKING : "vehicle_id null saat pending; hapus armada diblok bila ada booking"
  DRIVER |o--o{ BOOKING : "driver_id; hapus sopir diblok hanya bila booking aktif"
  BOOKING ||--o{ TRIP : "booking_id; kode anggap 0..1 aktif, DB tanpa unik"
  VEHICLE |o--o{ TRIP : "vehicle_id; bisa beda dari booking.vehicle_id"
  DRIVER |o--o{ TRIP : "driver_id; bisa beda dari booking.driver_id"
  BOOKING ||--o{ PAYMENT : "booking_id; booking.paid_amount = cache inc/recompute"
  BOOKING ||--o{ INVOICE : "booking_id; alokasi IMPLISIT rentang paid_before..+amount"
  BOOKING ||--o{ PAYMENT_PROOF : "booking_id; booking.proof_status = cermin tunggal"
  PAYMENT_PROOF |o--o| PAYMENT : "payment_id + idempotency proof:id (unik parsial)"
  BOOKING ||--o{ SUBCHARTER : "booking_id; TANPA cek status booking"
  PARTNER ||--o{ SUBCHARTER : "partner_id"
  SUBCHARTER |o--o| EXPENSE : "expense_id COGS; dihapus permanen saat batal"
  SUBCHARTER |o--o{ PARTNER_SETTLEMENT : "subcharter_id nullable; tanpa batas sisa"
  TRIP ||--o| DRIVER_FEE_ENTRY : "trip_id UNIK parsial (satu-satunya FK berindeks unik)"
  DRIVER_FEE_ENTRY ||--|| EXPENSE : "expense akrual gaji_driver"
  DRIVER ||--o{ DRIVER_WITHDRAWAL : "driver_id; melunasi fee FIFO per nominal, tanpa tautan"
  DRIVER ||--o{ DRIVER_PAYOUT : "driver_id; trip dihitung per periode, tanpa tautan"
  BOOKING |o--o{ EXPENSE : "booking_id opsional"
  TRIP |o--o{ EXPENSE : "trip_id opsional; tidak dicek sejalan booking_id"
  VEHICLE ||--o{ MAINTENANCE : "vehicle_id; hapus armada TIDAK cek perawatan"
  WORKSHOP |o--o{ MAINTENANCE : "workshop_id + salinan nama; hapus bengkel tanpa cek"
  TRIP ||--o{ TRIP_SHARE : "trip_id; token hidup lepas dari status trip"
  TRIP ||--o{ LOCATION : "trip_id"
  CUSTOMER |o--o{ CONVERSATION : "customer_id/lead_id; tanpa cek saat hapus"
  CONVERSATION ||--o{ MESSAGE : "conversation_id (INV-23)"
  EVENT ||--o{ AUTOMATION_RUN : "event_id; dedupe rule:event"
  BOOKING ||--o{ EVENT : "ref_type/ref_id polimorfik"
```

Catatan: **kwitansi** bukan entitas — `payments.receipt_no` ditempel saat terbit (`backend/routers/invoices.py:336-371`).
**Rombongan** bukan entitas — `bookings.group_id/group_size/group_index` tanpa dokumen induk (`backend/routers/bookings.py:318-350`).
**Add-on & promo**: `bookings.add_ons[]` salinan `{label, amount}` tanpa tautan ke master `addons` (snapshot — benar untuk harga);
promo = `promo_id/promo_code/promo_discount` + kuota `promos.used_count` (`backend/services/promos.py:213-235`).

### 1.2 Tabel relasi aktual

Kolom: **Kard.** kardinalitas aktual · **Pemegang** sisi yang menyimpan referensi · **Cek tulis** apakah keberadaan
(dan keadaan) target dicek saat ditulis · **Hapus/batal target** apa yang terjadi · **Salinan** denormalisasi & sinkronnya.

| Relasi | Kard. | Pemegang | Cek tulis | Hapus/batal target | Salinan & sinkron | Bukti @ 9e4bb3d |
|---|---|---|---|---|---|---|
| booking → customer | N:1 | booking | ada (`find_one`), keadaan tidak relevan | hapus customer **restrict** (ada booking) | `customer_name` **hanya saat insert**, tak pernah disegarkan (inventaris: 5 situs, semuanya insert) | `backend/routers/bookings.py:162-164,231`; `backend/routers/customers.py:159-170` |
| booking → vehicle | N:0..1 | booking | ada; **status armada (sold/inactive) TIDAK dicek** kecuali dispatch & katalog publik | hapus armada restrict (booking apa pun) | `vehicle_name` disegarkan saat approve/assign/reschedule, **tidak** saat rename master | `backend/routers/bookings.py:165-167`; `backend/services/booking_search.py:31,56`; `backend/routers/dispatch.py:181`; `backend/routers/vehicles.py:195-206` |
| booking → driver | N:0..1 | booking | ada; bentrok sopir dicek di create/approve/reschedule/assign/PATCH; `driver_lock` hanya PATCH | hapus sopir restrict **hanya** bila booking pending/hold/confirmed/ongoing → booking selesai/batal yatim | `driver_name` disegarkan saat assign/PATCH | `backend/routers/drivers.py:168-187`; `backend/routers/bookings.py:408-438` |
| booking ↔ quotation | 1:0..1 (niat) | keduanya | `quo.booking_id` dicek di Python, tanpa CAS/unik (E-22) | booking batal → quotation tetap `converted`, lead tetap `won` | `customer_name`, `total` disalin | `backend/routers/quotations.py:258-342` |
| booking → group | N:1 (tanpa induk) | booking | — | batal satu anak tidak mengubah `group_size` | `group_size` hanya saat insert | `backend/routers/bookings.py:318-350` |
| trip → booking | N:1 (niat 1:0..1 aktif) | trip | booking dicek `DISPATCHABLE` **sebelum** kunci, update booking tanpa filter status | batal booking → trip non-terminal (termasuk **on_trip**) dibatalkan | `revenue` salinan total saat insert, tak pernah disegarkan (E-11); `dest_name` disegarkan di reschedule; `dest_lat/lng` **tidak** ikut PATCH destinasi | `backend/routers/dispatch.py:68-74,171-174,218-259`; `backend/routers/driver.py:91-112`; `backend/services/trips.py:476-493`; `backend/routers/bookings.py:404-407,659-661` |
| trip → vehicle/driver | N:1 | trip | assign dicek bentrok via **booking** (bukan trip) | hapus armada tidak cek trip | — | `backend/services/availability.py:93-132` |
| payment → booking | N:1 | payment | booking ada & `status != cancelled` (atomik di filter `$inc`) | booking tak bisa dihapus (tak ada endpoint) | `booking.paid_amount` = cache (`$inc` atomik + `recompute_booking_payment` di 3 jalur) | `backend/routers/payments.py:37-69`; `backend/services/finance.py:41-53` |
| invoice → booking | N:1; ≤1 terbuka non-denda (niat) | invoice | booking ada & tidak batal; mutex `invoice:{booking}` + `_open_unpaid` | batal **admin** → void terbuka; batal lain (penyapu, publik, tolak) → **tidak** | `customer_name`, `booking_code`, `subtotal`, `paid_before` beku saat terbit | `backend/routers/invoices.py:102-161`; `backend/services/booking_cancel.py:24-27` |
| invoice ↔ payment | N:M **implisit** | — (dihitung) | — | refund menurunkan `paid_amount` → alokasi invoice lama ikut turun | — | `backend/services/documents.py:310-332`; `backend/services/finance_automation.py:144-212` |
| payment_proof → booking | N:1 | proof | booking ada, `status ∉ {cancelled,pending}` (cek-lalu-tulis); **tanpa** batas 1 pending | — | `booking.proof_status` = status bukti **terakhir disentuh** | `backend/routers/booking_public.py:255-279`; `backend/services/booking_public.py:399-449`; `backend/routers/booking_admin.py:81-134` |
| subcharter → booking | N:1 | subcharter | booking **ada**, status **tidak dicek** (create & confirm) | batal/jadwal ulang booking tidak menyentuh sub-charter (E-10) | `booking_code`, `partner_name`, `vehicle_label` beku | `backend/routers/subcharters.py:74-122,178-196` |
| subcharter → vehicle (unit mitra) | N:0..1 | subcharter | bentrok dicek **hanya** terhadap sub-charter lain | — | — | `backend/services/subcharter.py:49-61` |
| partner_settlement → subcharter/partner | N:0..1 / N:1 | settlement | ada; tanpa batas sisa AP (E-10) | hapus mitra restrict bila sub-charter non-batal/armada; settlement tak dicek | `partner_name` | `backend/routers/partners.py:85-134` |
| driver_fee_entry → trip | 0..1:1 | entry | **indeks unik parsial `trip_id`** | trip selesai tak bisa batal (aman); tanpa status pembalikan | `driver_name`, `booking_code` | `backend/services/trips.py:266-290`; `backend/server.py:325-328` |
| driver_fee_entry → expense | 1:1 | keduanya | idempoten `find_one` (tanpa unik) | — | — | `backend/services/driver_fee_ledger.py:21-41` |
| driver_withdrawal ↔ fee | N:M **implisit** (FIFO nominal) | — | saldo dicek di `named_lock` per sopir | hapus sopir tak cek (E-47) | `driver_name`, rekening diketik bebas (E-16) | `backend/routers/driver_fees.py:66-97`; `backend/services/driver_fee_ledger.py:52-70` |
| driver_payout ↔ trip | N:M **implisit** (periode + `completed` + tanpa fee) | — | cek tumpang-tindih periode tanpa kunci (E-42) | — | `driver_name`, `snapshot_comp` | `backend/routers/payroll.py:81-95` |
| expense → booking/trip | N:0..1 | expense | keduanya dicek ada; **tidak** dicek `trip.booking_id == booking_id` | — | `booking_code` | `backend/routers/expenses.py:34-64` |
| maintenance → vehicle/workshop | N:1 / N:0..1 | maintenance | ada (`must_exist`) | hapus armada tak cek perawatan; hapus bengkel **tanpa cek** | `vehicle_name`, `workshop` beku | `backend/routers/maintenance.py:153-196`; `backend/routers/workshops.py:75-84` |
| lead → customer; quotation → lead | N:0..1 | lead/quotation | ada | hapus lead: cascade `lead_activities` saja; quotation/conversation `lead_id` yatim | `customer_name` | `backend/routers/leads.py:223-238` |
| conversation → customer/lead; message → conversation | N:0..1 / N:1 | anak | `must_exist` (INV-REF-01) | hapus customer/lead tak cek percakapan | `contact_name/phone` | `scripts/guardrails/verify_reference_integrity.py` probe conversation |
| event/automation_run | polimorfik | event | — | tidak pernah di-purge | payload salinan | `backend/services/events.py:80-95` |
| trip_share → trip; schedule_share → vehicles[] | N:1 / N:M | share | trip ada; `vehicle_ids` dicek | share tetap aktif s.d. kedaluwarsa walau trip batal/selesai | `vehicle_name` beku | `backend/routers/shares.py:47-68,150-160` |

### 1.3 Registri relasi yang **dipercaya kode** vs perilaku tulis nyata

| Registri | Isi | Selisih dengan perilaku tulis |
|---|---|---|
| Penjaga hapus master (router) | vehicle→bookings; driver→booking aktif; customer→bookings; partner→subcharter non-batal & armada; lead→won/quotation converted; workshop: tidak ada | Penjaga hanya melihat **satu** koleksi anak. Tidak ada yang melihat trips, maintenance, fee/pencairan/payout, settlement, conversations, quotations (E-47, E-48, E-57) |
| `scripts/verify_schema.py:67-108` (FK, gate) | `bookings.driver_id`, `trips.driver_id` "nullable tapi wajib ada bila diisi"; `maintenance_records.vehicle_id` wajib | `delete_driver` **mengizinkan** menghapus sopir yang dirujuk booking selesai/batal & trip → verify_schema MERAH setelah tindakan sah; FK list **tanpa** `driver_fee_entries.*`, `driver_withdrawals.driver_id`, `conversations.customer_id/lead_id`, `bookings.quotation_id` |
| `scripts/verify_data_integrity.py:313-358` (INV-25/26) | INV-25 hanya cek sopir untuk booking **aktif**; INV-26 "armada ber-trip aktif (termasuk standby) wajib on_trip" | INV-25 bertentangan dengan verify_schema (dua definisi FK sopir). INV-26 bertentangan dengan dispatch yang **sengaja** tidak menandai armada saat trip standby (`backend/routers/dispatch.py:260-261`) → eksperimen R2-E5. Keduanya dijalankan **hanya pada seed bersih** (`scripts/seed_reset.sh:28-29`), tidak pada data nyata |
| `scripts/guardrails/_common.py:84-99,302-332` (purge cascade uji) | booking → payments, invoices, expenses, trips, proofs(+media), locations, trip_shares, notifikasi, review_requests | **Tanpa** `driver_fee_entries`, `driver_withdrawals`, `subcharters`, `partner_settlements`, ekspense akrual fee via trip, `quotations.booking_id` → sesuai E-65 (yatim setelah reseed) |
| `scripts/guardrails/verify_reference_integrity.py` (INV-REF-01) | probe 30+ referensi "hantu" & enum liar | Hanya **keberadaan** target. Tidak ada probe **keadaan** target: sub-charter ke booking batal, booking ke armada terjual, pembayaran ke booking pending, verifikasi bukti `rejected` |
| `scripts/verify_cross_entity.py` (CE1/CE2) | sopir dobel via dispatch; payroll tumpang-tindih (berurutan) | Tidak menguji rombongan, PATCH, checkin, paralel (E-24) |
| `scripts/verify_state_machine.py` (SM1-5) | assign→cancel, complete, geofence, AR, bayar ke batal | Tidak menguji jalur batal non-admin (penyapu/publik/tolak) → anak invoice/sub-charter (R2-01) |

---

## 2. Mesin status AKTUAL

Sumber: `putaran2/r2/status_writers.out` (dari `inventaris/write_sites.json`, dikonfirmasi baca kode). "CAS" = filter
memuat status asal.

### 2.1 Booking (`bookings.status`, 16 situs tulis — **semua 11 situs update ber-CAS**)

| Transisi | Penulis (berkas:baris) | Penjaga |
|---|---|---|
| ∅ → pending | `backend/services/booking_public.py:181,248,252` | web request-only / mode ops_approval |
| ∅ → hold | `backend/routers/bookings.py:217-223,248`; `:333-351` (grup); `backend/services/booking_public.py:183-186` | require_dp / hold_dp |
| ∅ → confirmed | `backend/routers/bookings.py:217,248,351`; `backend/routers/quotations.py:303,325` | — |
| pending → confirmed | `backend/routers/booking_lifecycle.py:98-105` (approve: armada+harga wajib); **`backend/routers/bookings.py:468-503` (`/confirm`: armada & harga TIDAK wajib)** | CAS `pending` / `pending,hold` |
| pending → hold | `backend/routers/booking_admin.py:193-199` | CAS `pending` |
| pending/hold → cancelled | `backend/routers/booking_lifecycle.py:132-135` (tolak, tolak bila paid>0); `backend/services/booking_public.py:460-464` (pelanggan) | CAS |
| hold → confirmed | `backend/routers/payments.py:132-147` (DP terpenuhi); `/confirm` manual | CAS `hold` |
| hold → cancelled | `backend/services/notifications.py:262-264` (penyapu, `proof_status != pending`) | CAS |
| any¬(completed,cancelled) → cancelled | `backend/routers/bookings.py:562-563` (admin, **termasuk `ongoing`**) | CAS |
| confirmed → ongoing | `backend/services/trips.py:354` | CAS |
| confirmed/ongoing → completed | `backend/services/trips.py:234-236`; `backend/routers/booking_lifecycle.py:171-172` | CAS |
| `draft` | ada di registri (`frontend/src/lib/statusLabels.js:7`, `docs/03_DATA_MODEL.md:53`, `scripts/verify_schema.py:123`) — **tak pernah ditulis** | — |

**Kebangkitan via status: terbantah.** Tidak ada penulis yang keluar dari `cancelled`/`completed`. **Kebangkitan lewat
pintu samping: ada**, bukan pada status booking tetapi pada data yang tergantung padanya (lihat R2-01, R2-05, R2-13, R2-16).

```mermaid
stateDiagram-v2
  [*] --> pending: web request-only / ops_approval
  [*] --> hold: ERP require_dp / web hold_dp / grup
  [*] --> confirmed: ERP / grup / konversi penawaran
  pending --> confirmed: approve (armada+harga) / confirm (TANPA armada)
  pending --> hold: approve-hold
  pending --> cancelled: tolak / batal pelanggan / batal admin
  hold --> confirmed: bayar >= DP / confirm manual
  hold --> cancelled: penyapu (tanpa pembukuan) / batal pelanggan / tolak / batal admin
  confirmed --> ongoing: trip mulai
  confirmed --> completed: trip selesai / tutup ops
  confirmed --> cancelled: batal admin (pembukuan lengkap)
  ongoing --> completed: trip selesai / tutup ops
  ongoing --> cancelled: batal admin (trip on_trip ikut batal)
  completed --> [*]
  cancelled --> [*]
  note right of pending : draft ada di registri FE/dokumen, tak pernah ditulis
```

### 2.2 `bookings.payment_status` (10 penulis, 5 dinamis lewat `derive_payment_status`)

Nilai ditulis: `belum_bayar`, `dp`, `lunas` (`backend/services/finance.py:14-26`). `selesai` **tidak pernah ditulis** sejak
RC-02 tetapi masih di `frontend/src/lib/statusLabels.js:39-44`, `frontend/src/lib/bookingRules.js:29`,
`backend/services/calendar_export.py:25` dan definisi INV-3 di `docs/03_DATA_MODEL.md:159`. Status ini adalah **rasio
terbayar/total tanpa melihat status operasional**: untuk booking batal berarti "uang tertahan / total" (R2-08); untuk hold
berarti "ada uang" walau < DP (FE menurunkan "DP kurang" sendiri, `statusLabels.js:45-51`).

```mermaid
stateDiagram-v2
  [*] --> belum_bayar
  belum_bayar --> dp: bayar (paid < total)
  belum_bayar --> lunas: bayar (paid >= total)
  dp --> lunas: bayar / harga turun (approve tanpa batas)
  lunas --> dp: refund / harga naik (reschedule, approve)
  dp --> belum_bayar: refund penuh
  lunas --> belum_bayar: refund penuh
  note right of lunas : pada booking BATAL nilai ini = rasio uang tertahan, bukan status pelunasan
```

### 2.3 Trip (`trips.status`, 6 penulis; maju-saja & CAS — **baik**)

`standby → to_pickup → on_trip → completed`; `standby → on_trip` (geofence); `* → cancelled` oleh batal booking
(`backend/services/trips.py:483-485`, termasuk `on_trip`) dan penyapu (`backend/services/notifications.py:270-272`, hanya
standby/to_pickup). Penulis: insert `backend/routers/dispatch.py:252-258`, `backend/routers/driver.py:104-112` (checkin
membuat trip bila belum ada — tanpa kunci, E-55); transisi `backend/services/trips.py:312-340`; selesai `:181-226`.
Registri `TRIP_STATUSES` di `backend/routers/trips.py:22` tanpa `cancelled` (E-62).

```mermaid
stateDiagram-v2
  [*] --> standby: assign dispatch / checkin (tanpa kunci)
  standby --> to_pickup: berangkat jemput
  standby --> on_trip: geofence / tombol
  to_pickup --> on_trip: penumpang naik
  to_pickup --> completed: checkout
  on_trip --> completed: checkout / tutup ops
  standby --> completed: tutup ops (force)
  standby --> cancelled: batal booking / penyapu
  to_pickup --> cancelled: batal booking / penyapu
  on_trip --> cancelled: batal booking admin (penumpang di jalan)
  completed --> [*]
  cancelled --> [*]
```

### 2.4 Invoice (`invoices.status`, 7 penulis, 3 di antaranya **menghitung** status dengan aturan berbeda)

| Penulis | Aturan | Bukti |
|---|---|---|
| buat | `draft` (mutex + `_open_unpaid`) | `backend/routers/invoices.py:102-161` |
| invoice denda | lahir `paid`/`partial`/**`sent`** (tanpa pernah dikirim) | `backend/services/booking_cancel.py:55-83` |
| kirim WA | `draft → sent` (tanpa CAS) | `backend/routers/invoices.py:244-245` |
| manual | `draft↔sent`, `draft/sent/partial → void`, `void → draft` (tolak bila booking batal) | `backend/routers/invoices.py:32-33,272-316` |
| sinkron per pembayaran | non-void → `partial/paid`; **bisa turun `paid → partial`**, tak pernah ke `sent`; tanpa CAS | `backend/services/documents.py:321-332` |
| "Selaraskan" massal | non-void → `paid/partial/sent`; **turun `paid → sent`** (E-09) | `backend/services/finance_automation.py:144-149,193-212` |
| batal admin | `draft/sent/partial → void` (bukan invoice denda) | `backend/services/booking_cancel.py:24-27` |
| pemindai lewat tempo (pembaca) | `sent/unpaid/partial` — **`unpaid` tak pernah ditulis** | `backend/services/notifications.py:181-182` |

```mermaid
stateDiagram-v2
  [*] --> draft: buat
  [*] --> paid: denda (uang tertahan >= denda)
  [*] --> partial: denda (sebagian)
  [*] --> sent: denda (tanpa uang)
  draft --> sent: kirim WA / manual
  sent --> draft: manual
  draft --> partial: sinkron bayar
  draft --> paid: sinkron bayar
  sent --> partial: sinkron bayar
  sent --> paid: sinkron bayar
  partial --> paid: sinkron bayar
  paid --> partial: sinkron bayar setelah refund
  paid --> sent: Selaraskan (E-09)
  partial --> sent: Selaraskan
  draft --> void: manual / batal admin
  sent --> void: manual / batal admin
  partial --> void: manual / batal admin
  void --> draft: manual (bila booking tidak batal)
  draft --> [*]: hapus permanen
  void --> [*]: hapus permanen
```

### 2.5 Entitas lain

| Entitas.field | Nilai ditulis (penulis) | Temuan transisi | Bukti |
|---|---|---|---|
| `payment_proofs.status` | pending (insert), verified, rejected — **tanpa CAS** | `rejected → verified` diizinkan (hanya `verified` yang dihentikan); unggah tanpa batas 1 pending | `backend/routers/booking_admin.py:87-111,126-134`; `backend/services/booking_public.py:439` |
| `bookings.proof_status` (cermin) | pending/verified/rejected, tanpa CAS | cermin bukti **terakhir disentuh** → bisa `verified` saat bukti lain pending (R2-04) | `backend/routers/booking_admin.py:111,134`; `backend/services/booking_public.py:440-442` |
| `driver_withdrawals.status` | requested → paid / rejected, **CAS** | baik | `backend/routers/driver_fees.py:149-152,176-178` |
| `driver_payouts.status` | draft → approved → paid, **CAS**; hapus draft | baik; PATCH draft tanpa CAS (E-42) | `backend/routers/payroll.py:143-200` |
| `driver_fee_entries.status` | hanya `earned` | tidak ada pembalikan/koreksi | `backend/services/trips.py:282` |
| `maintenance_records.status` | scheduled/in_progress/done/cancelled, **tanpa CAS**, PATCH transisi bebas | `done → scheduled`, `cancelled → in_progress` (hidup lagi); `/complete` dari `cancelled` (E-14) | `backend/routers/maintenance.py:206-275` |
| `quotations.status` | draft, sent, accepted, rejected, converted; `expired` tak pernah ditulis; **tanpa CAS** | `accepted → rejected` diizinkan; tak ikut nasib booking | `backend/routers/quotations.py:208-255,326-328` |
| `leads.stage` | 9 penulis, `move_stage` bebas ke tahap mana pun tanpa CAS | `won` oleh `convert_lead` tanpa booking; tetap `won` saat booking batal | `backend/routers/leads.py:242-261,300-318`; `backend/routers/quotations.py:332-335` |
| `subcharters.status` | requested → confirmed → settled; requested/confirmed → cancelled; **tanpa CAS** (E-10) | dibuat/dikonfirmasi untuk booking batal | `backend/routers/subcharters.py:74-256` |
| `vehicles.status` | available, on_trip, maintenance, inactive, sold — **7 penulis**, 5 tanpa CAS | dua dimensi dalam satu field (R2-06) | `backend/services/trips.py:153-178`; `backend/routers/maintenance.py:48-62,192,236`; `backend/routers/vehicles.py:158-165` |
| `drivers.status` | online/offline (+resting/on_trip registri tak ditulis); 6 penulis tanpa CAS | tak ada lifecycle aktif/berhenti — sopir berhenti hanya bisa dihapus | `backend/services/refs.py:41`; `backend/routers/drivers.py:106,161` |

---

## 3. Register cacat R2

Rubrik severity brief. Kolom "Verifikasi": **kode** = jalur dibaca penuh di snapshot; **skrip** = `putaran2/r2/exp_r2_pure.py`
(fungsi murni/predikat direplikasi, bukan uji end-to-end); **dugaan** = butuh eksekusi paralel/DB untuk dibuktikan.

### 3.1 Jumlah

| Severity | Jumlah | ID |
|---|---|---|
| Kritis | 0 | — |
| Tinggi | 2 | R2-01, R2-03 |
| Sedang | 11 | R2-02, R2-04, R2-05, R2-06, R2-07, R2-08, R2-10, R2-11, R2-12, R2-13, R2-16 |
| Rendah | 5 | R2-09, R2-14, R2-15, R2-17, R2-18 |
| **Total** | **18** | |

### 3.2 Akar khusus R2 (AR2-x → AM-x putaran 1)

| AR2 | Akar | AM |
|---|---|---|
| AR2-a | **Tidak ada agregat/penulis tunggal per transisi.** Efek samping transisi (batal, setujui, selesai) ditulis ulang di tiap jalur; hanya sebagian jalur memanggil layanan efek (`post_cancellation`, `release_booking_resources`). | AM-6, AM-2 |
| AR2-b | **Turunan disimpan sebagai cermin tanpa pemilik** (`proof_status`, `paid_amount`, `vehicles.status`, `trips.revenue`, alokasi invoice) dan disegarkan oleh sebagian penulis saja. | AM-8 |
| AR2-c | **Satu field menyandikan beberapa dimensi** (`payment_status`, `vehicles.status`, `invoices.status=sent`, `leads.stage=won`). | AM-7 |
| AR2-d | **Relasi dicek keberadaannya, bukan keadaannya** (`must_exist`/`find_one` tanpa memeriksa status target). | AM-1 |
| AR2-e | **Registri relasi tersebar & saling bertentangan** (penjaga hapus, verify_schema, INV-25/26, purge cascade). | AM-10 |

### 3.3 Tabel cacat

| ID | Cacat | Sev | Bukti @ 9e4bb3d | Akibat | Akar | Aturan ideal | Tautan | Verifikasi |
|---|---|---|---|---|---|---|---|---|
| **R2-01** | **Invoice & anak lain tidak ikut batal pada 3 dari 4 jalur pembatalan.** Hanya batal admin yang mem-void invoice terbuka; **tolak** (`pending/hold`), **batal pelanggan**, dan **penyapu hold hangus** tidak. Invoice DP yang sudah `sent` tetap terbuka; pemindai lewat tempo hanya melihat status invoice (bukan booking) dan aturan otomasi bawaan mengirim WA "Mohon segera melakukan pelunasan". DP invoice jatuh tempo +3 hari, hold hangus +24 jam → skenario normal. "Kirim invoice WA" untuk booking batal juga memilih invoice terbuka itu. Sub-charter juga tidak ikut batal pada jalur mana pun (E-10). | **Tinggi** | void hanya `backend/services/booking_cancel.py:24-27` (dipanggil `backend/routers/bookings.py:570-571`); tolak `backend/routers/booking_lifecycle.py:117-150`; pelanggan `backend/services/booking_public.py:452-474`; penyapu `backend/services/notifications.py:262-279`; pemindai `:179-200` (`:181-182`); aturan `backend/services/automation.py:329-332`; jatuh tempo DP `backend/services/documents.py:89-90`; kirim WA `backend/routers/invoices.py:257-269` | Pelanggan menerima tagihan & pengingat untuk pesanan batal (dokumen tagihan salah terkirim); invoice ikut rekonsiliasi/daftar tagihan terbuka; ops bingung status pesanan | AR2-a | Satu layanan `cancel_booking(reason, actor, policy)` dipakai SEMUA jalur (admin, tolak, pelanggan, hangus); efek ke anak (void invoice, batal sub-charter, tutup bukti pending, cabut share, lepas promo, keputusan uang K-01) dalam saga ber-jejak; pemindai tagihan memfilter `booking.status` | E-05, E-08, E-10, K-01 | kode |
| **R2-02** | **Dua pintu persetujuan dengan aturan berbeda.** `POST /bookings/{id}/confirm` menerima `pending` tanpa armada & tanpa harga (pemesanan web *request-only*: `vehicle_id=None`, `total=0`) — `find_conflicts`/`find_maintenance_conflicts` mengembalikan `[]` untuk `vehicle_id` kosong — sedangkan `/approve` mewajibkan armada & harga. Endpoint tidak dipakai UI (API-only). | Sedang | `backend/routers/bookings.py:447-503` (`:481`, `:499`); `backend/services/availability.py:95-96,141-142`; request-only `backend/services/booking_public.py:157,179-181,195`; UI hanya `/approve` (`frontend/src/components/app/BookingApproveDialog.jsx:20-24`) | Booking `confirmed` Rp0 tanpa armada: melanggar INV-10 & `verify_schema` (`scripts/verify_schema.py:119-126` hanya membebaskan pending/draft/cancelled); WA konfirmasi terkirim tanpa unit/harga | AR2-a, AR2-d | Satu perintah `approve(booking, vehicle, price, mode)`; prasyarat status `confirmed`: armada aktif + total > 0 + snapshot; `/confirm` dihapus atau hanya `hold → confirmed` | E-62 | kode + skrip R2-E2 |
| **R2-03** | **Persetujuan tidak menjaga `paid ≤ total`.** Pembayaran ke booking `pending` diizinkan (hanya `cancelled` yang ditolak). `approve` (harga manual atau harga ulang unit lain) dan `approve-hold` (harga ulang bawaan) dapat menurunkan total di bawah terbayar; `reschedule` punya pengaman, kedua jalur ini tidak. | **Tinggi** (bersyarat, kemungkinan rendah) | bayar ke pending `backend/routers/payments.py:41-42,58-69`; approve `backend/routers/booking_lifecycle.py:69-82,98-103`; approve-hold `backend/routers/booking_admin.py:170-199`; pembanding `backend/routers/bookings.py:637-642` | `paid_amount > total_amount`, status "Lunas", **kelebihan bayar tanpa kewajiban refund tercatat**; invoice rentang rusak; AR tidak melihatnya | AR2-a | Invarian agregat I-03 di satu penulis harga: setiap perubahan total menolak/memaksa keputusan bila `total < Σ penerimaan bersih`; kelebihan → entri "kewajiban refund" | E-06, E-39, E-41 | kode + skrip R2-E1 |
| **R2-04** | **`booking.proof_status` cermin tunggal atas N bukti; bukti tanpa identitas transfer.** Unggah bukti tak dibatasi satu pending (form UI saja yang menyembunyikan); verifikasi/tolak bukti A menimpa cermin walau bukti B masih pending; penyapu hold memakai cermin → membatalkan hold dengan bukti B pending dan uang A tertahan; bukti `rejected` dapat diverifikasi kemudian; dua bukti atas satu transfer bisa menjadi dua `payments` (hanya dibatasi sisa tagihan). | Sedang | `backend/routers/booking_public.py:255-279`; `backend/services/booking_public.py:399-449` (`:440-442`); `backend/routers/booking_admin.py:87-111,126-134`; penyapu `backend/services/notifications.py:248,262-264`; UI-only guard `backend/services/booking_public.py:372` | Hold batal dengan uang masuk & bukti menggantung (pembayaran ke booking batal ditolak); potensi pencatatan ganda satu transfer | AR2-b | `proof_status` diturunkan (`exists pending proof`) bukan disimpan; unik parsial `payment_proofs(booking_id) where status=pending`; transisi bukti CAS `pending→verified/rejected` saja; bukti membawa referensi transfer (bank, tanggal, nominal) untuk dedupe | E-05, C-07 | kode + skrip R2-E3 |
| **R2-05** | **Satu aset, dua buku reservasi; sub-charter lepas dari keadaan booking.** Unit mitra (`vehicles.ownership=partner`) bisa menjadi `booking.vehicle_id` (dicek `find_conflicts` terhadap bookings) **dan** `subcharter.vehicle_id` (dicek hanya terhadap subcharters) — tak ada silang. "Armada yang melayani booking" punya 3 sumber (booking, trip, sub-charter). Sub-charter dibuat & dikonfirmasi (COGS) tanpa cek status booking; COGS memilih trip apa pun (termasuk batal). | Sedang (silang reservasi = dugaan; sub-charter atas booking batal = terbukti kode) | `backend/routers/subcharters.py:74-122` (`:77-79`), `:178-196`; `backend/services/subcharter.py:49-61,95-96`; `backend/services/availability.py:93-107`; jalur booking tidak menyaring `ownership` (grep `ownership` di `frontend/src` hanya muncul di `components/app/VehicleFormDialog.jsx` & `features/app/Vehicles.jsx`; backend booking tidak membacanya) | COGS sewa mitra atas pesanan batal masuk P&L; unit mitra bisa terjadwal dobel; laporan per armada salah | AR2-d | Buku reservasi tunggal `resource_reservations` (sumber: armada sendiri, unit mitra, sopir) dengan satu penulis + kunci; sub-charter = reservasi berjenis `partner_unit` yang wajib menunjuk booking aktif | E-10 | kode (+dugaan) |
| **R2-06** | **Lifecycle armada tidak ditegakkan pada booking; `vehicles.status` mencampur dua dimensi.** Create/rombongan/approve/approve-hold/reschedule/konversi tidak menolak unit `sold/inactive` (hanya dispatch & katalog publik). `vehicles.status` = lifecycle (available/inactive/sold) + operasional (on_trip/maintenance), 7 penulis: perawatan `in_progress` menimpa `on_trip`; selesai perawatan mengembalikan `available` tanpa melihat trip aktif; PATCH master boleh menulis `available` di atas `on_trip/maintenance`. | Sedang | `backend/services/booking_search.py:31,56`; `backend/routers/dispatch.py:181`; tanpa cek: `backend/routers/bookings.py:165-167,268-270,607-610`, `backend/routers/booking_lifecycle.py:58-60`, `backend/routers/booking_admin.py:166-168`, `backend/routers/quotations.py:268-270`; status `backend/routers/maintenance.py:48-62,192,236`; `backend/routers/vehicles.py:158-165`; `backend/services/trips.py:153-178` | Pesanan dikonfirmasi untuk unit terjual, gagal baru saat dispatch; papan armada menampilkan "Tersedia" untuk unit di jalan/bengkel | AR2-c | `vehicles.lifecycle` (active/inactive/sold, ditulis master) terpisah dari `availability` **turunan** (dihitung dari reservasi/trip/perawatan aktif); booking/reservasi menolak lifecycle ≠ active | E-57, E-31 | kode |
| **R2-07** | **Batal admin pada booking `ongoing` membatalkan trip yang sedang berjalan.** Batal hanya menolak `completed`; `release_booking_resources` mengubah semua trip non-terminal (termasuk `on_trip`) menjadi `cancelled`, membebaskan armada & sopir. | Sedang | `backend/routers/bookings.py:522-525,562-563,573`; `backend/services/trips.py:476-493` (`:483-485`) | Armada "tersedia" saat masih membawa penumpang (bisa dipesan lagi); fee sopir tak terkredit untuk kerja yang terjadi; km/odometer tak tercatat; tak ada status "dihentikan" untuk penagihan proporsional | AR2-a | Status `terminated_early` untuk booking `in_service`: trip ditutup (bukan dibatalkan) dengan odometer & fee proporsional; batal penuh hanya sebelum trip dimulai | E-05, E-31 | kode |
| **R2-08** | **`payment_status` & `payments.type` bermakna ganda.** Untuk booking batal, `payment_status` = rasio uang tertahan/total (`dp`/`lunas`) dan FE menamai "Denda ditahan" padahal jalur penyapu/pelanggan tidak mencatat denda; `selesai` mati tetapi masih di FE/ekspor kalender/INV-3; `payments.type` `dp` vs `settlement` ditentukan urutan bayar, bukan DP. | Sedang | `backend/services/finance.py:14-26`; `frontend/src/lib/statusLabels.js:39-51` (`:49`); `backend/services/calendar_export.py:25`; `frontend/src/lib/bookingRules.js:29`; `docs/03_DATA_MODEL.md:159`; `backend/routers/booking_admin.py:101` | Laporan & layar menyebut uang tertahan sebagai denda tanpa dasar; filter "belum lunas" FE masih memperlakukan `selesai` | AR2-c | Pisahkan: `booking.status` (operasional) vs posisi keuangan **turunan** dari buku besar (`unbilled/deposit_due/partially_paid/paid/overpaid/refund_due/settled`) + jenis entri (`receipt/refund/penalty_retained/adjustment`) | E-05, E-50, E-62 | kode + skrip R2-E4 |
| **R2-09** | **Registri relasi saling bertentangan & tak dijalankan pada data nyata.** `delete_driver` mengizinkan sopir yang dirujuk booking selesai/batal & trip dihapus → `verify_schema` (FK sopir wajib ada bila diisi) merah, INV-25 (hanya booking aktif) hijau; INV-26 menuntut armada `on_trip` untuk trip `standby` padahal dispatch sengaja tidak; integritas hanya dijalankan di seed bersih; FK/purge tanpa fee/pencairan/sub-charter. | Rendah | `backend/routers/drivers.py:168-187`; `scripts/verify_schema.py:67-108,113-123`; `scripts/verify_data_integrity.py:313-358`; `backend/routers/dispatch.py:260-261`; `scripts/seed_reset.sh:28-29`; `scripts/guardrails/_common.py:302-332` | Pelanggaran nyata tak terdeteksi; gate bisa merah palsu setelah tindakan sah | AR2-e | Satu registri relasi mesin-terbaca (koleksi, field, target, aksi hapus: restrict/archive/cascade/snapshot) yang dipakai penjaga hapus **dan** pemeriksa; pemeriksa dijalankan terjadwal pada DB produksi (baca-saja) | E-62, E-65, E-69 | kode + skrip R2-E5 |
| **R2-10** | **Aksi referensial tidak konsisten antar master (hapus keras dengan penjaga satu-koleksi).** Armada: cek bookings saja (perawatan, trip, lokasi, sub-charter yatim); sopir: aktif saja (fee, pencairan, payout, trip, akun yatim); customer: bookings saja (lead, penawaran, percakapan yatim); **bengkel: tanpa cek** (`maintenance.workshop_id` yatim); lead: cascade aktivitas, `quotation.lead_id`/`conversation.lead_id` yatim; dokumen keuangan bernomor dihapus permanen. | Sedang | `backend/routers/vehicles.py:195-206`; `backend/routers/drivers.py:168-187`; `backend/routers/customers.py:159-170`; `backend/routers/workshops.py:75-84`; `backend/routers/leads.py:223-238`; `backend/routers/invoices.py:319-328`; `backend/routers/maintenance.py:278-289` | Riwayat menampilkan "-"; utang ke sopir tanpa pemilik; nomor bolong | AR2-e | Master = **arsip (soft-delete)**, bukan hapus; `RESTRICT` bila dirujuk dokumen keuangan; `CASCADE` hanya untuk anak milik (aktivitas lead); dokumen legal memakai snapshot (K-10) | E-13, E-47, E-48, E-57 | kode |
| **R2-11** | **Salinan denormalisasi tanpa kebijakan penyegaran.** `customer_name` di booking/invoice/proof/fee hanya saat insert; `vehicle_name`/`driver_name` disegarkan sebagian; `trips.revenue` basi (E-11); **`trips.dest_lat/lng` tidak ikut PATCH destinasi booking** → geofence "tiba" & ETA memakai koordinat lama; `trip_shares.vehicle_name`, `group_size`, `customers.total_trips` basi. | Sedang | inventaris (situs tulis `*_name` — `putaran2/r2/status_writers.py` sumber yang sama); `backend/routers/bookings.py:404-407` vs `backend/routers/dispatch.py:224-233`; `backend/services/trips.py:441-454`; `backend/routers/shares.py:56-62` | WA "Anda telah tiba" bisa salah/terlambat setelah ganti tujuan; laporan per nama tidak cocok | AR2-b | Kebijakan per field: *snapshot beku* (dokumen legal), *join saat baca* (tampilan operasional), *turunan dengan penulis tunggal* (koordinat tujuan trip dari destinasi booking) | E-11, E-33, E-49 | kode |
| **R2-12** | **Lead & penawaran tidak mengikuti nasib booking.** `convert_lead` menandai `won` hanya karena customer dibuat; lead `won`/penawaran `converted` tetap walau booking hasil konversi dibatalkan; tahap lead bebas lompat (mis. `won → new`) tanpa CAS; `_set_status` penawaran tanpa CAS; `expired` tak pernah ditulis. | Sedang | `backend/routers/leads.py:242-261,300-318`; `backend/routers/quotations.py:208-255,326-335` | KPI konversi, tingkat menang, ROAS menggelembung | AR2-c, AR2-a | `lead.outcome` diturunkan dari booking terkait (won = ada booking non-batal); penawaran `converted` ↔ booking aktif; penjadwal `expired` | E-22, E-33, E-52 | kode |
| **R2-13** | **Perawatan tanpa mesin status.** PATCH mengizinkan transisi apa pun termasuk **`done → scheduled/in_progress`** dan **`cancelled → in_progress`** (hidup lagi) — hanya dicek bentrok jendela; `/complete` dari status apa pun (E-14); `in_progress` menimpa status armada `on_trip`. | Sedang | `backend/routers/maintenance.py:206-241` (`:214-216`), `:244-275`, `:192,236` | Biaya perawatan pindah periode / ganda; armada salah status | AR2-a | Tabel transisi: `scheduled→in_progress→done`, `scheduled/in_progress→cancelled`; `done/cancelled` terminal (koreksi = entri pembalik); CAS di setiap transisi | E-14 | kode |
| **R2-14** | **Balapan lintas agregat tanpa penjaga (dugaan).** (a) checkout trip vs batal booking: trip `completed` + fee terkredit sementara booking menjadi `cancelled` (CAS keduanya lolos pada urutan tertentu); (b) assign dispatch memeriksa status booking **sebelum** kunci dan menulis booking tanpa filter status → batal bersamaan dapat meninggalkan trip `standby` untuk booking batal. | Rendah | (a) `backend/services/trips.py:196,221,234-236,266-290` vs `backend/routers/bookings.py:562-563`, `backend/services/trips.py:483-485`; (b) `backend/routers/dispatch.py:171-174,199,218-259` | Fee sopir untuk pesanan batal; trip yatim menahan sopir/armada (E-31) | AR2-a | Transisi lintas booking↔trip lewat satu penulis dengan urutan kunci `booking → armada → sopir`; filter status di setiap tulis | E-55, E-31 | dugaan (kode) |
| **R2-15** | **Tautan pelacakan hidup lepas dari trip.** `trip_shares` tetap aktif (default 72 jam, maks 30 hari) setelah trip/booking batal/selesai dan tetap menyajikan jejak lengkap. | Rendah | `backend/routers/shares.py:47-68,81-120`; `backend/services/share_links.py:44-60` | Jejak perjalanan tetap dapat dibuka (privasi; UU PDP — perlu dikonfirmasi ke konsultan hukum) | AR2-a | Share mewarisi siklus trip: dicabut otomatis saat trip terminal + masa tenggang | E-61 | kode |
| **R2-16** | **Invoice: alokasi implisit + 3 penghitung status berbeda + status ambigu.** Alokasi = rentang `[paid_before, +amount]` atas agregat `paid_amount` yang bisa turun (refund); sinkron per bayar bisa `paid→partial`, sinkron massal `paid→sent`, batal admin `void`; `sent` berarti "terbit" (invoice denda lahir `sent`) sekaligus "terkirim"; pemindai memakai status hantu `unpaid`; `paid_at` tak diisi sinkron massal. | Sedang | `backend/services/documents.py:310-332`; `backend/services/finance_automation.py:144-149,193-212`; `backend/services/booking_cancel.py:61-83`; `backend/services/notifications.py:181-182` | Invoice lunas "hidup lagi" (E-09); status tidak bisa dipercaya untuk penagihan | AR2-b, AR2-c | Alokasi **eksplisit** `invoice_allocations(ledger_entry_id, invoice_id, amount)` append-only; status invoice monoton kecuali entri pembalik; `issued` ≠ `sent_at` | E-09, E-41, E-08 | kode + skrip R2-E6 |
| **R2-17** | **Status tak terjangkau / registri drift.** `bookings.status=draft`, `payment_status=selesai`, `quotations.status=expired`, `drivers.status=resting/on_trip`, `conversations.status=closed/snoozed` di registri tetapi tak pernah ditulis; `trips` registri tanpa `cancelled`. | Rendah | `backend/services/refs.py:41`; `frontend/src/lib/statusLabels.js:7,43`; `inventaris/status_literals.json` (`registry_never_written_literal`) | Filter/label mati, kebingungan analis | AR2-e | Satu kamus status per entitas (SSOT) yang juga menjadi tabel transisi yang diuji | E-62 | kode + inventaris |
| **R2-18** | **Fee/pencairan/payroll terhubung secara implisit.** Pencairan melunasi fee FIFO per nominal (tanpa tautan entri); payout menghitung trip per periode tanpa menandai trip; fee entry hanya `earned` (tanpa pembalikan); ganti sopir pada booking selesai (PATCH, tanpa kunci) tidak memindahkan fee. | Rendah | `backend/services/driver_fee_ledger.py:52-70`; `backend/routers/payroll.py:81-95`; `backend/services/trips.py:282`; `backend/routers/bookings.py:434-435` | Koreksi fee hanya lewat DB; audit "pencairan X melunasi trip mana" tidak mungkin | AR2-b | Entri buku sopir (accrual/adjustment/withdrawal) dengan tautan settlement eksplisit; trip menyimpan `payout_id` | E-42, E-68, E-32 | kode |

### 3.4 Diperiksa & ternyata baik / terbantah

- **Booking batal tidak bisa hidup lagi lewat status** — 11 situs update `bookings.status` semuanya CAS (`putaran2/r2/status_writers.out`). Reschedule, approve, confirm, bayar, dispatch, checkin, trip status, invoice baru, pembayaran: semuanya menolak booking batal (`backend/routers/bookings.py:598,651-652`; `backend/routers/dispatch.py:171-172`; `backend/routers/payments.py:41,61`; `backend/routers/invoices.py:122-123`; `backend/services/trips.py:112-124`).
- **Trip maju-saja + CAS** (`backend/services/trips.py:94,319-337`); POD tidak lagi menyelesaikan trip (`backend/routers/dispatch.py:351-354`).
- **Fee sekali per trip ditegakkan DB** (indeks unik parsial `trip_id`, `backend/server.py:325-328`; `DuplicateKeyError` ditangani `backend/services/trips.py:284-290`).
- **Pencairan & payroll**: transisi CAS, saldo diserialkan per sopir (`backend/routers/driver_fees.py:77-78,149-152,176-178`; `backend/routers/payroll.py:157-159,178-180`).
- **Invoice `void → draft` ditolak bila booking batal**; `paid` terkunci dari transisi manual (`backend/routers/invoices.py:32-33,285-288`).
- **Semua jalur yang menulis `bookings.vehicle_id` untuk status aktif berada di dalam `vehicle_lock`** (create, grup, approve, approve-hold, confirm, reschedule, dispatch, konversi, web hold) — dimensi armada INV-4 terjaga di aplikasi.
- **Penjaga hapus**: sopir dengan booking aktif, mitra dengan sub-charter/armada, lead `won`, penawaran `converted` dilindungi. `schedule_shares.vehicle_ids` dan `trip_shares.trip_id` divalidasi.
- **Terbantah:** dugaan awal bahwa `_trip_for` fallback (`backend/routers/dispatch.py:68-71`) dapat memperbarui trip `cancelled` milik booking aktif — tidak terjangkau, karena penulis `trips.status=cancelled` hanya ada di jalur yang sekaligus membatalkan booking (`backend/services/trips.py:483`, `backend/services/notifications.py:270`).

---

## 4. Model IDEAL (ringkas; detail multi-unit = R5)

### 4.1 Alur bisnis yang dimodelkan

Permintaan → penawaran/harga → **persetujuan + reservasi sumber daya** → DP (liabilitas kontrak) → **konfirmasi**
(snapshot syarat & kebijakan batal) → penugasan sopir/unit → perjalanan (layanan diberikan) → selesai → penagihan sisa →
pelunasan → tutup. Cabang: hangus DP, batal sebelum layanan (denda/refund sesuai kebijakan yang disnapshot), **dihentikan di
tengah layanan**, penyesuaian (biaya tambahan, kelebihan bayar). Kebijakan pembatalan & klausul "DP hangus" terkait
UU 8/1999 Pasal 18 (klausula baku) — **perlu dikonfirmasi ke konsultan hukum**; implikasi data: syarat yang disetujui
pelanggan harus tersimpan per booking (versi + waktu persetujuan), bukan hanya di pengaturan global.

### 4.2 ER ideal (inti)

```mermaid
erDiagram
  CUSTOMER ||--o{ BOOKING : "memesan"
  BOOKING_GROUP |o--|{ BOOKING : "opsional, desain R5"
  BOOKING ||--|| TERMS_SNAPSHOT : "harga, DP, kebijakan batal, versi syarat"
  BOOKING ||--o{ RESERVATION : "alokasi sumber daya"
  RESOURCE ||--o{ RESERVATION : "armada sendiri / unit mitra / sopir"
  PARTNER ||--o{ RESOURCE : "unit mitra"
  BOOKING ||--o| TRIP : "maks 1 trip aktif (unik parsial)"
  TRIP ||--o| DRIVER_LEDGER_ENTRY : "fee accrual unik per trip"
  BOOKING ||--o{ LEDGER_ENTRY : "receipt / refund / penalty / adjustment, append-only"
  PAYMENT_PROOF |o--o| LEDGER_ENTRY : "1 bukti -> maks 1 penerimaan"
  LEDGER_ENTRY ||--o| RECEIPT_DOC : "kwitansi bernomor (unik)"
  BOOKING ||--o{ INVOICE : "dokumen tagihan"
  INVOICE ||--o{ ALLOCATION : "alokasi eksplisit"
  LEDGER_ENTRY ||--o{ ALLOCATION : "alokasi eksplisit"
  RESERVATION |o--o| SUBCHARTER_ORDER : "reservasi unit mitra + AP"
  SUBCHARTER_ORDER ||--o{ AP_ENTRY : "biaya & pelunasan mitra"
  DRIVER ||--o{ DRIVER_LEDGER_ENTRY : "accrual / pencairan / koreksi"
  VEHICLE ||--o{ MAINTENANCE : "reservasi berjenis perawatan"
```

Prinsip:
1. **Booking = agregat & batas konsistensi** (Fowler: aggregate root menjaga integritas klaster; transaksi tidak melintasi
   agregat; Vernon: modelkan *invarian sejati* di dalam batas konsistensi, rujuk agregat lain dengan **identitas**).
   Invarian di dalam Booking (status, harga, syarat, posisi keuangan turunan) diubah hanya oleh **satu layanan perintah**
   dengan CAS `version`.
2. **Reservasi sumber daya** adalah agregat sendiri (per armada/sopir/unit mitra) — invarian "tidak tumpang-tindih" butuh
   konsistensi *transaksional* lintas booking. Di PostgreSQL ini cukup `EXCLUDE USING gist (resource_id WITH =, during WITH &&)`;
   di MongoDB standalone (tanpa transaksi multi-dokumen) pakai koleksi reservasi + kunci per sumber daya (sudah ada
   `vehicle_lock`) **ditambah** rekonsiliasi berkala; dengan replica set (K-13) pakai transaksi.
3. **Uang = buku besar append-only** per booking; `paid_amount`, `payment_status`, status invoice adalah **turunan**.
   Koreksi = entri pembalik (Fowler, *Reversal Adjustment*), tidak menghapus/mengubah.
4. **Aksi referensial eksplisit** per relasi (model SQL: RESTRICT / CASCADE / SET NULL): master yang dirujuk dokumen
   keuangan → *archive + RESTRICT*; anak milik (aktivitas lead, lokasi trip) → *CASCADE*; dokumen legal → *snapshot*.
5. **Pemisahan dimensi status**: operasional vs keuangan (booking); lifecycle vs ketersediaan (armada); hasil penjualan vs
   tahap kerja (lead).

### 4.3 Pengakuan pendapatan (PSAK 115, d/h PSAK 72 = IFRS 15) — implikasi data

- DP yang diterima sebelum jasa diberikan = **liabilitas kontrak** (IFRS/AASB 15 ¶106: disajikan saat pembayaran diterima
  atau jatuh tempo, mana yang lebih dulu). Jasa angkutan/sewa dengan sopir umumnya memenuhi ¶35(a) (pelanggan menerima dan
  mengonsumsi manfaat bersamaan) → **diakui sepanjang waktu layanan** (praktisnya: per hari pemakaian atau saat trip selesai
  untuk perjalanan pendek). Penomoran PSAK berubah 1 Jan 2024 (PSAK 72 → PSAK 115, substansi sama).
- Implikasi data minimum: `service_period` per booking, peristiwa "jasa diberikan" (trip selesai / per hari), saldo
  liabilitas kontrak = Σ penerimaan − Σ refund − pendapatan diakui; denda batal diakui saat hak timbul sesuai syarat yang
  disnapshot; invoice ≠ pendapatan. Kode saat ini mengakui pendapatan = kas masuk (E-15). **Perlu dikonfirmasi ke
  konsultan (akuntan/pajak).**

### 4.4 Regulasi angkutan — implikasi data (perlu dikonfirmasi ke konsultan hukum)

- **Koreksi rujukan:** menurut basis data BPK, **PM 15/2019** mengatur angkutan orang **dalam trayek**; layanan sewa/carter/
  pariwisata RahazaTrans berada di **PM 117/2018** (angkutan orang **tidak** dalam trayek; diubah PM 16/2019, sebagian
  dicabut PM 25/2021). Relevansi PM 15/2019 bagi model data kemungkinan kecil — perlu dikonfirmasi.
- PM 117/2018 (ringkasan sekunder): angkutan carter/sewa umum dibayar **berdasarkan waktu penggunaan sesuai perjanjian**,
  kendaraan bertanda khusus; pengemudi wajib SIM & tanda identitas perusahaan; kartu pengawasan (KPS) per kendaraan.
  Implikasi data: (a) dokumen **perjanjian sewa** per booking (periode, dasar tarif, pihak) — saat ini hanya invoice/kwitansi;
  (b) atribut kendaraan `kps_number/kps_expiry` & tanda khusus (sekarang hanya KIR/pajak, `docs/03_DATA_MODEL.md:34`);
  (c) `drivers.sim_expiry` sudah ada — belum dipakai sebagai syarat penugasan; (d) **daftar penumpang/manifest**: kewajibannya
  **tidak dapat diverifikasi** dari teks primer (situs BPK/JDIH menolak akses otomatis) — perlu dikonfirmasi ke konsultan hukum
  sebelum menambah entitas `passenger_manifest`.

### 4.5 Mesin status ideal

**Booking (operasional)**

```mermaid
stateDiagram-v2
  [*] --> requested
  requested --> awaiting_deposit: disetujui + reservasi dibuat
  requested --> confirmed: disetujui tanpa syarat DP
  requested --> rejected: ditolak (tanpa uang)
  awaiting_deposit --> confirmed: DP tercatat >= syarat
  awaiting_deposit --> expired: batas lewat dan uang = 0
  awaiting_deposit --> cancel_review: batas lewat dan uang > 0
  confirmed --> in_service: trip dimulai
  confirmed --> cancel_review: permintaan batal
  cancel_review --> cancelled: settlement batal dicatat (void, denda, refund)
  cancel_review --> confirmed: batal dibatalkan
  in_service --> completed: trip selesai
  in_service --> terminated_early: dihentikan di jalan (tagih proporsional)
  completed --> closed: posisi keuangan settled
  terminated_early --> closed: posisi keuangan settled
  cancelled --> closed: refund terkirim / denda lunas
  rejected --> [*]
  expired --> [*]
  closed --> [*]
```

**Posisi keuangan booking (TURUNAN dari buku besar, tidak ditulis tangan)**

```mermaid
stateDiagram-v2
  [*] --> unbilled
  unbilled --> deposit_due: syarat DP berlaku
  deposit_due --> deposit_paid: penerimaan >= DP
  deposit_paid --> partially_paid: tagihan sisa terbit
  partially_paid --> paid: penerimaan = total
  paid --> overpaid: total turun / bayar lebih
  overpaid --> refund_due: kewajiban refund dicatat
  refund_due --> settled: refund dibayar (bukti transfer)
  paid --> settled: jasa selesai
  deposit_paid --> refund_due: batal dengan refund
  deposit_paid --> settled: batal, uang = denda tercatat
  settled --> [*]
```

**Trip**

```mermaid
stateDiagram-v2
  [*] --> scheduled: reservasi sopir+unit (booking confirmed)
  scheduled --> en_route_pickup
  scheduled --> in_progress: geofence
  en_route_pickup --> in_progress
  in_progress --> completed: odometer + POD
  in_progress --> stopped_early: booking terminated_early (odometer + fee proporsional)
  scheduled --> cancelled: booking batal sebelum mulai
  en_route_pickup --> cancelled: booking batal sebelum penumpang naik
  completed --> [*]
  stopped_early --> [*]
  cancelled --> [*]
```

**Invoice (dokumen; angka dari alokasi eksplisit)**

```mermaid
stateDiagram-v2
  [*] --> draft
  draft --> issued: nomor final + snapshot
  draft --> discarded: dibuang sebelum bernomor
  issued --> partially_allocated: alokasi entri penerimaan
  issued --> settled: alokasi penuh
  partially_allocated --> settled: alokasi penuh
  issued --> voided: dibatalkan (alasan, aktor) — nomor tetap
  partially_allocated --> credited: nota kredit / pembalik alokasi
  settled --> credited: nota kredit
  voided --> [*]
  credited --> [*]
  settled --> [*]
```

(`sent` menjadi atribut `sent_at[]`, bukan status. Tidak ada transisi turun tanpa entri pembalik.)

---

## 5. Daftar invarian lintas entitas

Kolom: **Sekarang** = penegakan di snapshot · **Seharusnya** = lapisan yang tepat. Legenda lapisan: **DB** indeks
unik/parsial/validator · **AGG** layanan agregat penulis tunggal + CAS `version` · **REK** rekonsiliasi berkala (alarm).

| ID | Invarian | Sekarang | Seharusnya | Terkait |
|---|---|---|---|---|
| **I-01** | Satu sumber daya fisik (armada sendiri **atau** unit mitra) ≤ 1 reservasi aktif per rentang waktu (booking hold/confirmed/ongoing, sub-charter aktif, jendela perawatan) | AGG sebagian: `vehicle_lock` + `find_conflicts` di semua penulis booking; perawatan dua arah; **sub-charter buku terpisah tanpa silang** | AGG `resource_reservations` satu penulis + kunci per sumber daya (atau `EXCLUDE` di SQL / transaksi bila replica set) + REK harian | R2-05, E-18 |
| **I-02** | Sopir ≤ 1 penugasan aktif per rentang waktu, dihitung atas **trip dan booking** | AGG sebagian: `find_driver_conflicts` atas `booking.driver_id` di create/approve/reschedule/assign/PATCH; `driver_lock` hanya PATCH; rombongan tak cek antar-unit; trip.driver_id tak dicek | sopir = sumber daya di I-01 (reservasi), kunci urut `armada → sopir`, REK | E-24, E-32 |
| **I-03** | `booking.paid_amount = Σ ledger(booking)` (bertanda) dan `0 ≤ paid ≤ total` kecuali ada entri `refund_due` | AGG sebagian: `$inc` atomik ber-guard di bayar; recompute di batal/selesai; **approve/approve-hold tanpa guard** (R2-03); pemeriksa INV-2 hanya seed bersih | AGG (paid turunan/cached dgn version) + validator `$expr` di update harga + REK harian | R2-03, E-06 |
| **I-04** | Booking batal ⇒ tidak menerima penerimaan/penugasan/trip/invoice/sub-charter baru **dan** `uang tertahan = Σ denda tercatat`, refund tercatat untuk sisanya | AGG sebagian: bayar/invoice/assign/trip ditolak ✓; **sub-charter ✗**; dasar uang hanya jalur admin ✗ | AGG `cancel_booking` tunggal (semua jalur) + REK "batal dengan uang tanpa dasar" | R2-01, R2-05, E-05, E-08 |
| **I-05** | Invoice anak mengikuti siklus booking: booking batal ⇒ tak ada invoice terbuka selain denda sisa; ≤ 1 invoice terbuka non-denda; Σ invoice ≤ total | AGG sebagian: mutex + `_open_unpaid` saat buat; void hanya jalur admin; `void→draft` tanpa cek tumpang-tindih | AGG + DB unik parsial `invoices(booking_id) where status open & kind!=penalty` + REK | R2-01, R2-16, E-41 |
| **I-06** | Satu fee per trip selesai; fee hanya untuk trip `completed` dari booking `completed` | DB ✓ unik parsial `driver_fee_entries.trip_id`; keadaan booking tak dicek saat balapan | DB (tetap) + AGG urutan transisi + REK fee vs booking batal | R2-14 |
| **I-07** | Trip `completed` ⇒ booking `completed`; booking `completed` ⇒ tak ada trip aktif; trip mulai ⇒ booking `confirmed/ongoing`; booking `ongoing` ⇔ ada trip dimulai | AGG ✓ di `finalize_trip_completion`/`apply_trip_status`; dilanggar oleh trip ganda (E-55) & batal `ongoing` (R2-07); tak ada pemeriksa (E-69) | AGG + REK | R2-07, E-55, E-69 |
| **I-08** | ≤ 1 trip aktif per booking | ✗ (checkin membuat trip tanpa kunci/unik) | DB unik parsial `trips(booking_id) where status ∈ {standby,to_pickup,on_trip}` | E-55 |
| **I-09** | Booking ≥ confirmed ⇒ armada ada & lifecycle aktif, total > 0, snapshot nama terisi | ✗ (`/confirm` tanpa armada; unit sold/inactive diterima) | AGG prasyarat transisi + REK INV-10 | R2-02, R2-06 |
| **I-10** | Nomor dokumen unik (booking code, invoice number, receipt_no, quotation number, subcharter code, counter id) | ✗ hanya kode (E-12) | DB indeks unik | E-12 |
| **I-11** | Penawaran ↔ booking 1:1 (`quotation.booking_id` & `booking.quotation_id` unik); penawaran `converted` ⇒ booking ada & tak batal (atau ditandai) | AGG sebagian (cek Python tanpa CAS) | DB unik parsial + AGG CAS `accepted→converting` + REK | E-22, R2-12 |
| **I-12** | Bukti transfer terverifikasi ↔ tepat 1 penerimaan; ≤ 1 bukti pending per booking; satu transfer ↔ satu bukti; `proof_status` = turunan | DB ✓ idempotency `proof:{id}` (unik parsial); sisanya ✗ | DB unik parsial (pending per booking) + AGG CAS transisi bukti + field turunan | R2-04 |
| **I-13** | `vehicle.availability` konsisten: on_trip ⇔ ∃ trip dimulai; in_maintenance ⇔ ∃ perawatan in_progress; lifecycle terpisah | ✗ (7 penulis, saling timpa); INV-26 salah definisi | turunan saat baca (tidak disimpan) atau AGG satu penulis + REK | R2-06, E-31, R2-09 |
| **I-14** | Sub-charter aktif ⇒ booking aktif; Σ pelunasan mitra per sub-charter ≤ biaya; ≤ 1 COGS per sub-charter | ✗ | AGG + DB unik `expenses.subcharter_id` parsial + REK AP | R2-05, E-10 |
| **I-15** | `promos.used_count = #booking non-batal yang memakai promo` | AGG sebagian (consume/release atomik per jalur) | REK harian (counter = turunan) | — |
| **I-16** | Lead `won` ⇔ ada booking non-batal yang berasal darinya (atau kebijakan eksplisit) | ✗ | turunan / REK | R2-12 |
| **I-17** | Per sopir: Σ pencairan (requested+paid) ≤ Σ fee earned; pembayar ≠ pengaju | AGG ✓ saldo di `named_lock`; ✗ pemisahan tugas | AGG + kebijakan K-02 | E-16 |
| **I-18** | Payout per sopir tidak tumpang-tindih periode; trip dibayar ≤ 1 kali (fee atau payout) | AGG sebagian (cek tanpa kunci) | DB/AGG: tautan `trip.payout_id` unik + kunci per sopir | E-42, R2-18 |
| **I-19** | Perawatan `done/cancelled` terminal; biaya & `completed_at` tidak berubah tanpa entri koreksi | ✗ | AGG tabel transisi + CAS | R2-13, E-14 |
| **I-20** | Status invoice = f(alokasi) dan monoton kecuali entri pembalik; invoice bernomor tidak dihapus | ✗ (3 penghitung, hapus permanen) | AGG + alokasi eksplisit + larangan hapus (void saja) | R2-16, E-09, E-13 |

Ringkas: **DB** menegakkan 2 (I-06, I-12 — keduanya sebagian) · **AGG saja** 10 (I-01, I-02, I-03, I-04, I-05, I-07, I-11, I-15,
I-17, I-18 — kebanyakan parsial) · **tidak ditegakkan** 8 (I-08, I-09, I-10, I-13, I-14, I-16, I-19, I-20).

---

## 6. Urutan perbaikan yang disarankan (selaras P0/P1 putaran 1)

1. **P0 (bersama P0-3 E-05):** layanan `cancel_booking` tunggal untuk 4 jalur + filter `booking.status` di pemindai invoice
   lewat tempo dan "kirim invoice WA" → menutup R2-01 (dan menurunkan risiko R2-04). Perbaikan data: daftar invoice
   `sent/partial` milik booking `cancelled` non-denda → void dengan alasan "booking batal (perbaikan audit)".
2. **P1:** guard `total ≥ paid` di approve/approve-hold (R2-03); hapus/batasi `/confirm` (R2-02); prasyarat lifecycle armada
   di semua penulis booking (R2-06); unik parsial trip aktif per booking (I-08); `proof_status` turunan + unik bukti pending (R2-04);
   sub-charter wajib booking aktif & ikut batal (R2-05); status `terminated_early` (R2-07); tabel transisi perawatan (R2-13).
3. **P2:** buku besar uang + alokasi eksplisit (R2-08, R2-16), registri relasi mesin-terbaca + rekonsiliasi terjadwal pada
   data nyata (R2-09, R2-10), kebijakan snapshot/join per field (R2-11), turunan lead (R2-12).

Tes yang wajib ada (kebutuhan, tidak dijalankan audit ini): hold dengan invoice DP terkirim → hangus → tidak ada invoice
terbuka & tidak ada event `invoice.overdue`; approve dengan harga < terbayar → 400 atau entri `refund_due`; `/confirm`
booking tanpa armada → 400; dua bukti pending → kedua ditolak/diterima secara deterministik; batal `ongoing` → trip
`stopped_early` dengan fee proporsional; sub-charter ke booking batal → 400.

---

## 7. Sumber

Kode & artefak (lokal): snapshot `@ 9e4bb3d`; `putaran2/r2/status_writers.py` + `.out`; `putaran2/r2/exp_r2_pure.py` + `.out`;
`inventaris/status_literals.json`, `inventaris/write_sites.json`; laporan putaran 1 `putaran1/2026-12-16-audit-data.md`.

Riset web (baca-saja, diakses 2026-12-16):
- Martin Fowler, *DDD_Aggregate* — https://martinfowler.com/bliki/DDD_Aggregate.html (diverifikasi: agregat sebagai satu unit, akses hanya lewat root, transaksi tidak melintasi agregat).
- Vaughn Vernon, *Effective Aggregate Design Part I* — https://dddcommunity.org/wp-content/uploads/files/pdf_articles/Vernon_2011_1.pdf ; ringkasan bab "Model True Invariants in Consistency Boundaries" — https://www.informit.com/articles/article.aspx?p=2020371 (isi via cuplikan mesin pencari; PDF tidak dibuka penuh → **URL belum diverifikasi penuh**).
- Martin Fowler, *Reversal Adjustment* — https://martinfowler.com/eaaDev/ReversalAdjustment.html (diverifikasi).
- PostgreSQL docs, *Constraints* (aksi referensial RESTRICT/CASCADE/SET NULL; exclusion constraint) — https://www.postgresql.org/docs/current/ddl-constraints.html (diverifikasi).
- MongoDB docs, *Production Considerations (transactions)* — https://www.mongodb.com/docs/manual/core/transactions-production-consideration/ (diverifikasi: standalone tidak mendukung transaksi).
- AASB 15 (identik substansi IFRS 15) ¶106 liabilitas kontrak — https://standards.aasb.gov.au/node/94 (isi via cuplikan mesin pencari; **teks resmi IFRS di ifrs.org berbayar, tidak dibuka**).
- BDO, *IFRS FAQ Topic 301 — Revenue* (IFRS 15 ¶32, ¶35(a)) — https://www.bdo.global/en-gb/microsites/ifrs/ifrs-accounting-standards/ifrs-faqs/topic301 (diverifikasi).
- IAI, *Perubahan Penomoran PSAK & ISAK* (PSAK 72 → PSAK 115, efektif 1 Jan 2024) — https://web.iaiglobal.or.id/assets/files/file_publikasi/Perubahan_Penomoran_PSAK_ISAK_dalam_SAK_Indonesia.pdf ; PwC *PSAK vs IFRS 2024* — https://pwc.com/id/en/publications/assurance/psak-vs-ifrs-2024.pdf (isi via cuplikan mesin pencari; **URL belum diverifikasi penuh**).
- Permenhub PM 117/2018 (tidak dalam trayek) — https://peraturan.bpk.go.id/Details/102884/permenhub-no-117-tahun-2018 ; PDF https://peraturan.bpk.go.id/Download/93554/PM_117_TAHUN_2018.pdf (**HTTP 403 untuk pengambilan otomatis — URL belum diverifikasi**); ringkasan sekunder Radar Jogja — https://radarjogja.jawapos.com/pemerintahan/1903220005/memahami-aturan-angkutan-tidak-dalam-trayek (diverifikasi).
- Permenhub PM 15/2019 (dalam trayek, menurut daftar BPK) — https://peraturan.bpk.go.id/Details/129467/permenhub-no-15-tahun-2019 (cuplikan mesin pencari; **URL belum diverifikasi**); PM 16/2019 (perubahan PM 117/2018) — https://peraturan.bpk.go.id/Details/129470/permenhub-no-16-tahun-2019 (**belum diverifikasi**).
- UU 8/1999 Pasal 18 (klausula baku) — https://pasal.id/peraturan/uu/uu-no-8-tahun-1999/pasal-18 (cuplikan mesin pencari; **URL belum diverifikasi**).

Semua butir regulasi/akuntansi di §4.3–§4.4 berstatus **perlu dikonfirmasi ke konsultan hukum/akuntan**.
