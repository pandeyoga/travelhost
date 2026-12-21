# R5 — Desain IDEAL skema data & aturan: booking multi-unit "satu transaksi" (sebelum dibangun)

| | |
|---|---|
| Putaran / sudut | Putaran 2, sudut **R5** (fitur rencana, desain ideal) |
| Tanggal | 2026-12-16 |
| Kode acuan | snapshot baca-saja `src/` @ **9e4bb3d** (semua rujukan `berkas:baris` relatif terhadap root snapshot) |
| Masukan | `FITUR_RENCANA.md`, laporan putaran 1 `putaran1/C-fitur-rencana.md` (C-01..C-20, K-C1..K-C12), ringkasan `putaran1/2026-12-16-audit-data.md` (E-xx, AM-x, K-xx), prototipe `prototipe/alokasi_dp.py` & `rekonsiliasi_grup.py` |
| Metode | baca kode snapshot; riset regulasi web (baca-saja); 2 skrip baru **tanpa MongoDB** (fungsi murni + DB tiruan di memori + fungsi ASLI `services/availability.py`) |
| Skrip & keluaran | `putaran2/r5/alokasi_ideal.py` (+`.out`), `putaran2/r5/saga_sim.py` (+`.out`) — dijalankan `python -I -B`; jumlah `.pyc` di snapshot tetap 158 sebelum/sesudah |
| Severity | rubrik `BRIEF_UMUM.md`, dinilai **"bila fitur dibangun tanpa desain ini"**; yang sudah ada di kode ditandai *(sudah ada)* |
| ID | temuan **R5-01..R5-14**, kasus tidak bahagia **NH-01..NH-19**, invarian **INV-G1..INV-G16**, keputusan **KP-R5-1..KP-R5-12**; semua ditautkan ke C-xx/E-xx/K-xx |

---

## 0. Ringkasan untuk pemilik

**Kesimpulan:** rencana orkestrator (1 booking per unit + dokumen induk grup, DP grup = Σ DP per unit,
DP dipenuhi dulu, batal sebagian boleh, 2–30 unit, tanpa transaksi DB) **layak dibangun**, asal aturan
di bawah ini (rinci di §7) masuk spesifikasi **sebelum** kode ditulis. Kalau tidak, kesalahan sistem lama akan
terulang: banyak penulis untuk satu status, uang di luar pembukuan, dan grup yang setengah jadi.

**5 risiko desain teratas** (yang paling mahal bila terlewat):

1. **Rencana pembagian uang wajib disimpan dulu, baru diterapkan (R5-01, Kritis bila terlewat).** Simulasi:
   satu transfer Rp2.000.000 untuk 5 unit, sistem mati setelah baris pertama, lalu admin mengulang. Pola
   "hitung ulang saat diulang" mencatat **Rp2.239.000**, yaitu Rp239.000 lebih dari uang yang masuk, dan
   tidak ada error yang muncul. Pola "rencana disimpan + kunci per baris" tepat Rp2.000.000 di semua titik
   mati yang diuji.
2. **Gerbang DP harus di tingkat grup, bukan per unit (R5-02).** Bila DP grup dibayar sebagian, gerbang per
   unit (aturan sekarang) mengonfirmasi sebagian unit dan membiarkan sisanya menunggu sampai hangus. Hal ini
   terjadi pada **89,4%** pembayaran DP parsial dalam simulasi. Usulan: semua unit naik bersama saat DP grup
   lengkap. Bila batas waktu lewat dan sudah ada uang masuk, grup masuk antrean keputusan ops, bukan
   dibatalkan diam-diam.
3. **Uang yang tidak muat harus tetap tercatat (R5-03).** Contohnya kelebihan bayar, atau transfer yang
   datang setelah grup batal. Sistem sekarang menolak keduanya (`routers/payments.py:40-42,76`), sehingga
   uang yang sudah ada di bank tidak tercatat di buku. Usulan: "titipan" di pembayaran grup, tetap masuk
   laporan kas, dan menunggu keputusan refund.
4. **Satu jalur masuk per aksi grup (R5-01/R5-06/R5-10).** Pembayaran, batal, jadwal ulang, dan hangus
   untuk unit anggota grup hanya boleh lewat layanan grup, dengan kunci operasi grup yang punya pemilik dan
   masa sewa. Kunci (mutex) yang ada sekarang terbukti bisa **melepas kunci milik proses lain** setelah 20
   detik (eksperimen A, memakai fungsi asli), sehingga dua proses bisa berjalan bersamaan.
5. **Potongan pajak & meterai harus ada di model sejak awal (R5-04/R5-05).** Pelanggan korporat yang
   memotong PPh 23 2% akan terlihat "kurang bayar" selamanya. Kwitansi grup di atas Rp5 juta termasuk objek
   bea meterai (UU 10/2020 Psl 3 ayat (2) huruf g), dan yang terutang adalah *penerima dokumen* (Psl 9 ayat (1)). Keduanya perlu dikonfirmasi ke konsultan pajak.

**Regulasi yang mengubah model data:** UU 10/2020 Bea Meterai → kwitansi dibuat **per transfer grup**
dengan penanda meterai. PSAK 72 (kini PSAK 115, setara IFRS 15) → harga paket dibagi **berbobot tarif**;
DP adalah **liabilitas kontrak**, bukan pendapatan; pembatalan sebagian adalah modifikasi kontrak, sehingga
realokasi non-kas sah. UU PDP → manifest penumpang tidak masuk MVP (data anak termasuk data spesifik) dan
kontak cukup satu PIC per grup. PM Perhubungan → dokumen operasional berlaku **per kendaraan**; ini
memperkuat keputusan "1 booking per unit". Rincian di §2.

**Keputusan pemilik teratas:** KP-R5-1 gerbang DP grup (rekomendasi: semua unit naik bersama) · KP-R5-3
titipan uang lebih/terlambat (rekomendasi: dicatat, bukan ditolak) · KP-R5-4 invoice grup bernomor masuk
MVP (rekomendasi: ya; jangan buat "proforma lalu invoice" = dua dunia) · KP-R5-6 meterai siapa yang
menanggung (konsultan) · KP-R5-8 replica set (rekomendasi: ya sebelum P1; saga tetap wajib). Daftar lengkap
di §8.

**Hitungan temuan R5:** Kritis **1** · Tinggi **4** · Sedang **6** · Rendah **3** (14). Selain itu ada 10 hal
yang diperiksa dan ternyata baik (§9.2).

---

## 1. Asumsi orkestrator: diterima, dikoreksi, atau diperkuat

| # | Keputusan orkestrator | Sikap R5 | Bukti |
|---|---|---|---|
| 1 | 1 booking per unit + induk `booking_groups` | **Diterima & diperkuat.** Unit = kewajiban pelaksanaan terpisah (IFRS 15) dan dokumen angkutan per kendaraan (PM Perhubungan). Induk menyimpan **identitas, kebijakan, status saga, dan kunci operasi**, bukan angka (C-12) | §2, §3 |
| 2 | DP grup = Σ DP per unit; alokasi DP dulu | **Diterima + 3 koreksi:** (a) gerbang DP **level grup** (R5-02); (b) "lalu sisa" = **jatuh tempo terdekat dulu**, bukan proporsional (R5-11); (c) rencana alokasi **disimpan sebelum diterapkan** (R5-01) | `r5/alokasi_ideal.out` S1, S3; `r5/saga_sim.out` C |
| 3 | Batal sebagian boleh | **Diterima** dengan urutan tetap: uang unit batal → tutup dendanya sendiri → sisa **direalokasi berpasangan** (−x/+x, non-kas) ke unit aktif → yang tak tertampung → refund | S1c + properti acak (0 pelanggaran) |
| 4 | Harga per unit dari tarif + opsi harga paket dibagi | **Diterima**, pembagian **berbobot tarif** (largest remainder), bukan rata (R5-07) | S2; IFRS 15 ¶74, ¶81 |
| 5 | 2–30 unit | **Diterima** + batas unit `hold` aktif per pelanggan & ukuran payload (§5) | `backend/schemas.py:139` (sekarang min 1, tanpa maks) |
| 6 | Tanpa replica set → saga/intent + penyapu | **Diterima.** Kunci operasi grup = field `active_op` ber-lease & berpemilik di dokumen grup (bukan `named_lock`); versi transaksi = opsi (§7.8). Transaksi **tidak** menghapus kebutuhan kunci armada (write skew, R5-13) | `r5/saga_sim.out` A, B |

---

## 2. Regulasi & standar yang MENGUBAH model data

Hal hukum dan pajak di bawah ini **perlu dikonfirmasi ke konsultan hukum/pajak/akuntan**. Kolom "Status"
menyebut seberapa jauh teksnya sudah dibaca di sesi ini.

| Aturan | Isi yang relevan | Dampak ke model data fitur grup | Status sumber |
|---|---|---|---|
| **UU 10/2020 Bea Meterai** | Psl 3 ayat (2) huruf g: dokumen yang menyatakan jumlah uang **lebih dari Rp5.000.000** yang (1) menyebutkan penerimaan uang, atau (2) berisi pengakuan bahwa utang telah dilunasi/diperhitungkan. Psl 5: tarif tetap Rp10.000. Psl 7: tanda terima untuk keperluan **intern** dikecualikan. Psl 9 ayat (1): untuk dokumen sepihak, bea meterai **terutang oleh pihak yang menerima dokumen** | (a) **Kwitansi per transfer** (`group_payments`), bukan per baris alokasi unit; satu transfer = satu kwitansi. Memecah satu transfer menjadi N kwitansi di bawah Rp5 jt berisiko dipersoalkan (C-08). (b) Field `stamp_duty_required = amount > 5_000_000` (ketat ">"; Rp5.000.000 pas = tidak), `stamp_duty_mode` (none/physical/e_meterai), `stamp_serial`, `stamp_duty_borne_by` (customer/company), karena menurut Psl 9(1) yang terutang adalah penerima kwitansi (pelanggan). (c) **Invoice grup yang dicetak "LUNAS"** > Rp5 jt dapat bersifat "pengakuan utang dilunasi" → penanda yang sama di invoice | Psl 3(2)g, 5, 7, 9(1) dibaca dari transkripsi Wikisource; teks resmi JDIH belum dibaca langsung. **Perlu dikonfirmasi ke konsultan pajak** |
| **PSAK 72 → PSAK 115** (penomoran ulang IAI sejak 1-1-2024, isi = IFRS 15); entitas privat mungkin memakai **SAK EP** (efektif 1-1-2025, berbasis IFRS for SMEs) | IFRS 15 ¶17: kontrak dengan pelanggan yang sama pada waktu yang sama digabung. ¶74: harga transaksi dialokasikan ke tiap kewajiban pelaksanaan secara relatif terhadap harga jual berdiri sendiri. ¶81: diskon dialokasikan proporsional ke semua kewajiban. ¶106: pembayaran sebelum jasa diserahkan = **liabilitas kontrak**. ¶35(a): pelanggan menerima & memakai manfaat seiring jasa berjalan (pengakuan sepanjang waktu). ¶18–21: modifikasi kontrak | (a) Grup = **satu kontrak**, unit = kewajiban pelaksanaan → mendukung "1 booking per unit" dengan `total_amount` per unit = harga transaksi teralokasi. (b) **Harga paket dibagi berbobot tarif** (bobot = tarif normal unit), bukan rata (R5-07). (c) DP/pelunasan sebelum jalan = liabilitas kontrak per unit (Σ `payments` unit yang belum selesai); laporan "pendapatan diterima di muka" per grup bisa diturunkan tanpa field baru. (d) Batal sebagian = modifikasi kontrak → **realokasi non-kas** uang ke unit tersisa itu sah; denda yang ditahan = pendapatan pada tanggal batal. (e) Butuh `service_start/end` & `completed_at` per unit (sudah ada) | ¶17, 21(a), 35(a), 74, 81, 106 dibaca sebagian di ifrs.org; penomoran PSAK 115 & SAK EP dari publikasi IAI/KPMG (hasil penelusuran). **Kerangka yang dipakai perusahaan (PSAK/SAK EP/SAK EMKM) dikonfirmasi ke akuntan** (terkait K-03) |
| **PPh Pasal 23 atas sewa kendaraan** (bukan diminta, tetapi mengubah model) | Sewa kendaraan oleh pelanggan **badan yang ditunjuk pemotong** dipotong 2% dari bruto dan diberi bukti potong (4% tanpa NPWP) | `group_payments.withholding {pph23_amount, bukti_potong_no, status}`: alokasi dihitung atas **bruto** (uang diterima + potongan). Bagian yang dipotong dicatat sebagai baris `payments` dengan `cash_effect = none`, sehingga unit bisa lunas tanpa kas palsu (R5-04). PPN (status PKP, sewa vs angkutan umum) → sisakan `tax_lines[]` kosong di invoice grup | Sumber sekunder (Ortax, Pajak.com, DDTC). **Perlu dikonfirmasi ke konsultan pajak** (terkait K-04, E-39, E-46) |
| **UU 27/2022 PDP** | Psl 4: data spesifik mencakup **data anak**. Psl 25: pemrosesan data anak wajib persetujuan orang tua/wali. Prinsip pemrosesan terbatas & spesifik (Psl 16, teks belum dibaca langsung). Psl 20: dasar pemrosesan termasuk pelaksanaan perjanjian | (a) **Tanpa manifest penumpang di MVP**; rombongan sekolah/umrah/keluarga hampir pasti memuat anak. (b) Kontak cukup **satu PIC per grup** (`pic.name/phone`) + opsional `unit_contact` per unit yang hanya terlihat oleh sopir unit itu, H-1 sampai selesai. (c) Payload event/WA minimal (id + kode); halaman publik grup memakai allowlist. (d) Bila kelak manifest wajib (lihat baris PM Perhubungan): koleksi terpisah `unit_manifests` dengan field minimal, penanda anak, retensi terbatas | Psl 4 & 25 dari transkripsi Wikisource/hukumonline; Psl 16 & 20 **belum diverifikasi**. **Perlu dikonfirmasi ke konsultan hukum** (terkait K-12) |
| **PM Perhubungan 117/2018** (angkutan orang tidak dalam trayek, termasuk pariwisata & sewa; diubah PM 16/2019) dan **PM 15/2019** | PM 117/2018: jenis layanan tidak dalam trayek mencakup angkutan pariwisata (Psl 4, dari cuplikan). Aturan pendahulu (PM 32/2016) mensyaratkan **dokumen perjalanan sah per kendaraan**: STNK, kartu uji, kartu pengawasan (cuplikan). **PM 15/2019 mengatur angkutan DALAM trayek** (judul Berita Negara 304/2019); cuplikannya menyebut kartu pengawasan elektronik memuat daftar identitas penumpang | (a) Dokumen operasional/legal melekat **per kendaraan** → tetap 1 booking per unit, dan "surat jalan" dicetak per unit, bukan per grup. (b) PM 15/2019 kemungkinan **tidak berlaku** untuk sewa/pariwisata karena mengatur dalam trayek. Kewajiban manifest untuk pariwisata **belum terverifikasi**, jadi manifest = P2 opsional, menunggu konsultan. (c) Referensi `vehicle_id` cukup; dokumen kendaraan (KIR, kartu pengawasan) di master armada, bukan di grup | Teks pasal **tidak bisa dibaca** (peraturan.go.id 503, peraturan.bpk.go.id 403); hanya judul/status (BPK) & cuplikan mesin pencari. **URL belum diverifikasi isinya; perlu dikonfirmasi ke konsultan hukum** |
| **UU KUP — retensi 10 tahun** (dari brief) | Buku, catatan & dokumen dasar pembukuan disimpan 10 tahun | `group_payments`, invoice grup, kwitansi grup, `group_ops` **tidak boleh dihapus**; koreksi = pembalikan (reversal) / void. Validator & endpoint tanpa DELETE (terkait E-13, K-05) | Dari brief; **perlu dikonfirmasi ke konsultan** |

---

## 3. Model data ideal

### 3.1 Hierarki, identitas, penomoran

```
customers ─1:n─ booking_groups ─1:n(2..30)─ bookings (unit) ─1:≤1 aktif─ trips
                     │                         │
                     ├─1:n─ group_payments ─1:n─ payments (baris alokasi per unit)
                     ├─1:n─ group_ops (niat operasi: batal/jadwal ulang/hangus/perpanjang)
                     ├─1:n─ invoices (scope=group)            bookings ─1:n─ invoices (scope=booking: denda unit)
                     └─1:n─ payment_proofs (group_id, P1) ──0..1── group_payments
```

| Identitas | Aturan | Alasan |
|---|---|---|
| `booking_groups.id` | `grp_` + 16 hex (`core_utils.new_id`, `backend/core_utils.py:28-29`), sama dengan format E20 sekarang | data lama tinggal di-upsert |
| `booking_groups.code` | `GRP-{seq:04d}` dari `counters.next_seq(db,"booking_group")` (**tanpa reset periode**) + indeks **unik**; tangani `DuplicateKeyError` dengan menarik nomor berikutnya | bukan dokumen legal; **boleh bolong** (dinyatakan eksplisit). `services/numbering` khusus dokumen keuangan ber-periode (C-19). Counter sendiri belum unik (E-12) → indeks unik `counters.id` jadi prasyarat |
| Booking unit | kode `BK-xxxx` tetap per unit (`services/counters.py:30-32`); `group_index` 1..n **unik per grup** | dispatch, sopir, kalender tetap per unit |
| Kwitansi grup | nomor aturan `receipt` (`services/numbering`) di `group_payments.receipt_no`, `_TAKEN_IN` diperluas | satu transfer = satu kwitansi (§2) |
| Invoice grup | nomor aturan `invoice_dp`/`invoice_settlement`/`invoice` (sama dengan per booking), periode **WIB** (E-26 prasyarat) | satu mesin penomoran |

### 3.2 ER ideal

```mermaid
erDiagram
    CUSTOMERS ||--o{ BOOKING_GROUPS : "memesan"
    BOOKING_GROUPS ||--|{ BOOKINGS : "unit 2..30 (group_id, group_index unik)"
    BOOKINGS ||--o{ TRIPS : "maks 1 trip aktif"
    BOOKING_GROUPS ||--o{ GROUP_OPS : "niat operasi multi-dokumen"
    BOOKING_GROUPS ||--o{ GROUP_PAYMENTS : "kas masuk/keluar, realokasi, pembalikan"
    GROUP_PAYMENTS ||--|{ PAYMENTS : "baris alokasi per unit"
    BOOKINGS ||--o{ PAYMENTS : "paid_amount = jumlah baris"
    BOOKING_GROUPS ||--o{ INVOICES : "scope=group"
    BOOKINGS ||--o{ INVOICES : "scope=booking (hanya denda unit)"
    BOOKING_GROUPS ||--o{ PAYMENT_PROOFS : "bukti transfer grup (P1)"
    PAYMENT_PROOFS |o--o| GROUP_PAYMENTS : "diverifikasi menjadi"

    BOOKING_GROUPS {
        string id PK "grp_hex16"
        string code UK "GRP-0001"
        string customer_id FK
        string state "creating|active|failed"
        string finance_mode "group|per_unit_legacy"
        string pricing_mode "per_unit|package"
        long package_total "rupiah, mode package"
        bool require_dp
        string hold_expires_at "ISO UTC, cermin di anak hold"
        int unit_count "2..30, beku saat dibuat"
        object active_op "id, kind, lease_until (kunci operasi)"
        string idempotency_key UK "parsial"
        int version "CAS"
    }
    BOOKINGS {
        string id PK
        string group_id FK "parsial"
        int group_index "unik per grup"
        long total_amount
        long paid_amount "= jumlah payments"
        long dp_amount
        string status
    }
    GROUP_PAYMENTS {
        string id PK "gpy_hex16"
        string group_id FK
        string kind "receipt|refund|reallocation|reversal"
        long amount
        long unapplied_amount "titipan"
        string state "planned|applied|needs_review"
        array plan "baris alokasi disimpan sebelum diterapkan"
        string idempotency_key UK
        string receipt_no UK "parsial"
    }
    PAYMENTS {
        string id PK
        string booking_id FK
        string group_payment_id FK "parsial"
        long amount
        string type "dp|settlement|penalty|refund|realokasi|withholding"
        string cash_effect "in|out|none"
        string idempotency_key UK "gp:gpid:booking"
    }
    INVOICES {
        string id PK
        string scope "booking|group"
        string group_id FK
        array booking_ids "komposisi beku"
        long paid_before "basis grup saat terbit"
        long amount
        string status
    }
    GROUP_OPS {
        string id PK "gop_hex16"
        string group_id FK
        string kind "cancel_units|cancel_all|reschedule|extend_hold|expire"
        string state "planned|applying|applied|needs_review"
        object plan
        string idempotency_key UK
    }
```

### 3.3 Arus uang (satu sumber angka, tanpa uang di luar buku)

```text
Transfer pelanggan Rp X (+ potongan PPh 23 Rp W bila ada; P1)
  └─ group_payments{kind=receipt, amount=X, plan=[(unit, a_i)], unapplied=U, state planned→applied}
        Σ a_i + U == X + W                                         (INV-G3)
        ├─ payments{booking=unit_i, amount=a_i, type=dp|settlement, cash_effect=in,
        │           idempotency_key="gp:{gpid}:{unit}", group_payment_id}   ← lewat payments_core
        ├─ payments{type=withholding, cash_effect=none} untuk porsi W (P1)
        └─ U = titipan (kelebihan / grup tanpa unit aktif) → antrean refund / dipakai nanti
  unit.paid_amount := Σ payments(unit)            (INV-2 lama, dihitung ulang di bawah kunci grup)
  "terbayar grup"  := Σ paid_amount anak          (TURUNAN, tidak disimpan — C-12)
  Laporan kas      := Σ payments(cash_effect≠none) + Σ group_payments.unapplied_amount
  Kwitansi         := satu per group_payments(kind=receipt) — tidak per baris
Batal sebagian:  group_payments{kind=reallocation, amount=0} → pasangan payments
                 (−x unit batal / +x unit aktif, type=realokasi, cash_effect=none)   (INV-G4)
Refund:          group_payments{kind=refund, amount<0} → payments{type=refund, cash_effect=out}
Koreksi salah catat: group_payments{kind=reversal, reverses_id} → baris negatif persis (tanpa hapus)
```

Prinsip: **satu rupiah berada di tepat satu tempat buku kas.** Baris realokasi dan potongan pajak tidak
pernah menjadi kas. `cash_effect` diturunkan dari `type` saat ditulis (bukan dari filter tersebar di tiap
laporan), sehingga laporan kas cukup memeriksa satu field.

### 3.4 Invoice grup yang kompatibel dengan mesin invoice per booking

| Mesin sekarang @ 9e4bb3d | Aturan untuk `scope=group` |
|---|---|
| `invoice_paid_portion(inv, booking_paid)` = `clamp(paid − paid_before, 0, amount)` (`backend/services/documents.py:310-318`) | **Fungsi tidak diubah.** Yang berubah hanya basis: `paid_basis(db, inv)` = `booking.paid_amount` untuk `scope=booking`, dan **Σ `paid_amount` semua anak grup** (termasuk yang batal) untuk `scope=group`. Basis grup **tidak berubah oleh realokasi** (Σ=0), hanya oleh kas masuk/keluar. `paid_before` = basis grup saat terbit |
| Aturan 409 tagihan tumpang-tindih + mutex `invoice:{booking_id}` (`backend/routers/invoices.py:95-117`) | Untuk anak grup **dan** invoice grup dipakai satu kunci `invoice:group:{gid}`. **Eksklusivitas level** (INV-G8): selama grup punya invoice grup terbuka, anak tidak boleh punya invoice non-denda terbuka, dan sebaliknya. `_open_unpaid` grup = invoice grup terbuka dengan porsi < amount |
| `sync_invoice_status(db, booking_id)` setelah pembayaran (`documents.py:321-334`) | Satu panggilan `sync_group_invoices(db, gid)` per `group_payments` (bukan N kali); tidak pernah menurunkan `paid` (P0-4/E-09) |
| `sync_invoice_statuses` & `reconciliation` (`backend/services/finance_automation.py:152-213`) | Memakai `paid_basis`; eksperimen putaran 1 (`prototipe/rekonsiliasi_grup.out`) menunjukkan keduanya menurunkan invoice grup lunas bila basis tetap per `booking_id` |
| Void saat batal `update_many({booking_id})` (`backend/services/booking_cancel.py:24-27`) | Komposisi grup berubah (batal sebagian, jadwal ulang berharga baru, ganti paket) → **void + terbit ulang** invoice grup **terbuka** (nomor baru; yang lama disimpan, tidak boleh dihapus). Invoice grup `paid` tidak disentuh |
| PDF membaca satu booking (`documents.py:205-233`) | Varian PDF grup: baris per unit dari `lines[]` yang **dibekukan saat terbit** (kode BK, armada, periode WIB, subtotal); total, sudah dibayar, dan ditagih dari field invoice |

### 3.5 Diagram status

**(a) Dokumen grup: status yang disimpan, penulis tunggal `services/booking_groups.py`**

```mermaid
stateDiagram-v2
    [*] --> creating : POST /booking-groups (niat + idempotency_key + active_op)
    creating --> active : semua anak tersimpan, CAS state=creating dan active_op.id=milik
    creating --> creating : klik ulang kunci sama setelah lease habis = lanjutkan (roll-forward)
    creating --> failed : penyapu, lease + 5 menit lewat, anak dibatalkan (group_creation_failed)
    active --> active : operasi grup (bayar, batal, jadwal ulang, perpanjang, hangus) lewat active_op
    failed --> [*]
```

**(b) Status tampilan grup: TURUNAN dari anak, tidak disimpan (`derive_group`, fungsi murni)**

| Kondisi anak (non-batal) | Status tampilan grup |
|---|---|
| tidak ada anak non-batal | `cancelled` |
| ada `hold` | `hold` (menunggu DP grup; batas = `group.hold_expires_at`) |
| ada `ongoing` | `ongoing` |
| semua `completed` | `completed` |
| selain itu | `confirmed` (+ lencana "k unit batal" bila ada) |
| `payment_status` grup | `derive_payment_status(Σ paid anak non-batal, Σ total anak non-batal)` |

**(c) Status booking unit di dalam grup (transisi sah)**

```mermaid
stateDiagram-v2
    [*] --> hold : buat grup (require_dp)
    [*] --> confirmed : buat grup (tanpa DP)
    hold --> confirmed : gerbang DP GRUP (semua unit hold naik bersama)
    hold --> cancelled : hangus paid=0 / batal grup / rollback pembuatan / batal publik seluruh grup (P1)
    confirmed --> cancelled : batal sebagian atau seluruh (admin, lewat layanan grup)
    confirmed --> ongoing : trip mulai (services/trips.py, tidak berubah)
    ongoing --> completed : trip selesai / selesai manual (tidak berubah)
    confirmed --> completed : selesai manual
    completed --> [*]
    cancelled --> [*]
```

Dilarang untuk anak grup `finance_mode=group`: promosi DP per unit (`routers/payments.py:130-147`),
pembatalan oleh penyapu per unit (`services/notifications.py:238-284`), batal publik per unit
(`services/booking_public.py:452-474`), batal/jadwal ulang/bayar/terbit invoice non-denda per unit lewat
endpoint lama (semuanya membalas **409** yang menunjuk endpoint grup).

### 3.6 Urutan langkah pembayaran grup

```mermaid
sequenceDiagram
    participant UI as Admin (finance)
    participant GP as services/group_payments
    participant G as booking_groups (active_op)
    participant P as services/payments_core
    UI->>GP: POST /booking-groups/{id}/payments (idempotency_key)
    GP->>GP: insert group_payments{state:planned} (kunci unik → replay)
    GP->>G: CAS active_op (lease 30 dtk, pemilik)
    GP->>GP: plan_allocation (DP dulu, lalu jatuh tempo terdekat) → SIMPAN plan
    loop tiap baris
        GP->>P: record_payment(key="gp:{gpid}:{unit}", notify=False, promote=False)
        P->>P: insert payments (unik) → paid_amount = Σ payments
    end
    GP->>GP: CAS state planned→applied
    GP->>G: gerbang DP grup → CAS tiap anak hold→confirmed, confirmed_at
    GP->>GP: sync_group_invoices + 1 event (dedupe gpid)
    GP->>G: lepas active_op (CAS pemilik)
```

---

## 4. Jalur tidak bahagia (dirancang sejak awal)

| ID | Kasus | Perilaku ideal | Data yang dibutuhkan | Tautan |
|---|---|---|---|---|
| NH-01 | Gagal di tengah pembuatan (unit ke-3 dari 5) | Semua validasi (armada, perawatan, sopir, bentrok **antar-unit** armada & sopir) dijalankan **di dalam kunci** sebelum insert pertama → konflik = 400 tanpa efek. Bila proses mati setelah k insert: klik ulang dengan kunci yang sama (setelah lease habis) **melanjutkan** sampai lengkap; tanpa klik ulang, penyapu me-**rollback** (anak `cancelled`, alasan `group_creation_failed`, tanpa WA) dan grup `failed`. Tidak pernah ada grup `active` dengan anak < n | `booking_groups.state/plan/unit_count/active_op/idempotency_key/request_hash`; unik `(group_id, group_index)` | C-04, `r5/saga_sim.out` B (14/14 titik crash OK) |
| NH-02 | Klik ganda / retry pembuatan | Kunci sama + isi sama → **replay** (200, grup yang sama); kunci sama + isi beda → **422**; kunci sama saat sedang diproses → **409** (FE mengulang otomatis); grup `failed` → 409 "buat ulang dengan kunci baru" | `idempotency_key` (dibuat FE saat dialog dibuka, dipakai ulang saat retry), `request_hash` sha256 isi kanonik | C-04, saga_sim B |
| NH-03 | Pembayaran grup ganda | Kunci sama → replay. Dua admin mencatat transfer yang sama (kunci beda) → detektor duplikat lunak (grup, nominal, `business_date`, metode, `bank_ref`) → 409 kecuali `confirm_duplicate=true` (tercatat di audit). Bukti transfer → kunci `proof:{id}` (pola `routers/booking_admin.py:104`). P1: unik `(bank_account_id, bank_ref)` | `bank_ref`, `business_date`, `proof_id`, `request_hash` | C-05, E-39 |
| NH-04 | Pembayaran terlambat (grup sudah hangus/batal) | **Tidak ditolak.** Bila ada unit aktif → alokasi biasa. Bila tidak ada → seluruhnya **titipan** (`unapplied_amount`) + alarm `attention` "dana grup tanpa unit" → keputusan ops: aktifkan ulang (grup baru dengan armada tersedia, titipan dipindah lewat realokasi antar-grup **dilarang** → refund lalu bayar baru, atau KP) atau refund | `unapplied_amount`, kelas attention `group_unapplied_funds` | R5-03, C-02 |
| NH-05 | Bayar kurang (DP parsial) | Alokasi DP dulu; semua unit tetap `hold` (gerbang grup); WA "DP diterima Rp X, kurang Rp Y sebelum {batas WIB}". Lewat batas + `paid>0` → **antrean keputusan ops** (perpanjang / kurangi unit / batal + refund/denda), bukan batal otomatis (K-01a) | `hold_expires_at` grup + cermin anak, `confirmed_at` | R5-02, C-01, C-02, S1a |
| NH-06 | Bayar lebih | Alokasi sampai Σ sisa tagihan unit aktif; kelebihan → titipan + alarm; P1: alur refund (`requested→paid` dengan bukti, E-40) atau dipakai booking berikutnya | `unapplied_amount` | R5-03, S1d |
| NH-07 | Satu unit batal setelah DP grup | `cancel_units`: uang unit batal → tutup dendanya (`retained = min(paid, fee)`) → sisa direalokasi DP-dulu ke unit aktif (pasangan −x/+x) → sisa tak tertampung → refund. Lalu gerbang grup dievaluasi ulang, invoice grup terbuka di-void + diterbitkan ulang, satu WA. **Tanpa refund palsu & pembayaran palsu** | `group_ops(kind=cancel_units, plan)`, `group_payments(kind=reallocation)`, `payments(type=realokasi, cash_effect=none)` | C-06, S1c, properti acak |
| NH-08 | Hold grup kedaluwarsa | Penyapu **per grup**: `paid=0` & tanpa bukti tertunda → batal semua unit lewat `cancel_core` (satu op, satu WA `booking_group.hold_expired`); `paid>0` atau bukti tertunda → tidak dibatalkan, alarm `group_dp_short` | `group_ops(kind=expire)`; penyapu per unit melewati anak grup | C-02, E-05 |
| NH-09 | Jadwal ulang sebagian unit | `reschedule` untuk subset unit, **semua-atau-tidak**: kunci operasi grup → kunci armada (lama+baru, urut) → kunci sopir (urut) → validasi semua → tulis. `reprice` bawaan **False** (wajib untuk `package`; untuk `per_unit` tampilkan selisih harga dan minta konfirmasi). DP unit `hold` dihitung ulang; unit `confirmed` tidak pernah diturunkan; invoice grup terbuka void+terbit ulang bila total berubah; trip `standby` & fee sopir ikut; satu WA berisi daftar unit yang berubah | `group_ops(kind=reschedule, plan)` | C-13, E-11 |
| NH-10 | Ganti armada satu unit | Endpoint yang sama dengan `vehicle_id` baru; cek bentrok antar-unit; baris invoice yang sudah terbit tetap memakai snapshot saat terbit (dokumen legal) | sama dengan NH-09 | C-13, E-32 |
| NH-11 | Sopir dobel antar-unit | Ditolak saat buat/PATCH/jadwal ulang: cek antar-unit dalam grup + cek DB **di dalam kunci sopir yang diurutkan** setelah kunci armada (INV-G13) | `driver_id` per unit | C-09, E-24 |
| NH-12 | Batas tanggal WIB | Input waktu **wajib ber-offset** (naif → 422); FE mengirim `+07:00` dari zona bisnis, bukan `toISOString()` zona browser (`frontend/src/components/app/GroupBookingDialog.jsx:16-20`). Jatuh tempo pelunasan H-1 = `business_date(start) − 1` pukul 23.59 WIB (aturan eksplisit); `group_payments.business_date` (WIB) = tanggal kas; penomoran per periode WIB (E-26); satu `now` per operasi untuk semua `hold_expires_at` | `business_date`, `paid_at` (tanggal bank, ≤ sekarang) terpisah dari `recorded_at` (server) | C-18, E-26, E-66, R5-12 |
| NH-13 | Batal seluruh grup setelah sebagian trip jalan | `cancel_all` hanya menyentuh unit `hold/confirmed`; `completed` tetap (pendapatan diakui); `ongoing` → ditolak (penghentian dini = di luar MVP, manual). Uang unit batal: denda → realokasi ke unit tersisa yang masih punya sisa tagihan (termasuk `completed`) → refund. Respons menyebut unit yang dilewati | `group_ops(kind=cancel_all, skipped[])` | C-06 |
| NH-14 | Pembayaran bersamaan dengan pembatalan/penyapu | Semua penulis grup mengambil `active_op` → operasi kedua 409 "grup sedang diproses" (klien mengulang); penyapu melewati grup yang `active_op`-nya masih berlaku | `active_op{id, kind, lease_until}` | C-04, saga_sim C |
| NH-15 | Proses mati di tengah pembayaran | Ulang dengan kunci sama → memakai **rencana tersimpan** (baris yang sudah ada dilewati kunci unik); penyapu melanjutkan `planned` > 2 menit; rencana tidak valid lagi (mis. unit batal) → `needs_review` + alarm, **tanpa** menghitung ulang diam-diam | `group_payments.plan/state` | **R5-01**, saga_sim C |
| NH-16 | Koreksi pembayaran salah catat | `reverse`: `group_payments(kind=reversal)` dengan baris negatif persis; kwitansi lama ditandai batal dengan alasan; tidak ada DELETE; hanya owner atau user ≠ pencatat (KP-R5-9) | `reverses_id`, `reversed_by_id` | E-13, E-16, E-39 |
| NH-17 | Bukti transfer tertunda saat ops membatalkan | Batal grup ditolak selama ada bukti grup `pending` (aturan sekarang `backend/routers/bookings.py:545-547`, dinaikkan ke level grup) | `payment_proofs.group_id` (P1) | C-07 |
| NH-18 | Grup lama E20 | Dimigrasi sebagai `finance_mode=per_unit_legacy` (kode GRP dibagikan, tanpa memindah uang); endpoint uang grup → 409; alur per unit lama tetap jalan | `finance_mode`, `legacy`, `kind` | C-14, R5-10 |
| NH-19 | Pelanggan korporat memotong PPh 23 | Pembayaran grup = uang diterima + potongan; alokasi atas bruto; porsi potongan = baris `withholding` non-kas berstatus `pending` sampai bukti potong diterima (P1) | `withholding{pph23_amount, bukti_potong_no, status}` | R5-04, E-39 |

---

## 5. Desain keamanan

### 5.1 Otorisasi per peran (penegak: `require_role`/`require_section` + `rbac_scope`)

| Aksi grup | owner | ops_admin | marketing_admin | driver | publik bertoken (P1) |
|---|---|---|---|---|---|
| Lihat daftar & detail grup (operasional) | ✓ | ✓ | ✗ (403) | ✗: hanya booking unit miliknya, **tanpa** info grup & uang (`scope_bookings_query`, `backend/services/rbac_scope.py:41-52`) | ringkasan allowlist |
| Lihat angka keuangan grup & PIC | ✓ | ✓ | ✗ | ✗; `unit_contact` unitnya saja, H-1 s.d. selesai | total/terbayar/DP grup saja |
| Buat grup; ubah jadwal/armada/sopir; perpanjang hold | ✓ | ✓ (`MANAGER`) | ✗ | ✗ | ✗ |
| Catat pembayaran grup; terbit/kirim invoice & kwitansi grup | ✓ | ✓ (section `finance`) | ✗ | ✗ | unggah bukti (P1) |
| Balik (reversal) pembayaran; refund di atas ambang | ✓ | hanya bila ≠ pencatat dan ≤ ambang (KP-R5-9, K-02) | ✗ | ✗ | ✗ |
| Batal sebagian/seluruh dengan denda/realokasi/refund | ✓ | ✓ | ✗ | ✗ | batal **seluruh** grup hanya bila semua unit `hold`, `paid=0`, tanpa bukti tertunda (K-C9) |

Endpoint baru wajib masuk anchor INV-RBAC-02/INV-AUTH-01, dan setiap aksi dicatat `audit_logs` dengan
`entity_type="booking_group"` + per anak (menutup C-20/E-54).

### 5.2 Status publik pelanggan per grup (P1)

- **Token turunan HMAC**: `token = base64url(HMAC-SHA256(K_grp, gid ‖ token_version))`. `K_grp` diturunkan
  (HKDF) dari kunci master yang sudah ada `SETTINGS_ENCRYPTION_KEY_B64` (`backend/services/secrets_vault.py:13-14`).
  Token **tidak disimpan** di DB (dump DB tidak membocorkan tautan), dibandingkan dengan
  `hmac.compare_digest`, dan dirotasi dengan `token_version += 1`. Sekarang token booking disimpan
  plaintext (`backend/services/booking_public.py:60`) dan dibandingkan dengan `!=`
  (`backend/routers/booking_public.py:248,264,287`), tanpa kedaluwarsa (R5-09, E-30).
- **Kedaluwarsa**: `public_token_expires_at` = 30 hari setelah unit terakhir selesai/batal; respons 404
  untuk tidak dikenal, 410 untuk kedaluwarsa (pola INV-22).
- **Allowlist payload**: kode GRP, status turunan, daftar unit (tipe/nama armada, mulai/selesai WIB, kota
  jemput, status), Σ total/terbayar/sisa/DP grup, batas hold, rekening tujuan, status bukti. **Tidak
  memuat**: telepon/alamat pelanggan, telepon sopir (hanya pada hari H), id internal, catatan internal,
  `media_url` bukti (sekarang ikut terkirim, `backend/services/booking_public.py:381-384`).
- **Lookup** kode GRP + telepon: batas 12/menit/IP (pola `_guard`, `backend/routers/booking_public.py:37-40`)
  **dan** 5/jam per kode (K-08).
- Halaman status **anak** grup: tampil "bagian dari GRP-…", tombol unggah/batal dimatikan (C-07).

### 5.3 Minimisasi PII

`booking_groups` hanya menyimpan `customer_id` + `pic` opsional (nama ≤120, telepon ≤24), tanpa salinan nama
pelanggan; nama di dokumen = snapshot di invoice/kwitansi saat terbit (K-10). Payload `events` grup hanya
berisi id + kode; WA dirender saat kirim. Log tanpa nomor telepon. Manifest penumpang di luar MVP (§2).
Retensi: data keuangan 10 tahun (UU KUP), `pic`/`unit_contact` dapat dipseudonimkan setelah masa yang
diputuskan (K-12, perlu dikonfirmasi ke konsultan hukum).

### 5.4 Batas penyalahgunaan

| Batas | Nilai usulan | Penegak |
|---|---|---|
| Jumlah unit | 2–30 | Pydantic `min_length=2, max_length=30` + validator `unit_count` |
| Ukuran body buat grup | ≤ 64 KB; add-on ≤ 6/unit; `note` ≤ 1000; teks ≤ 160 | middleware batas body + `max_length` (INV-STR-01) |
| Unit `hold` aktif per pelanggan | ≤ 30 (mencegah fleet dikunci oleh hold berulang) | cek di `create_group` (di dalam kunci) |
| `hold_hours` grup | 1–72 (sekarang dijepit 1–168, `backend/services/booking_flow.py:167`) | schema |
| Buat grup per user | 10/menit | `ratelimit.allow` |
| Bukti transfer grup tertunda | ≤ 3 per grup, gambar ≤ 5 MB (`PROOF_MAX_BYTES`) | `attach_group_proof` |
| Nominal | int, `0 < amount ≤ MAX_NUMBER` (`backend/schemas.py:13-30`) | schema |

---

## 6. Akar masalah rombongan lama & persyaratan wajib di spesifikasi

### 6.1 Mengapa rombongan E20 dibangun tanpa invoice/pembayaran grup

| Akar | Bukti @ 9e4bb3d | AM putaran 1 |
|---|---|---|
| **AR-1 Tidak ada entitas akar transaksi.** E20 hanyalah loop pembuat booking; `group_id` cuma penanda dan **tidak pernah dibaca backend**. Uang sengaja "dipakai ulang per unit" | docstring `backend/schemas.py:133-135` ("reuse dispatch/pembayaran/INV-4"); tulis saja di `backend/routers/bookings.py:318,349`; `docs/03_DATA_MODEL.md:53` hanya mencantumkan 3 field E20 di dalam `bookings` | AM-1, AM-8 |
| **AR-2 "Pakai ulang" tanpa matriks dampak pembaca.** Semua mesin uang, invoice & publik berkunci `booking_id` | C-03 (6 pembaca invoice), `routers/payments.py:33-149`, `services/booking_public.py:329-494` | AM-6 |
| **AR-3 Kriteria penerimaan hanya validasi input.** Tes rombongan yang ada hanya negatif (422/400); tidak ada tes alur uang, hangus, batal sebagian, atau konkurensi. Fitur setengah jadi lolos: mode DP tanpa WA instruksi DP; UI mengizinkan 1 unit | `backend/backend_test_negative_amounts.py:181-216`; `scripts/audit_r11/mutation_sweep.py:885-886`; `backend/routers/bookings.py:356-363`; `GroupBookingDialog.jsx:142` | AM-10 |
| **AR-4 Kontrak & skema tidak diperbarui; guardrail memeriksa teks, bukan makna** | `docs/04_API_CONTRACT.md` tidak memuat `/bookings/group`; tidak ada INV grup di `docs/03_DATA_MODEL.md` §3; INV-RACE-01 hijau palsu (`scripts/guardrails/verify_reservation_locks.py:9-12,73-93`, C-09) | AM-10 |
| **AR-5 Tidak ada infrastruktur atomik** (standalone, tanpa saga/outbox; mutex tanpa pemilik), sehingga operasi multi-dokumen ditulis sebagai loop | `backend/routers/bookings.py:323-355`; `backend/services/availability.py:33-55` (R5-06) | AM-3 |

### 6.2 Persyaratan wajib di spesifikasi

**Definition of Ready (sebelum kode):**
1. **Schema-first**: bagian `docs/03_DATA_MODEL.md` untuk `booking_groups`, `group_payments`, `group_ops`,
   field baru `bookings/payments/invoices/payment_proofs` + validator JSON Schema + daftar indeks (§7.1) +
   invarian INV-G (§7.2) + tabel penulis tunggal (§7.3) + diagram status (§3.5).
2. **Kontrak API** di `docs/04_API_CONTRACT.md`: request/response, kode error (400 validasi bisnis, 409
   konflik/sedang diproses/diarahkan ke endpoint grup, 410 token kedaluwarsa, 422 skema/kunci idempoten
   beda isi), dan perilaku endpoint lama untuk anak grup.
3. **Matriks dampak pembaca**: setiap pembaca `booking_id`/`payments`/`invoices`/`hold_expires_at`/
   event per booking (daftar §7.5) diberi keputusan: diubah, diblok 409, atau tidak berubah.
4. Daftar NH-01..NH-19 beserta perilaku yang diharapkan; matriks keamanan §5; rencana migrasi E20;
   keputusan KP-R5 tercatat.

**Kriteria penerimaan (contoh Given/When/Then yang wajib lulus):**
- *Given* 5 unit @Rp1.105.000 DP 30%, *when* dibayar Rp1.000.000, *then* 5 unit tetap `hold`, baris
  332/332/332/4 rb, WA menyebut kurang Rp660.000; *when* dibayar lagi Rp660.000, *then* 5 unit `confirmed`
  bersamaan dan hanya 1 WA konfirmasi.
- *Given* grup DP lunas, *when* unit 5 batal dengan denda Rp100.000, *then* tidak ada baris refund atau kas
  baru; ada pasangan realokasi Rp232.000 (Σ=0); invoice grup terbuka di-void dan diterbitkan ulang; Σ kas
  grup tidak berubah.
- *Given* proses mati setelah anak ke-3 dari 5, *when* admin mengulang dengan kunci sama, *then* grup
  `active` dengan 5 anak dan 1 event; *when* tidak ada yang mengulang, *then* 5 menit setelah lease grup
  `failed`, anak `cancelled`, tanpa WA.
- *Given* hold lewat dengan `paid>0`, *then* tidak ada unit yang batal dan muncul alarm keputusan ops.
- *Given* transfer Rp6 jt, *then* tepat 1 kwitansi bertanda "wajib meterai"; untuk Rp5.000.000 pas tidak
  bertanda.
- *Given* anak grup, *when* `POST /api/payments` / `POST /bookings/{id}/cancel` / `POST /invoices` (non-denda),
  *then* 409 yang menunjuk endpoint grup.

**Uji kontrak:** snapshot OpenAPI; allowlist field respons publik grup; driver/marketing → 403 di semua
endpoint grup; endpoint lama membalas 409 untuk anak grup.

**Uji konkurensi & crash** (pindahkan `r5/saga_sim.py` menjadi tes): `asyncio.gather` klik ganda buat grup
(1 grup), dua pembayaran berbeda (serial, tanpa lebih bayar), bayar vs batal, penyapu vs bayar, dua grup
berebut armada/sopir yang sama, injeksi crash di setiap langkah saga buat/bayar/batal; properti alokasi
(port `r5/alokasi_ideal.py`: Σ kekal, deterministik, tak bergantung jalur).

**Gate:** `verify_data_integrity.py` INV-G* hijau pada seed **dan** merah pada data anomali yang
disuntikkan (self-test); guardrail baru INV-GROUP-01 (§7.5).

---

## 7. TARGET KONKRET MVP (untuk engineer)

### 7.1 Koleksi, field, tipe, indeks, validator

Konvensi: uang = **integer rupiah** (BSON `int`/`long`, tidak pernah `double`, E-59); waktu = string ISO
**UTC berakhiran `+00:00`** (sama dengan `now_iso`, `backend/core_utils.py:32-33`; pola
`^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?\+00:00$`); tanggal bisnis = `YYYY-MM-DD` WIB.

**`booking_groups` (baru)**

| Field | Tipe | Wajib | Catatan |
|---|---|---|---|
| `id` | str `^grp_[0-9a-f]{16}$` | ✓ | |
| `code` | str `^GRP-\d{4,}$` | ✓ | unik |
| `customer_id` | str | ✓ | INV-G1 |
| `state` | enum creating/active/failed | ✓ | penulis tunggal |
| `finance_mode` | enum group/per_unit_legacy | ✓ | R5-10 |
| `kind` | enum multi_unit/multi_leg/mixed | ✓ | dihitung, C-14 |
| `pricing_mode` | enum per_unit/package | ✓ | |
| `package_total` | long ≥0 / null | | wajib bila package |
| `require_dp`, `dp_percent` | bool, num 0–100 | ✓ | `dp_percent` dibekukan saat buat |
| `hold_expires_at` | ISO / null | | dicerminkan ke anak `hold` (INV-G6) |
| `unit_count` | int 2–30 | ✓ | beku |
| `plan` | array ≤30 `{index, vehicle_id, driver_id, start, end, origin_slug, destination_slug, base, add_ons, total, dp, package_share}` | ✓ | rencana pembuatan (resume) |
| `pic` | `{name≤120, phone≤24}` / null | | PII minimal |
| `note` | str ≤1000 | | tidak disalin ke anak (C-17) |
| `idempotency_key`, `request_hash` | str ≤64, hex64 | ✓ | |
| `active_op` | `{id, kind, lease_until(ISO), owner}` / null | | kunci operasi grup |
| `confirmed_at`, `created_event_at` | ISO / null | | sekali tulis (CAS null→nilai); outbox |
| `public_token_version`, `public_token_expires_at` | int ≥0, ISO | | P1 |
| `legacy` | bool | | migrasi E20 |
| `created_by`, `created_at`, `updated_at`, `version` | str, ISO, ISO, int | ✓ | `version` naik tiap tulis |

Tidak ada field total/terbayar/status tampilan: dijaga `additionalProperties: false` (INV-G5).

**`group_payments` (baru)**: `id ^gpy_[0-9a-f]{16}$` · `group_id` · `kind` enum receipt/refund/reallocation/reversal ·
`amount` long (receipt >0, refund <0, reallocation =0, reversal = −asal) · `method` enum
transfer/cash/qris/card/other/internal · `paid_at` ISO (tanggal bank, ≤ sekarang+5 mnt) · `business_date`
(WIB) · `recorded_at` ISO · `state` enum planned/applied/needs_review · `plan` array ≤60
`{line_no, booking_id, amount, type, payment_id}` · `unapplied_amount` long ≥0 · `reverses_id` ·
`withholding {pph23_amount ≥0, bukti_potong_no ≤64, status pending/received}` (field MVP, alur P1) ·
`bank_ref ≤64` · `proof_id` · `idempotency_key`/`request_hash` · `receipt_no`, `receipt_issued_at/by` ·
`stamp_duty_required` bool, `stamp_duty_mode` enum none/physical/e_meterai, `stamp_serial`,
`stamp_duty_borne_by` enum customer/company · `note ≤400` · `recorded_by` · `created_at`.

**`group_ops` (baru)**: `id ^gop_…` · `group_id` · `kind` enum cancel_units/cancel_all/reschedule/extend_hold/expire ·
`state` enum planned/applying/applied/failed/needs_review · `plan` (objek; untuk batal = keluaran
`plan_cancellation` + `fees` + `disposition`) · `idempotency_key`/`request_hash` · `actor` · `created_at`,
`finished_at` · `error`.

**Perluasan koleksi lama**
- `bookings`: `group_id` (ada), `group_index` (ada), `group_size` **dibekukan** (warisan, bukan sumber),
  `package_share` long, `group_last_op_id`.
- `payments`: `group_id`, `group_payment_id`, `line_no`, `cash_effect` enum in/out/none, `type` + `realokasi`
  (MVP) & `withholding` (P1), `method` + `internal`; `paid_at` = `group_payments.paid_at`.
- `invoices`: `scope` enum booking/group (bawaan booking), `group_id`, `booking_ids[]`, `lines[]` (beku),
  `stamp_duty_required`, `tax_lines[]` (kosong).
- `payment_proofs` (P1): `group_id`, `booking_id` null untuk bukti grup.

**Indeks** (dibuat di `server.py` dengan **satu `try` per indeks** + log ERROR + health "indeks wajib", E-25):

```text
booking_groups : {id:1} unik · {code:1} unik · {idempotency_key:1} unik-parsial {$type:"string"}
                 {customer_id:1, created_at:-1} · {state:1, "active_op.lease_until":1}
                 {state:1, created_event_at:1}
bookings       : {group_id:1, group_index:1} unik-parsial {group_id:{$type:"string"}} · {group_id:1, status:1}
group_payments : {id:1} unik · {idempotency_key:1} unik-parsial · {receipt_no:1} unik-parsial
                 {group_id:1, paid_at:-1} · {state:1, created_at:1}
payments       : {group_payment_id:1, booking_id:1, type:1} unik-parsial {group_payment_id:{$type:"string"}}
                 (idempotency_key unik-parsial SUDAH ada: backend/server.py:232-234)
group_ops      : {id:1} unik · {idempotency_key:1} unik-parsial · {group_id:1, created_at:-1} · {state:1, created_at:1}
invoices       : {group_id:1, status:1} parsial {group_id:{$type:"string"}} · {number:1} unik-parsial (E-12)
counters       : {id:1} unik (prasyarat, E-12)
```

**Validator** (koleksi baru: `validationLevel: strict`, `validationAction: error`; `bookings`/`payments`/`invoices`
lama: `collMod` dengan `validationLevel: moderate`, mulai `warn` lalu `error` setelah data dibersihkan).
Contoh `booking_groups`:

```json
{"$jsonSchema": {
  "bsonType": "object", "additionalProperties": false,
  "required": ["_id","id","code","customer_id","state","finance_mode","kind","pricing_mode",
               "require_dp","unit_count","plan","created_by","created_at","version"],
  "properties": {
    "_id": {"bsonType": "objectId"},
    "id": {"bsonType": "string", "pattern": "^grp_[0-9a-f]{16}$"},
    "code": {"bsonType": "string", "pattern": "^GRP-[0-9]{4,}$"},
    "customer_id": {"bsonType": "string", "minLength": 1, "maxLength": 40},
    "state": {"enum": ["creating", "active", "failed"]},
    "finance_mode": {"enum": ["group", "per_unit_legacy"]},
    "kind": {"enum": ["multi_unit", "multi_leg", "mixed"]},
    "pricing_mode": {"enum": ["per_unit", "package"]},
    "package_total": {"bsonType": ["int", "long", "null"], "minimum": 0},
    "require_dp": {"bsonType": "bool"},
    "dp_percent": {"bsonType": ["int", "long", "double", "null"], "minimum": 0, "maximum": 100},
    "hold_expires_at": {"bsonType": ["string", "null"],
                        "pattern": "^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(\\.\\d{1,6})?\\+00:00$"},
    "unit_count": {"bsonType": "int", "minimum": 2, "maximum": 30},
    "plan": {"bsonType": "array", "minItems": 2, "maxItems": 30},
    "pic": {"bsonType": ["object", "null"], "additionalProperties": false,
            "properties": {"name": {"bsonType": "string", "maxLength": 120},
                           "phone": {"bsonType": "string", "maxLength": 24}}},
    "note": {"bsonType": "string", "maxLength": 1000},
    "idempotency_key": {"bsonType": ["string", "null"], "maxLength": 64},
    "request_hash": {"bsonType": ["string", "null"], "pattern": "^[0-9a-f]{64}$"},
    "active_op": {"bsonType": ["object", "null"], "required": ["id", "kind", "lease_until"]},
    "confirmed_at": {"bsonType": ["string", "null"]},
    "created_event_at": {"bsonType": ["string", "null"]},
    "public_token_version": {"bsonType": "int", "minimum": 0},
    "public_token_expires_at": {"bsonType": ["string", "null"]},
    "legacy": {"bsonType": "bool"},
    "created_by": {"bsonType": "string"}, "created_at": {"bsonType": "string"},
    "updated_at": {"bsonType": "string"}, "version": {"bsonType": "int", "minimum": 0}
  }}}
```

`group_payments` mengikuti pola yang sama, ditambah aturan per jenis memakai `oneOf` (`kind=receipt` →
`amount ≥ 1`; `refund` → `amount ≤ -1`; `reallocation` → `amount = 0`).

### 7.2 Invarian & penegaknya

| ID | Invarian | Penegak DB | Penegak layanan | Pemeriksa / tes |
|---|---|---|---|---|
| INV-G1 | anak ∈ grup; `child.customer_id == group.customer_id`; grup `active` ⇒ jumlah anak = `unit_count` ∈ [2,30] | validator `unit_count` | `create_group` (saga) | verify + tes crash NH-01 |
| INV-G2 | `(group_id, group_index)` unik | indeks unik-parsial | insert idempoten | verify |
| INV-G3 | per `group_payments` `applied`: Σ baris + `unapplied` = `amount` (+potongan); tiap baris ⇔ tepat 1 `payments` berkunci `gp:{gpid}:{booking}` dengan nominal sama | unik `idempotency_key` & `(group_payment_id, booking_id, type)` | rencana disimpan sebelum diterapkan | verify + tes crash NH-15 |
| INV-G4 | realokasi berpasangan, Σ=0 per `group_payment_id`, hanya di dalam satu grup, `cash_effect=none`, tidak berkwitansi | validator `kind=reallocation → amount=0` | `plan_cancellation` | verify + properti |
| INV-G5 | grup tidak menyimpan total/terbayar/status tampilan | `additionalProperties:false` | `derive_group` murni | validator |
| INV-G6 | anak `hold` dalam grup: `hold_expires_at == group.hold_expires_at` | — | penulis tunggal `extend_hold`/`create_group` | verify |
| INV-G7 | gerbang grup: tidak ada anak `hold` bila semua anak hold `paid ≥ dp` (toleransi 1 siklus penyapu); anak `confirmed` lewat gerbang ⇒ `paid ≥ dp` saat `dp_met_at` | — | `evaluate_dp_gate` (CAS) | verify + tes S1 |
| INV-G8 | eksklusivitas invoice: invoice grup terbuka ⇒ `booking_ids` = anak aktif saat terbit, dan tidak ada invoice non-denda terbuka di anak; perubahan komposisi/total ⇒ invoice grup terbuka di-void | — | kunci `invoice:group:{gid}` | verify |
| INV-G9 | anak `cancelled` dengan `paid>0` ⇒ `paid ≤ denda` dan ada invoice denda/refund yang menjelaskan (juga booking tunggal, E-05) | — | `cancel_core` | verify |
| INV-G10 | maksimal satu `active_op` per grup; tidak ada `group_payments`/`group_ops` `planned/applying` atau grup `creating` yang lebih tua dari lease + grace | — | CAS `active_op` | penyapu + alarm |
| INV-G11 | anak `finance_mode=group` tidak punya `payments` tanpa `group_payment_id` (kecuali baris `cancel_core` ber-`op_id`) | — | `POST /payments` → 409 | verify |
| INV-G12 | kas grup: Σ `amount` `group_payments(receipt+refund+reversal)` = Σ `payments(cash_effect≠none)` anak + Σ `unapplied_amount` | — | `group_payments` | verify |
| INV-G13 | tidak ada dua booking aktif dengan sopir sama yang waktunya beririsan | — | `driver_lock` urut + cek ulang di dalam kunci | verify + tes konkurensi |
| INV-G14 | token publik grup: HMAC berversi, kedaluwarsa, payload allowlist | — | `booking_groups.public_*` | tes kontrak |
| INV-G15 | semua `*_at`/`*_datetime` grup ISO `+00:00`; input tanpa offset ditolak; `business_date` = WIB | pola validator | Pydantic `AwareDatetime` | tes batas WIB |
| INV-G16 | `pricing_mode=package` ⇒ Σ `package_share` anak = `package_total` saat dibuat; `total_amount` anak = share + Σ add-on | — | `split_package` | verify |

### 7.3 Penulis tunggal per status (semua transisi compare-and-set)

| Field / transisi | Penulis tunggal | Pemicu | Filter CAS |
|---|---|---|---|
| `booking_groups.state` creating→active | `booking_groups.create_group` / `_finish_create` | POST buat grup / klik ulang kunci sama | `{id, state:"creating", "active_op.id": op}` |
| `booking_groups.state` creating→failed | `booking_groups.sweep_creating` | scheduler (lease + 5 mnt) | sama, `op="sweep:<uuid>"` |
| `booking_groups.active_op` ambil/lepas | `booking_groups.acquire_op/release_op` | setiap operasi grup | ambil: `{id, $or:[{active_op:null},{"active_op.lease_until":{$lt:now}}]}`; lepas: `{id,"active_op.id":op}` |
| `booking_groups.hold_expires_at` (+cermin anak) | `booking_groups.extend_hold` | admin | `{id, version:v, "active_op.id":op}` + anak `{group_id, status:"hold"}` |
| `booking_groups.confirmed_at` null→ts | `booking_groups.evaluate_dp_gate` | setelah pembayaran/batal/jadwal ulang | `{id, confirmed_at:null}` |
| anak insert (hold/confirmed) | `booking_groups._finish_create` | buat grup | unik `(group_id, group_index)` |
| anak hold→confirmed | `booking_groups.evaluate_dp_gate` | sama | `{id, group_id, status:"hold"}` |
| anak hold/confirmed→cancelled | `booking_cancel.cancel_core` dipanggil **hanya** oleh `booking_groups.cancel_units/cancel_all/expire/rollback` (+ jalur tunggal non-grup) | admin / penyapu / rollback | `{id, status:{$in:[…sah…]}}` (pola `backend/routers/bookings.py:562-563`) |
| anak confirmed→ongoing→completed | tidak berubah: `services/trips.py` (`_on_trip_started`, `finalize_trip_completion`), `booking_lifecycle.complete_booking` | sopir/dispatch | sudah CAS (inventaris: 12/16 situs) |
| anak jadwal/armada/harga | `booking_groups.reschedule_units` | admin | `{id, status:{$nin:[cancelled,completed]}}` di dalam kunci armada+sopir |
| `bookings.paid_amount` | `payments_core.record_payment` (recompute Σ untuk anak grup, `$inc` beratur RC-01 untuk booking tunggal) | pembayaran / refund / realokasi | di bawah `active_op` grup |
| `group_payments.state` planned→applied / needs_review | `group_payments.apply/resume` | POST bayar / klik ulang / penyapu | `{id, state:"planned"}` |
| `group_payments.plan` null→rencana | `group_payments.apply` | sama | `{id, plan:null}` |
| `group_payments.receipt_no` null→nomor | `group_payments.issue_receipt` | admin | `{id, receipt_no:{$in:[null,""]}}` (nomor diambil **setelah** CAS memesan, agar tidak bolong: pola `routers/invoices.py:356-375` sekarang membuang nomor saat kalah) |
| `group_ops.state` | `booking_groups.run_op/resume_op` | admin / penyapu | `{id, state:<asal>}` |
| `invoices(scope=group).status` draft↔sent, →void | `routers/invoices.update_invoice` (manual), `booking_groups` (void karena komposisi) | admin / op grup | `{id, status:<asal>}` (sudah ada, `routers/invoices.py:307-310`) |
| `invoices(scope=group).status` →partial/paid | `documents.sync_group_invoices` | setelah `group_payments` applied | `{id, status:<asal>}`; tidak pernah turun dari `paid` |
| `payment_proofs(group).status` pending→verified/rejected | `booking_admin.verify_group_proof/reject` | admin finance | `{id, status:"pending"}` → `group_payments` kunci `proof:{id}` |

### 7.4 Algoritma (deterministik, idempoten)

Implementasi rujukan yang sudah diuji: `putaran2/r5/alokasi_ideal.py` (properti acak N=20.000, **0 pelanggaran**).

```text
urut(u) = (u.start_datetime, u.group_index)             # jatuh tempo terdekat; seri → group_index
PENERIMA = anak berstatus hold|confirmed|ongoing|completed

plan_allocation(amount:int>0, units, targets=None):
  act = urut(PENERIMA ∩ targets) ; cap_i = max(total_i − paid_i, 0) ; left = amount
  1) DP dulu: untuk u ∈ act dengan status hold: a_u += min(max(dp_u − paid_u,0), left, cap_u)
  2) sisa: untuk u ∈ act (urutan sama): a_u += min(cap_u − a_u, left)     # tanpa pembulatan
  3) unapplied = left (titipan)                       # Σ a + unapplied == amount, selalu
  rencana DISIMPAN di group_payments.plan sebelum baris pertama ditulis (R5-01)

evaluate_dp_gate(units):   holds = anak hold
  bila holds ≠ ∅ dan ∀u∈holds: paid_u ≥ dp_u → CAS tiap u hold→confirmed (+dp_met_at), group.confirmed_at

split_package(package_total, tarif_i):  largest remainder berbobot tarif normal (integer, tanpa float);
  sisa rupiah → pecahan terbesar, seri → urut(u); tarif kosong → bagi rata + catatan audit
  dp_i = dp_amount_for(share_i + addons_i, dp_percent, rounding)  ; DP grup = Σ dp_i (K-C1)

plan_cancellation(units, C, fee_i, disposition="reallocate"):
  syarat: ∀c∈C status ∈ {hold, confirmed}
  retained_c = min(paid_c, fee_c) ; movable_c = paid_c − retained_c ; pool = Σ movable
  (lines, unplaced) = plan_allocation(pool, units \ C)      # DP dulu di unit tersisa
  pasangkan greedy: sumber urut(c), tujuan urutan lines → moves (c, t, x)
  refund_c = sisa movable_c yang tak tertampung (Σ = unplaced)
  tulis: payments(c, −x, realokasi) + payments(t, +x, realokasi)  [satu group_payments kind=reallocation]
         payments(c, −refund_c, refund, cash_effect=out)            [group_payments kind=refund]
         invoice denda unit (status jujur dari retained, pola booking_cancel.py:51-83)
  lalu evaluate_dp_gate; void+terbit ulang invoice grup terbuka
```

**Mengapa sisa "jatuh tempo terdekat dulu", bukan proporsional (koreksi K-C2):** pelunasan per unit jatuh
tempo H-1 keberangkatan (`backend/services/documents.py:87-101`). Pada keberangkatan bertahap, pembayaran
parsial Rp1,5 jt melunasi unit yang berangkat 2 Jan bila memakai jatuh-tempo-dulu, sedangkan proporsional
membuat **tidak ada** unit yang lunas (S3). Cara ini juga tanpa pembulatan, sehingga tidak ada sisa rupiah.
Untuk grup yang berangkat di hari yang sama, hasil akhirnya identik.

### 7.5 Perubahan per modul

**Backend: baru**
- `services/group_alloc.py`: port fungsi murni prototipe (`plan_allocation`, `evaluate_dp_gate` murni,
  `split_package`, `plan_cancellation`, `derive_group`).
- `services/booking_groups.py`: `create_group` (saga), `acquire_op/release_op`, `cancel_units/cancel_all`,
  `reschedule_units`, `extend_hold`, `expire_due` & `sweep_creating` & `resume_ops` & `deliver_pending_events`
  (dipanggil scheduler), `public_token/verify_token` (P1), `migrate_legacy` (idempoten).
- `services/group_payments.py`: `apply` (saga), `resume`, `reverse`, `issue_receipt`, detektor duplikat.
- `services/payments_core.py`: ekstrak dari `routers/payments.py:33-149` → `record_payment(db, booking_id, amount,
  type, method, paid_at, idempotency_key, group_payment_id=None, notify=True, promote=True)`. **Validasi
  type/method sebelum efek** (E-06); `type=refund/penalty` hanya dari `cancel_core` (E-07); `cash_effect`
  ditetapkan di sini.
- `routers/booking_groups.py`: `POST /api/booking-groups` · `POST /api/booking-groups/quote` (harga & DP
  per unit, pembagian paket) · `POST /api/booking-groups/availability` (matriks armada untuk periode) ·
  `GET /api/booking-groups[?customer_id&status]` · `GET /{id}` (turunan) · `POST /{id}/payments` ·
  `POST /{id}/payments/{gpid}/reverse` · `POST /{id}/cancel-units` (+`/preview`) · `POST /{id}/cancel` ·
  `POST /{id}/reschedule` · `POST /{id}/extend-hold` · `POST /{id}/invoices` · `POST /{id}/send-invoice-wa` ·
  `POST /group-payments/{gpid}/receipt` (+`/pdf`, `/send-wa`).

**Backend: diubah**
- `routers/bookings.py` `POST /bookings/group` (`:255-365`): jadikan pembungkus kompatibel yang memanggil
  `create_group` (wajib `idempotency_key`; tanpa kunci → 422 setelah masa transisi). `GET /bookings`
  (`:60-99`): tambahkan `group_code`; untuk anak grup `has_invoice` diambil dari invoice grup.
  `cancel_booking` (`:512-588`) & `reschedule_booking` (`:590-679`): anak `finance_mode=group` → 409 dengan
  tautan endpoint grup.
- `routers/payments.py`: anak grup → 409; lewat `payments_core`; promosi DP per unit dilewati untuk anak grup.
- `routers/booking_admin.py` `verify_proof` (`:82-118`): bukti anak grup → alur bukti grup.
- `routers/invoices.py`: `_create_invoice` (`:118-160`) anak grup non-denda → 409; jalur invoice grup dengan
  kunci `invoice:group:{gid}`; `_invoice_caption` (`:218-230`) memakai `paid_basis`; `update_invoice`
  void→draft untuk grup ditolak bila komposisi berubah; **`delete_invoice` (`:319-328`) dilarang untuk
  dokumen bernomor (E-13, prasyarat)**; `_issue_receipt` (`:356-375`) menolak payment ber-`group_payment_id`
  (kwitansi di level grup) dan memperbaiki urutan nomor↔CAS.
- `services/documents.py`: `paid_basis`, `sync_group_invoices`, `invoice_pdf` & `receipt_pdf` varian grup
  (tabel alokasi + kotak meterai bila wajib), `paid_upto` varian grup.
- `services/finance_automation.py`: `reconciliation`/`sync_invoice_statuses` (`:152-213`) memakai
  `paid_basis` dan tidak pernah menurunkan `paid` (E-09); arus kas (`:216-271`) = `cash_effect` + titipan;
  pengingat AR (`:286-336`) satu per grup.
- `services/booking_cancel.py` (`:18-83`): refaktor menjadi `cancel_core(db, booking, fee, refund, reason, actor,
  op_id)` dipakai admin tunggal, grup, penyapu, publik. Idempotensi refund per **op** (`refund:{op_id}:{bk}`),
  bukan "satu refund per booking" (`:32-36`), supaya realokasi lalu refund bisa dilakukan. Void invoice grup
  ditangani layanan grup.
- `services/notifications.py`: penyapu hold (`:238-284`) melewati anak grup → `booking_groups.expire_due`;
  pengingat H-1 (`:150-177`) & invoice lewat tempo (`:179-203`) sadar grup (`ref_type=booking_group`).
- `services/booking_public.py`: `status_payload` anak grup (`:329-386`) → "bagian dari GRP"; `cancel_public`
  (`:452-474`) menolak anak grup; payload & bukti grup (P1).
- `services/events.py` `EVENT_TYPES` (`:23-51`): `booking_group.created|hold_created|confirmed|payment_recorded|
  units_cancelled|cancelled|rescheduled|hold_expired|needs_decision`. `services/automation.py`: aturan
  bawaan untuk event grup + **peredam** event pelanggan per unit untuk anak grup (payment.recorded,
  booking.confirmed/cancelled/rescheduled/hold_expired; P1: trip.assigned, departure_due, trip.completed,
  ulasan) (C-10); event internal/sopir tetap per unit. Pastikan aturan terpasang di instalasi baru (E-20).
- `services/availability.py` (`:28-55`): kunci ber-**token pemilik**, lepas hanya bila pemilik cocok,
  perpanjangan (heartbeat) untuk operasi panjang (R5-06).
- `services/counters.py` / `services/numbering.py`: `next_group_code`; periode WIB (E-26); `_TAKEN_IN`
  mencakup `group_payments.receipt_no`.
- `server.py` (`:213-309`): indeks §7.1 (satu `try` per indeks), validator (`create_collection`/`collMod`),
  dan pemanggilan penyapu grup di `_scheduler_loop` (`:348-419`, interval ±120 dtk).
- `services/attention.py`: kelas `group_dp_short`, `group_stuck_op`, `group_unapplied_funds`,
  `group_payment_needs_review`.
- `scripts/verify_data_integrity.py`: INV-G1..G16. `scripts/guardrails/verify_reservation_locks.py`: pindai
  `services/`, periksa finder berada di dalam blok kunci (C-09). Guardrail baru **INV-GROUP-01** (AST):
  hanya `services/booking_groups.py`/`group_payments.py` yang menulis `booking_groups`/`group_payments`/
  `group_ops`; hanya `payments_core` yang menulis `bookings.paid_amount`; tidak ada `update` `bookings.status`
  untuk anak grup di luar modul tabel §7.3.
- `docs/03_DATA_MODEL.md`, `docs/04_API_CONTRACT.md`, `memory/INVARIANTS.md`: entri baru (aturan pertumbuhan
  `docs/03_DATA_MODEL.md` §4).

**Frontend**
- `components/app/GroupBookingDialog.jsx`: `idempotency_key = crypto.randomUUID()` saat dialog dibuka dan
  dipakai ulang saat retry (409 "sedang diproses" → ulang otomatis); langkah: pelanggan → jadwal & rute bersama
  → matriks armada (tersedia/bentrok/perawatan, "ambil N unit tipe X" sebagai bantuan FE) → tabel unit
  (sopir dengan peringatan dobel antar-unit, override jadwal) → mode harga (per unit / paket, pratinjau
  pembagian dari `/quote`) → Σ DP dari server; minimal **2** unit, maks 30 (sekarang 1,
  `GroupBookingDialog.jsx:142`); waktu dikirim ber-offset `+07:00` (C-18); tombol nonaktif saat menyimpan.
- `features/app/Bookings.jsx`: mode tampilan "Transaksi" (baris `GRP-0007 · 5 unit · status turunan ·
  Σ total/terbayar`) vs "Unit".
- Baru `features/app/BookingGroupDetail.jsx`: ringkasan turunan, tabel unit + status trip, riwayat
  `group_payments` (baris alokasi bisa dibuka), dialog catat pembayaran (nominal, metode, tanggal bank WIB,
  `bank_ref`, bukti), invoice & kwitansi grup, dialog batal unit dengan **pratinjau rencana**
  (denda/realokasi/refund dari `/cancel-units/preview`), jadwal ulang subset, perpanjang hold, jejak audit.
- `components/app/bookings/BookingListParts.jsx` (`:48-53`): lencana dari kode GRP & status turunan, bukan
  `group_size` beku; detail anak grup menonaktifkan tombol bayar/batal/invoice per unit.

### 7.6 Urutan bangun

| Tahap | Isi | Selesai bila |
|---|---|---|
| **0 Prasyarat** (P0/P1 putaran 1) | E-06/E-07 (validasi sebelum `$inc`), E-05 + K-01 (tidak ada batal otomatis bila ada uang), E-09 (sinkron tidak menurunkan `paid`), E-12 + E-25 (indeks unik + satu `try` per indeks), E-13 (dokumen bernomor tidak bisa dihapus), E-26 (penomoran WIB), E-24 + **R5-06** (kunci sopir; kunci berpemilik) | tes masing-masing paket P0/P1 lulus |
| **1 Fondasi data** (tanpa UI baru) | `group_alloc` + port tes properti; koleksi/validator/indeks; `create_group` saga + `active_op` + penyapu; `derive_group`; kode GRP; migrasi E20 → `per_unit_legacy`; verify INV-G1/G2/G5/G6/G10 | tes crash NH-01/NH-02 hijau; migrasi idempoten pada salinan data |
| **2 Input** | endpoint buat/quote/availability + dialog baru + daftar "Transaksi" + detail (baca); 1 WA per grup (dibuat/instruksi DP dengan Σ DP); endpoint uang per unit membalas 409 untuk anak grup | kriteria penerimaan buat grup; driver/marketing 403 |
| **3 Uang** | `payments_core`; `group_payments` + gerbang grup + titipan + reversal; penyapu hangus grup; kwitansi grup + meterai; invoice grup (6 pembaca); batal sebagian/seluruh + realokasi; jadwal ulang subset; attention; verify INV-G3/4/7/8/9/11/12/13/16 | seluruh kriteria §6.2 + uji konkurensi & crash |
| **4 (P1)** | halaman publik grup + bukti grup; peredam WA penuh; laporan transaksi vs unit (C-11); alur PPh 23 & refund titipan; replica set (opsional); konversi penawaran → grup (C-15) | — |

MVP = tahap 1–3.

### 7.7 Di luar MVP

Manifest penumpang (P2; menunggu konsultan, data anak), penghentian dini unit `ongoing`, realokasi
lintas grup (dilarang), grup multi-pelanggan (dilarang), diskon grup selain harga paket, tampilan timeline
"Armada", halaman publik & bukti grup (P1), alur refund titipan & PPh 23 (P1), BSON `Date` menggantikan string
ISO (P2, harus serentak seluruh aplikasi).

### 7.8 Versi dengan transaksi (opsi, KP-R5-8 / K-13)

Dengan **replica set 1 node** (`mongod --replSet rs0` + `rs.initiate()` sekali + `?replicaSet=rs0` di URI,
`mongodump --oplog` di `deploy/backup.sh`):
- buat grup (dokumen grup + anak + penanda aktif) dan bayar grup (`group_payments` + baris + `paid_amount` +
  promosi) dibungkus `session.with_transaction`; penyapu "rollback pembuatan" tidak diperlukan lagi untuk
  atomisitas. **Tetap dipertahankan:** `idempotency_key`, rencana tersimpan (jejak audit), outbox event,
  dan **kunci armada/sopir**. Transaksi snapshot tidak mencegah *write skew* (dua transaksi sama-sama
  membaca "armada kosong" lalu meng-insert booking berbeda), jadi tetap perlu kunci, atau tulis dokumen
  penjaga per armada di dalam transaksi supaya berubah menjadi write conflict (R5-13).
- Catatan: counter `$inc` di dalam transaksi menimbulkan konflik tulis pada beban tinggi (ulang otomatis
  `with_transaction`); batas umur transaksi bawaan 60 detik. Rujukan umum dokumentasi MongoDB, tidak dibaca
  di sesi ini.

---

## 8. Keputusan pemilik (KP-R5)

| ID | Pertanyaan | Rekomendasi | Alasan | Terkait |
|---|---|---|---|---|
| **KP-R5-1** | DP parsial: unit naik satu per satu, atau semua naik bersama saat DP grup lengkap? | **Semua bersama (gerbang grup)** | 89,4% DP parsial memecah grup dengan gerbang per unit; satu transaksi = satu keputusan; kurangi unit lewat batal sebagian yang eksplisit | R5-02, K-14, K-15 |
| KP-R5-2 | Sisa pembayaran setelah DP: jatuh tempo terdekat dulu atau proporsional? | **Jatuh tempo terdekat dulu** | cocok dengan H-1 per unit & umur piutang; tanpa pembulatan; hasil akhir sama untuk keberangkatan sehari | R5-11, K-15 |
| **KP-R5-3** | Uang lebih/terlambat: tolak atau titipan? | **Titipan tercatat** + antrean refund | menolak = uang di bank tidak ada di buku | R5-03, E-39 |
| **KP-R5-4** | Invoice grup bernomor di MVP atau proforma dulu? | **Bernomor di MVP** (tahap 3), bersama perubahan 6 pembaca | proforma lalu invoice = dua dunia (pelajaran E20); desain basis grup sudah siap (§3.4) | K-16, C-03 |
| KP-R5-5 | Harga paket dibagi rata atau berbobot tarif? | **Berbobot tarif** | IFRS 15 ¶74/81; laba per unit & Fleet ROI jujur | R5-07, K-19 |
| **KP-R5-6** | Meterai kwitansi grup > Rp5 jt: siapa menanggung, meterai fisik atau e-Meterai; invoice "LUNAS" > Rp5 jt? | Model mendukung semua opsi; bawaan **perusahaan menanggung** (ramah pelanggan) sampai konsultan memutuskan | Psl 9(1): terutang oleh penerima dokumen (pelanggan) | R5-05, K-04, K-17 |
| KP-R5-7 | Pelanggan korporat memotong PPh 23 | Field di MVP, alur di P1; **konfirmasi konsultan pajak** (objek, tarif, kode) | tanpa model, grup korporat tak pernah lunas | R5-04, K-04 |
| **KP-R5-8** | Replica set (transaksi) | **Ya sebelum P1**; MVP tetap saga (§7.8) | kesederhanaan pemulihan; kunci tetap perlu | K-13, R5-13 |
| KP-R5-9 | Siapa boleh membalik pembayaran / menyetujui refund > ambang | **Owner, atau user ≠ pencatat** (maker-checker); ambang = keputusan owner | pemisahan tugas | K-02, E-16 |
| KP-R5-10 | Grup lama E20 | **`per_unit_legacy`** (hanya pengelompokan + kode GRP), tanpa memindah uang | data tidak homogen; uang lama per unit sudah tercatat | R5-10, C-14 |
| KP-R5-11 | Manifest penumpang per unit | **Tidak di MVP**; bila wajib menurut konsultan → P2, field minimal, penanda anak, retensi | UU PDP Psl 4/25; kewajiban PM Perhubungan belum terverifikasi | §2 |
| KP-R5-12 | Zona waktu bisnis (WIB tetap, atau per lokasi jemput, mis. Bali = WITA) | **Tetapkan eksplisit di pengaturan**; tampilkan zona di semua jam | `BUSINESS_TZ` +07 berkomentar "Jawa–Bali" (`backend/services/geo.py:14`) | R5-12 |

---

## 9. Register temuan R5

### 9.1 Temuan

| ID | Temuan | Sev | Bukti | Tautan |
|---|---|---|---|---|
| **R5-01** | Bila rencana alokasi pembayaran grup tidak disimpan sebelum diterapkan, pengulangan setelah proses mati menghitung ulang dari sisa tagihan terkini, melewati baris lama (kunci sama), dan menulis baris baru dengan nominal lain. Hasilnya Σ `payments` ≠ uang masuk **tanpa error**: +Rp239.000 untuk transfer Rp2.000.000 bila mati setelah baris ke-1. Pola rencana tersimpan: Σ tepat di 6/6 titik mati, tanpa baris ganda, 1 event | **Kritis** (bila dibangun naif; uang ganda tanpa terdeteksi) | `putaran2/r5/saga_sim.out` bagian C | C-04, C-05 |
| **R5-02** | Gerbang DP per unit (perilaku sekarang `backend/routers/payments.py:130-147`) memecah grup pada DP parsial: 3 dari 5 unit naik, 2 menunggu lalu hangus oleh penyapu per unit (`backend/services/notifications.py:238-284`). Terjadi pada 89,4% DP parsial acak (2–30 unit) | Tinggi | `putaran2/r5/alokasi_ideal.out` S1a + properti | C-01, C-02, E-05 |
| **R5-03** | Tidak ada tempat untuk uang yang tidak muat: kelebihan bayar ditolak (`backend/routers/payments.py:70-77`), bayar ke booking batal ditolak (`:40-42`). Untuk grup (transfer besar, sering terlambat) uang di bank tidak tercatat di buku. Perlu `unapplied_amount` + `cash_effect` | Tinggi | kode + S1d | C-02, C-06, E-39 |
| **R5-04** | Potongan PPh 23 2% oleh pelanggan korporat tidak dimodelkan: pembayaran grup 98% membuat semua unit `dp` selamanya, piutang palsu, pengingat AR ke pelanggan yang sudah menyelesaikan kewajiban | Tinggi (bersyarat pelanggan pemotong; **perlu dikonfirmasi ke konsultan pajak**) | §2; `backend/services/refs.py:43` (jenis pembayaran tanpa potongan) | E-39, E-46, C-05 |
| **R5-05** | Kwitansi per baris alokasi (pola sekarang `backend/routers/invoices.py:356-375`) memecah satu penerimaan > Rp5 jt; model tidak punya penanda meterai/penanggung (hanya sakelar tata letak, C-08). Invoice tercetak "Lunas" > Rp5 jt mungkin objek meterai | Tinggi (bersyarat desain; **perlu dikonfirmasi ke konsultan pajak**) | UU 10/2020 Psl 3(2)g, 9(1); `backend/services/documents.py:224` (status tercetak) | C-08, K-04 |
| **R5-06** | *(sudah ada)* `named_lock`: kunci > 20 detik dianggap basi dan diambil alih, tetapi `_release_lock` menghapus berdasarkan `_id` tanpa cek pemilik. Pemegang lama menghapus kunci pemegang baru, lalu proses ketiga masuk saat pemegang baru masih di bagian kritis. Mekanisme **terbukti dengan fungsi asli**; pemicu di produksi (operasi > 20 detik) = dugaan, lebih mungkin pada operasi grup 30 unit | Sedang | `putaran2/r5/saga_sim.out` A; `backend/services/availability.py:28-55` | C-04, E-24 |
| **R5-07** | Harga paket dibagi rata membuat Elf lebih murah dari Hiace (S2), mendistorsi laba per unit/Fleet ROI dan bertentangan dengan alokasi relatif harga jual berdiri sendiri (IFRS 15 ¶74/81) | Sedang | S2 | C-13, C-16, K-19 |
| **R5-08** | Event/WA yang dipancarkan setelah data ditulis hilang bila proses mati di antaranya (pola sekarang: insert lalu `emit`, `backend/routers/bookings.py:351-363`). Grup perlu outbox (`created_event_at` + penyapu). Rujukan saga menunjukkan crash setelah aktivasi tetap menghasilkan tepat 1 event | Sedang | saga_sim B (crash@activate) | C-04, C-10 |
| **R5-09** | *(sudah ada)* token status publik disimpan plaintext, dibandingkan `!=`, tanpa kedaluwarsa; payload menyertakan `media_url` bukti. Untuk grup: token HMAC berversi + kedaluwarsa + allowlist | Sedang | `backend/services/booking_public.py:60,381-384`; `backend/routers/booking_public.py:248,264,287` | C-07, E-30 |
| **R5-10** | Grup E20 lama tidak boleh menerima alur uang grup (uang per unit sudah tercatat, komposisi tidak homogen); tanpa `finance_mode`, alokasi & invoice grup bercampur dengan pembayaran per unit lama | Sedang | C-14; `backend/routers/bookings.py:257-259,336,348` | C-14 |
| R5-11 | Sisa pembayaran proporsional (rekomendasi K-C2 putaran 1) tidak melunasi unit yang berangkat lebih dulu; jatuh-tempo-dulu lebih sederhana dan tanpa pembulatan | Rendah | S3 | C-01, K-15 |
| R5-12 | `BUSINESS_TZ` tetap +07 dengan komentar "operasional Jawa–Bali" padahal Bali memakai WITA (+08); FE memakai zona browser | Rendah | `backend/services/geo.py:14`; `GroupBookingDialog.jsx:16-20` | C-18, E-66 |
| R5-13 | Transaksi DB (bila replica set) tidak menghapus kebutuhan kunci armada/sopir (write skew pada cek-lalu-insert dokumen berbeda) | Rendah (catatan desain) | penalaran; §7.8 | C-04, K-13 |
| **R5-14** | Akar proses: E20 dibangun tanpa entitas, kontrak API, invarian, dan tes alur uang (§6.1); bila spesifikasi fitur baru tidak mewajibkan §6.2, pola ini berulang | Sedang | §6.1 | C-12, C-17, AM-1/3/10 |

### 9.2 Diperiksa & ternyata baik (dipakai ulang oleh desain)

1. DP per unit punya satu sumber yang konsisten: `dp_amount_for` (`backend/services/pricing.py:218-226`) dipakai
   `hold_fields` (`backend/services/booking_flow.py:159-174`). Jadi "DP grup = Σ DP unit" tidak butuh rumus baru.
2. Indeks unik-parsial `payments.idempotency_key` sudah ada (`backend/server.py:232-234`), fondasi kunci
   `gp:{gpid}:{booking}`.
3. `invoice_paid_portion` berbentuk rentang (`backend/services/documents.py:310-318`), sehingga cukup diganti
   basisnya untuk invoice grup; fungsinya tidak perlu diubah.
4. Counter atomik `$inc` (`backend/services/counters.py:19-27`) cukup untuk kode GRP, asal ditambah indeks unik.
5. Sebagian besar transisi `bookings.status` sudah CAS (inventaris: 12 dari 16 situs tulis; pengecualian
   insert), jadi penulis tunggal grup bisa memakai pola yang sama.
6. Helper tanggal bisnis WIB sudah ada (`backend/services/geo.py:17-24`).
7. Kunci master untuk menurunkan token HMAC sudah ada (`backend/services/secrets_vault.py:13-14`).
8. Batas `hold_hours` sudah dijepit 1–168 (`backend/services/booking_flow.py:167`).
9. Verifikasi bukti memakai kunci idempoten `proof:{id}` (`backend/routers/booking_admin.py:104`), pola yang
   bisa dipakai bukti grup.
10. Hasil putaran 1 C-01 direproduksi ulang dengan fungsi baru: pembayaran ≥ Σ DP dengan alokasi DP dulu →
    semua unit memenuhi DP (0 pelanggaran dari 20.000).

---

## 10. Lampiran: cara mengulang

```bash
cd <folder-kerja-audit>/putaran2/r5
python -I -B alokasi_ideal.py   # S1–S3 + properti acak (seed 20261216)
python -I -B saga_sim.py        # A mutex asli, B saga buat, C saga bayar
```

Keduanya tanpa koneksi MongoDB (DB tiruan di memori), tanpa menulis ke snapshot (`sys.dont_write_bytecode`,
`-B`; `.pyc` snapshot tetap 158). `saga_sim.py` bagian A memanggil `services.availability._acquire_lock/_release_lock`
asli; bagian B/C adalah **implementasi rujukan** desain ini, bukan kode produksi.

## 11. Sumber

- UU 10/2020 Bea Meterai: transkripsi [Wikisource](https://id.wikisource.org/wiki/Undang-Undang_Republik_Indonesia_Nomor_10_Tahun_2020)
  (Psl 3(2)g, 5, 7, 9(1) dibaca); teks resmi [JDIH Setkab](https://jdih.setkab.go.id/PUUdoc/176264/UU_Nomor_10_Tahun_2020.pdf)
  (belum dibaca langsung); [DDTCNews: daftar dokumen kena meterai](https://news.ddtc.co.id/berita/nasional/1823597/catat-ini-daftar-dokumen-yang-terkena-bea-meterai).
- IFRS 15 (¶17, 21(a), 35(a), 74, 81, 106 dibaca sebagian): [ifrs.org IFRS 15](https://www.ifrs.org/content/dam/ifrs/publications/html-standards/english/2026/issued/ifrs15.html).
- PSAK 72 → PSAK 115: [IAI: Perubahan Penomoran PSAK/ISAK](https://web.iaiglobal.or.id/assets/files/file_publikasi/Perubahan_Penomoran_PSAK_ISAK_dalam_SAK_Indonesia.pdf)
  (dari hasil penelusuran; belum dibaca langsung). SAK EP efektif 1-1-2025: [IAI sosialisasi SAK EP](https://web.iaiglobal.or.id/assets/files/file_berita/Materi%20Presentasi_Sosialisasi%20SAK%20Entitas%20Privat.pdf),
  [KPMG SAK Indonesia overview](https://assets.kpmg.com/content/dam/kpmg/id/pdf/2025/01/id-sak-indonesia-an-overview.pdf).
- UU 27/2022 PDP: [Wikisource](https://id.wikisource.org/wiki/Undang-Undang_Republik_Indonesia_Nomor_27_Tahun_2022),
  [JDIH Komdigi](https://jdih.komdigi.go.id/produk_hukum/view/id/832/t/undangundang%2Bnomor%2B27%2Btahun%2B2022),
  [Hukumonline: privasi anak](https://www.hukumonline.com/klinik/a/pelanggaran-hak-privasi-anak-lt5ce97312bcfae/)
  (Psl 4 & 25 dari cuplikan; Psl 16 & 20 belum diverifikasi).
- PM Perhubungan 117/2018 (status diubah PM 16/2019): [BPK detail](https://peraturan.bpk.go.id/Details/102884/permenhub-no-117-tahun-2018);
  PDF [BPK](https://peraturan.bpk.go.id/Download/93554/PM_117_TAHUN_2018.pdf) — **403, isi belum diverifikasi**.
  PM 15/2019 (dalam trayek): [peraturan.go.id BN 304/2019](https://www.peraturan.go.id/files/BN+304-2019.pdf) — **503**;
  cuplikan kartu pengawasan elektronik dari [BPK PM 15/2019](https://peraturan.bpk.go.id/Download/120381/PM_15_TAHUN_2019_Update.pdf) —
  **403, belum diverifikasi**. PM 32/2016 (pendahulu; dokumen perjalanan per kendaraan): [BPK](https://peraturan.bpk.go.id/Download/262245/PM_32_Tahun_2016.pdf) — cuplikan, status berlaku perlu dicek.
- PPh 23 sewa kendaraan: [Ortax](https://ortax.org/ketentuan-pph-23-atas-sewa-mesin-kendaraan-dan-harta-lainnya),
  [Pajak.com](https://www.pajak.com/pajak/pahami-ketentuan-pph-pasal-23-atas-sewa-angkutan-darat/),
  [DDTCNews kode objek](https://news.ddtc.co.id/berita/nasional/43462/kode-objek-pajak-untuk-bukti-potong-pph-pasal-23-atas-sewa).
- MongoDB (validator, indeks parsial, transaksi): dokumentasi resmi mongodb.com/docs, **URL belum diverifikasi**
  di sesi ini (rujukan umum).
