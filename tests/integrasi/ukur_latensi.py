#!/usr/bin/env python3
"""Mengukur latensi endpoint Gateway di bawah beban ringan (data nyata untuk laporan).

Contoh:  python tests/integrasi/ukur_latensi.py --jumlah 200 --paralel 5
Hasil (p50, p95, p99, maks, jumlah galat) dicetak sebagai teks yang bisa disalin ke laporan.
Hanya memakai pustaka standar Python.
"""
import argparse
import json
import math
import os
import pathlib
import sys
import threading
import time
import urllib.error
import urllib.request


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


def minta(metode, url, body=None, token=None, timeout=30):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=metode, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, None


def persentil(urut, p):
    if not urut:
        return float("nan")
    return urut[max(0, math.ceil(p / 100 * len(urut)) - 1)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gateway", default="http://127.0.0.1:8000")
    ap.add_argument("--endpoint", default="/v1/beranda")
    ap.add_argument("--jumlah", type=int, default=100, help="total permintaan")
    ap.add_argument("--paralel", type=int, default=5, help="jumlah permintaan serentak")
    ap.add_argument("--pengguna", default=None, help="bawaan: pelanggan pertama pada PENGGUNA (.env)")
    ap.add_argument("--sandi", default=None)
    a = ap.parse_args()
    if a.pengguna is None or a.sandi is None:
        pelanggan, _ = baca_pengguna_env()
        if not pelanggan:
            print("Isi PENGGUNA lewat variabel lingkungan atau berkas .env, atau beri --pengguna dan --sandi.")
            return 2
        a.pengguna, a.sandi = pelanggan[0]

    st, j = minta("POST", a.gateway + "/v1/auth/login", {"username": a.pengguna, "password": a.sandi})
    if st != 200:
        print(f"Login gagal (status {st}). Pastikan Gateway berjalan dan akun benar.")
        return 2
    token = j["access_token"]
    for _ in range(3):  # pemanasan, tidak dihitung
        minta("GET", a.gateway + a.endpoint, token=token)

    sisa = [a.jumlah]
    kunci = threading.Lock()
    durasi, galat = [], []

    def pekerja():
        while True:
            with kunci:
                if sisa[0] <= 0:
                    return
                sisa[0] -= 1
            mulai = time.perf_counter()
            try:
                status, _ = minta("GET", a.gateway + a.endpoint, token=token)
            except Exception as e:
                status = f"galat:{type(e).__name__}"
            selesai = (time.perf_counter() - mulai) * 1000
            with kunci:
                (durasi if status == 200 else galat).append(selesai if status == 200 else status)

    mulai = time.perf_counter()
    utas = [threading.Thread(target=pekerja) for _ in range(a.paralel)]
    for u in utas:
        u.start()
    for u in utas:
        u.join()
    total = time.perf_counter() - mulai

    d = sorted(durasi)
    print(f"Endpoint        : GET {a.endpoint}")
    print(f"Permintaan      : {a.jumlah} (paralel {a.paralel}), selesai dalam {total:.1f} detik")
    print(f"Sukses / galat  : {len(d)} / {len(galat)}")
    if d:
        print(f"Throughput      : {len(d) / total:.1f} permintaan/detik")
        print(f"Latensi (ms)    : p50={persentil(d, 50):.1f}  p95={persentil(d, 95):.1f}  "
              f"p99={persentil(d, 99):.1f}  maks={d[-1]:.1f}  rata-rata={sum(d) / len(d):.1f}")
    if galat:
        print(f"Contoh galat    : {galat[:3]}")
    return 0 if not galat else 1


if __name__ == "__main__":
    sys.exit(main())
