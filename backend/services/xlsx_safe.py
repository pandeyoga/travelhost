"""services/xlsx_safe.py — netralkan injeksi formula pada ekspor Excel (R4-30, OWASP CSV/Formula Injection).

openpyxl menyimpan string berawalan "=" sebagai FORMULA aktif (data_type 'f'). Data bebas dari pengguna
(nama pelanggan/lead, catatan) seperti `=HYPERLINK(...)` lalu tereksekusi saat staf membuka ekspor.
Ekspor kita tidak memakai formula sengaja, jadi semua sel formula dikembalikan menjadi teks biasa.
"""


def defuse_formulas(wb) -> int:
    """Ubah semua sel ber-tipe formula menjadi teks (nilai tetap terlihat apa adanya). Return jumlah sel."""
    n = 0
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    cell.data_type = "s"
                    n += 1
    return n
