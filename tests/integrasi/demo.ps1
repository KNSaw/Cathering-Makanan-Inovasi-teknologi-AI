# Fungsi bantu untuk demo KateringKu (PowerShell). Muat dari akar repositori dengan:
#     . .\tests\integrasi\demo.ps1
# Kredensial dibaca dari PENGGUNA di berkas .env (atau variabel lingkungan PENGGUNA), tidak ditulis di sini.
# Bila skrip diblokir:  Set-ExecutionPolicy -Scope Process Bypass

$ErrorActionPreference = "Stop"
# Mencari akar repositori (folder yang berisi docker-compose.yml), juga bila baris-baris ini ditempel langsung di terminal.
$akar = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
while ($akar -and -not (Test-Path (Join-Path $akar "docker-compose.yml"))) {
    $induk = Split-Path $akar -Parent
    if (-not $induk -or $induk -eq $akar) { $akar = $null; break }
    $akar = $induk
}
if (-not $akar) { throw "Akar repositori (docker-compose.yml) tidak ditemukan. Jalankan dari dalam folder repositori." }
$g = "http://127.0.0.1:8000"
$tgl = Get-Date -Format "yyyy-MM-dd"

$pengguna = $env:PENGGUNA
if (-not $pengguna) {
    $berkasEnv = Join-Path $akar ".env"
    if (Test-Path $berkasEnv) {
        $baris = Get-Content $berkasEnv | Where-Object { $_ -like "PENGGUNA=*" } | Select-Object -First 1
        if ($baris) { $pengguna = $baris.Substring(9).Trim() }
    }
}
if (-not $pengguna) { throw "PENGGUNA tidak ditemukan. Salin .env.example menjadi .env lebih dulu." }

$akun = $null
foreach ($entri in $pengguna.Split(",")) {
    $p = $entri.Trim().Split(":")
    if ($p.Count -eq 3 -and $p[2] -eq "pelanggan" -and -not $akun) { $akun = @{ Nama = $p[0]; Sandi = $p[1] } }
}
if (-not $akun) { throw "Tidak ada akun pelanggan pada PENGGUNA." }

function Masuk {
    $badan = @{ username = $akun.Nama; password = $akun.Sandi } | ConvertTo-Json
    $r = Invoke-RestMethod -Method Post -Uri "$g/v1/auth/login" -ContentType "application/json" -Body $badan
    $script:token = $r.access_token
    $script:auth = @{ Authorization = "Bearer $($script:token)" }
    Write-Host "Login berhasil sebagai $($akun.Nama)"
}

function Kuota {
    $m = @(Invoke-RestMethod "$g/v1/menu?tanggal=$tgl" -Headers $script:auth)
    if ($m.Count -eq 0) { throw "Tidak ada menu terjadwal pada $tgl. Jalankan Jadwal." }
    $m[0] | Select-Object nama, sisa_kuota
}

function Menu {
    # Daftar menu beserta id dan sisa kuota pada satu tanggal (id inilah yang dipakai pada Pesan -Menu).
    param([string]$Tanggal = $tgl)
    Invoke-RestMethod "$g/v1/menu?tanggal=$Tanggal" -Headers $script:auth | Select-Object id, nama, sisa_kuota
}

function Jadwal {
    # Menu yang tersedia pada 7 hari ke depan.
    0..6 | ForEach-Object {
        $t = (Get-Date).AddDays($_).ToString("yyyy-MM-dd")
        $m = @(Invoke-RestMethod "$g/v1/menu?tanggal=$t" -Headers $script:auth)
        [pscustomobject]@{ tanggal = $t; menu = (($m | ForEach-Object { $_.id }) -join ", ") }
    }
}

function Pesan {
    # Semua parameter opsional. Contoh: Pesan | Pesan -Jumlah 3 | Pesan -Jumlah 999 | Pesan -Kunci "k1" (dua kali = pesanan sama)
    param(
        [int]$Jumlah = 1,
        [string]$Menu = "",
        [string]$Tanggal = $tgl,
        [string]$Kunci = ""
    )
    if (-not $Kunci) { $Kunci = [guid]::NewGuid().ToString() }
    if (-not $Menu) {
        $daftar = @(Invoke-RestMethod "$g/v1/menu?tanggal=$Tanggal" -Headers $script:auth)
        if ($daftar.Count -eq 0) { throw "Tidak ada menu terjadwal pada $Tanggal. Jalankan Jadwal untuk melihat tanggal yang punya menu, lalu pakai -Tanggal." }
        $Menu = $daftar[0].id
    }
    $h = @{ Authorization = "Bearer $($script:token)"; "Idempotency-Key" = $Kunci }
    $b = @{ item = @(@{ tanggal = $Tanggal; menu_id = $Menu; jumlah = $Jumlah }) } | ConvertTo-Json -Depth 5
    Invoke-RestMethod -Method Post -Uri "$g/v1/pesanan" -Headers $h -ContentType "application/json" -Body $b |
        Select-Object id, status, alasan_gagal, total
}

function PesanWaktu {
    param([int]$Jumlah = 1, [string]$Kunci = "")
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $hasil = Pesan -Jumlah $Jumlah -Kunci $Kunci
    $sw.Stop()
    $hasil
    "Waktu: {0:N1} detik" -f $sw.Elapsed.TotalSeconds
}

function Sim([string]$mode, [double]$detik = 10) {
    $badan = @{ mode = $mode; detik = $detik } | ConvertTo-Json
    Invoke-RestMethod -Method Put -Uri "http://127.0.0.1:8003/v1/simulasi" -ContentType "application/json" -Body $badan
}

function Beranda {
    $r = Invoke-RestMethod "$g/v1/beranda" -Headers $script:auth
    [pscustomobject]@{
        tidak_tersedia = ($r.tidak_tersedia -join ", ")
        hari_dengan_menu = @($r.menu_minggu_ini).Count
        pesanan_aktif = @($r.pesanan_aktif).Count
    }
}

function Rekon { Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8002/v1/rekonsiliasi" }

function LogNotif {
    Push-Location $akar
    try { docker compose logs notifikasi --tail 4 --no-color } finally { Pop-Location }
}

function Jejak {
    $r = Invoke-WebRequest "$g/v1/beranda" -Headers $script:auth -UseBasicParsing
    $id = [string]$r.Headers["X-Trace-ID"]
    Write-Host "trace_id: $id"
    Push-Location $akar
    try { docker compose logs --no-color | Select-String $id } finally { Pop-Location }
}

function Metrik([int]$port = 8000, [string]$pola = "beranda") {
    (Invoke-RestMethod "http://127.0.0.1:$port/metrics") -split "`n" | Select-String $pola | Select-String "total|count"
}

Masuk
Write-Host "Perintah siap: Kuota, Menu [-Tanggal], Jadwal, Pesan [-Jumlah n] [-Menu id] [-Tanggal yyyy-MM-dd] [-Kunci teks], PesanWaktu, Sim <berhasil|gagal|lambat> [detik], Beranda, Rekon, LogNotif, Jejak, Metrik [port] [pola]"
