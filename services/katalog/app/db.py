"""Akses basis data Katalog (SQLite, satu berkas milik layanan ini saja)."""
import json
import sqlite3
from datetime import date, timedelta

SKEMA = """
CREATE TABLE IF NOT EXISTS menu (
    id TEXT PRIMARY KEY,
    nama TEXT NOT NULL,
    deskripsi TEXT NOT NULL DEFAULT '',
    harga INTEGER NOT NULL CHECK (harga >= 0),
    kategori TEXT NOT NULL DEFAULT '',
    alergen TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS jadwal (
    tanggal TEXT NOT NULL,
    menu_id TEXT NOT NULL REFERENCES menu(id),
    kuota INTEGER NOT NULL CHECK (kuota >= 0),
    terpakai INTEGER NOT NULL DEFAULT 0 CHECK (terpakai >= 0),
    PRIMARY KEY (tanggal, menu_id)
);
CREATE TABLE IF NOT EXISTS reservasi (
    pesanan_id TEXT NOT NULL,
    tanggal TEXT NOT NULL,
    menu_id TEXT NOT NULL,
    jumlah INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('DIRESERVASI', 'DILEPAS')),
    PRIMARY KEY (pesanan_id, tanggal, menu_id)
);
"""

MENU_DEMO = [
    ("Ayam Bakar Madu", "Ayam bakar bumbu madu, nasi, dan lalapan", 25000, "utama", []),
    ("Pepes Ikan", "Pepes ikan kembung, nasi, dan sambal", 24000, "utama", ["ikan"]),
    ("Gado-gado", "Sayuran rebus dengan bumbu kacang dan lontong", 20000, "utama", ["kacang"]),
    ("Soto Ayam", "Soto ayam kuah bening dengan nasi", 22000, "utama", []),
    ("Nasi Telur Balado", "Nasi, telur balado, dan sayur", 19000, "utama", ["telur"]),
    ("Tahu Tempe Orek", "Tahu dan tempe orek manis, nasi, dan sayur", 18000, "vegetarian", ["kedelai"]),
    ("Sayur Lodeh", "Sayur lodeh santan, tempe, dan nasi", 18000, "vegetarian", ["kedelai"]),
]


def sambungkan(path):
    """Membuka koneksi baru. Transaksi diatur manual (isolation_level=None)."""
    conn = sqlite3.connect(path, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def siapkan_db(path):
    conn = sambungkan(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SKEMA)
    finally:
        conn.close()


def buat_slug(nama):
    huruf = "".join(c.lower() if c.isalnum() else "-" for c in nama)
    return "-".join(bagian for bagian in huruf.split("-") if bagian)


def isi_data_demo(path, hari=7, kuota=50):
    """Mengisi contoh menu dan jadwal bila basis data masih kosong."""
    conn = sambungkan(path)
    try:
        if conn.execute("SELECT COUNT(*) FROM menu").fetchone()[0] > 0:
            return False
        ids = []
        for nama, deskripsi, harga, kategori, alergen in MENU_DEMO:
            menu_id = "menu-" + buat_slug(nama)
            ids.append(menu_id)
            conn.execute(
                "INSERT INTO menu (id, nama, deskripsi, harga, kategori, alergen) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (menu_id, nama, deskripsi, harga, kategori, json.dumps(alergen)),
            )
        hari_ini = date.today()
        for i in range(hari):
            tanggal = (hari_ini + timedelta(days=i)).isoformat()
            for j in range(3):
                menu_id = ids[(i * 3 + j) % len(ids)]
                conn.execute(
                    "INSERT OR IGNORE INTO jadwal (tanggal, menu_id, kuota) VALUES (?, ?, ?)",
                    (tanggal, menu_id, kuota),
                )
        return True
    finally:
        conn.close()
