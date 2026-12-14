"""Memperbarui riwayat pilihan dari event pesanan.dikonfirmasi. Idempoten berdasarkan event_id."""
import sqlite3

from .db import sambungkan


def proses_event(db_path, event):
    if event.get("tipe") != "pesanan.dikonfirmasi" or not event.get("event_id"):
        return False
    data = event.get("data") or {}
    pelanggan = data.get("pelanggan_id")
    item = data.get("item")
    if not pelanggan or not isinstance(item, list):
        return False
    conn = sambungkan(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("INSERT INTO event_diproses (event_id) VALUES (?)", (event["event_id"],))
        except sqlite3.IntegrityError:
            conn.execute("ROLLBACK")
            return False
        for i in item:
            menu_id, jumlah = i.get("menu_id"), i.get("jumlah")
            if not menu_id or not isinstance(jumlah, int) or jumlah < 1:
                continue
            conn.execute(
                "INSERT INTO pilihan (pelanggan_id, menu_id, jumlah) VALUES (?, ?, ?) "
                "ON CONFLICT (pelanggan_id, menu_id) DO UPDATE SET jumlah = jumlah + excluded.jumlah",
                (pelanggan, menu_id, jumlah),
            )
        conn.execute("COMMIT")
        return True
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
