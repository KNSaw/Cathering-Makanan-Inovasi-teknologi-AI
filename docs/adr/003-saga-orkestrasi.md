# ADR-003: Saga dengan orkestrasi oleh layanan Pesanan

- Status: diterima
- Tanggal: 2026-12-10

## Konteks
Alur pemesanan melibatkan reservasi kuota dan pembayaran yang harus dibatalkan bila salah satunya gagal.

## Keputusan
Pesanan menjadi orkestrator: memanggil Katalog lalu Pembayaran berurutan dan menjalankan kompensasi bila gagal.

## Alternatif yang ditolak
Koreografi murni berbasis event: alur sulit dilacak dan di-debug untuk tim kecil.

## Konsekuensi
Pesanan memegang logika alur dan menjadi titik kritis, sehingga perlu timeout, retry, dan circuit breaker.
