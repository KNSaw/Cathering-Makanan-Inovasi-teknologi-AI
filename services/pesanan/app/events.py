"""Penerbitan event. Mengirim ke Redis Stream bila REDIS_URL ada, selain itu hanya dicatat di log."""
import json
import logging
import uuid
from datetime import datetime, timezone

NAMA_STREAM = "kateringku.events"
log = logging.getLogger("pesanan")


def buat_event(tipe, data, trace_id=None):
    return {
        "event_id": str(uuid.uuid4()),
        "tipe": tipe,
        "versi": 1,
        "waktu": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "trace_id": trace_id,
        "data": data,
    }


class PenerbitLog:
    """Dipakai saat Redis tidak tersedia (mis. menjalankan layanan tanpa Docker)."""

    def terbitkan(self, tipe, data, trace_id=None):
        event = buat_event(tipe, data, trace_id)
        log.info("event (tidak dikirim, Redis tidak dikonfigurasi): " + json.dumps(event, ensure_ascii=False))
        return event


class PenerbitMemori:
    """Dipakai pada tes: menyimpan event yang diterbitkan."""

    def __init__(self):
        self.terkirim = []

    def terbitkan(self, tipe, data, trace_id=None):
        event = buat_event(tipe, data, trace_id)
        self.terkirim.append(event)
        return event


class PenerbitRedis:
    def __init__(self, url):
        import redis  # diimpor di sini agar tes tidak membutuhkan paket redis

        self.klien = redis.Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1)

    def terbitkan(self, tipe, data, trace_id=None):
        event = buat_event(tipe, data, trace_id)
        self.klien.xadd(NAMA_STREAM, {"event": json.dumps(event, ensure_ascii=False)}, maxlen=10000, approximate=True)
        return event


def buat_penerbit(redis_url):
    if not redis_url:
        return PenerbitLog()
    try:
        return PenerbitRedis(redis_url)
    except Exception:
        log.exception("gagal menyiapkan Redis, event hanya dicatat di log")
        return PenerbitLog()


def terbitkan_aman(penerbit, tipe, data, trace_id=None):
    """Kegagalan menerbitkan event tidak boleh menggagalkan proses pesanan.

    Keterbatasan: event yang gagal dikirim hilang (tidak ada outbox). Dicatat untuk Bab 6.
    """
    try:
        penerbit.terbitkan(tipe, data, trace_id)
    except Exception:
        log.exception("gagal menerbitkan event %s", tipe, extra={"trace_id": trace_id})
