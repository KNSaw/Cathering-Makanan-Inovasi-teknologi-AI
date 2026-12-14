"""Endpoint layanan Rekomendasi AI, mengikuti docs/api/rekomendasi-ai.yaml."""
import re
from datetime import date

from flask import Blueprint, current_app, g, jsonify, request

from .db import sambungkan
from .klien_katalog import KatalogTidakTersedia
from .model import VERSI_MODEL, beri_peringkat
from .pemroses import proses_event

bp = Blueprint("rekomendasi", __name__)
POLA_TANGGAL = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class GalatApi(Exception):
    def __init__(self, status, kode, pesan):
        super().__init__(pesan)
        self.status = status
        self.kode = kode
        self.pesan = pesan


@bp.get("/health")
def health():
    return jsonify(status="ok", layanan="rekomendasi-ai")


@bp.get("/v1/rekomendasi")
def rekomendasi():
    pelanggan_id = request.args.get("pelanggan_id", "").strip()
    if not pelanggan_id:
        raise GalatApi(400, "FIELD_TIDAK_VALID", "Parameter 'pelanggan_id' wajib diisi")
    tanggal = request.args.get("tanggal", "")
    if not POLA_TANGGAL.match(tanggal):
        raise GalatApi(400, "TANGGAL_TIDAK_VALID", "'tanggal' harus berformat YYYY-MM-DD")
    try:
        date.fromisoformat(tanggal)
    except ValueError:
        raise GalatApi(400, "TANGGAL_TIDAK_VALID", "'tanggal' bukan tanggal yang valid") from None
    try:
        limit = int(request.args.get("limit", "3"))
    except ValueError:
        limit = 0
    if not 1 <= limit <= 10:
        raise GalatApi(400, "FIELD_TIDAK_VALID", "'limit' harus bilangan 1 sampai 10")

    try:
        menu = current_app.config["KATALOG"].menu_pada(tanggal, g.trace_id)
    except KatalogTidakTersedia:
        raise GalatApi(503, "KATALOG_TIDAK_TERSEDIA", "Katalog tidak dapat dihubungi") from None

    conn = sambungkan(current_app.config["DB_PATH"])
    try:
        pribadi = {r["menu_id"]: r["jumlah"] for r in conn.execute(
            "SELECT menu_id, jumlah FROM pilihan WHERE pelanggan_id = ?", (pelanggan_id,))}
        populer = {r["menu_id"]: r["total"] for r in conn.execute(
            "SELECT menu_id, SUM(jumlah) AS total FROM pilihan GROUP BY menu_id")}
    finally:
        conn.close()
    metode, saran = beri_peringkat(menu, pribadi, populer, limit)
    return jsonify(pelanggan_id=pelanggan_id, tanggal=tanggal, metode=metode, versi_model=VERSI_MODEL, saran=saran)


@bp.post("/v1/event")
def terima_event():
    """Internal: memasukkan event secara manual (untuk uji dan demo tanpa Redis)."""
    event = request.get_json(silent=True)
    if not isinstance(event, dict) or not event.get("event_id") or not event.get("tipe"):
        raise GalatApi(400, "BODY_TIDAK_VALID", "Event wajib memuat event_id dan tipe")
    return jsonify(diproses=proses_event(current_app.config["DB_PATH"], event))
