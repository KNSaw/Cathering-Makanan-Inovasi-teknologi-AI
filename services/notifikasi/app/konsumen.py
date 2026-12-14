"""Konsumen Redis Stream: membaca event, memanggil penangan, lalu mengonfirmasi (XACK)."""
import json
import logging
import time

NAMA_STREAM = "kateringku.events"


def proses_pesan(klien, stream, grup, msg_id, fields, penangan, log):
    """Mengembalikan True bila pesan boleh dikonfirmasi (berhasil atau rusak permanen)."""
    try:
        event = json.loads(fields["event"])
    except (KeyError, TypeError, ValueError):
        log.warning("pesan event rusak diabaikan: %s", msg_id)
        klien.xack(stream, grup, msg_id)
        return True
    try:
        penangan(event)
    except Exception:
        log.exception("penangan event gagal, akan dicoba lagi: %s", msg_id)
        return False
    klien.xack(stream, grup, msg_id)
    return True


def satu_putaran(klien, grup, nama, penangan, log, stream=NAMA_STREAM, blok_ms=2000, id_baca=">"):
    """Membaca satu batch. id_baca '0' membaca pesan tertunda, '>' membaca pesan baru."""
    hasil = klien.xreadgroup(grup, nama, {stream: id_baca}, count=10, block=blok_ms)
    jumlah = 0
    for _, pesan in hasil or []:
        for msg_id, fields in pesan:
            proses_pesan(klien, stream, grup, msg_id, fields, penangan, log)
            jumlah += 1
    return jumlah


def jalankan_konsumen(redis_url, grup, nama, penangan, berhenti, nama_log, stream=NAMA_STREAM, jeda_ulang=2.0):
    """Loop utama (dijalankan di thread). Tahan terhadap Redis yang belum atau sedang mati."""
    import redis

    log = logging.getLogger(nama_log)
    while not berhenti.is_set():
        try:
            klien = redis.Redis.from_url(redis_url, decode_responses=True, socket_timeout=10)
            try:
                klien.xgroup_create(stream, grup, id="0", mkstream=True)
            except redis.ResponseError as e:
                if "BUSYGROUP" not in str(e):
                    raise
            log.info("konsumen tersambung ke Redis, grup=%s", grup)
            satu_putaran(klien, grup, nama, penangan, log, stream, blok_ms=1, id_baca="0")  # pesan tertunda
            while not berhenti.is_set():
                satu_putaran(klien, grup, nama, penangan, log, stream)
        except Exception as e:
            log.warning("konsumen terputus (%s); mencoba lagi dalam %.0f detik", e, jeda_ulang)
            time.sleep(jeda_ulang)
