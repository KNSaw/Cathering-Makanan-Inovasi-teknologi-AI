# ADR-002: Satu basis data per layanan

- Status: diterima
- Tanggal: 2026-12-10

## Konteks
Berbagi basis data mengikat layanan pada skema satu sama lain dan menghilangkan kemandirian rilis.

## Keputusan
Tiap layanan memiliki basis data sendiri (SQLite per layanan pada prototipe). Layanan lain hanya mengakses data lewat API atau event.

## Alternatif yang ditolak
Satu basis data bersama dengan skema terpisah: mudah dilanggar dan menimbulkan kopling tersembunyi.

## Konsekuensi
Tidak ada transaksi lintas layanan, sehingga konsistensi dijaga dengan Saga dan konsistensi akhir.
