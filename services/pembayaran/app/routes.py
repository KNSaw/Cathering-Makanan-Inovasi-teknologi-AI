"""Endpoint layanan Pembayaran, mengikuti docs/api/pembayaran.yaml."""
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from flask import Blueprint, current_app, g, jsonify, request

from .db import sambungkan
from .events import terbitkan_aman

bp = Blueprint("pembayaran", __name__)
METODE = ("transfer", "dompet_digital", "kartu")
MODE_SIMULASI = ("berhasil", "gagal", "lambat")


class GalatApi(Exception):
    def __init__(self, status, kode, pesan, tambahan=None):
        super().__init__(pesan)
        self.status = status
        self.kode = kode
        self.pesan = pesan
        self.tambahan = tambahan or {}


def get_db():
    if "db" not in g:
        g.db = sambungkan(current_app.config["DB_PATH"])
    return g.db


@bp.teardown_app_request
def tutup_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


@contextmanager
def transaksi(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise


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


def transaksi_ke_json(baris):
    return {
        "id": baris["id"],
        "pesanan_id": baris["pesanan_id"],
        "jumlah": baris["jumlah"],
        "status": baris["status"],
        "dibuat_pada": baris["dibuat_pada"],
    }


def terbit(tipe, data):
    terbitkan_aman(current_app.config["PENERBIT"], tipe, data, g.get("trace_id"))


def balasan_transaksi(baris):
    """BERHASIL atau DIKEMBALIKAN -> 201. GAGAL -> 402 dengan format galat."""
    if baris["status"] == "GAGAL":
        raise GalatApi(
            402, "PEMBAYARAN_DITOLAK", "Pembayaran ditolak", {"transaksi_id": baris["id"]}
        )
    return jsonify(transaksi_ke_json(baris)), 201


@bp.get("/health")
def health():
    return jsonify(status="ok", layanan="pembayaran")


@bp.post("/v1/pembayaran")
def bayar():
    kunci = request.headers.get("Idempotency-Key", "").strip()
    if not kunci:
        raise GalatApi(400, "IDEMPOTENCY_KEY_WAJIB", "Header Idempotency-Key wajib diisi")
    body = ambil_body()
    pesanan_id = teks_wajib(body, "pesanan_id")
    jumlah = body.get("jumlah")
    if isinstance(jumlah, bool) or not isinstance(jumlah, int) or jumlah < 1:
        raise GalatApi(400, "FIELD_TIDAK_VALID", "Field 'jumlah' wajib bilangan bulat >= 1")
    metode = body.get("metode", "transfer")
    if metode not in METODE:
        raise GalatApi(400, "FIELD_TIDAK_VALID", f"'metode' harus salah satu dari {', '.join(METODE)}")

    db = get_db()

    def cek_ulang(lama):
        if lama["pesanan_id"] != pesanan_id or lama["jumlah"] != jumlah:
            raise GalatApi(
                409, "IDEMPOTENCY_KEY_BERBEDA",
                "Idempotency-Key ini sudah dipakai untuk permintaan lain",
            )
        return balasan_transaksi(lama)

    lama = db.execute("SELECT * FROM transaksi WHERE idempotency_key = ?", (kunci,)).fetchone()
    if lama is not None:
        return cek_ulang(lama)

    sim = current_app.config["SIMULASI"]
    if sim["mode"] == "lambat":
        time.sleep(sim["detik"])  # di luar transaksi agar tidak menahan penulisan lain
    status = "GAGAL" if sim["mode"] == "gagal" else "BERHASIL"

    with transaksi(db):
        lama = db.execute("SELECT * FROM transaksi WHERE idempotency_key = ?", (kunci,)).fetchone()
        baru = lama is None
        if baru:
            trx_id = "trx-" + uuid.uuid4().hex[:12]
            db.execute(
                "INSERT INTO transaksi (id, idempotency_key, pesanan_id, jumlah, metode, status, dibuat_pada) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (trx_id, kunci, pesanan_id, jumlah, metode, status,
                 datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )
            lama = db.execute("SELECT * FROM transaksi WHERE id = ?", (trx_id,)).fetchone()
    if not baru:
        return cek_ulang(lama)

    if status == "BERHASIL":
        terbit("pembayaran.berhasil",
               {"pesanan_id": pesanan_id, "transaksi_id": lama["id"], "jumlah": jumlah})
    else:
        terbit("pembayaran.gagal",
               {"pesanan_id": pesanan_id, "transaksi_id": lama["id"], "alasan": "ditolak (simulasi)"})
    return balasan_transaksi(lama)


@bp.get("/v1/pembayaran")
def daftar_by_pesanan():
    """Dipakai Pesanan untuk rekonsiliasi saat hasil pembayaran tidak diketahui (timeout)."""
    pesanan_id = request.args.get("pesanan_id", "").strip()
    if not pesanan_id:
        raise GalatApi(400, "FIELD_TIDAK_VALID", "Parameter 'pesanan_id' wajib diisi")
    baris = get_db().execute(
        "SELECT * FROM transaksi WHERE pesanan_id = ? ORDER BY dibuat_pada, id", (pesanan_id,)
    ).fetchall()
    return jsonify([transaksi_ke_json(b) for b in baris])


@bp.get("/v1/pembayaran/<trx_id>")
def detail_transaksi(trx_id):
    baris = get_db().execute("SELECT * FROM transaksi WHERE id = ?", (trx_id,)).fetchone()
    if baris is None:
        raise GalatApi(404, "TRANSAKSI_TIDAK_DITEMUKAN", f"Transaksi '{trx_id}' tidak ditemukan")
    return jsonify(transaksi_ke_json(baris))


@bp.post("/v1/pembayaran/<trx_id>/pengembalian")
def kembalikan_dana(trx_id):
    db = get_db()
    with transaksi(db):
        baris = db.execute("SELECT * FROM transaksi WHERE id = ?", (trx_id,)).fetchone()
        if baris is None:
            raise GalatApi(404, "TRANSAKSI_TIDAK_DITEMUKAN", f"Transaksi '{trx_id}' tidak ditemukan")
        if baris["status"] == "GAGAL":
            raise GalatApi(409, "TIDAK_DAPAT_DIKEMBALIKAN", "Transaksi gagal tidak dapat dikembalikan")
        berubah = baris["status"] == "BERHASIL"
        if berubah:
            db.execute("UPDATE transaksi SET status = 'DIKEMBALIKAN' WHERE id = ?", (trx_id,))
        baris = db.execute("SELECT * FROM transaksi WHERE id = ?", (trx_id,)).fetchone()
    if berubah:
        terbit("pembayaran.dikembalikan",
               {"pesanan_id": baris["pesanan_id"], "transaksi_id": trx_id})
    return jsonify(transaksi_ke_json(baris))


@bp.get("/v1/simulasi")
def lihat_simulasi():
    return jsonify(current_app.config["SIMULASI"])


@bp.put("/v1/simulasi")
def atur_simulasi():
    """Mengatur perilaku pembayaran simulasi (untuk demo): berhasil, gagal, atau lambat."""
    body = ambil_body()
    mode = body.get("mode")
    if mode not in MODE_SIMULASI:
        raise GalatApi(400, "FIELD_TIDAK_VALID", f"'mode' harus salah satu dari {', '.join(MODE_SIMULASI)}")
    sim = dict(current_app.config["SIMULASI"])
    sim["mode"] = mode
    if "detik" in body:
        detik = body["detik"]
        if isinstance(detik, bool) or not isinstance(detik, (int, float)) or not 0 <= detik <= 30:
            raise GalatApi(400, "FIELD_TIDAK_VALID", "'detik' harus angka 0 sampai 30")
        sim["detik"] = float(detik)
    current_app.config["SIMULASI"] = sim
    return jsonify(sim)
