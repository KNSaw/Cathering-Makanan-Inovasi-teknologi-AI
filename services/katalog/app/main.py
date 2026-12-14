"""Layanan Katalog: menu, jadwal menu per tanggal, dan kuota porsi harian."""
import json
import logging
import os
import sys
import time
import uuid

from flask import Flask, g, jsonify, request
from werkzeug.exceptions import HTTPException

from .db import isi_data_demo, siapkan_db
from .metrik import pasang_metrik
from .routes import GalatApi, bp

NAMA_LAYANAN = "katalog"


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


def create_app(db_path=None, seed_demo=None):
    app = Flask(__name__)
    app.json.ensure_ascii = False
    app.config["DB_PATH"] = db_path or os.environ.get("DB_PATH", "katalog.db")
    log = atur_log()

    siapkan_db(app.config["DB_PATH"])
    if seed_demo is None:
        seed_demo = os.environ.get("SEED_DEMO", "").lower() in ("1", "true", "yes")
    if seed_demo and isi_data_demo(app.config["DB_PATH"]):
        log.info("data demo dimasukkan")

    app.register_blueprint(bp)
    pasang_metrik(app, NAMA_LAYANAN)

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


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8001"))
    create_app().run(host="0.0.0.0", port=port, threaded=True)
