# ADR-005: Gateway sebagai pintu tunggal dengan autentikasi token

- Status: diterima
- Tanggal: 2026-12-10

## Konteks
Pelanggan tidak boleh mengakses layanan internal langsung dan identitas perlu diverifikasi sekali.

## Keputusan
Hanya Gateway yang terbuka ke luar. Gateway memverifikasi token JWT lalu meneruskan identitas dan trace ID ke layanan internal lewat header.

## Alternatif yang ditolak
Tiap layanan memverifikasi sendiri tanpa gateway: logika terduplikasi dan permukaan serangan lebih luas.

## Konsekuensi
Gateway menjadi titik tunggal kegagalan pada prototipe dan dicatat di register risiko (R8).
