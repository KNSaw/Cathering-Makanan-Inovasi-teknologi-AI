# KateringKu

Platform catering delivery online dengan pilihan menu per hari, dibangun sebagai sistem microservices dengan Python (Flask).
Proyek UAS Inovasi Solusi Teknologi berbasis AI.

## Layanan

| Layanan | Port | Status |
| --- | --- | --- |
| gateway | 8000 | **selesai**: login JWT, kepemilikan pesanan, peran admin, `/v1/beranda` (komposit, degradasi anggun) |
| katalog | 8001 | **selesai**: menu, jadwal, kuota porsi, reservasi dan pelepasan |
| pesanan | 8002 | **selesai**: Saga (reservasi kuota, pembayaran, kompensasi), idempotensi, circuit breaker, rekonsiliasi |
| pembayaran | 8003 | **selesai**: transaksi simulasi, idempotensi, pengembalian dana, event ke Redis |
| notifikasi | 8004 | **selesai**: konsumen event Redis (idempoten), notifikasi disimulasikan lewat log |
| rekomendasi-ai | 8005 | **selesai**: saran menu dari riwayat dan popularitas (aturan statistik), belajar dari event |

Kontrak API ada di `docs/api/` (OpenAPI), keputusan arsitektur di `docs/adr/`, diagram Saga di `docs/diagram/`.

## Menjalankan satu layanan tanpa Docker (contoh: katalog)

Windows PowerShell:

```powershell
cd services\katalog
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:SEED_DEMO = "true"
python -m app.main
```

macOS atau Linux:

```bash
cd services/katalog
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
SEED_DEMO=true python -m app.main
```

Lalu buka `http://localhost:8001/health` dan `http://localhost:8001/v1/menu?tanggal=YYYY-MM-DD` (pakai tanggal hari ini).
Jika PowerShell menolak mengaktifkan venv, jalankan sekali: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

## Menjalankan tes (per layanan)

```bash
pip install -r requirements.txt -r ../../requirements-dev.txt
pytest
```

> Catatan Windows: saat menjalankan layanan tanpa Docker, pakai `127.0.0.1`, jangan `localhost`.
> Windows mencoba IPv6 (`::1`) lebih dulu dan menunggu sekitar 2 detik sebelum jatuh ke IPv4, sehingga timeout dan retry meleset.

## Uji skenario end-to-end

Jalankan Katalog (dengan `SEED_DEMO=true`), Pembayaran, dan Pesanan, masing-masing di terminalnya sendiri, lalu:

```bash
python tests/integrasi/jalankan_skenario.py
```

Skrip memeriksa pesanan sukses, pembayaran ditolak (kompensasi), kuota habis, idempotensi, pembayaran lambat
(timeout dan rekonsiliasi), dan circuit breaker. Skenario lambat memakan waktu sekitar satu menit.
Perintah menjalankan Pesanan tanpa Docker (PowerShell):

```powershell
cd services\pesanan
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:KATALOG_URL = "http://127.0.0.1:8001"
$env:PEMBAYARAN_URL = "http://127.0.0.1:8003"
python -m app.main
```

Alur pelanggan lewat Gateway (login, beranda, pesan, kepemilikan, batal, peran admin):

```bash
python tests/integrasi/jalankan_via_gateway.py
```

Akun uji ada pada `.env.example` (variabel `PENGGUNA`), bukan di kode. Hanya untuk prototipe.
Tanpa Redis, tambahkan event secara manual lewat `POST /v1/event` pada Notifikasi atau Rekomendasi AI.

## Observabilitas

- Log JSON per permintaan di semua layanan, dengan `trace_id` yang sama diteruskan lewat header `X-Trace-ID`
  (cari satu id di `docker compose logs` untuk menelusuri satu permintaan antarlayanan).
- `GET /metrics` di setiap layanan: `kateringku_permintaan_total` dan histogram `kateringku_durasi_detik` per rute,
  ditambah `kateringku_sirkuit_pembayaran_terbuka` di Pesanan.
- Ukur latensi Gateway: `python tests/integrasi/ukur_latensi.py --jumlah 200 --paralel 5`.

## Menjalankan semuanya dengan Docker

Langkah pertama, salin pengaturan (berisi rahasia JWT dan akun uji, tidak ada di kode):

```bash
cp .env.example .env      # Windows PowerShell: copy .env.example .env
docker compose up --build
```

Tanpa Docker, atur `JWT_SECRET` dan `PENGGUNA` sebagai variabel lingkungan sebelum menjalankan Gateway (`$env:JWT_SECRET="..."`).

## Peran

| Anggota | Bidang |
| --- | --- |
| A | Arsitektur dan integrasi (gateway, OpenAPI, event, Saga, ADR) |
| B | Layanan bisnis (katalog, pesanan, pembayaran, notifikasi) |
| C | Layanan AI dan operasi (rekomendasi, Docker, CI, observabilitas) |

## Alur Git

- `main` hanya berisi yang sudah jalan.
- Tiap fitur di cabang sendiri (contoh `feat/katalog-reservasi`), digabung lewat pull request yang ditinjau anggota lain.
- Pesan commit diawali nama layanan, contoh `katalog: tambah pelepasan kuota`.
