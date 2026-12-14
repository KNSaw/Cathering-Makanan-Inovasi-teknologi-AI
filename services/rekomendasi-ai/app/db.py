"""Basis data Rekomendasi AI: riwayat pilihan menu per pelanggan (SQLite)."""
import sqlite3

SKEMA = """
CREATE TABLE IF NOT EXISTS pilihan (
    pelanggan_id TEXT NOT NULL,
    menu_id TEXT NOT NULL,
    jumlah INTEGER NOT NULL,
    PRIMARY KEY (pelanggan_id, menu_id)
);
CREATE TABLE IF NOT EXISTS event_diproses (
    event_id TEXT PRIMARY KEY
);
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
