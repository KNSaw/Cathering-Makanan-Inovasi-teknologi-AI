#!/usr/bin/env python3
"""Uji skenario end-to-end KateringKu terhadap layanan yang sedang berjalan.

Jalankan Katalog (8001, dengan SEED_DEMO=true), Pesanan (8002), dan Pembayaran (8003) lebih dulu,
lalu:  python tests/integrasi/jalankan_skenario.py

--lambat harus lebih besar dari (HTTP_TIMEOUT x HTTP_PERCOBAAN + jeda retry) milik Pesanan.
Dengan nilai bawaan (timeout 2 detik, 3 percobaan) cukup 10 detik, yaitu bawaan skrip ini.
Hanya memakai pustaka standar Python.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import date

hasil_uji = []


def http(metode, url, body=None, headers=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, method=metode, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            isi = r.read()
            return r.status, (json.loads(isi) if isi else None)
    except urllib.error.HTTPError as e:
        isi = e.read()
        return e.code, (json.loads(isi) if isi else None)


def cek(nama, kondisi, rincian=""):
    hasil_uji.append(bool(kondisi))
    print(("  [LULUS] " if kondisi else "  [GAGAL] ") + nama + (f"  ({rincian})" if rincian and not kondisi else ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--katalog", default="http://127.0.0.1:8001")
    ap.add_argument("--pesanan", default="http://127.0.0.1:8002")
    ap.add_argument("--pembayaran", default="http://127.0.0.1:8003")
    ap.add_argument("--lambat", type=float, default=10.0, help="lama tunda pembayaran pada mode lambat (detik)")
    a = ap.parse_args()

    for nama, url in (("katalog", a.katalog), ("pesanan", a.pesanan), ("pembayaran", a.pembayaran)):
        try:
            http("GET", url + "/health", timeout=5)
        except Exception as e:
            print(f"Layanan {nama} tidak dapat dihubungi di {url}: {e}")
            return 2

    tgl = date.today().isoformat()
    sim = lambda mode, **kw: http("PUT", a.pembayaran + "/v1/simulasi", {"mode": mode, **kw})  # noqa: E731
    sim("berhasil")
    _, menus = http("GET", f"{a.katalog}/v1/menu?tanggal={tgl}")
    if not menus:
        print("Tidak ada menu hari ini. Jalankan Katalog dengan SEED_DEMO=true.")
        return 2
    menu_id = menus[0]["id"]

    def sisa():
        _, m = http("GET", f"{a.katalog}/v1/menu?tanggal={tgl}")
        return next(x["sisa_kuota"] for x in m if x["id"] == menu_id)

    def pesan(jumlah, kunci=None):
        mulai = time.perf_counter()
        st, j = http("POST", a.pesanan + "/v1/pesanan",
                     {"pelanggan_id": "demo", "item": [{"tanggal": tgl, "menu_id": menu_id, "jumlah": jumlah}]},
                     {"Idempotency-Key": kunci or str(uuid.uuid4())})
        return st, j, time.perf_counter() - mulai

    awal = sisa()
    print(f"Menu uji: {menu_id}, sisa kuota awal: {awal}\n")

    print("Skenario 1: pesanan sukses, lalu dibatalkan")
    st, p, _ = pesan(2)
    cek("pesanan terkonfirmasi", st == 201 and p["status"] == "TERKONFIRMASI", p)
    cek("kuota berkurang 2", sisa() == awal - 2, sisa())
    _, trx = http("GET", f"{a.pembayaran}/v1/pembayaran?pesanan_id={p['id']}")
    cek("ada satu transaksi BERHASIL", len(trx) == 1 and trx[0]["status"] == "BERHASIL", trx)
    st, b = http("POST", f"{a.pesanan}/v1/pesanan/{p['id']}/batal")
    cek("pembatalan berhasil", st == 200 and b["status"] == "DIBATALKAN", b)
    cek("kuota kembali", sisa() == awal, sisa())
    _, trx = http("GET", f"{a.pembayaran}/v1/pembayaran?pesanan_id={p['id']}")
    cek("dana dikembalikan", trx[0]["status"] == "DIKEMBALIKAN", trx)

    print("\nSkenario 2: pembayaran ditolak -> kuota dilepas (kompensasi Saga)")
    sim("gagal")
    st, p, _ = pesan(1)
    cek("pesanan GAGAL karena pembayaran ditolak", p["status"] == "GAGAL" and p["alasan_gagal"] == "PEMBAYARAN_DITOLAK", p)
    cek("kuota tidak berkurang", sisa() == awal, sisa())
    sim("berhasil")

    print("\nSkenario 3: kuota habis")
    st, p, _ = pesan(999)
    cek("pesanan GAGAL karena kuota habis", p["status"] == "GAGAL" and p["alasan_gagal"] == "KUOTA_HABIS", p)
    cek("kuota tidak berubah", sisa() == awal, sisa())

    print("\nSkenario 4: permintaan ulang dengan kunci yang sama (idempotensi)")
    kunci = str(uuid.uuid4())
    _, p1, _ = pesan(1, kunci)
    _, p2, _ = pesan(1, kunci)
    cek("id pesanan sama", p1["id"] == p2["id"], (p1["id"], p2["id"]))
    cek("kuota hanya berkurang sekali", sisa() == awal - 1, sisa())
    http("POST", f"{a.pesanan}/v1/pesanan/{p1['id']}/batal")
    cek("kuota kembali setelah dibatalkan", sisa() == awal, sisa())

    print(f"\nSkenario 5: pembayaran lambat {a.lambat:.0f} detik (timeout) lalu rekonsiliasi")
    sim("lambat", detik=a.lambat)
    mulai = time.perf_counter()
    st, p, dur = pesan(1)
    cek("pesanan GAGAL, hasil pembayaran tidak pasti", p["status"] == "GAGAL" and p["alasan_gagal"] == "PEMBAYARAN_TIDAK_PASTI",
        f"{p}; jika TERKONFIRMASI, naikkan --lambat")
    cek("kuota dilepas", sisa() == awal, sisa())
    print(f"       (permintaan memakan {dur:.1f} detik; menunggu pembayaran lambat selesai...)")
    time.sleep(max(0.0, a.lambat + 1.5 - (time.perf_counter() - mulai)))
    _, rk = http("POST", a.pesanan + "/v1/rekonsiliasi")
    cek("rekonsiliasi mengembalikan dana yang terlanjur terproses", rk["dana_dikembalikan"] >= 1, rk)

    print("\nSkenario 6: circuit breaker membuka setelah pembayaran terus bermasalah")
    cepat = None
    for i in range(4):
        st, p, dur = pesan(1)
        print(f"       pesanan {i + 1}: {p['alasan_gagal']} dalam {dur:.1f} detik")
        if p["alasan_gagal"] == "PEMBAYARAN_TIDAK_TERSEDIA":
            cepat = dur
            break
    cek("sirkuit terbuka dan permintaan gagal cepat", cepat is not None and cepat < 2.0, cepat)

    print("\nMembersihkan: menunggu pembayaran lambat selesai lalu rekonsiliasi...")
    sim("berhasil")
    time.sleep(a.lambat + 1.5)
    http("POST", a.pesanan + "/v1/rekonsiliasi")
    cek("kuota akhir sama dengan awal", sisa() == awal, sisa())

    lulus = sum(hasil_uji)
    print(f"\nRingkasan: {lulus} dari {len(hasil_uji)} pemeriksaan lulus")
    print("Catatan: sirkuit Pembayaran tetap terbuka sekitar 15 detik; tunggu sebelum memesan lagi.")
    return 0 if lulus == len(hasil_uji) else 1


if __name__ == "__main__":
    sys.exit(main())
