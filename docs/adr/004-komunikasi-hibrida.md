# ADR-004: Komunikasi hibrida, HTTP untuk perintah dan event untuk pemberitahuan

- Status: diterima
- Tanggal: 2026-12-10

## Konteks
Reservasi kuota dan pembayaran membutuhkan jawaban langsung, sedangkan notifikasi dan pembaruan data rekomendasi tidak boleh menahan pemesanan.

## Keputusan
HTTP/REST untuk Katalog dan Pembayaran. Event lewat Redis untuk Notifikasi dan Rekomendasi AI.

## Alternatif yang ditolak
Semua sinkron (layanan hilir yang lambat menghambat pesanan) atau semua asinkron (Saga menjadi rumit tanpa manfaat).

## Konsekuensi
Perlu skema event baku dan Redis ikut dijalankan pada Docker Compose.
