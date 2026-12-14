import os
import tempfile
import threading
import unittest

os.environ.setdefault("LOG_LEVEL", "WARNING")

from app.klien_katalog import KatalogTidakTersedia  # noqa: E402
from app.main import create_app  # noqa: E402
from app.model import BERKAS_MODEL, VERSI_MODEL, beri_peringkat, muat_model  # noqa: E402
from app.pemroses import proses_event  # noqa: E402

TGL = "2026-12-14"
MENU = [
    {"id": "menu-a", "nama": "Ayam", "sisa_kuota": 10},
    {"id": "menu-b", "nama": "Gado", "sisa_kuota": 10},
    {"id": "menu-c", "nama": "Soto", "sisa_kuota": 10},
    {"id": "menu-d", "nama": "Habis", "sisa_kuota": 0},
]


class KatalogPalsu:
    def __init__(self):
        self.menu = MENU
        self.turun = False

    def menu_pada(self, tanggal, trace_id=None):
        if self.turun:
            raise KatalogTidakTersedia("mati")
        return self.menu


def konfirmasi(eid, pelanggan, *item):
    return {"event_id": eid, "tipe": "pesanan.dikonfirmasi", "versi": 1, "trace_id": "t",
            "data": {"pesanan_id": "p-" + eid, "pelanggan_id": pelanggan,
                     "item": [{"tanggal": TGL, "menu_id": m, "jumlah": j} for m, j in item], "total": 1}}


class UjiBerkasModel(unittest.TestCase):
    def test_versi_berasal_dari_berkas(self):
        self.assertEqual(muat_model()["versi"], VERSI_MODEL)
        self.assertEqual(BERKAS_MODEL, VERSI_MODEL + ".json")  # nama berkas mengikuti versi

    def test_bobot_tidak_valid_ditolak(self):
        import json
        for bobot in ({"bobot_pribadi": 0.5, "bobot_populer": 0.2}, {"bobot_pribadi": 1.5, "bobot_populer": -0.5}):
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "m.json")
                json.dump({"versi": "x-1.0.0", **bobot}, open(path, "w"))
                with self.assertRaises(ValueError):
                    muat_model(path)

    def test_field_wajib(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "m.json")
            json.dump({"versi": "x-1.0.0"}, open(path, "w"))
            with self.assertRaises(ValueError):
                muat_model(path)


class UjiModel(unittest.TestCase):
    def test_tanpa_data_urut_sisa_kuota_dan_menu_habis_dibuang(self):
        menu = [{"id": "x", "nama": "X", "sisa_kuota": 3}, {"id": "y", "nama": "Y", "sisa_kuota": 9},
                {"id": "z", "nama": "Z", "sisa_kuota": 0}]
        metode, saran = beri_peringkat(menu, {}, {}, 5)
        self.assertEqual(metode, "tanpa_data")
        self.assertEqual([s["menu_id"] for s in saran], ["y", "x"])

    def test_cold_start_memakai_popularitas(self):
        metode, saran = beri_peringkat(MENU, {}, {"menu-b": 8, "menu-a": 2}, 3)
        self.assertEqual(metode, "populer")
        self.assertEqual(saran[0]["menu_id"], "menu-b")
        self.assertEqual(saran[0]["alasan"], "Populer di pelanggan lain")

    def test_riwayat_pribadi_mengalahkan_popularitas(self):
        metode, saran = beri_peringkat(MENU, {"menu-c": 5}, {"menu-a": 90, "menu-c": 5}, 3)
        self.assertEqual(metode, "riwayat_pilihan")
        self.assertEqual(saran[0]["menu_id"], "menu-c")
        self.assertEqual(saran[0]["alasan"], "Mirip dengan menu yang sering Anda pilih")

    def test_skor_dihitung_sesuai_bobot(self):
        _, saran = beri_peringkat(MENU, {"menu-a": 1}, {"menu-a": 1}, 1)
        self.assertEqual(saran[0]["skor"], 1.0)  # 0,7 x 1 + 0,3 x 1
        _, saran = beri_peringkat(MENU, {"menu-a": 1}, {"menu-a": 1, "menu-b": 1}, 3)
        skor = {s["menu_id"]: s["skor"] for s in saran}
        self.assertEqual(skor["menu-a"], 0.85)  # 0,7 x 1 + 0,3 x 0,5
        self.assertEqual(skor["menu-b"], 0.15)  # 0,3 x 0,5

    def test_limit(self):
        _, saran = beri_peringkat(MENU, {}, {}, 2)
        self.assertEqual(len(saran), 2)


class Dasar(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "r.db")
        self.katalog = KatalogPalsu()
        self.app = create_app(db_path=self.db, katalog=self.katalog)
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def ambil(self, pelanggan="u1", tanggal=TGL, extra=""):
        return self.client.get(f"/v1/rekomendasi?pelanggan_id={pelanggan}&tanggal={tanggal}{extra}")


class UjiApi(Dasar):
    def test_health(self):
        self.assertEqual(self.client.get("/health").status_code, 200)

    def test_versi_model_ada_pada_respons(self):
        j = self.ambil().get_json()
        self.assertEqual(j["versi_model"], VERSI_MODEL)
        self.assertRegex(VERSI_MODEL, r"^[a-z-]+-\d+\.\d+\.\d+$")

    def test_tanpa_data(self):
        j = self.ambil().get_json()
        self.assertEqual(j["metode"], "tanpa_data")
        self.assertEqual(len(j["saran"]), 3)  # menu habis tidak ikut

    def test_belajar_dari_event(self):
        self.assertTrue(proses_event(self.db, konfirmasi("e1", "u1", ("menu-c", 3), ("menu-a", 1))))
        j = self.ambil().get_json()
        self.assertEqual(j["metode"], "riwayat_pilihan")
        self.assertEqual(j["saran"][0]["menu_id"], "menu-c")

    def test_pelanggan_lain_mendapat_popularitas(self):
        proses_event(self.db, konfirmasi("e1", "u1", ("menu-c", 3)))
        j = self.ambil(pelanggan="baru").get_json()
        self.assertEqual(j["metode"], "populer")
        self.assertEqual(j["saran"][0]["menu_id"], "menu-c")

    def test_event_idempoten(self):
        e = konfirmasi("e1", "u1", ("menu-a", 2))
        self.assertTrue(proses_event(self.db, e))
        self.assertFalse(proses_event(self.db, e))
        self.client.post("/v1/event", json=konfirmasi("e2", "u1", ("menu-a", 1)))
        _, saran = beri_peringkat(MENU, {"menu-a": 3}, {"menu-a": 3}, 1)
        self.assertEqual(self.ambil().get_json()["saran"][0]["skor"], saran[0]["skor"])

    def test_event_tidak_relevan_diabaikan(self):
        self.assertFalse(proses_event(self.db, {"event_id": "x", "tipe": "pesanan.gagal", "data": {}}))
        self.assertFalse(proses_event(self.db, {"event_id": "x", "tipe": "pesanan.dikonfirmasi", "data": {}}))
        self.assertEqual(self.client.post("/v1/event", json={}).status_code, 400)

    def test_event_serentak_hanya_dihitung_sekali(self):
        e = konfirmasi("e1", "u1", ("menu-a", 5))
        hasil = []

        def kerja():
            hasil.append(proses_event(self.db, e))

        utas = [threading.Thread(target=kerja) for _ in range(8)]
        for u in utas:
            u.start()
        for u in utas:
            u.join()
        self.assertEqual(hasil.count(True), 1)

    def test_validasi(self):
        self.assertEqual(self.client.get(f"/v1/rekomendasi?tanggal={TGL}").status_code, 400)
        self.assertEqual(self.client.get("/v1/rekomendasi?pelanggan_id=u1").status_code, 400)
        self.assertEqual(self.ambil(tanggal="14-12-2026").status_code, 400)
        self.assertEqual(self.ambil(tanggal="2026-13-45").status_code, 400)
        self.assertEqual(self.ambil(extra="&limit=0").status_code, 400)
        self.assertEqual(self.ambil(extra="&limit=abc").status_code, 400)
        self.assertEqual(len(self.ambil(extra="&limit=1").get_json()["saran"]), 1)

    def test_katalog_mati(self):
        self.katalog.turun = True
        r = self.ambil()
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.get_json()["kode"], "KATALOG_TIDAK_TERSEDIA")


if __name__ == "__main__":
    unittest.main()
