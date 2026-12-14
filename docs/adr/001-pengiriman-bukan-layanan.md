# ADR-001: Pengiriman tidak dijadikan layanan terpisah

- Status: diterima
- Tanggal: 2026-12-10

## Konteks
Pengantaran pesanan hanyalah rangkaian status (dikemas, diantar, diterima) pada skala sistem ini.

## Keputusan
Status pengantaran disimpan dan dikelola layanan Pesanan. Setiap perubahan status diterbitkan sebagai event ke Notifikasi.

## Alternatif yang ditolak
Layanan Pengiriman sendiri: menambah basis data, kontrak, dan Saga tanpa manfaat setara dalam 21 hari.

## Konsekuensi
Pesanan sedikit lebih besar. Ditinjau ulang bila ada pelacakan kurir atau banyak mitra pengantar.
