# Perbaikan audit — domain KEUANGAN putaran 2 (2026-12-16)

Menutup **sisa** L-72, L-18, L-27, L-32, L-70, L-12 dari [`keuangan.md`](keuangan.md) (putaran 1). Basis kode:
`claude/nice-faraday-e2ohg0` @ 104ddf4. Tes regresi: `backend/tests/test_fix_keuangan2.py` (15 tes) — **15 gagal**
terhadap salinan backend 104ddf4 dan **15 lulus** sesudah perbaikan (ekspektasi terbalik diverifikasi dengan
menjalankan berkas yang sama terhadap backend lama di port terpisah).

Default sementara yang menunggu keputusan pemilik ditandai **[default sementara — K-xx]**; butir akuntansi/pajak
ditandai **[perlu dikonfirmasi ke konsultan]**.

## Ringkasan status

| ID | Status | Berkas utama | Tes (`test_fix_keuangan2.py::`) | Catatan deploy / perbaikan data |
|---|---|---|---|---|
| L-72 (sisa) | **DIPERBAIKI** | `services/payments_core.py` (`_record`, `_apply_inc`, `_compensate`, `_finish`, `_replay`, `resume_pending`, `sweep_pending`), `services/finance.py` (`sum_payments`, `cash_payments_match`), `services/finance_automation.py`, `routers/invoices.py`, `routers/finance.py` (pembalik), `server.py` (penyapu) | `test_crash_at_payment_row_write_never_leaves_paid_without_record_and_replay_applies_once`, `test_crash_after_row_before_inc_is_finished_by_replay_and_pending_row_is_not_money`, `test_sweeper_finishes_or_compensates_stale_pending_rows`, `test_parallel_payments_still_never_overpay_and_leave_no_pending_rows` | Pola `post_group_line` tanpa transaksi: baris `payments` DITULIS DULU (`apply_state="pending"`, kunci idempoten unik, `created_at`), lalu `$inc paid_amount` ber-guard `$expr` (RC-01) **sekali** dengan penanda `bookings.applied_payments` (`$ne`), lalu `apply_state="applied"`. Guard gagal → baris dikompensasi (dihapus — belum pernah berlaku/berkwitansi) + 400 seperti dulu. Replay kunci sama menyelesaikan baris `pending` (atau mendeteksi `$inc` yang sudah terjadi lewat penanda). Penyapu `payments_core.sweep_pending` (scheduler, ambang 60 dtk atas `created_at`) menyelesaikan baris tanpa kunci; yang tak lagi muat dihapus + notifikasi `payment_dropped`. Baris `pending` TIDAK dihitung `sum_payments`, laporan kas/P&L, daftar/terbit kwitansi, pembalik. Pembalik pembayaran (L-18 putaran 1) kini juga memakai penanda `applied_payments` (ulang setelah crash melanjutkan, tak mengurangi dua kali). Data lama tanpa `apply_state` = sudah berlaku (tidak diubah). Perilaku dipertahankan: anti-overpay paralel, idempotensi 409/422, gerbang DP, sisa denda booking batal (CAS `paid_amount`). |
| L-18 (sisa) | **DIPERBAIKI** (pembalik grup + kredit lebih bayar). Penyesuaian tagihan anak grup tetap 409 (di luar lingkup putaran ini). | `services/booking_groups.py` (`reverse_group_payment`, `_finish_group_reversal`, penyapu), `routers/booking_groups.py`, `services/group_docs.py` (`issue_receipt`, `sync_group_invoices(keep_paid=)`), `services/customer_credits.py` (baru), `services/payments_core.py` (`accept_overpay`), `routers/finance.py`, `services/finance_automation.py` (`cashflow`), `schemas.py` | `test_group_payment_reversal_mirrors_unit_lines_and_titipan_owner_only`, `test_overpay_on_single_booking_becomes_customer_credit_usable_for_same_customer_only` | **Pembalik grup** `POST /api/booking-groups/{id}/payments/{gpid}/reverse` (owner, `reason` ≥3): `group_payments{kind=reversal, reverses_id (unik), amount=−asal, plan=baris negatif persis per baris asal (termasuk alokasi titipan kemudian), titipan_reversed}`; baris unit lewat `post_group_line` (`type=reversal`, kunci `gp:{rev}:{n}`); titipan dibalik CAS ber-penanda (`titipan_reversals`, `titipan_reversed` di penerimaan asal); penerimaan asal `reversed_by_id/reversed_at/reversal_reason`; kwitansi lama `receipt_voided_at/receipt_void_reason` (nomor tetap); invoice grup disinkron `keep_paid=False`. Ditolak 409 bila titipan sudah dikembalikan, unit sudah batal, atau terbayar unit < alokasi. Arus kas: titipan dibalik = kas masuk negatif di bulan pembalik. Unit yang sudah dikonfirmasi lewat DP tidak diturunkan. **Kredit lebih bayar** (booking tunggal): `POST /api/payments` + `accept_overpay=true` → bagian yang muat = baris `payments` (`received_amount`, `credit_amount`), kelebihan = `customer_credits{kind=overpay}` milik pelanggan booking; `POST /api/finance/customer-credits/{id}/apply` (booking lain pelanggan SAMA, lewat `record_payment` → gerbang DP, invoice; tanggal kas = tanggal uang diterima, pola titipan grup) dan `/refund` (kas keluar; S-11 pemisahan tugas); `GET /api/finance/customer-credits`. Tanpa `accept_overpay` tetap 400. Pembalik pembayaran ber-kredit → 409 (kembalikan kreditnya dulu). **[perlu dikonfirmasi ke konsultan]**: kredit = kewajiban ke pelanggan (belum masuk `deferred_revenue` P&L akrual). |
| L-27 (sisa) | **DIPERBAIKI** | `services/driver_fee_ledger.py` (`_fifo_items`, `settle`, `available`, `adjust`, `reverse_entry`, `transfer_completed_trip_fee`, `accrue_fee`), `routers/driver_fees.py`, `routers/bookings.py` (`POST /bookings/{id}/driver-correction`, pesan PATCH), `schemas.py` | `test_fee_reversal_and_adjustment_are_paired_entries_owner_only`, `test_reversing_withdrawn_fee_requires_explicit_adjustment`, `test_correcting_driver_of_completed_booking_moves_fee_with_paired_entries` | Koreksi = ENTRI BARU di `driver_fee_entries` (+ expense akrual ±): `kind=reversal` (negatif, `reverses` unik), `kind=adjustment` (± ber-alasan), `kind=transfer` (`transfer_of` unik, `trip_ref`). `POST /api/driver/fees/entries/{id}/reverse` & `POST /api/driver/fees/adjustments` (owner, alasan wajib). Fee yang sudah dicairkan (`settled_amount>0`) / saldo tersedia kurang → 409 kecuali `allow_settled`/`allow_negative` (penyesuaian eksplisit: saldo sopir minus, dipotong dari fee berikutnya). `POST /api/bookings/{id}/driver-correction` (owner, booking **selesai**): pembalik untuk sopir lama + entri `transfer` untuk sopir baru, trip & booking menunjuk sopir baru (`driver_corrections[]`), laba trip dihitung ulang; trip yang sudah masuk payroll (`payout_id`) atau fee sudah dicairkan → 409 kecuali `allow_settled`; idempoten (ulang = `moved: []`), kunci saldo kedua sopir urut. `settle` FIFO kini memakai jumlah EFEKTIF (dikurangi pembalik) dan potongan sebagai sumber pelunasan non-kas; expense entri yang dibalik ditutup (`closed_by_reversal`), expense negatif `paid=True` → `unpaid_accrued` = saldo yang benar. PATCH ganti sopir booking selesai tetap 400 (L-42, domain operasional) — pesannya menunjuk jalur koreksi. |
| L-32 (sisa) | **DIPERBAIKI** | `services/documents.py` (`record_allocation`, `sync_invoice_status`, `invoice_status_for`), `services/finance_automation.py` (`sync_invoice_statuses`), `services/group_docs.py`, `routers/invoices.py` (kirim WA, PATCH status), `services/booking_cancel.py` (invoice denda), `services/notifications.py` (pemindai lewat tempo) | `test_invoice_allocations_are_append_only_ledger_and_source_of_allocated_amount`, `test_issued_is_not_sent_until_actually_sent` | **Alokasi append-only** `invoice_allocations{invoice_id, payment_id, amount (+alokasi / −pembalik), kind, seq, balance_after, source}`; `(invoice_id, seq)` unik → dua sinkron bersamaan: satu menang, yang lain menghitung ulang (delta 0). Porsi dihitung dari basis terbayar SAAT menulis (sinkron terlambat tak menulis angka basi). `invoices.allocated_amount` = Σ entri (cache). Ditulis oleh sinkron per-bayar (dengan `payment_id`), sinkron massal, sinkron invoice grup. **Terbit ≠ terkirim**: terbit = `draft` + `issued_at`; `sent` + `sent_at`/`sent_via` hanya saat benar-benar dikirim (WA → `sent_at` pertama + `last_sent_at`; "Tandai terkirim" manual → `sent_via=manual`; kembali ke draft mengosongkan `sent_at`). Invoice denda pembatalan yang belum dibayar kini lahir **`draft`** (dulu `sent`) dan tetap diingatkan pemindai lewat tempo & tampil di piutang. Invoice yang turun dari partial/paid (refund/pembalik) kembali ke `sent` hanya bila pernah terkirim, selain itu `draft`; data lama tanpa `issued_at` tetap `sent`. Enum status & FE tidak berubah. **Perbaikan data (opsional):** invoice denda lama `sent` tanpa `sent_at` = sebenarnya belum terkirim. |
| L-70 (sisa) | **DIPERBAIKI** | `services/finance_automation.py`, `services/finance.py` (`profit_loss`), `services/reports.py`, `services/analytics.py`, `services/subcharter.py` (`partner_ap`), `services/driver_report.py`, `services/payroll_report.py`, `services/trips.py`, `routers/driver.py`, `scripts/migrate_money_ints.py` (baru) | `test_finance_report_money_fields_are_integers_and_trip_revenue_int`, `test_money_migration_script_is_dry_run_unless_apply` | Respons uang laporan keuangan (P&L kas/akrual, arus kas + proyeksi, rekonsiliasi, ringkasan, laporan, analitik, AP mitra, laporan sopir/payroll, riwayat trip) = rupiah **integer** (`money()`, setengah-ke-atas) — persen/rasio/km tetap desimal; forecast jumlah booking tetap desimal. `trips.revenue` saat check-in sopir = `money(total)`. **Skrip** `scripts/migrate_money_ints.py`: DRY-RUN bawaan (per koleksi.field: jumlah float, yang berubah nilai, Σ|selisih|, contoh), `--apply` eksplisit, pembulatan setengah-ke-atas, tulis CAS (aman saat aplikasi hidup), `--mongo-url/--db/--only/--examples`. **Deploy:** jalankan dry-run di produksi → tinjau → `--apply`. (`migrate_money_to_int.py` lama tetap untuk `seed_reset.sh`.) |
| L-12 (sisa) | **DIPERBAIKI** | `services/availability.py` (`find_conflicts` + sub-charter), `routers/subcharters.py` (`_assert_no_booking_clash`, `settle` di bawah kunci `partner-ap`) | `test_partner_unit_booking_and_subcharter_check_each_other`, `test_subcharter_settle_waits_for_shared_partner_ap_lock` | **Silang reservasi**: `find_conflicts` (dipakai SEMUA penulis booking di dalam `vehicle_lock`, juga matriks ketersediaan & perawatan) kini ikut mengembalikan sub-charter aktif (`requested/confirmed`) yang beririsan pada armada itu (`conflict_kind="subcharter"`, kode SC-xxxx), kecuali sub-charter milik booking yang sedang dicek (reservasi yang sama). Sub-charter create/PATCH (di dalam `vehicle_lock` yang sama) menolak bila unit dipakai booking aktif LAIN. Perbandingan waktu memakai `overlaps()` (bukan string). Pemeriksaan berlaku untuk semua armada (sub-charter memang hanya menunjuk unit `ownership=partner`). **Kunci bersama**: tombol Lunasi sub-charter kini di bawah `partner-ap:{mitra}` — kunci yang sama dengan pelunasan manual (`POST /partners/{id}/settlements`); sisa dihitung integer. **Data lama:** booking aktif di unit mitra yang beririsan dengan sub-charter aktif booking lain → tinjau manual. |

## Perubahan API (untuk `docs/04_API_CONTRACT.md` — digabung orkestrator)

Baru:
- `POST /api/booking-groups/{group_id}/payments/{gpid}/reverse` (owner) `{reason}` → detail grup.
- `GET /api/finance/customer-credits?customer_id=&open=` (finance) → daftar kredit + `entries`.
- `POST /api/finance/customer-credits/{credit_id}/apply` (finance) `{booking_id, amount?, idempotency_key?}`.
- `POST /api/finance/customer-credits/{credit_id}/refund` (finance; pemisahan tugas S-11) `{amount?, method, note, idempotency_key?}`.
- `POST /api/driver/fees/adjustments` (owner) `{driver_id, amount ≠ 0, reason, allow_negative?}`.
- `POST /api/driver/fees/entries/{entry_id}/reverse` (owner) `{reason, allow_settled?}`.
- `POST /api/bookings/{booking_id}/driver-correction` (owner; booking selesai) `{driver_id, reason, allow_settled?}` →
  `{booking_id, from_driver_ids, to_driver_id, moved[], booking}`.

Berubah:
- `POST /api/payments`: + `accept_overpay` (lebih bayar → kredit pelanggan; respons + `received_amount`, `credit_amount`);
  respons + `apply_state`.
- `POST /api/finance/payments/{id}/reverse`: 409 untuk pembayaran ber-kredit; pesan pembayaran grup menunjuk pembalik grup;
  ulang setelah crash melanjutkan.
- `POST /api/payments/{id}/receipt`: 409 untuk baris `pending`; `GET /api/receipts` tanpa baris `pending`.
- `PATCH /api/invoices/{id}`: status `sent` mengisi `sent_at/sent_via/sent_by`; `sent→draft` mengosongkan `sent_at`.
- `POST /api/invoices/{id}/send-wa` (+ `/bookings/{id}/send-invoice-wa`): `sent_at` (pertama) + `last_sent_at` + `sent_via`.
- `POST /api/subcharters` & `PATCH /api/subcharters/{id}`: 400 bila unit dipakai booking aktif lain.
- `POST /api/subcharters/{id}/settle`: di bawah kunci utang mitra (bisa 409 "sedang diproses").
- Penulis booking (buat/konfirmasi/jadwal ulang/setujui/konversi/grup/dispatch/publik) & `GET` cek ketersediaan:
  bentrok juga dengan sub-charter aktif unit itu.
- Respons uang laporan keuangan/laporan/analitik = integer.

## Perubahan data (untuk `docs/03_DATA_MODEL.md`)

- `payments`: `apply_state (pending|applied)` (tak ada = data lama, sudah berlaku), `created_at`, `received_amount`,
  `credit_amount`, `credit_id`, `credit_entry_id`, `reverses_group_payment`; `type` + `reversal` untuk baris grup.
- `bookings`: `applied_payments[]` (penanda `$inc` sekali per baris payment/pembalik), `driver_corrections[]`.
- `group_payments`: `kind` + `reversal` (`reverses_id` unik, `reason`, `titipan_reversed`); penerimaan:
  `reversed_by_id/reversed_at/reversal_reason`, `titipan_reversed`, `titipan_reversals[]`, `receipt_voided_at/receipt_void_reason`.
- Koleksi baru `customer_credits`: `overpay {customer_id, amount, remaining, refunded, applications[], refunds[],
  source_payment_id, source_booking_id, method, paid_at}`, `apply {credit_id, booking_id, amount<0, payment_id, state}`,
  `refund {credit_id, amount<0, method, paid_at, state}`.
- Koleksi baru `invoice_allocations {id, invoice_id, invoice_number, booking_id, group_id, payment_id, amount, kind
  (allocation|reversal), seq, balance_after, source, created_at}`.
- `invoices`: `sent_via`, `sent_by`, `last_sent_at` (`sent_at` = benar-benar terkirim; `issued_at` = terbit).
- `driver_fee_entries`: `kind (reversal|adjustment|transfer; tak ada = earned lama)`, `reverses`, `transfer_of`,
  `transfer_to`, `trip_ref`, `reason`, `created_by(_name)`; `expenses` fee: `closed_by_reversal`; `trips.driver_corrected_at`.
- Indeks baru (`services/customer_credits.ensure_indexes`, satu baris di `server.py`): `customer_credits` (id unik,
  idempotency_key unik-parsial, customer_id+kind, credit_id, kind+state+created_at), `payments.payments_pending_apply`
  (parsial pending), `payments.payments_overpay_credit` (parsial), `invoice_allocations.uniq_invoice_alloc_seq`
  (unik) + payment_id, `driver_fee_entries.uniq_fee_reversal` & `uniq_fee_transfer` (unik parsial) + trip_ref,
  `subcharters(vehicle_id, status)`. Via `booking_groups.ensure_indexes`: `group_payments.uniq_group_reversal` (unik parsial).

## Catatan deploy

1. Tidak ada migrasi wajib: data lama tanpa `apply_state`/penanda dianggap sudah berlaku; `invoice_allocations` terisi
   bertahap saat invoice disinkron (entri pertama = saldo alokasi saat itu, `source` = asal sinkron).
2. Scheduler kini menjalankan `payments.sweep_pending` (baris pending > 60 dtk + kredit lebih bayar yang belum tercatat
   + entri pakai/kembali kredit yang macet).
3. Jalankan `python scripts/migrate_money_ints.py` (dry-run) → tinjau → `--apply`.
4. Invoice denda baru lahir `draft`; pengingat lewat tempo tetap berjalan (pemindai menyertakan `draft` bertipe denda).

## Berkas bersama yang disentuh

`backend/server.py` (1 baris indeks + 1 entri penyapu di loop scheduler), `backend/schemas.py` (+`accept_overpay`,
+6 skema), `routers/bookings.py` (endpoint koreksi sopir + pesan PATCH + import/`OWNER_ONLY`), `routers/finance.py`,
`routers/invoices.py`, `routers/booking_groups.py`, `routers/subcharters.py`, `routers/driver_fees.py`, `routers/driver.py`
(1 baris), `services/payments_core.py`, `services/booking_groups.py`, `services/group_docs.py`, `services/documents.py`,
`services/finance_automation.py`, `services/finance.py`, `services/availability.py`, `services/driver_fee_ledger.py`,
`services/booking_cancel.py` (1 baris), `services/notifications.py` (1 kueri), `services/analytics.py`,
`services/reports.py`, `services/subcharter.py`, `services/driver_report.py`, `services/payroll_report.py`,
`services/trips.py` (2 baris), FE `features/app/BookingGroupDetail.jsx` (tombol "Balik (salah catat)" + label/penanda
pembalik; lint 0 warning). Kredit pelanggan, pembalik/penyesuaian fee, dan koreksi sopir booking selesai baru tersedia
lewat API (UI menyusul). Baru: `services/customer_credits.py`, `scripts/migrate_money_ints.py`,
`backend/tests/test_fix_keuangan2.py`. Tes lama diubah: `tests/test_flow_fixes.py::test_unpaid_cancellation_fee_is_not_marked_paid`
(1 asersi: invoice denda belum dibayar kini `draft` + `issued_at`, bukan `sent` — perilaku yang diminta L-32).

## Tes yang dijalankan

- `tests/test_fix_keuangan2.py`: 15 lulus (kode baru); 15 gagal terhadap salinan backend 104ddf4 (ekspektasi terbalik).
- Wajib tetap lulus: `test_fix_keuangan.py`, `test_fix_grup.py`, `test_booking_groups_r6.py`, `test_audit_fixes_r6.py`,
  `test_audit_fixes_r6b.py` — 89/89 lulus.
- Seluruh `backend/tests/` (-n 4) dibandingkan dengan backend 104ddf4 pada DB yang sama: himpunan kegagalan SAMA
  (lingkungan: OpenWA tak terpasang, berkas impor konten tak ada, tanggal uji Nov 2026 sudah lewat di
  `test_i110_features`/`test_i111_*`/`test_restore_smoke_i109`, `PUBLIC_SITE_URL` di env, CMS video). Satu kegagalan
  bergantian antar-run (`test_broadcast_media_invoice::test_booking_send_invoice_wa` — provider WA diubah ke OpenWA oleh
  tes OpenWA yang berjalan paralel) lulus bila dijalankan sendiri (`-n 0`: 92/92 bersama `test_flow_fixes`,
  `test_documents_invoicing`, `test_wa_docs_fixes_r3`).
- Guardrail statis: INV-RACE-01, INV-AUTH-01, INV-RBAC-*, INV-NUM-01, INV-STR-01, INV-META-01, INV-5XX-01, INV-SEC-02,
  INV-SET-01 lulus; `verify_ssot_relations` (origin_or_400) & `verify_reference_integrity` (perawatan) sudah gagal di 104ddf4.
- `flake8 --select=F,E9` bersih untuk semua berkas Python yang diubah.

## Tambahan orkestrator saat penggabungan (2026-12-16)

- **L-18 sisa ditutup:** penyesuaian tagihan anak grup kini didukung (`routers/finance._adjust_group_child`): di bawah
  lease grup, total grup turunan ikut, invoice grup terbuka di-void & terbit ulang; unit `hold` → 409. FE: bagian
  "Penyesuaian tagihan" di `PaymentDialog.jsx` tampil juga untuk anak grup non-hold. Tes:
  `test_fix_merge_r2.py::test_group_child_bill_adjustment_updates_group_total_and_reissues_open_group_invoice`.
- Pemeriksa INV-G3/G12 (`services/group_integrity.py`) kini mengenal pembalik penerimaan grup; pemantau integritas,
  `documents.paid_upto`, dan status publik tidak menghitung baris `pending`; pemasukan Ringkasan/Analitik/Payroll memakai
  definisi kas yang sama dengan Laba-Rugi. Tes: `test_fix_merge_r2.py`.
