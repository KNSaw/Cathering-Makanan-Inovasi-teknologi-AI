"""Basis data Notifikasi (SQLite, satu berkas milik layanan ini saja)."""
import sqlite3

SKEMA = """
CREATE TABLE IF NOT EXISTS notifikasi (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    pesanan_id TEXT,
    jenis TEXT NOT NULL,
    pesan TEXT NOT NULL,
    dikirim_pada TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notifikasi_pesanan ON notifikasi (pesanan_id);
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
