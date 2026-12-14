"""Endpoint layanan Notifikasi, mengikuti docs/api/notifikasi.yaml."""
from flask import Blueprint, current_app, jsonify, request

from .db import sambungkan
from .pemroses import proses_event

bp = Blueprint("notifikasi", __name__)


class GalatApi(Exception):
    def __init__(self, status, kode, pesan):
        super().__init__(pesan)
        self.status = status
        self.kode = kode
        self.pesan = pesan


@bp.get("/health")
def health():
    return jsonify(status="ok", layanan="notifikasi")


@bp.get("/v1/notifikasi")
def riwayat():
    pesanan_id = request.args.get("pesanan_id", "").strip()
    conn = sambungkan(current_app.config["DB_PATH"])
    try:
        sql = "SELECT id, pesanan_id, jenis, pesan, dikirim_pada FROM notifikasi"
        par = []
        if pesanan_id:
            sql += " WHERE pesanan_id = ?"
            par.append(pesanan_id)
        baris = conn.execute(sql + " ORDER BY id", par).fetchall()
    finally:
        conn.close()
    return jsonify([dict(b) for b in baris])


@bp.post("/v1/event")
def terima_event():
    """Internal: memasukkan event secara manual (untuk uji dan demo tanpa Redis)."""
    event = request.get_json(silent=True)
    if not isinstance(event, dict) or not event.get("event_id") or not event.get("tipe"):
        raise GalatApi(400, "BODY_TIDAK_VALID", "Event wajib memuat event_id dan tipe")
    baru = proses_event(current_app.config["DB_PATH"], event)
    return jsonify(diproses=baru)
