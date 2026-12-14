"""Mengubah event bisnis menjadi notifikasi. Idempoten berdasarkan event_id."""
import logging
import sqlite3
from datetime import datetime, timezone

from .db import sambungkan

log = logging.getLogger("notifikasi")


def rupiah(angka):
    return "Rp" + f"{int(angka):,}".replace(",", ".")


def susun_pesan(event):
    """Mengembalikan (jenis, pesanan_id, teks) atau None bila tipe event tidak dikenal."""
    tipe, d = event.get("tipe"), event.get("data") or {}
    pid = d.get("pesanan_id")
    if tipe == "pesanan.dikonfirmasi":
        return "KONFIRMASI_PESANAN", pid, f"Pesanan {pid} dikonfirmasi. Total {rupiah(d.get('total', 0))}."
    if tipe == "pesanan.gagal":
        return "PESANAN_GAGAL", pid, f"Pesanan {pid} tidak dapat diproses: {d.get('alasan', 'tidak diketahui')}."
    if tipe == "pesanan.status_berubah":
        return "STATUS_PESANAN", pid, f"Status pesanan {pid} sekarang {d.get('status')}."
    if tipe == "pembayaran.berhasil":
        return "PEMBAYARAN_BERHASIL", pid, f"Pembayaran pesanan {pid} berhasil."
    if tipe == "pembayaran.gagal":
        return "PEMBAYARAN_GAGAL", pid, f"Pembayaran pesanan {pid} ditolak."
    if tipe == "pembayaran.dikembalikan":
        return "DANA_DIKEMBALIKAN", pid, f"Dana pesanan {pid} telah dikembalikan."
    return None


def proses_event(db_path, event):
    """Menyimpan dan 'mengirim' notifikasi (disimulasikan lewat log). True bila notifikasi baru dibuat."""
    event_id = event.get("event_id")
    hasil = susun_pesan(event)
    if not event_id or hasil is None:
        return False
    jenis, pesanan_id, teks = hasil
    conn = sambungkan(db_path)
    try:
        conn.execute(
            "INSERT INTO notifikasi (event_id, pesanan_id, jenis, pesan, dikirim_pada) VALUES (?, ?, ?, ?, ?)",
            (event_id, pesanan_id, jenis, teks, datetime.now(timezone.utc).isoformat(timespec="seconds")),
        )
    except sqlite3.IntegrityError:
        return False  # event ini sudah pernah diproses
    finally:
        conn.close()
    log.info("NOTIFIKASI TERKIRIM [%s] %s", jenis, teks, extra={"trace_id": event.get("trace_id")})
    return True
