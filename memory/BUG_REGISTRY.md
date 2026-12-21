# BUG_REGISTRY — register temuan HIDUP (satu pintu)

> **Dipulihkan 2026-12-16 (audit L-76 / L-78, R1-05).** Berkas ini dirujuk 11 dokumen/skrip
> (`docs/16`, `docs/17`, `PLAYBOOKS`, `AGENT_START_HERE`, `scripts/preflight.py`, …) tetapi tidak ada di
> repo, sehingga temuan audit lama (mis. CAMP-RACE putaran 6, RC-MATRIX-A) tidak pernah dilacak sampai
> tertutup dan muncul lagi sebagai temuan baru. Agar tidak ada dua register yang saling menyimpang,
> berkas ini **tidak menyalin** temuan — ia menunjuk ke register yang benar-benar dipelihara.

## Register yang berlaku

| Lingkup | Berkas | Isi |
|---|---|---|
| Register gabungan audit data 2026-12-16 | `docs/audit/2026-12-16-audit-data-lanjutan.md` §8.1 (+ "Adendum status") | L-xx (sistem), S-xx (keamanan), H-xx, keputusan pemilik KP-xx — dengan kolom status |
| Catatan perbaikan per domain | `docs/audit/perbaikan/<domain>.md` | ID → DIPERBAIKI/SEBAGIAN/TIDAK, berkas, tes, catatan deploy/perbaikan data |
| Temuan putaran 1 (E-xx) | `docs/audit/2026-12-16-audit-data.md` | dipetakan ke L-xx lewat §10.1 laporan akhir |
| Riwayat audit lama | `docs/AUDIT_REPORT*.md` | arsip; status terbuka dipindah ke register gabungan |

## Aturan
1. Bug/temuan BARU dicatat sebagai baris baru di register gabungan (ID berikutnya, format §4
   `docs/17_BUGHUNT_SOP.md`: gejala · akar · gate penangkap · perbaikan · regresi · status).
2. Temuan hanya boleh ditandai **DIPERBAIKI** bila ada tes regresi yang dulu MERAH dan kini HIJAU
   (sebutkan berkas tes) — tes menegaskan INVARIAN, bukan sekadar perbaikan (R1-06).
3. Perbaikan per KELAS, bukan per instans: cari semua situs dengan pola yang sama sebelum menutup (R1-06).
4. Invarian yang dijaga otomatis terdaftar di `memory/INVARIANTS.md`; pemantauan produksi di
   `backend/services/integrity_monitor.py` (ringkasan owner: `GET /api/integrity/summary`).
