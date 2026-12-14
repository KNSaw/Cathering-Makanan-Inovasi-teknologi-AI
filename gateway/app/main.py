"""API Gateway (BFF): pintu masuk tunggal, autentikasi token, dan endpoint komposit."""
import json
import logging
import os
import sys
import time
import uuid

from flask import Flask, g, jsonify, request
from werkzeug.exceptions import HTTPException

from .hulu import HuluHttp
from .metrik import pasang_metrik
from .routes import GalatApi, bp

NAMA_LAYANAN = "gateway"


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


def baca_pengguna(teks):
    """Format 'nama:sandi:peran,nama2:sandi2:peran2'. Hanya untuk demo, bukan untuk produksi."""
    hasil = {}
    for entri in teks.split(","):
        bagian = entri.strip().split(":")
        if len(bagian) == 3 and all(bagian):
            hasil[bagian[0]] = (bagian[1], bagian[2])
    return hasil


def create_app(hulu=None, rahasia=None, pengguna=None):
    app = Flask(__name__)
    app.json.ensure_ascii = False
    log = atur_log()
    app.config["RAHASIA"] = rahasia or os.environ.get("JWT_SECRET", "")
    if not app.config["RAHASIA"]:
        raise RuntimeError("JWT_SECRET wajib diisi lewat variabel lingkungan (lihat .env.example)")
    app.config["PENGGUNA"] = pengguna or baca_pengguna(os.environ.get("PENGGUNA", ""))
    if not app.config["PENGGUNA"]:
        raise RuntimeError("PENGGUNA wajib diisi dengan format nama:sandi:peran,... (lihat .env.example)")
    app.config["TOKEN_BERLAKU_DETIK"] = int(os.environ.get("TOKEN_BERLAKU_DETIK", "3600"))
    app.config["HARI_BERANDA"] = int(os.environ.get("HARI_BERANDA", "7"))
    app.config["HULU"] = hulu or HuluHttp(
        {
            "katalog": os.environ.get("KATALOG_URL", "http://127.0.0.1:8001"),
            "pesanan": os.environ.get("PESANAN_URL", "http://127.0.0.1:8002"),
            "rekomendasi": os.environ.get("REKOMENDASI_URL", "http://127.0.0.1:8005"),
        },
        timeout=float(os.environ.get("HTTP_TIMEOUT", "2")),
    )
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
    create_app().run(host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), threaded=True)
