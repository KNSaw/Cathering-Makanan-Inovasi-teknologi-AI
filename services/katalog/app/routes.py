"""Endpoint layanan Katalog, mengikuti docs/api/katalog.yaml."""
import json
import re
from contextlib import contextmanager
from datetime import date

from flask import Blueprint, current_app, g, jsonify, request

from .db import buat_slug, sambungkan

bp = Blueprint("katalog", __name__)
POLA_TANGGAL = re.compile(r"^\d{4}-\d{2}-\d{2}$")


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


@contextmanager
def transaksi(db):
    """Transaksi tulis atomik. Galat apa pun membatalkan seluruh perubahan."""
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise


# ---------- validasi masukan ----------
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


def bilangan(body, kunci, minimum):
    nilai = body.get(kunci)
    if isinstance(nilai, bool) or not isinstance(nilai, int) or nilai < minimum:
        raise GalatApi(400, "FIELD_TIDAK_VALID", f"Field '{kunci}' wajib bilangan bulat >= {minimum}")
    return nilai


def tanggal_valid(nilai, kunci="tanggal"):
    if not isinstance(nilai, str) or not POLA_TANGGAL.match(nilai):
        raise GalatApi(400, "TANGGAL_TIDAK_VALID", f"'{kunci}' harus berformat YYYY-MM-DD")
    try:
        date.fromisoformat(nilai)
    except ValueError:
        raise GalatApi(400, "TANGGAL_TIDAK_VALID", f"'{kunci}' bukan tanggal yang valid") from None
    return nilai


def baca_item(body):
    item = body.get("item")
    if not isinstance(item, list) or not item:
        raise GalatApi(400, "FIELD_TIDAK_VALID", "Field 'item' wajib berupa daftar tidak kosong")
    hasil = []
    for entri in item:
        if not isinstance(entri, dict):
            raise GalatApi(400, "FIELD_TIDAK_VALID", "Setiap item harus berupa objek")
        hasil.append(
            {
                "tanggal": tanggal_valid(entri.get("tanggal")),
                "menu_id": teks_wajib(entri, "menu_id"),
                "jumlah": bilangan(entri, "jumlah", 1),
            }
        )
    return hasil


def menu_ke_json(baris):
    return {
        "id": baris["id"],
        "nama": baris["nama"],
        "deskripsi": baris["deskripsi"],
        "harga": baris["harga"],
        "kategori": baris["kategori"],
        "alergen": json.loads(baris["alergen"]),
    }


# ---------- endpoint ----------
@bp.get("/health")
def health():
    return jsonify(status="ok", layanan="katalog")


@bp.get("/v1/menu")
def daftar_menu():
    tanggal = tanggal_valid(request.args.get("tanggal"))
    baris = get_db().execute(
        "SELECT m.*, j.kuota - j.terpakai AS sisa_kuota FROM jadwal j "
        "JOIN menu m ON m.id = j.menu_id WHERE j.tanggal = ? ORDER BY m.nama",
        (tanggal,),
    ).fetchall()
    hasil = []
    for b in baris:
        entri = menu_ke_json(b)
        entri["tanggal"] = tanggal
        entri["sisa_kuota"] = b["sisa_kuota"]
        hasil.append(entri)
    return jsonify(hasil)


@bp.post("/v1/menu")
def tambah_menu():
    body = ambil_body()
    nama = teks_wajib(body, "nama")
    harga = bilangan(body, "harga", 0)
    deskripsi = body.get("deskripsi", "")
    kategori = body.get("kategori", "")
    alergen = body.get("alergen", [])
    if not isinstance(deskripsi, str) or not isinstance(kategori, str):
        raise GalatApi(400, "FIELD_TIDAK_VALID", "'deskripsi' dan 'kategori' harus berupa teks")
    if not isinstance(alergen, list) or not all(isinstance(a, str) for a in alergen):
        raise GalatApi(400, "FIELD_TIDAK_VALID", "'alergen' harus berupa daftar teks")
    db = get_db()
    dasar = "menu-" + (buat_slug(nama) or "tanpa-nama")
    menu_id, urutan = dasar, 1
    with transaksi(db):
        while db.execute("SELECT 1 FROM menu WHERE id = ?", (menu_id,)).fetchone():
            urutan += 1
            menu_id = f"{dasar}-{urutan}"
        db.execute(
            "INSERT INTO menu (id, nama, deskripsi, harga, kategori, alergen) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (menu_id, nama, deskripsi, harga, kategori, json.dumps(alergen)),
        )
    baris = db.execute("SELECT * FROM menu WHERE id = ?", (menu_id,)).fetchone()
    return jsonify(menu_ke_json(baris)), 201


@bp.get("/v1/menu/<menu_id>")
def detail_menu(menu_id):
    baris = get_db().execute("SELECT * FROM menu WHERE id = ?", (menu_id,)).fetchone()
    if baris is None:
        raise GalatApi(404, "MENU_TIDAK_DITEMUKAN", f"Menu '{menu_id}' tidak ditemukan")
    return jsonify(menu_ke_json(baris))


@bp.post("/v1/jadwal")
def jadwalkan_menu():
    body = ambil_body()
    tanggal = tanggal_valid(body.get("tanggal"))
    menu_id = teks_wajib(body, "menu_id")
    kuota = bilangan(body, "kuota", 0)
    db = get_db()
    with transaksi(db):
        if db.execute("SELECT 1 FROM menu WHERE id = ?", (menu_id,)).fetchone() is None:
            raise GalatApi(404, "MENU_TIDAK_DITEMUKAN", f"Menu '{menu_id}' tidak ditemukan")
        ada = db.execute(
            "SELECT terpakai FROM jadwal WHERE tanggal = ? AND menu_id = ?", (tanggal, menu_id)
        ).fetchone()
        if ada is None:
            db.execute(
                "INSERT INTO jadwal (tanggal, menu_id, kuota) VALUES (?, ?, ?)",
                (tanggal, menu_id, kuota),
            )
        else:
            if kuota < ada["terpakai"]:
                raise GalatApi(
                    409, "KUOTA_DI_BAWAH_TERPAKAI",
                    f"Kuota tidak boleh kurang dari porsi yang sudah dipesan ({ada['terpakai']})",
                )
            db.execute(
                "UPDATE jadwal SET kuota = ? WHERE tanggal = ? AND menu_id = ?",
                (kuota, tanggal, menu_id),
            )
    return jsonify(tanggal=tanggal, menu_id=menu_id, kuota=kuota), 201


@bp.post("/v1/kuota/reservasi")
def reservasi_kuota():
    """Langkah Saga: kurangi kuota semua item sekaligus (semua atau tidak sama sekali).

    Idempoten per pesanan_id: pengulangan tidak mengurangi kuota dua kali.
    """
    body = ambil_body()
    pesanan_id = teks_wajib(body, "pesanan_id")
    item = baca_item(body)
    kebutuhan = {}
    for entri in item:
        kunci = (entri["tanggal"], entri["menu_id"])
        kebutuhan[kunci] = kebutuhan.get(kunci, 0) + entri["jumlah"]

    db = get_db()
    with transaksi(db):
        sudah = db.execute(
            "SELECT DISTINCT status FROM reservasi WHERE pesanan_id = ?", (pesanan_id,)
        ).fetchall()
        if sudah:
            if any(b["status"] == "DILEPAS" for b in sudah):
                raise GalatApi(
                    409, "RESERVASI_SUDAH_DILEPAS",
                    "Reservasi pesanan ini sudah dilepas; buat pesanan baru",
                )
            return jsonify(pesanan_id=pesanan_id, status="DIRESERVASI")

        for (tanggal, menu_id), jumlah in kebutuhan.items():
            baris = db.execute(
                "SELECT kuota - terpakai AS sisa FROM jadwal WHERE tanggal = ? AND menu_id = ?",
                (tanggal, menu_id),
            ).fetchone()
            if baris is None:
                raise GalatApi(
                    409, "MENU_TIDAK_TERJADWAL",
                    f"Menu '{menu_id}' tidak dijadwalkan pada {tanggal}",
                )
            if baris["sisa"] < jumlah:
                raise GalatApi(
                    409, "KUOTA_HABIS",
                    f"Kuota '{menu_id}' pada {tanggal} tidak cukup (sisa {baris['sisa']})",
                )
        for (tanggal, menu_id), jumlah in kebutuhan.items():
            db.execute(
                "UPDATE jadwal SET terpakai = terpakai + ? WHERE tanggal = ? AND menu_id = ?",
                (jumlah, tanggal, menu_id),
            )
            db.execute(
                "INSERT INTO reservasi (pesanan_id, tanggal, menu_id, jumlah, status) "
                "VALUES (?, ?, ?, ?, 'DIRESERVASI')",
                (pesanan_id, tanggal, menu_id, jumlah),
            )
    return jsonify(pesanan_id=pesanan_id, status="DIRESERVASI")


@bp.post("/v1/kuota/pelepasan")
def lepas_kuota():
    """Transaksi kompensasi Saga. Idempoten dan aman dipanggil tanpa reservasi."""
    body = ambil_body()
    pesanan_id = teks_wajib(body, "pesanan_id")
    db = get_db()
    with transaksi(db):
        baris = db.execute(
            "SELECT tanggal, menu_id, jumlah FROM reservasi "
            "WHERE pesanan_id = ? AND status = 'DIRESERVASI'",
            (pesanan_id,),
        ).fetchall()
        for b in baris:
            db.execute(
                "UPDATE jadwal SET terpakai = terpakai - ? WHERE tanggal = ? AND menu_id = ?",
                (b["jumlah"], b["tanggal"], b["menu_id"]),
            )
        db.execute(
            "UPDATE reservasi SET status = 'DILEPAS' WHERE pesanan_id = ? AND status = 'DIRESERVASI'",
            (pesanan_id,),
        )
    return jsonify(pesanan_id=pesanan_id, status="DILEPAS")
