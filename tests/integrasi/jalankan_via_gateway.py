#!/usr/bin/env python3
"""Uji alur pelanggan lewat Gateway: login, beranda, pesan, kepemilikan, idempotensi, batal, peran admin.

Semua layanan harus berjalan (Katalog dengan SEED_DEMO=true). Tanpa Redis, notifikasi dan
pembelajaran rekomendasi tidak dapat diperiksa; tambahkan --dengan-redis bila dijalankan via Docker Compose.
Hanya memakai pustaka standar Python.
"""
import argparse
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import date

hasil_uji = []


def baca_pengguna_env():
    """Kredensial dibaca dari variabel PENGGUNA atau berkas .env di akar repositori; tidak ditulis di kode."""
    nilai = os.environ.get("PENGGUNA", "")
    if not nilai:
        env = pathlib.Path(__file__).resolve().parents[2] / ".env"
        if env.exists():
            for baris in env.read_text(encoding="utf-8").splitlines():
                if baris.startswith("PENGGUNA="):
                    nilai = baris.split("=", 1)[1].strip()
    pelanggan, admin = [], None
    for entri in nilai.split(","):
        bagian = entri.strip().split(":")
        if len(bagian) != 3:
            continue
        if bagian[2] == "admin" and admin is None:
            admin = (bagian[0], bagian[1])
        elif bagian[2] == "pelanggan":
            pelanggan.append((bagian[0], bagian[1]))
    return pelanggan, admin


def http(metode, url, body=None, token=None, headers=None, timeout=30):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    h.update(headers or {})
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, method=metode, headers=h), timeout=timeout) as r:
            isi = r.read()
            return r.status, (json.loads(isi) if isi else None)
    except urllib.error.HTTPError as e:
        isi = e.read()
        return e.code, (json.loads(isi) if isi else None)


def cek(nama, kondisi, rincian=""):
    hasil_uji.append(bool(kondisi))
    print(("  [LULUS] " if kondisi else "  [GAGAL] ") + nama + (f"  ({rincian})" if rincian and not kondisi else ""))


def tunggu(fungsi, batas=12.0):
    akhir = time.time() + batas
    while time.time() < akhir:
        hasil = fungsi()
        if hasil:
            return hasil
        time.sleep(0.5)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gateway", default="http://127.0.0.1:8000")
    ap.add_argument("--notifikasi", default="http://127.0.0.1:8004")
    ap.add_argument("--dengan-redis", action="store_true")
    a = ap.parse_args()
    g = a.gateway

    try:
        http("GET", g + "/health", timeout=5)
    except Exception as e:
        print(f"Gateway tidak dapat dihubungi di {g}: {e}")
        return 2

    pelanggan, admin = baca_pengguna_env()
    if len(pelanggan) < 2 or admin is None:
        print("PENGGUNA harus berisi minimal dua pelanggan dan satu admin. Isi lewat variabel lingkungan atau berkas .env (lihat .env.example).")
        return 2
    (u_a, s_a), (u_b, s_b), (u_x, s_x) = pelanggan[0], pelanggan[1], admin

    print("Autentikasi")
    st, _ = http("GET", g + "/v1/beranda")
    cek("tanpa token ditolak (401)", st == 401, st)
    st, j = http("POST", g + "/v1/auth/login", {"username": u_a, "password": "salah"})
    cek("password salah ditolak (401)", st == 401, st)
    tok = {}
    for alias, (u, s) in (("demo", (u_a, s_a)), ("budi", (u_b, s_b)), ("admin", (u_x, s_x))):
        st, j = http("POST", g + "/v1/auth/login", {"username": u, "password": s})
        tok[alias] = j["access_token"] if st == 200 else None
    cek("login demo, budi, dan admin berhasil", all(tok.values()), tok)

    print("\nBeranda (endpoint komposit)")
    st, b = http("GET", g + "/v1/beranda", token=tok["demo"])
    cek("beranda 200 dengan menu seminggu", st == 200 and len(b["menu_minggu_ini"]) >= 1, b)
    cek("semua bagian tersedia", b["tidak_tersedia"] == [], b["tidak_tersedia"])
    tgl = date.today().isoformat()
    hari_ini = next((x for x in b["menu_minggu_ini"] if x["tanggal"] == tgl), None)
    if not hari_ini or not hari_ini["menu"]:
        print("Tidak ada menu hari ini. Jalankan Katalog dengan SEED_DEMO=true.")
        return 2
    menu_id = hari_ini["menu"][0]["id"]
    item = [{"tanggal": tgl, "menu_id": menu_id, "jumlah": 1}]

    print("\nPemesanan lewat Gateway")
    kunci = str(uuid.uuid4())
    st, p = http("POST", g + "/v1/pesanan", {"pelanggan_id": u_b, "item": item}, tok["demo"], {"Idempotency-Key": kunci})
    cek("pesanan terkonfirmasi", st == 201 and p["status"] == "TERKONFIRMASI", p)
    cek("pelanggan_id diambil dari token (bukan dari isi permintaan)", p["pelanggan_id"] == u_a, p.get("pelanggan_id"))
    st, p2 = http("POST", g + "/v1/pesanan", {"item": item}, tok["demo"], {"Idempotency-Key": kunci})
    cek("kunci sama menghasilkan pesanan yang sama", p2["id"] == p["id"], (p["id"], p2["id"]))
    st, _ = http("GET", f"{g}/v1/pesanan/{p['id']}", token=tok["demo"])
    cek("pemilik dapat melihat pesanannya", st == 200, st)
    st, _ = http("GET", f"{g}/v1/pesanan/{p['id']}", token=tok["budi"])
    cek("pelanggan lain tidak dapat melihatnya (404)", st == 404, st)
    st, _ = http("POST", f"{g}/v1/pesanan/{p['id']}/batal", token=tok["budi"])
    cek("pelanggan lain tidak dapat membatalkannya (404)", st == 404, st)
    _, b = http("GET", g + "/v1/beranda", token=tok["demo"])
    cek("pesanan muncul di pesanan_aktif beranda", p["id"] in [x["id"] for x in b["pesanan_aktif"]], b["pesanan_aktif"])

    print("\nPeran admin")
    st, _ = http("PATCH", f"{g}/v1/pesanan/{p['id']}/status", {"status": "DIKEMAS"}, tok["demo"])
    cek("pelanggan tidak boleh mengubah status (403)", st == 403, st)
    st, r = http("PATCH", f"{g}/v1/pesanan/{p['id']}/status", {"status": "DIKEMAS"}, tok["admin"])
    cek("admin dapat mengubah status menjadi DIKEMAS", st == 200 and r["status"] == "DIKEMAS", r)
    st, _ = http("POST", f"{g}/v1/pesanan/{p['id']}/batal", token=tok["demo"])
    cek("pesanan yang sudah dikemas tidak dapat dibatalkan (409)", st == 409, st)

    print("\nPembatalan")
    st, q = http("POST", g + "/v1/pesanan", {"item": item}, tok["demo"], {"Idempotency-Key": str(uuid.uuid4())})
    st, r = http("POST", f"{g}/v1/pesanan/{q['id']}/batal", token=tok["demo"])
    cek("pesanan baru dapat dibatalkan", st == 200 and r["status"] == "DIBATALKAN", r)

    if a.dengan_redis:
        print("\nEvent lewat Redis (Notifikasi dan Rekomendasi AI)")
        ada = tunggu(lambda: [n for n in http("GET", f"{a.notifikasi}/v1/notifikasi?pesanan_id={p['id']}")[1]
                              if n["jenis"] == "KONFIRMASI_PESANAN"])
        cek("Notifikasi menerima event pesanan.dikonfirmasi", bool(ada))
        rek = tunggu(lambda: (lambda r: r if r["metode"] == "riwayat_pilihan" else None)(
            http("GET", f"{g}/v1/beranda", token=tok["demo"])[1]["rekomendasi"] and
            http("GET", f"http://127.0.0.1:8005/v1/rekomendasi?pelanggan_id={u_a}&tanggal={tgl}")[1]))
        cek("Rekomendasi AI belajar dari pesanan (metode riwayat_pilihan)", bool(rek))
    else:
        print("\n(Pemeriksaan event Redis dilewati; gunakan --dengan-redis saat memakai Docker Compose.)")

    lulus = sum(hasil_uji)
    print(f"\nRingkasan: {lulus} dari {len(hasil_uji)} pemeriksaan lulus")
    return 0 if lulus == len(hasil_uji) else 1


if __name__ == "__main__":
    sys.exit(main())
