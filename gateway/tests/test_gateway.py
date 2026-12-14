import os
import unittest
from datetime import date

os.environ.setdefault("LOG_LEVEL", "WARNING")

from app.hulu import HuluTidakTersedia  # noqa: E402
from app.jwt_mini import TokenKedaluwarsa, TokenTidakValid, baca_token, buat_token  # noqa: E402
from app.main import create_app  # noqa: E402

RAHASIA = "rahasia-uji"
PENGGUNA = {"demo": ("demo123", "pelanggan"), "budi": ("budi123", "pelanggan"), "admin": ("admin123", "admin")}
HARI_INI = date.today().isoformat()


class HuluPalsu:
    def __init__(self):
        self.panggilan = []
        self.mati = set()
        self.pesanan = {"psn-1": {"id": "psn-1", "pelanggan_id": "demo", "status": "TERKONFIRMASI"}}
        self.daftar = [
            {"id": "psn-1", "pelanggan_id": "demo", "status": "TERKONFIRMASI"},
            {"id": "psn-0", "pelanggan_id": "demo", "status": "GAGAL"},
        ]

    def panggil(self, layanan, metode, path, trace_id=None, params=None, json=None, headers=None):
        self.panggilan.append({"layanan": layanan, "metode": metode, "path": path, "trace_id": trace_id,
                               "params": params, "json": json, "headers": headers or {}})
        if layanan in self.mati:
            raise HuluTidakTersedia(layanan)
        if layanan == "katalog" and path == "/v1/menu" and metode == "GET":
            return 200, [{"id": "menu-a", "nama": "Ayam", "sisa_kuota": 5, "tanggal": params["tanggal"]}]
        if layanan == "rekomendasi":
            return 200, {"metode": "populer", "saran": [{"menu_id": "menu-a", "skor": 0.5}]}
        if layanan == "pesanan" and path == "/v1/pesanan" and metode == "GET":
            return 200, self.daftar
        if layanan == "pesanan" and path == "/v1/pesanan" and metode == "POST":
            return 201, {"id": "psn-9", "status": "TERKONFIRMASI", "pelanggan_id": json["pelanggan_id"]}
        if layanan == "pesanan" and path.startswith("/v1/pesanan/"):
            kunci = path.split("/")[3]
            if kunci not in self.pesanan:
                return 404, {"kode": "PESANAN_TIDAK_DITEMUKAN"}
            if path.endswith("/batal"):
                return 200, {**self.pesanan[kunci], "status": "DIBATALKAN"}
            if path.endswith("/status"):
                return 200, {**self.pesanan[kunci], "status": json["status"]}
            return 200, self.pesanan[kunci]
        if layanan == "katalog" and metode == "POST":
            return 201, {"ok": True}
        return 404, {"kode": "TIDAK_DITEMUKAN"}

    def jumlah(self, layanan, metode=None):
        return sum(1 for p in self.panggilan if p["layanan"] == layanan and (metode is None or p["metode"] == metode))


class Dasar(unittest.TestCase):
    def setUp(self):
        self.hulu = HuluPalsu()
        self.app = create_app(hulu=self.hulu, rahasia=RAHASIA, pengguna=PENGGUNA)
        self.client = self.app.test_client()

    def token(self, user="demo", sandi=None):
        r = self.client.post("/v1/auth/login", json={"username": user, "password": sandi or PENGGUNA[user][0]})
        self.assertEqual(r.status_code, 200)
        return r.get_json()["access_token"]

    def auth(self, user="demo"):
        return {"Authorization": f"Bearer {self.token(user)}"}


class UjiKonfigurasi(unittest.TestCase):
    def test_tanpa_rahasia_gagal_start(self):
        from unittest import mock
        with mock.patch.dict(os.environ, {"PENGGUNA": "a:b:pelanggan"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "JWT_SECRET"):
                create_app(hulu=HuluPalsu())

    def test_tanpa_pengguna_gagal_start(self):
        from unittest import mock
        with mock.patch.dict(os.environ, {"JWT_SECRET": "x"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "PENGGUNA"):
                create_app(hulu=HuluPalsu())

    def test_konfigurasi_dari_lingkungan(self):
        from unittest import mock
        env = {"JWT_SECRET": "rahasia-env", "PENGGUNA": "ani:sandi-ani:pelanggan"}
        with mock.patch.dict(os.environ, env, clear=True):
            c = create_app(hulu=HuluPalsu()).test_client()
        r = c.post("/v1/auth/login", json={"username": "ani", "password": "sandi-ani"})
        self.assertEqual(r.status_code, 200)

    def test_kode_sumber_tidak_memuat_kredensial_bawaan(self):
        import pathlib
        for berkas in pathlib.Path("app").glob("*.py"):
            isi = berkas.read_text(encoding="utf-8")
            for terlarang in ("demo123", "budi123", "admin123", "rahasia-pengembangan"):
                self.assertNotIn(terlarang, isi, f"{berkas}: {terlarang}")


class UjiJwt(unittest.TestCase):
    def test_bolak_balik(self):
        t = buat_token({"sub": "demo", "peran": "pelanggan"}, "r")
        isi = baca_token(t, "r")
        self.assertEqual(isi["sub"], "demo")
        self.assertIn("exp", isi)

    def test_rahasia_salah(self):
        with self.assertRaises(TokenTidakValid):
            baca_token(buat_token({"sub": "x"}, "r1"), "r2")

    def test_payload_diubah(self):
        h, p, s = buat_token({"sub": "demo", "peran": "pelanggan"}, "r").split(".")
        import base64
        import json
        isi = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
        isi["peran"] = "admin"
        p2 = base64.urlsafe_b64encode(json.dumps(isi).encode()).rstrip(b"=").decode()
        with self.assertRaises(TokenTidakValid):
            baca_token(f"{h}.{p2}.{s}", "r")

    def test_kedaluwarsa(self):
        t = buat_token({"sub": "x"}, "r", berlaku_detik=10, sekarang=lambda: 1000)
        self.assertEqual(baca_token(t, "r", sekarang=lambda: 1005)["sub"], "x")
        with self.assertRaises(TokenKedaluwarsa):
            baca_token(t, "r", sekarang=lambda: 1010)

    def test_algoritma_none_ditolak(self):
        import base64
        import json
        b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()  # noqa: E731
        palsu = b({"alg": "none", "typ": "JWT"}) + "." + b({"sub": "admin", "exp": 9999999999}) + "."
        with self.assertRaises(TokenTidakValid):
            baca_token(palsu, "r")

    def test_sampah(self):
        for t in ("", "a.b", "a.b.c", "bukan token sama sekali"):
            with self.assertRaises(TokenTidakValid):
                baca_token(t, "r")


class UjiAuth(Dasar):
    def test_health_tanpa_token(self):
        self.assertEqual(self.client.get("/health").status_code, 200)

    def test_login_berhasil(self):
        r = self.client.post("/v1/auth/login", json={"username": "demo", "password": "demo123"})
        j = r.get_json()
        self.assertEqual(j["token_type"], "Bearer")
        self.assertEqual(j["expires_in"], 3600)

    def test_login_gagal(self):
        for body in ({"username": "demo", "password": "salah"}, {"username": "tidak-ada", "password": "x"}):
            r = self.client.post("/v1/auth/login", json=body)
            self.assertEqual(r.status_code, 401)
            self.assertEqual(r.get_json()["kode"], "KREDENSIAL_SALAH")
        self.assertEqual(self.client.post("/v1/auth/login", json={"username": 1}).status_code, 400)

    def test_endpoint_butuh_token(self):
        for metode, url in (("get", "/v1/beranda"), ("get", "/v1/menu?tanggal=2026-12-14"),
                            ("post", "/v1/pesanan"), ("get", "/v1/pesanan/psn-1")):
            r = getattr(self.client, metode)(url)
            self.assertEqual(r.status_code, 401, url)
            self.assertEqual(r.get_json()["kode"], "TOKEN_TIDAK_ADA")
        self.assertEqual(self.hulu.panggilan, [])  # tidak ada yang diteruskan ke layanan

    def test_token_rusak_dan_kedaluwarsa(self):
        r = self.client.get("/v1/beranda", headers={"Authorization": "Bearer abc.def.ghi"})
        self.assertEqual(r.get_json()["kode"], "TOKEN_TIDAK_VALID")
        lama = buat_token({"sub": "demo", "peran": "pelanggan"}, RAHASIA, berlaku_detik=-5)
        r = self.client.get("/v1/beranda", headers={"Authorization": f"Bearer {lama}"})
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.get_json()["kode"], "TOKEN_KEDALUWARSA")

    def test_trace_id_dibuat_dan_diteruskan(self):
        r = self.client.get("/v1/menu?tanggal=2026-12-14", headers={**self.auth(), "X-Trace-ID": "t-77"})
        self.assertEqual(r.headers["X-Trace-ID"], "t-77")
        self.assertEqual(self.hulu.panggilan[0]["trace_id"], "t-77")


class UjiPesanan(Dasar):
    def test_pelanggan_id_diambil_dari_token(self):
        r = self.client.post("/v1/pesanan", headers={**self.auth("budi"), "Idempotency-Key": "k1"},
                             json={"pelanggan_id": "demo", "item": [{"tanggal": "2026-12-14", "menu_id": "a", "jumlah": 1}]})
        self.assertEqual(r.status_code, 201)
        dikirim = self.hulu.panggilan[-1]
        self.assertEqual(dikirim["json"]["pelanggan_id"], "budi")  # 'demo' dari klien diabaikan
        self.assertEqual(dikirim["headers"]["Idempotency-Key"], "k1")

    def test_pesanan_milik_sendiri(self):
        r = self.client.get("/v1/pesanan/psn-1", headers=self.auth("demo"))
        self.assertEqual(r.status_code, 200)

    def test_pesanan_orang_lain_dibalas_404(self):
        r = self.client.get("/v1/pesanan/psn-1", headers=self.auth("budi"))
        self.assertEqual(r.status_code, 404)
        r = self.client.post("/v1/pesanan/psn-1/batal", headers=self.auth("budi"))
        self.assertEqual(r.status_code, 404)
        self.assertFalse(any(p["path"].endswith("/batal") for p in self.hulu.panggilan))  # batal tidak diteruskan

    def test_batal_milik_sendiri(self):
        r = self.client.post("/v1/pesanan/psn-1/batal", headers=self.auth("demo"))
        self.assertEqual(r.get_json()["status"], "DIBATALKAN")

    def test_pesanan_tidak_ada(self):
        self.assertEqual(self.client.get("/v1/pesanan/psn-x", headers=self.auth()).status_code, 404)

    def test_daftar_hanya_milik_sendiri(self):
        self.client.get("/v1/pesanan?status=GAGAL", headers=self.auth("budi"))
        p = self.hulu.panggilan[-1]
        self.assertEqual(p["params"], {"pelanggan_id": "budi", "status": "GAGAL"})

    def test_admin_boleh_lihat_semua(self):
        self.assertEqual(self.client.get("/v1/pesanan/psn-1", headers=self.auth("admin")).status_code, 200)

    def test_endpoint_admin(self):
        for metode, url, body in (("post", "/v1/menu", {"nama": "x", "harga": 1}),
                                  ("post", "/v1/jadwal", {"tanggal": "2026-12-14", "menu_id": "a", "kuota": 1}),
                                  ("patch", "/v1/pesanan/psn-1/status", {"status": "DIKEMAS"})):
            self.assertEqual(getattr(self.client, metode)(url, json=body, headers=self.auth("demo")).status_code, 403, url)
            self.assertNotIn(getattr(self.client, metode)(url, json=body, headers=self.auth("admin")).status_code, (401, 403))

    def test_layanan_mati_menjadi_503(self):
        self.hulu.mati.add("pesanan")
        r = self.client.post("/v1/pesanan", headers=self.auth(), json={"item": []})
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.get_json()["kode"], "LAYANAN_TIDAK_TERSEDIA")

    def test_body_bukan_objek(self):
        r = self.client.post("/v1/pesanan", headers=self.auth(), data="x", content_type="application/json")
        self.assertEqual(r.status_code, 400)


class UjiBeranda(Dasar):
    def test_lengkap(self):
        j = self.client.get("/v1/beranda", headers=self.auth()).get_json()
        self.assertEqual(len(j["menu_minggu_ini"]), 7)
        self.assertEqual(j["menu_minggu_ini"][0]["tanggal"], HARI_INI)
        self.assertEqual(j["rekomendasi"][0]["menu_id"], "menu-a")
        self.assertEqual([p["id"] for p in j["pesanan_aktif"]], ["psn-1"])  # yang GAGAL tidak ikut
        self.assertEqual(j["tidak_tersedia"], [])
        self.assertEqual(self.hulu.jumlah("katalog"), 7)

    def test_rekomendasi_mati_hasil_sebagian(self):
        self.hulu.mati.add("rekomendasi")
        r = self.client.get("/v1/beranda", headers=self.auth())
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertEqual(j["tidak_tersedia"], ["rekomendasi"])
        self.assertEqual(j["rekomendasi"], [])
        self.assertEqual(len(j["menu_minggu_ini"]), 7)

    def test_semua_mati_tetap_200(self):
        self.hulu.mati.update({"katalog", "rekomendasi", "pesanan"})
        j = self.client.get("/v1/beranda", headers=self.auth()).get_json()
        self.assertEqual(sorted(j["tidak_tersedia"]), ["menu", "pesanan", "rekomendasi"])

    def test_pesanan_diambil_milik_pengguna_yang_login(self):
        self.client.get("/v1/beranda", headers=self.auth("budi"))
        p = [x for x in self.hulu.panggilan if x["layanan"] == "pesanan"][0]
        self.assertEqual(p["params"]["pelanggan_id"], "budi")
        r = [x for x in self.hulu.panggilan if x["layanan"] == "rekomendasi"][0]
        self.assertEqual(r["params"]["pelanggan_id"], "budi")


if __name__ == "__main__":
    unittest.main()
