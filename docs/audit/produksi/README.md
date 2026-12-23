# Kueri dampak produksi (baca-saja) — audit data RahazaTrans 2026-12-16

Skrip `kueri-dampak.py` mengukur **seberapa besar** temuan audit benar-benar terjadi di data produksi.
Hanya `count` / `sum` / distribusi. Tidak ada tulis/hapus, dan tidak ada nama, telepon, email, atau isi
pesan yang diambil. Contoh paling banyak 5 id internal per temuan.

## Cara menjalankan (oleh pemilik/DBA)

Jalankan di luar jam sibuk (sebagian kueri memindai seluruh koleksi `bookings`, `payments`,
`invoices`, `trips`; pada data ribuan baris selesai dalam hitungan detik).

```bash
cd /opt/travel/deploy
docker compose exec -T backend python - < kueri-dampak.py > hasil-kueri.json
```

Bila PR perbaikan belum di-merge (berkas belum ada di `/opt/travel`), ambil skrip dari branch-nya **tanpa**
mengubah kode yang sedang berjalan (`git fetch` hanya memperbarui referensi, bukan berkas kerja):

```bash
cd /opt/travel && git fetch origin claude/nice-faraday-e2ohg0 && git show FETCH_HEAD:docs/audit/produksi/kueri-dampak.py > /tmp/kueri-dampak.py
```

lalu jalankan dengan `< /tmp/kueri-dampak.py`. **Waktu terbaik: SEBELUM deploy PR** — bagian `IDX` memberi tahu
indeks unik mana yang akan gagal dibuat oleh kode baru.

- Skrip memakai `MONGO_URL` dan `DB_NAME` dari env container backend.
- Lebih aman lagi: jalankan pada **salinan** hasil backup (`deploy/backup.sh` → restore ke container
  mongo terpisah) dengan `MONGO_URL` diarahkan ke salinan itu.
- **User baca-saja**: MongoDB produksi saat ini berjalan **tanpa autentikasi** (temuan R3-08), jadi tidak
  ada user yang bisa dibatasi. Skrip ini sendiri hanya memanggil `find`/`aggregate`/`count_documents`.
  Setelah autentikasi diaktifkan (rekomendasi R3-08), buat user dengan role `read` pada DB `travel` dan
  pakai URL user itu.

## Cara mengirim hasil

Kirim berkas `hasil-kueri.json` apa adanya (isinya hanya angka + id internal). Bentuk keluarannya:

```json
{"E-05/R4-02 batal-dengan-uang-tanpa-refund-atau-denda": {"jumlah": 3, "nominal_rupiah": 1500000,
  "catatan": "…", "contoh_id": ["bk_…"], "biaya": "scan bookings"}, "…": {}}
```

## Yang diukur (20 kelompok)

| Label | Temuan | Arti angka |
|---|---|---|
| E-05/R4-02 | batal dengan uang | booking batal ber-uang tanpa refund/denda tercatat |
| R2-01/E-09 | invoice terbuka booking batal | tagihan yang masih bisa ditagih ke pesanan batal |
| I-03/R4-03 | paid_amount ≠ Σ pembayaran | selisih buku besar per booking |
| R2-03 | lebih bayar | kewajiban refund tak tercatat |
| E-12/R4-08 | nomor dokumen kembar | wajib dibersihkan sebelum indeks unik bisa aktif |
| R4-04 | bukti transfer ganda | pending ganda; terverifikasi kembar nominal |
| R3-01 | bukti pada booking tanpa token | indikasi pemakaian celah token kosong |
| R4-05 | pembayaran ganda < 5 detik | indikasi klik ganda |
| E-10/R4-06, R2-05 | sub-charter ganda / atas booking batal | biaya mitra ganda / salah |
| E-42/R4-07 | payout tumpang tindih | beban gaji ganda |
| E-11/R4-28 | pendapatan trip basi | laba trip & ROI salah |
| R2-07/R4-24 | trip berjalan dibatalkan | armada dilepas saat jalan |
| R3-03 | notifikasi bertarget terbuka | kebocoran ke peran lain (sudah ditutup di kode) |
| B-02, E-20 | event dedupe null; aturan otomasi | kesehatan otomasi WA |
| E-26/R4-21 | nomor invoice tahun salah | dokumen legal bernomor tahun keliru |
| E-66 | format tanggal | distribusi ISO berzona vs naif |
| R4-23 | telepon tak lazim / kembar | pelanggan ganda |
| E-59 | uang berdesimal | nilai rupiah bukan bilangan bulat |
| R5 | grup rombongan lama | jumlah & yang statusnya terpecah (migrasi per_unit_legacy) |
| R2-04 | batal dengan bukti menunggu | uang mungkin masuk tanpa tercatat |
| IDX (L-29, q20) | kesiapan indeks unik | untuk 73 indeks unik yang dibuat kode baru saat start: jumlah nilai kunci kembar (filter parsial/sparse sama dengan indeksnya). `IDX-RINGKAS` = berapa indeks akan **gagal** dibuat tanpa perapian manual; baris bertanda "OTOMATIS" dirapikan migrasi saat start. Nilai kunci tidak dikeluarkan — hanya id internal |

**Tidak bisa diukur dari data:** balapan yang tidak meninggalkan jejak (mis. dua dispatch paralel yang
salah satunya gagal), kebocoran akses yang tidak tercatat (R3-02/R3-05; log akses tidak disimpan), dan
nomor yang bolong karena dokumen dihapus permanen (E-13; tidak ada jejak penghapusan).

Diuji sintaksnya pada DB lokal `audit_kueri` (salinan data demo, sudah di-drop). Versi `2026-12-16b` (+ q20) diuji
pada DB demo (0 indeks terblokir) dan DB uji berisi duplikat sengaja (terdeteksi semua; jumlah dokumen & indeks DB
sebelum = sesudah; nilai kunci seperti email tidak muncul di keluaran).

## `kueri-pendapatan.py` (2026-12-23)

Membandingkan pendapatan per bulan menurut tiga aturan (kas masuk, saat lunas, saat berangkat), saldo DP ditahan, dan
jumlah kasus yang perlu keputusan. Baca-saja; keluaran hanya angka dan kode booking. Latar belakang:
[audit keuangan](../2026-12-23-audit-keuangan.md).
