"""Basis data Pembayaran (SQLite, satu berkas milik layanan ini saja)."""
import sqlite3

SKEMA = """
CREATE TABLE IF NOT EXISTS transaksi (
    id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    pesanan_id TEXT NOT NULL,
    jumlah INTEGER NOT NULL CHECK (jumlah > 0),
    metode TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('BERHASIL', 'GAGAL', 'DIKEMBALIKAN')),
    dibuat_pada TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_transaksi_pesanan ON transaksi (pesanan_id);
"""


def sambungkan(path):
    conn = sqlite3.connect(path, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def siapkan_db(path):
    conn = sambungkan(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SKEMA)
    finally:
        conn.close()
