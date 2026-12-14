"""Layanan Pesanan: pesanan paket multi-hari dan orkestrator Saga."""
import json
import logging
import os
import sys
import threading
import time
import uuid

from flask import Flask, g, jsonify, request
from werkzeug.exceptions import HTTPException

from .clients import KlienKatalog, KlienPembayaran, SirkuitPemutus
from .db import sambungkan, siapkan_db
from .events import buat_penerbit
from .metrik import pasang_metrik
from .routes import GalatApi, bp
from .saga import Konteks, rekonsiliasi

NAMA_LAYANAN = "pesanan"


class FormatJson(logging.Formatter):
    def format(self, record):
        data = {
            "waktu": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "layanan": NAMA_LAYANAN,
            "pesan": record.getMessage(),
        }
        for kunci in ("trace_id", "metode", "path", "status", "durasi_ms"):
            nilai = getattr(record, kunci, None)
            if nilai is not None:
                data[kunci] = nilai
        return json.dumps(data, ensure_ascii=False)


def atur_log():
    logger = logging.getLogger(NAMA_LAYANAN)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(FormatJson())
        logger.addHandler(handler)
        logger.propagate = False
    logger.setLevel(os.environ.get("LOG_LEVEL", "INFO"))
    return logger


def buat_galat(status, kode, pesan):
    return jsonify(kode=kode, pesan=pesan, trace_id=g.get("trace_id")), status


def klien_dari_env():
    timeout = float(os.environ.get("HTTP_TIMEOUT", "2"))
    percobaan = int(os.environ.get("HTTP_PERCOBAAN", "3"))
    katalog = KlienKatalog(os.environ.get("KATALOG_URL", "http://127.0.0.1:8001"),
                           timeout=timeout, percobaan=percobaan)
    pemutus = SirkuitPemutus(int(os.environ.get("CB_AMBANG", "3")), float(os.environ.get("CB_JEDA", "15")))
    pembayaran = KlienPembayaran(os.environ.get("PEMBAYARAN_URL", "http://127.0.0.1:8003"),
                                 pemutus=pemutus, timeout=timeout, percobaan=percobaan)
    return katalog, pembayaran


def create_app(db_path=None, katalog=None, pembayaran=None, penerbit=None, recon_umur=None):
    app = Flask(__name__)
    app.json.ensure_ascii = False
    app.config["DB_PATH"] = db_path or os.environ.get("DB_PATH", "pesanan.db")
    app.config["RECON_UMUR_DETIK"] = (
        recon_umur if recon_umur is not None else float(os.environ.get("RECON_UMUR_DETIK", "300"))
    )
    log = atur_log()
    siapkan_db(app.config["DB_PATH"])
    if katalog is None or pembayaran is None:
        k_env, p_env = klien_dari_env()
        katalog, pembayaran = katalog or k_env, pembayaran or p_env
    penerbit = penerbit or buat_penerbit(os.environ.get("REDIS_URL"))
    app.config["KONTEKS"] = Konteks(katalog, pembayaran, penerbit)
    app.register_blueprint(bp)

    def metrik_sirkuit():
        pemutus = getattr(app.config["KONTEKS"].pembayaran, "pemutus", None)
        if pemutus is None:
            return []
        terbuka = 0 if pemutus.keadaan == "tertutup" else 1
        return ["# HELP kateringku_sirkuit_pembayaran_terbuka 1 bila circuit breaker ke Pembayaran tidak tertutup",
                "# TYPE kateringku_sirkuit_pembayaran_terbuka gauge",
                f'kateringku_sirkuit_pembayaran_terbuka{{layanan="pesanan"}} {terbuka}']

    pasang_metrik(app, NAMA_LAYANAN, metrik_sirkuit)

    @app.before_request
    def awal_permintaan():
        g.trace_id = request.headers.get("X-Trace-ID") or str(uuid.uuid4())
        g.mulai = time.perf_counter()

    @app.after_request
    def akhir_permintaan(respons):
        respons.headers["X-Trace-ID"] = g.get("trace_id", "")
        if request.path != "/health":
            log.info(
                "permintaan selesai",
                extra={
                    "trace_id": g.get("trace_id"),
                    "metode": request.method,
                    "path": request.path,
                    "status": respons.status_code,
                    "durasi_ms": round((time.perf_counter() - g.get("mulai", time.perf_counter())) * 1000, 1),
                },
            )
        return respons

    @app.errorhandler(GalatApi)
    def tangani_galat_api(e):
        return buat_galat(e.status, e.kode, e.pesan)

    @app.errorhandler(HTTPException)
    def tangani_http(e):
        kode = {404: "TIDAK_DITEMUKAN", 405: "METODE_TIDAK_DIIZINKAN"}.get(e.code, "PERMINTAAN_TIDAK_VALID")
        return buat_galat(e.code, kode, e.description)

    @app.errorhandler(Exception)
    def tangani_tak_terduga(e):
        log.exception("galat tak terduga", extra={"trace_id": g.get("trace_id")})
        return buat_galat(500, "GALAT_INTERNAL", "Terjadi galat pada layanan")

    return app


def mulai_rekonsiliasi_berkala(app, interval):
    log = logging.getLogger(NAMA_LAYANAN)

    def putar():
        while True:
            time.sleep(interval)
            db = sambungkan(app.config["DB_PATH"])
            try:
                hasil = rekonsiliasi(app.config["KONTEKS"], db, app.config["RECON_UMUR_DETIK"])
                if hasil["diperiksa"]:
                    log.info("rekonsiliasi berkala: " + json.dumps(hasil))
            except Exception:
                log.exception("rekonsiliasi berkala gagal")
            finally:
                db.close()

    threading.Thread(target=putar, daemon=True).start()


if __name__ == "__main__":
    aplikasi = create_app()
    interval = float(os.environ.get("REKONSILIASI_DETIK", "0"))
    if interval > 0:
        mulai_rekonsiliasi_berkala(aplikasi, interval)
    aplikasi.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8002")), threaded=True)
