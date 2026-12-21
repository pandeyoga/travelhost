# Spesifikasi booking multi-unit "satu transaksi" (grup GRP-xxxx) — sesuai yang DIBANGUN (H-20)

Status: berlaku untuk kode di branch perbaikan domain grup (basis `9b681f4`). Desain rujukan: audit R5
(`docs/audit/rincian/putaran2/R5-fitur-ideal.md` §3, §7). Bagian yang menyimpang dari R5 disebut eksplisit.
Konvensi: uang = integer rupiah; waktu = ISO UTC `+00:00` (input wajib ber-zona); tanggal bisnis = `YYYY-MM-DD` WIB.

## 1. Ringkasan & keputusan

- Grup = induk tipis; tiap unit = 1 booking anak (dispatch, trip, fee sopir, kalender tetap per unit).
- Angka grup (total, terbayar, status tampilan) **diturunkan** dari anak (`derive_group`), tidak disimpan (INV-G5).
- Semua tulis level grup sesudah pembuatan memegang **`active_op`** (lease 30 dtk, pemilik, heartbeat).
- Uang: satu penerimaan (`group_payments` kind `receipt`) → rencana alokasi DISIMPAN → baris `payments` per unit
  (`gp:{gpid}:{line_no}`); sisa = **titipan**; potongan PPh 23 = data.
- `finance_mode`: `group` (baru) | `per_unit_legacy` (rombongan E20 lama — uang/invoice/batal tetap per unit).
- `pricing_mode`: `per_unit` | `package` (satu harga dibagi berbobot tarif).
- Keputusan sementara (bisa diubah, menunggu pemilik/konsultan): titipan butuh konfirmasi eksplisit
  (`accept_unapplied`); ambang meterai `> Rp5.000.000`, penanggung perusahaan, mode `physical` (KP-04, konsultan);
  PPh 23 hanya data (KP-04, konsultan); kunci token publik = HKDF dari kunci vault bila ada, selain itu rahasia
  acak di `settings` (S-09); maks. 30 unit hold per pelanggan.

## 2. Model data

### 2.1 `booking_groups`

| Field | Tipe | Catatan |
|---|---|---|
| `id` | `grp_` + hex | |
| `code` | `GRP-0001` | counter `booking_group` + indeks unik (boleh bolong) |
| `customer_id`, `customer_name` | str | satu pelanggan per transaksi (INV-G1) |
| `state` | `creating`/`active`/`failed` | saga pembuatan |
| `finance_mode` | `group`/`per_unit_legacy` | H-15 |
| `kind` | `multi_unit`/`multi_leg` | dihitung saat buat/migrasi |
| `pricing_mode`, `package_total` | `per_unit`/`package`, int/null | H-14 |
| `require_dp`, `dp_percent`, `hold_expires_at` | | satu batas hold untuk semua anak (INV-G6) |
| `unit_count` | int 2–30 | beku |
| `note` | str ≤1000 | tidak disalin ke anak |
| `idempotency_key`, `request_hash` | | `request_hash` tidak dikirim ke klien |
| `active_op` | `{id, kind, owner, started_at, lease_until}`/null | H-08 |
| `confirmed_at`, `created_event_at`, `confirmed_event_at` | ISO/null | penanda event (outbox) |
| `public_token_version` | int ≥1 | rotasi tautan publik |
| `legacy`, `migrated_at`, `mixed_customers` | | hanya hasil migrasi |
| `created_by`, `created_at`, `updated_at` | | |

### 2.2 `group_payments`

| Field | Catatan |
|---|---|
| `id` (`gpy_`), `group_id`, `group_code` | |
| `kind` | `receipt` (amount > 0) · `refund` (amount < 0; `source:"titipan"` atau `op_id` batal unit) · `reallocation` (amount = 0) |
| `amount`, `method` (`transfer/cash/qris/card/other`, `internal` utk realokasi) | |
| `state` | `planned` → `applied` · `needs_review` (+`error`) |
| `plan[]` | `{line_no, booking_id, code, vehicle_name, amount, type}` — disimpan sebelum diterapkan |
| `unapplied_amount`, `titipan_refunded`, `titipan_refunds[]`, `applications[]` | titipan (H-04); `applications` = alokasi titipan berkunci |
| `withholding` | `{type:"pph23", amount, bukti_potong_no, status pending/received, note}` / null (H-05) |
| `paid_at` (tanggal bank, ber-zona, ≤ sekarang+5 mnt), `business_date` (WIB), `recorded_at` | |
| `bank_ref`, `proof_id`, `idempotency_key`, `recorded_by`, `note` | `proof:{id}` utk bukti transfer |
| `receipt_no`, `receipt_issued_at/by/by_name`, `receipt_claim` (sementara) | kwitansi H-06 |
| `stamp_duty_required`, `stamp_duty_threshold`, `stamp_duty_borne_by`, `stamp_duty_mode`, `stamp_duty_note` | penanda meterai |
| `event_at`, `audit_at`, `op_id` | penanda event/audit; asal operasi |

### 2.3 `group_ops`

`id` (`gop_`), `group_id`, `kind` (`cancel_units`/`reschedule`), `state` (`planned`→`applying`→`applied`;
`failed` = gagal validasi pertama; `needs_review`), `plan` (keluaran `plan_cancellation` / rencana jadwal),
`params` (fees, reallocate, refund_method, reason, `realloc_gp_id`, `refund_gp_id`), `idempotency_key`, `actor`,
`actor_name`, `created_at`, `started_at`, `finished_at`, `event_at`, `error`.

### 2.4 Perluasan koleksi lama

- `bookings` (anak): `group_id`, `group_code`, `group_index`, `group_size` (warisan), `group_finance_mode`,
  `package_share`, `package_weight`, `group_lines[]` (penanda `$inc` baris grup), `group_op_id`,
  `reallocated_amount`. Anak batal lewat grup: `paid_at_cancel` = uang ditahan, `refund_posted: true`.
- `payments`: `group_id`, `group_payment_id`, `line_no`, `group_op_id`, `group_line: true`, `cash_effect`
  (`in`/`out`/`none`), `type` + `realokasi`. Pembayaran tunggal kini juga `cash_effect:"in"`, refund batal `out`.
- `invoices` (grup): `scope:"group"`, `group_id`, `group_code`, `booking_ids[]`, `lines[]`, `items[]` (beku),
  `booking_id: null`, `booking_code` = kode GRP, `pricing_mode`, `package_total`.
- `payment_proofs` (grup): `group_id`, `scope:"group"`, `booking_id = group_id` (indeks unik "satu menunggu").
- `settings`: `group_token_secret` (bila kunci vault belum ada); `invoice_config.stamp_duty_threshold|borne_by|mode` (opsional).

### 2.5 Indeks

`booking_groups`: `id` unik, `code` unik, `idempotency_key` unik-parsial, `{state, created_at}`, `{state, created_event_at}`.
`group_payments`: `id` unik, `idempotency_key` unik-parsial, `receipt_no` unik-parsial, `{group_id, created_at}`, `{state, created_at}`.
`group_ops`: `id` unik, `idempotency_key` unik-parsial, `{group_id, created_at}`, `{state, created_at}`.
`bookings {group_id, group_index}` unik-parsial; `invoices {group_id, status}` parsial; `payment_proofs {group_id, status}` parsial.
Semua lewat `services/booking_groups.ensure_indexes` (juga menjalankan migrasi E20).

## 3. Kontrak API

Admin (`/api/booking-groups…`, owner/ops_admin; marketing/sopir 403). Error: 400 validasi bisnis · 404 tidak ada ·
409 konflik / sedang diproses (`active_op`) / kunci idempoten beda isi / rombongan lama / diarahkan ke halaman grup ·
410 tautan publik kedaluwarsa · 422 skema.

| Metode & path | Body (utama) | Hasil |
|---|---|---|
| `POST /booking-groups` | `customer_id, require_dp, note, idempotency_key, pricing_mode, package_total, units[{vehicle_id, driver_id?, origin, destination, start_datetime*, end_datetime*, base_price, add_ons≤10, customer_id?}]` | detail grup |
| `POST /booking-groups/quote` | sama | `{units[{tariff, base, total, package_share, dp}], total, dp_total}` |
| `POST /booking-groups/availability` | `start_datetime*, end_datetime*` | matriks armada |
| `GET /booking-groups[?q&status]`, `GET /{id}` | | detail: `summary` (+`unapplied_amount`, `withholding_total/pending`), `bookings`, `payments`, `invoices`, `proofs`, `ops` |
| `POST /{id}/payments/preview` | `amount` | `{lines, unplaced, outstanding, dp_outstanding}` |
| `POST /{id}/payments` | `amount, method, note, idempotency_key, accept_unapplied, paid_at*, bank_ref, withholding{amount, bukti_potong_no, status}` | `group_payments` + `confirmed_units`, `summary`; lebih tanpa `accept_unapplied` → 400 |
| `POST /{id}/unapplied/apply` | `group_payment_id, amount?, idempotency_key` | detail; tak ada sisa tagihan → 400 |
| `POST /{id}/unapplied/refund` | `group_payment_id, amount?, method, note, idempotency_key` | detail |
| `PUT /{id}/payments/{gpid}/withholding` | `amount, bukti_potong_no, status` | detail |
| `POST /{id}/payments/{gpid}/receipt` · `GET …/receipt/pdf` · `POST …/receipt/send-wa` | | kwitansi / PDF / hasil WA |
| `POST /{id}/invoices` | `kind (dp/settlement/full), due_at*, notes` | invoice grup; 409 bila invoice unit terbuka atau invoice grup belum dibayar |
| `POST /{id}/cancel-units/preview` · `POST /{id}/cancel-units` | `booking_ids[], fees[{booking_id, fee}], reallocate, refund_method, reason, idempotency_key` | rencana (`units, moves, fee/retained/realloc/refund_total, before, after`) / detail |
| `POST /{id}/reschedule/preview` · `POST /{id}/reschedule` | `units[{booking_id, start_datetime*, end_datetime*, vehicle_id?}], reprice, reason, idempotency_key` | rencana (`units, before, after`) / detail |
| `POST /{id}/cancel` | `reason` | hanya bila belum ada uang/titipan/bukti tertunda |
| `GET /{id}/public-link` · `POST /{id}/public-link/rotate` | | `{code, token, url, path, version}` |
| `POST /{id}/proofs/{pid}/verify` · `…/reject` | `amount?, method, note` · `reason` | verifikasi → pembayaran grup `proof:{pid}` |

`*` = ISO ber-zona (`…Z` atau `+07:00`); naif → 400.

Publik (tanpa login, `routers/booking_public.py`): `POST /api/public/booking/group/lookup {code, phone}` (12/menit/IP +
5/jam/kode) → `{code, token, status}`; `GET /api/public/booking/group/{code}?token=` → payload allowlist
(`code, status, message, unit_count, active_units, units[{index, vehicle_name, vehicle_type, start/end, origin,
destination, status}], total/paid/outstanding/dp_required/dp_outstanding, hold_expires_at, payment, can_upload_proof,
proofs[{id, status, amount_claimed, created_at, reject_reason}], link_expires_at`) — tanpa telepon, id internal, catatan,
URL bukti; `POST /api/public/booking/group/{code}/proof` (multipart `token, amount, sender_name, bank, note, image`).

Jalur lama untuk anak grup `finance_mode=group`: `POST /payments` 409 (kecuali sisa denda anak batal),
`POST /bookings/{id}/cancel|reschedule|confirm` 409, `POST /invoices` 409, `POST /payments/{id}/receipt` (baris grup)
409, `POST /bookings/{id}/send-invoice-wa` → invoice grup yang memuat unit, `POST /bookings/{gid}/proofs/{pid}/verify|reject`
→ alur bukti grup, halaman status per unit: `group_code` diisi, unggah/batal dimatikan. Rombongan lama: semua jalur
per unit tetap; endpoint uang grup → 409.

## 4. Penulis tunggal & transisi (semua CAS)

| Transisi | Penulis | Filter |
|---|---|---|
| grup creating→active / →failed | `create_group` / `sweep` | `{id, state:"creating"}` |
| `active_op` ambil/lepas/perpanjang | `group_op` | ambil `{id, $or:[{active_op:null},{lease_until<now}]}`; lepas & heartbeat `{id, "active_op.id":op}` |
| anak hold→confirmed, `confirmed_at` | `evaluate_dp_gate` | `{id, group_id, status:"hold"}`; `{id, confirmed_at:null}` |
| anak hold/confirmed→cancelled | `cancel_group`, `expire_hold`, `group_ops._run_cancel` (+ jalur tunggal non-grup) | status sah + `paid_amount 0` (tanpa uang) / `group_op_id` (batal unit) |
| anak jadwal/armada/harga | `group_ops._run_reschedule` | `{id, status:{$nin:[cancelled, completed]}}` di dalam kunci armada+sopir |
| `bookings.paid_amount` anak grup | `payments_core.post_group_line` | baris unik dulu, lalu `$inc` ber-penanda `{group_lines:{$ne:key}}` |
| `group_payments.state` planned→applied/needs_review | `_apply`, `_post_lines`, `_finish_titipan_refund` | `{id, state:"planned"}` |
| titipan → unit / refund | `apply_unapplied` / `_finish_titipan_refund` | `{unapplied_amount:v, applications.key ≠ k}` / `{titipan_refunds ≠ id}` |
| `receipt_no` null→nomor | `group_docs.issue_receipt` | klaim `{receipt_no:null, klaim kosong/basi}` lalu set `{receipt_claim.owner}` |
| invoice grup →partial/paid · →void | `sync_group_invoices` · `void_group_invoices` | `{id, status:<asal>}`; `paid` tak pernah turun |
| `group_ops.state` | `group_ops._run` | `{id, state:<asal>}` |
| bukti grup pending→verified/rejected | `group_public.verify_group_proof` / `reject_group_proof` | `{id, status:"pending"}` |

## 5. Algoritma

- `plan_allocation(amount, anak)`: urut `(start_datetime, group_index)` atas anak `hold/confirmed/ongoing/completed`;
  (1) DP unit hold dulu, (2) sisa ke jatuh tempo terdekat; Σ baris + sisa = amount; sisa = titipan.
- `evaluate_dp_gate`: bila semua anak hold `paid ≥ dp` → semua hold→confirmed serentak + satu WA.
- `split_package(total, bobot, urutan)`: largest remainder integer; seri → urutan berangkat; bobot kosong → rata.
  Bobot = harga acuan manual atau tarif otomatis; sebagian unit tanpa tarif → 400.
- `plan_cancellation(anak, C, denda, reallocate)`: `retained=min(paid, fee)`, `movable=paid−retained`,
  `plan_allocation(Σmovable, anak\C)` → pasangan greedy (sumber urut, tujuan urut baris) → `refund = movable − dipindah`.
  Eksekusi: (1) CAS status C→cancelled (verifikasi semua berhasil, bila tidak → needs_review tanpa memindah uang);
  (2) `reallocation` gp (−x/+x, `cash_effect none`); (3) `refund` gp (−r, `cash_effect out`); (4) `post_cancellation`
  per unit (void tagihan unit, invoice denda jujur, lepas armada); (5) gerbang DP; (6) void + terbit ulang invoice grup terbuka; (7) satu WA.
- Jadwal ulang: validasi + bentrok antar-unit dgn jadwal baru di rencana; kunci armada (lama+baru, urut) → sopir (urut);
  cek otoritatif mengecualikan unit grup sendiri; harga ulang per unit = tarif periode baru (+add-on), paket = bagi ulang
  Σ porsi aktif; total baru < terbayar → 400; DP unit hold dihitung ulang; trip standby/fee/pendapatan ikut; invoice grup void+terbit ulang bila total berubah.
- Migrasi E20 (`migrate_legacy`): `distinct group_id` anak tanpa `group_code` → buat grup legacy (bila belum) → isi
  `group_code`/`group_finance_mode` anak.

## 6. Invarian & penegak

| ID | Invarian | Penegak (dibangun) |
|---|---|---|
| G1 | satu pelanggan; grup active ⇒ anak = `unit_count` ∈ [2,30] | `_prepare_units` (unit `customer_id` beda → 400), saga + kompensasi |
| G2 | `(group_id, group_index)` unik | indeks unik-parsial |
| G3 | receipt applied: Σ plan + titipan + titipan dikembalikan = amount; tiap baris ⇔ 1 payments `gp:{id}:{n}` | rencana disimpan dulu; kunci unik; `post_group_line` |
| G4 | realokasi berpasangan Σ=0, `cash_effect none`, satu grup, tanpa kwitansi | `_run_cancel`; `_issue_receipt` 409; `/receipts` mengecualikan |
| G5 | grup tak menyimpan angka turunan | `derive_group` |
| G6 | `hold_expires_at` anak hold = grup | `create_group` (satu `now`) |
| G7 | gerbang DP grup | `evaluate_dp_gate` setelah bayar/titipan/batal/jadwal ulang |
| G8 | invoice grup terbuka ⇔ tak ada invoice non-denda unit terbuka; komposisi berubah ⇒ void | kunci `invoice:group:{gid}`, 409 dua arah, `void_group_invoices` |
| G9 | anak batal dgn paid>0 ⇒ paid ≤ denda + invoice denda | `plan_cancellation` (`retained=min`), `post_cancellation` |
| G10 | satu operasi grup aktif; planned/applying macet dilanjutkan | `active_op` + `sweep`/`resume_op` |
| G11 | anak grup tak punya payments tanpa `group_payment_id` (kecuali denda anak batal) | 409 di `/payments` |
| G12 | Σ kas group_payments (receipt+refund) = Σ payments(`cash_effect≠none`) anak + Σ titipan | desain baris; diuji `_cash_invariant` |
| G13 | sopir tidak dobel antar-unit | cek antar-unit (buat & jadwal ulang) + kunci sopir urut |
| G14 | token publik HMAC berversi, kedaluwarsa, allowlist | `group_public` |
| G15 | waktu ber-zona; `business_date` WIB | `aware_iso`, `wib_date` |
| G16 | paket: Σ `package_share` = `package_total` saat dibuat | `split_package` |

Semua baris di atas kini juga **diperiksa dari data** (`services/group_integrity.compute`, baca-saja) oleh
`scripts/verify_data_integrity.py` (L5) dan pemantau terjadwal produksi; tulis koleksi grup dijaga guardrail AST
INV-GROUP-01 dan validator `$jsonSchema` (ronde 2, [`grup2.md`](grup2.md)).

## 7. Matriks dampak pembaca (yang diubah)

| Pembaca | Keputusan |
|---|---|
| `routers/payments.create_payment` | anak grup → 409 (predikat `is_group_finance`; rombongan lama tetap) |
| `routers/bookings.cancel/reschedule/confirm` | anak grup → 409 |
| `routers/invoices` create / caption / update void→draft / send per booking / receipts | 409 · basis grup · ditolak utk invoice grup · fallback invoice grup · tanpa baris non-kas |
| `documents.invoice_pdf` | invoice grup → "booking" sintetis (GRP, N unit) + baris beku |
| `finance_automation.reconciliation` / `sync_invoice_statuses` | basis Σ unit `booking_ids`; kunci "teratas" per grup |
| `finance_automation.cashflow` | tanpa realokasi (`none`); + titipan pada bulan transfer, − refund titipan pada bulan refund |
| `notifications.scan` (hold) | anak grup → `booking_groups.expire_hold` (sekali per grup, di bawah `active_op`) |
| `automation.process_event` | WA pelanggan per unit anak grup diredam; agregat event grup |
| `reviews.request_and_send/scan_due` | satu ulasan per grup saat semua unit selesai |
| `booking_public.status_payload/attach_proof/cancel_public` | anak grup: `group_code`, unggah & batal dimatikan |
| `booking_admin.list_payment_proofs/verify/reject` | bukti grup → ringkasan grup + delegasi ke `group_public` |
| `numbering.generate("receipt")` | nomor juga dicek di `group_payments.receipt_no` |

## 8. Tes alur uang (`backend/tests/test_fix_grup.py`)

| Tes | Given / When / Then |
|---|---|
| `test_overpay_becomes_titipan_then_refund_is_idempotent` | 2 unit lunas; bayar total+400rb tanpa konfirmasi → 400; dengan konfirmasi → titipan 400rb, tak bisa dialokasikan (tak ada sisa); refund 150rb klik ganda → 1 refund; refund melebihi → 400; G12 |
| `test_late_transfer_to_expired_group_is_titipan` | hold hangus (penyapu) → transfer 600rb = seluruhnya titipan; batal tanpa uang → 400 |
| `test_withholding_pph23_is_data_only` | PPh > uang → 400; 980rb + PPh 20rb → terbayar 980rb, PPh tertunda 20rb → bukti potong diterima → 0 |
| `test_group_receipt_per_transfer_with_stamp_duty_flag` | 6 jt → 1 kwitansi bertanda meterai (idempoten), 5 jt pas → tidak; PDF; kwitansi per baris → 409 |
| `test_group_invoice_exclusive_and_paid_basis_not_double_counted` | invoice grup penuh; kedua → 409; invoice unit → 409; bayar ½ → partial (sinkron massal tak menurunkan; rekonsiliasi paid = ½); lunas → paid; PDF; `has_invoice` |
| `test_partial_cancel_reallocates_then_refunds_without_fake_cash` | 3×2 jt, bayar 2,5 jt (1,3/0,6/0,6); batal u1 denda 200rb → pratinjau = eksekusi: realokasi 1,1 jt ke u2, tanpa refund, invoice denda lunas, 1 WA, klik ganda = 1 op; per unit cancel/reschedule → 409; batal sisa → refund 2,3 jt (`out`); G12 |
| `test_partial_cancel_reallocates_dp_first_and_confirms_group` | DP u1+u2 masuk, u3 belum; batal u1 → uangnya menutup DP u3 → u2,u3 confirmed serentak |
| `test_plan_cancellation_properties` | 400 kasus acak: retained+dipindah+refund = terbayar unit batal; tujuan tak melebihi sisa tagihan |
| `test_package_split_weighted_and_reschedule_subset` | paket 3 jt bobot 1:2:3 → 500rb/1 jt/1,5 jt (Σ=paket); bentrok armada antar-unit → 400; waktu naif → 400; geser 1 unit → hanya unit itu, 1 WA, total tetap |
| `test_reschedule_reprice_per_unit_then_titipan_applies` | titipan 300rb; jadwal ulang + harga ulang menaikkan total → titipan teralokasi habis; G12 |
| `test_active_op_lease_and_event_outbox_and_crash_resume` | `active_op` berlaku → 409; lease habis → jalan & dilepas; event dibuat hilang → penyapu mengirim; baris tertulis tanpa `$inc` → penyapu menerapkan sekali |
| `test_interrupted_cancel_op_resumed_by_sweeper_once` | op batal unit terputus setelah status berubah → penyapu (2×) melanjutkan rencana tersimpan: realokasi 500rb + refund 500rb sekali, 1 WA; G12 |
| `test_public_group_page_token_allowlist_and_group_proof` | token tak disimpan; payload tanpa telepon/id; token salah 404; lookup; anak grup tanpa unggah/batal; satu bukti menunggu; verifikasi lewat antrean lama 2× → 1 pembayaran `proof:{id}`, semua confirmed; rotasi → token lama 404; 45 hari setelah selesai → 410 |
| `test_customer_wa_dampened_per_unit_and_aggregated_per_group` | assign 2 unit → WA per unit diredam, 1 event grup; H-1 → 1 event grup; selesai 1 unit → belum; 2 unit → 1 event grup + target ulasan unit pertama (kode GRP) |
| `test_legacy_e20_group_migrated_per_unit_idempotent` | migrasi → grup `per_unit_legacy`, ulang → tetap 1; bayar per unit 200; bayar grup 409 |
| `test_group_validation_offset_customer_and_note` | waktu naif 400; unit pelanggan lain 400; 31 unit 422; catatan tak disalin ke anak |

## 9. Sisa / di luar cakupan

- ~~Validator koleksi `$jsonSchema`, INV-G di `scripts/verify_data_integrity.py`, guardrail AST INV-GROUP-01~~ —
  dibangun ronde 2 ([`grup2.md`](grup2.md)): `services/group_integrity.py` (validator moderate/warn + `compute` INV-G1..G16,
  juga di pemantau terjadwal `integrity_monitor`), `scripts/guardrails/verify_group_writers.py`.
- ~~Detektor duplikat lunak (NH-03, NH-16); perpanjangan hold grup (`extend_hold`); laporan "transaksi vs unit" (L-65)~~ —
  ronde 2 (`POST /{id}/extend-hold`, `possible_duplicates`, `reports.transactions_vs_units`).
- Pembalikan (`reversal`) pembayaran grup salah catat (masih lewat titipan/refund/batal unit).
- Grup multi-pelanggan, realokasi lintas grup, manifest penumpang, penghentian dini unit `ongoing` (sengaja tidak).
- Konversi penawaran → grup (L-66): dibangun domain lain; penulis `booking_groups.quotation_id` kini `booking_groups.link_quotation`.
- Alur pajak PPh 23 sebagai baris non-kas yang dialokasikan (menunggu konsultan); meterai elektronik.
