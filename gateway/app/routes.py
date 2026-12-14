"""Endpoint Gateway (BFF), mengikuti docs/api/gateway.yaml.

Gateway hanya mengurus autentikasi, perutean, dan komposisi tipis. Tidak ada aturan bisnis di sini.
"""
import hmac
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from functools import wraps

from flask import Blueprint, current_app, g, jsonify, request

from .hulu import HuluTidakTersedia
from .jwt_mini import TokenTidakValid, baca_token, buat_token

bp = Blueprint("gateway", __name__)
STATUS_AKTIF = ("TERKONFIRMASI", "DIKEMAS", "DIANTAR")


class GalatApi(Exception):
    def __init__(self, status, kode, pesan):
        super().__init__(pesan)
        self.status = status
        self.kode = kode
        self.pesan = pesan


def hulu():
    return current_app.config["HULU"]


def panggil(layanan, metode, path, **kw):
    try:
        return hulu().panggil(layanan, metode, path, trace_id=g.trace_id, **kw)
    except HuluTidakTersedia:
        raise GalatApi(503, "LAYANAN_TIDAK_TERSEDIA", f"Layanan {layanan} tidak dapat dihubungi") from None


def teruskan(layanan, metode, path, **kw):
    status, isi = panggil(layanan, metode, path, **kw)
    return jsonify(isi), status


def wajib_login(f):
    @wraps(f)
    def bungkus(*a, **k):
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer ") or not auth[7:].strip():
            raise GalatApi(401, "TOKEN_TIDAK_ADA", "Header Authorization: Bearer <token> wajib diisi")
        try:
            g.pengguna = baca_token(auth[7:].strip(), current_app.config["RAHASIA"])
        except TokenTidakValid as e:
            raise GalatApi(401, e.kode, str(e)) from None
        return f(*a, **k)

    return bungkus


def wajib_admin(f):
    @wraps(f)
    @wajib_login
    def bungkus(*a, **k):
        if g.pengguna.get("peran") != "admin":
            raise GalatApi(403, "DILARANG", "Hanya admin yang dapat mengakses endpoint ini")
        return f(*a, **k)

    return bungkus


def ambil_body():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise GalatApi(400, "BODY_TIDAK_VALID", "Isi permintaan harus berupa objek JSON")
    return body


def pesanan_milik_pengguna(psn_id):
    """Mengambil pesanan dan memastikan miliknya. Pesanan orang lain dibalas 404 agar tidak bocor."""
    status, isi = panggil("pesanan", "GET", f"/v1/pesanan/{psn_id}")
    if status != 200:
        return status, isi
    if isi.get("pelanggan_id") != g.pengguna["sub"] and g.pengguna.get("peran") != "admin":
        raise GalatApi(404, "PESANAN_TIDAK_DITEMUKAN", f"Pesanan '{psn_id}' tidak ditemukan")
    return status, isi


@bp.get("/health")
def health():
    return jsonify(status="ok", layanan="gateway")


@bp.post("/v1/auth/login")
def login():
    body = ambil_body()
    username, password = body.get("username"), body.get("password")
    if not isinstance(username, str) or not isinstance(password, str):
        raise GalatApi(400, "FIELD_TIDAK_VALID", "'username' dan 'password' wajib berupa teks")
    akun = current_app.config["PENGGUNA"].get(username)
    # compare_digest dijalankan juga bila akun tidak ada, agar waktu respons tidak membocorkan keberadaan akun
    sandi = akun[0] if akun else ""
    cocok = hmac.compare_digest(sandi.encode(), password.encode())
    if not akun or not cocok:
        raise GalatApi(401, "KREDENSIAL_SALAH", "Username atau password salah")
    berlaku = current_app.config["TOKEN_BERLAKU_DETIK"]
    token = buat_token({"sub": username, "peran": akun[1]}, current_app.config["RAHASIA"], berlaku)
    return jsonify(access_token=token, token_type="Bearer", expires_in=berlaku)


# ---------- diteruskan ke layanan ----------
@bp.get("/v1/menu")
@wajib_login
def menu():
    return teruskan("katalog", "GET", "/v1/menu", params={"tanggal": request.args.get("tanggal", "")})


@bp.post("/v1/menu")
@wajib_admin
def tambah_menu():
    return teruskan("katalog", "POST", "/v1/menu", json=ambil_body())


@bp.post("/v1/jadwal")
@wajib_admin
def jadwal():
    return teruskan("katalog", "POST", "/v1/jadwal", json=ambil_body())


@bp.post("/v1/pesanan")
@wajib_login
def buat_pesanan():
    body = ambil_body()
    headers = {}
    if request.headers.get("Idempotency-Key"):
        headers["Idempotency-Key"] = request.headers["Idempotency-Key"]
    # pelanggan_id selalu diambil dari token; nilai dari klien diabaikan
    return teruskan("pesanan", "POST", "/v1/pesanan",
                    json={"pelanggan_id": g.pengguna["sub"], "item": body.get("item")}, headers=headers)


@bp.get("/v1/pesanan")
@wajib_login
def daftar_pesanan():
    params = {"pelanggan_id": g.pengguna["sub"]}
    if request.args.get("status"):
        params["status"] = request.args["status"]
    return teruskan("pesanan", "GET", "/v1/pesanan", params=params)


@bp.get("/v1/pesanan/<psn_id>")
@wajib_login
def detail_pesanan(psn_id):
    status, isi = pesanan_milik_pengguna(psn_id)
    return jsonify(isi), status


@bp.post("/v1/pesanan/<psn_id>/batal")
@wajib_login
def batalkan(psn_id):
    status, isi = pesanan_milik_pengguna(psn_id)
    if status != 200:
        return jsonify(isi), status
    return teruskan("pesanan", "POST", f"/v1/pesanan/{psn_id}/batal")


@bp.patch("/v1/pesanan/<psn_id>/status")
@wajib_admin
def ubah_status(psn_id):
    return teruskan("pesanan", "PATCH", f"/v1/pesanan/{psn_id}/status", json=ambil_body())


# ---------- endpoint komposit ----------
@bp.get("/v1/beranda")
@wajib_login
def beranda():
    """Menu satu minggu, rekomendasi, dan pesanan aktif dalam satu respons.

    Dipanggil paralel. Bila sebagian gagal, hasil sebagian tetap dikembalikan dan bagian yang gagal
    dicantumkan pada 'tidak_tersedia' (degradasi anggun).
    """
    h, trace_id, pelanggan = hulu(), g.trace_id, g.pengguna["sub"]
    hari_ini = date.today()
    hari = [(hari_ini + timedelta(days=i)).isoformat() for i in range(current_app.config["HARI_BERANDA"])]

    with ThreadPoolExecutor(max_workers=len(hari) + 2) as pool:
        f_menu = {t: pool.submit(h.panggil, "katalog", "GET", "/v1/menu", trace_id, {"tanggal": t}) for t in hari}
        f_rek = pool.submit(h.panggil, "rekomendasi", "GET", "/v1/rekomendasi", trace_id,
                            {"pelanggan_id": pelanggan, "tanggal": hari[0], "limit": 3})
        f_psn = pool.submit(h.panggil, "pesanan", "GET", "/v1/pesanan", trace_id, {"pelanggan_id": pelanggan})

    def hasil(masa_depan):
        try:
            status, isi = masa_depan.result()
        except HuluTidakTersedia:
            return None
        return isi if status == 200 else None

    tidak_tersedia = []
    menu_minggu = []
    for tanggal, f in f_menu.items():
        isi = hasil(f)
        if isi is not None:
            menu_minggu.append({"tanggal": tanggal, "menu": isi})
    if not menu_minggu:
        tidak_tersedia.append("menu")

    rek = hasil(f_rek)
    if rek is None:
        tidak_tersedia.append("rekomendasi")
    psn = hasil(f_psn)
    if psn is None:
        tidak_tersedia.append("pesanan")

    return jsonify(
        menu_minggu_ini=menu_minggu,
        rekomendasi=(rek or {}).get("saran", []),
        pesanan_aktif=[p for p in (psn or []) if p.get("status") in STATUS_AKTIF],
        tidak_tersedia=tidak_tersedia,
    )
