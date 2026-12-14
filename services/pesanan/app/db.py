"""Basis data Pesanan (SQLite, satu berkas milik layanan ini saja)."""
import sqlite3

SKEMA = """
CREATE TABLE IF NOT EXISTS pesanan (
    id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    sidik TEXT NOT NULL,
    pelanggan_id TEXT NOT NULL,
    status TEXT NOT NULL,
    total INTEGER NOT NULL DEFAULT 0,
    alasan_gagal TEXT,
    transaksi_id TEXT,
    perlu_rekonsiliasi INTEGER NOT NULL DEFAULT 0,
    perlu_lepas INTEGER NOT NULL DEFAULT 0,
    dibuat_pada TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pesanan_pelanggan ON pesanan (pelanggan_id);
CREATE TABLE IF NOT EXISTS item_pesanan (
    pesanan_id TEXT NOT NULL REFERENCES pesanan(id),
    urutan INTEGER NOT NULL,
    tanggal TEXT NOT NULL,
    menu_id TEXT NOT NULL,
    jumlah INTEGER NOT NULL,
    harga_satuan INTEGER NOT NULL,
    PRIMARY KEY (pesanan_id, urutan)
);
"""


def sambungkan(path):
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
