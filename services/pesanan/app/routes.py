"""Endpoint layanan Pesanan, mengikuti docs/api/pesanan.yaml."""
import json
import re
import sqlite3
import uuid
from datetime import date

from flask import Blueprint, current_app, g, jsonify, request

from .clients import (
    KatalogTidakTersedia,
    PembayaranDitolak,
    PembayaranTidakTersedia,
)
from .db import sambungkan
from .saga import (
    URUTAN_PENGANTARAN,
    ambil_pesanan,
    jalankan_saga,
    rekonsiliasi,
    sekarang,
)

bp = Blueprint("pesanan", __name__)
POLA_TANGGAL = re.compile(r"^\d{4}-\d{2}-\d{2}$")
STATUS_VALID = ["MENUNGGU", "KUOTA_DIRESERVASI", "TERKONFIRMASI", "DIKEMAS",
                "DIANTAR", "DITERIMA", "GAGAL", "DIBATALKAN"]
MAKS_ITEM = 62


class GalatApi(Exception):
    def __init__(self, status, kode, pesan):
        super().__init__(pesan)
        self.status = status
        self.kode = kode
        self.pesan = pesan


def get_db():
    if "db" not in g:
        g.db = sambungkan(current_app.config["DB_PATH"])
    return g.db


@bp.teardown_app_request
def tutup_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def konteks():
    return current_app.config["KONTEKS"]


def ambil_body():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise GalatApi(400, "BODY_TIDAK_VALID", "Isi permintaan harus berupa objek JSON")
    return body


def teks_wajib(body, kunci):
    nilai = body.get(kunci)
    if not isinstance(nilai, str) or not nilai.strip():
        raise GalatApi(400, "FIELD_TIDAK_VALID", f"Field '{kunci}' wajib berupa teks tidak kosong")
    return nilai.strip()


def baca_item(body):
    item = body.get("item")
    if not isinstance(item, list) or not item or len(item) > MAKS_ITEM:
        raise GalatApi(400, "FIELD_TIDAK_VALID", f"Field 'item' wajib berupa daftar 1 sampai {MAKS_ITEM} entri")
    hasil = []
    for e in item:
        if not isinstance(e, dict):
            raise GalatApi(400, "FIELD_TIDAK_VALID", "Setiap item harus berupa objek")
        tanggal = e.get("tanggal")
        if not isinstance(tanggal, str) or not POLA_TANGGAL.match(tanggal):
            raise GalatApi(400, "TANGGAL_TIDAK_VALID", "'tanggal' harus berformat YYYY-MM-DD")
        try:
            date.fromisoformat(tanggal)
        except ValueError:
            raise GalatApi(400, "TANGGAL_TIDAK_VALID", "'tanggal' bukan tanggal yang valid") from None
        jumlah = e.get("jumlah")
        if isinstance(jumlah, bool) or not isinstance(jumlah, int) or jumlah < 1:
            raise GalatApi(400, "FIELD_TIDAK_VALID", "'jumlah' wajib bilangan bulat >= 1")
        hasil.append({"tanggal": tanggal, "menu_id": teks_wajib(e, "menu_id"), "jumlah": jumlah})
    return hasil


@bp.get("/health")
def health():
    return jsonify(status="ok", layanan="pesanan")


@bp.post("/v1/pesanan")
def buat_pesanan():
    kunci = request.headers.get("Idempotency-Key", "").strip()
    if not kunci:
        raise GalatApi(400, "IDEMPOTENCY_KEY_WAJIB", "Header Idempotency-Key wajib diisi")
    body = ambil_body()
    pelanggan_id = teks_wajib(body, "pelanggan_id")
    item = baca_item(body)
    sidik = json.dumps({"p": pelanggan_id, "i": item}, sort_keys=True)
    db = get_db()
    k = konteks()

    def ulang(baris):
        if baris["sidik"] != sidik:
            raise GalatApi(409, "IDEMPOTENCY_KEY_BERBEDA", "Idempotency-Key ini sudah dipakai untuk permintaan lain")
        return jsonify(ambil_pesanan(db, baris["id"])), 201

    lama = db.execute("SELECT id, sidik FROM pesanan WHERE idempotency_key = ?", (kunci,)).fetchone()
    if lama:
        return ulang(lama)

    # Harga diambil dari Katalog saat pemesanan (disimpan sebagai harga_satuan).
    harga, tidak_terjadwal = {}, []
    try:
        for tanggal in sorted({i["tanggal"] for i in item}):
            for m in k.katalog.menu_pada(tanggal, g.trace_id):
                harga[(tanggal, m["id"])] = m["harga"]
    except KatalogTidakTersedia:
        raise GalatApi(503, "KATALOG_TIDAK_TERSEDIA", "Katalog tidak dapat dihubungi, coba lagi nanti") from None
    for i in item:
        if (i["tanggal"], i["menu_id"]) not in harga:
            tidak_terjadwal.append(i)
    total = 0 if tidak_terjadwal else sum(harga[(i["tanggal"], i["menu_id"])] * i["jumlah"] for i in item)

    psn_id = "psn-" + uuid.uuid4().hex[:12]
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "INSERT INTO pesanan (id, idempotency_key, sidik, pelanggan_id, status, total, dibuat_pada) "
            "VALUES (?, ?, ?, ?, 'MENUNGGU', ?, ?)",
            (psn_id, kunci, sidik, pelanggan_id, total, sekarang()),
        )
        for urutan, i in enumerate(item):
            db.execute(
                "INSERT INTO item_pesanan (pesanan_id, urutan, tanggal, menu_id, jumlah, harga_satuan) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (psn_id, urutan, i["tanggal"], i["menu_id"], i["jumlah"],
                 harga.get((i["tanggal"], i["menu_id"]), 0)),
            )
        db.execute("COMMIT")
    except sqlite3.IntegrityError:
        db.execute("ROLLBACK")
        lama = db.execute("SELECT id, sidik FROM pesanan WHERE idempotency_key = ?", (kunci,)).fetchone()
        if lama:
            return ulang(lama)
        raise
    except BaseException:
        db.execute("ROLLBACK")
        raise

    if tidak_terjadwal:
        db.execute("UPDATE pesanan SET status = 'GAGAL', alasan_gagal = 'MENU_TIDAK_TERJADWAL' WHERE id = ?", (psn_id,))
        k.terbit("pesanan.gagal", {"pesanan_id": psn_id, "alasan": "MENU_TIDAK_TERJADWAL"}, g.trace_id)
    else:
        jalankan_saga(k, db, psn_id, g.trace_id)
    return jsonify(ambil_pesanan(db, psn_id)), 201


@bp.get("/v1/pesanan")
def daftar_pesanan():
    pelanggan_id = request.args.get("pelanggan_id", "").strip()
    if not pelanggan_id:
        raise GalatApi(400, "FIELD_TIDAK_VALID", "Parameter 'pelanggan_id' wajib diisi")
    status = request.args.get("status")
    if status is not None and status not in STATUS_VALID:
        raise GalatApi(400, "FIELD_TIDAK_VALID", "Parameter 'status' tidak dikenal")
    db = get_db()
    sql, par = "SELECT id FROM pesanan WHERE pelanggan_id = ?", [pelanggan_id]
    if status:
        sql += " AND status = ?"
        par.append(status)
    ids = db.execute(sql + " ORDER BY dibuat_pada DESC, id", par).fetchall()
    return jsonify([ambil_pesanan(db, r["id"]) for r in ids])


@bp.get("/v1/pesanan/<psn_id>")
def detail_pesanan(psn_id):
    psn = ambil_pesanan(get_db(), psn_id)
    if psn is None:
        raise GalatApi(404, "PESANAN_TIDAK_DITEMUKAN", f"Pesanan '{psn_id}' tidak ditemukan")
    return jsonify(psn)


@bp.post("/v1/pesanan/<psn_id>/batal")
def batalkan_pesanan(psn_id):
    db, k = get_db(), konteks()
    psn = ambil_pesanan(db, psn_id)
    if psn is None:
        raise GalatApi(404, "PESANAN_TIDAK_DITEMUKAN", f"Pesanan '{psn_id}' tidak ditemukan")
    if psn["status"] == "DIBATALKAN":
        return jsonify(psn)
    if psn["status"] != "TERKONFIRMASI":
        raise GalatApi(409, "TIDAK_DAPAT_DIBATALKAN",
                       f"Pesanan berstatus {psn['status']} dan tidak dapat dibatalkan")
    trx = db.execute("SELECT transaksi_id FROM pesanan WHERE id = ?", (psn_id,)).fetchone()["transaksi_id"]
    try:
        k.katalog.pelepasan(psn_id, g.trace_id)
        if trx:
            k.pembayaran.pengembalian(trx, g.trace_id)
    except (KatalogTidakTersedia, PembayaranTidakTersedia):
        raise GalatApi(503, "LAYANAN_TIDAK_TERSEDIA",
                       "Pembatalan belum dapat diselesaikan, status pesanan tidak berubah; coba lagi") from None
    except PembayaranDitolak:
        raise GalatApi(409, "PENGEMBALIAN_DITOLAK", "Pengembalian dana ditolak oleh layanan pembayaran") from None
    db.execute("UPDATE pesanan SET status = 'DIBATALKAN' WHERE id = ?", (psn_id,))
    k.terbit("pesanan.status_berubah", {"pesanan_id": psn_id, "status": "DIBATALKAN"}, g.trace_id)
    return jsonify(ambil_pesanan(db, psn_id))


@bp.patch("/v1/pesanan/<psn_id>/status")
def ubah_status(psn_id):
    body = ambil_body()
    baru = body.get("status")
    if baru not in URUTAN_PENGANTARAN[1:]:
        raise GalatApi(400, "FIELD_TIDAK_VALID", "'status' harus DIKEMAS, DIANTAR, atau DITERIMA")
    db = get_db()
    psn = ambil_pesanan(db, psn_id)
    if psn is None:
        raise GalatApi(404, "PESANAN_TIDAK_DITEMUKAN", f"Pesanan '{psn_id}' tidak ditemukan")
    if psn["status"] not in URUTAN_PENGANTARAN or \
            URUTAN_PENGANTARAN.index(baru) != URUTAN_PENGANTARAN.index(psn["status"]) + 1:
        raise GalatApi(409, "TRANSISI_TIDAK_VALID", f"Tidak dapat berpindah dari {psn['status']} ke {baru}")
    db.execute("UPDATE pesanan SET status = ? WHERE id = ?", (baru, psn_id))
    konteks().terbit("pesanan.status_berubah", {"pesanan_id": psn_id, "status": baru}, g.trace_id)
    return jsonify(ambil_pesanan(db, psn_id))


@bp.post("/v1/rekonsiliasi")
def jalankan_rekonsiliasi():
    """Internal: menyelesaikan kompensasi tertunda dan memeriksa pembayaran yang tidak pasti."""
    umur = current_app.config["RECON_UMUR_DETIK"]
    return jsonify(rekonsiliasi(konteks(), get_db(), umur, g.trace_id))
