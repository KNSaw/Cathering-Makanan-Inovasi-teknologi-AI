import os
import tempfile
import threading
import unittest
from datetime import date

os.environ.setdefault("LOG_LEVEL", "WARNING")

from app.main import create_app  # noqa: E402

TGL = "2026-12-14"


class DasarUji(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "katalog.db")
        self.app = create_app(db_path=self.db_path, seed_demo=False)
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def buat_menu(self, nama="Ayam Bakar", harga=25000):
        r = self.client.post("/v1/menu", json={"nama": nama, "harga": harga})
        self.assertEqual(r.status_code, 201)
        return r.get_json()["id"]

    def jadwalkan(self, menu_id, kuota, tanggal=TGL):
        r = self.client.post("/v1/jadwal", json={"tanggal": tanggal, "menu_id": menu_id, "kuota": kuota})
        self.assertEqual(r.status_code, 201)

    def sisa(self, menu_id, tanggal=TGL):
        r = self.client.get(f"/v1/menu?tanggal={tanggal}")
        for m in r.get_json():
            if m["id"] == menu_id:
                return m["sisa_kuota"]
        return None

    def reservasi(self, pesanan_id, item, client=None):
        return (client or self.client).post(
            "/v1/kuota/reservasi", json={"pesanan_id": pesanan_id, "item": item}
        )


class UjiMenuDanJadwal(DasarUji):
    def test_health(self):
        r = self.client.get("/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["status"], "ok")

    def test_tambah_dan_detail_menu(self):
        menu_id = self.buat_menu("Pepes Ikan")
        self.assertTrue(menu_id.startswith("menu-"))
        r = self.client.get(f"/v1/menu/{menu_id}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["nama"], "Pepes Ikan")

    def test_menu_tidak_ditemukan(self):
        r = self.client.get("/v1/menu/tidak-ada")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.get_json()["kode"], "MENU_TIDAK_DITEMUKAN")

    def test_harga_tidak_valid(self):
        r = self.client.post("/v1/menu", json={"nama": "X", "harga": -5})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["kode"], "FIELD_TIDAK_VALID")

    def test_nama_kembar_mendapat_id_berbeda(self):
        a = self.buat_menu("Soto")
        b = self.buat_menu("Soto")
        self.assertNotEqual(a, b)

    def test_daftar_menu_menampilkan_sisa_kuota(self):
        menu_id = self.buat_menu()
        self.jadwalkan(menu_id, 40)
        self.assertEqual(self.sisa(menu_id), 40)

    def test_tanggal_wajib_dan_valid(self):
        r = self.client.get("/v1/menu")
        self.assertEqual(r.status_code, 400)
        r = self.client.get("/v1/menu?tanggal=14-12-2026")
        self.assertEqual(r.status_code, 400)
        r = self.client.get("/v1/menu?tanggal=2026-13-45")
        self.assertEqual(r.status_code, 400)

    def test_jadwal_menu_tidak_ada(self):
        r = self.client.post("/v1/jadwal", json={"tanggal": TGL, "menu_id": "x", "kuota": 5})
        self.assertEqual(r.status_code, 404)

    def test_trace_id_diteruskan(self):
        r = self.client.get("/v1/menu/tidak-ada", headers={"X-Trace-ID": "abc-123"})
        self.assertEqual(r.headers["X-Trace-ID"], "abc-123")
        self.assertEqual(r.get_json()["trace_id"], "abc-123")

    def test_trace_id_dibuat_bila_tidak_ada(self):
        r = self.client.get("/health")
        self.assertTrue(r.headers["X-Trace-ID"])

    def test_data_demo(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            app = create_app(db_path=os.path.join(tmp.name, "demo.db"), seed_demo=True)
            r = app.test_client().get(f"/v1/menu?tanggal={date.today().isoformat()}")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(len(r.get_json()), 3)
        finally:
            tmp.cleanup()


class UjiKuota(DasarUji):
    def test_reservasi_mengurangi_kuota(self):
        m = self.buat_menu()
        self.jadwalkan(m, 10)
        r = self.reservasi("p1", [{"tanggal": TGL, "menu_id": m, "jumlah": 3}])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["status"], "DIRESERVASI")
        self.assertEqual(self.sisa(m), 7)

    def test_kuota_habis_dan_atomik(self):
        a = self.buat_menu("A")
        b = self.buat_menu("B")
        self.jadwalkan(a, 10)
        self.jadwalkan(b, 1)
        r = self.reservasi("p1", [
            {"tanggal": TGL, "menu_id": a, "jumlah": 2},
            {"tanggal": TGL, "menu_id": b, "jumlah": 5},
        ])
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()["kode"], "KUOTA_HABIS")
        self.assertEqual(self.sisa(a), 10)  # item pertama tidak ikut terpotong
        self.assertEqual(self.sisa(b), 1)

    def test_menu_tidak_terjadwal(self):
        m = self.buat_menu()
        r = self.reservasi("p1", [{"tanggal": TGL, "menu_id": m, "jumlah": 1}])
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()["kode"], "MENU_TIDAK_TERJADWAL")

    def test_reservasi_idempoten(self):
        m = self.buat_menu()
        self.jadwalkan(m, 10)
        item = [{"tanggal": TGL, "menu_id": m, "jumlah": 4}]
        self.assertEqual(self.reservasi("p1", item).status_code, 200)
        self.assertEqual(self.reservasi("p1", item).status_code, 200)
        self.assertEqual(self.sisa(m), 6)

    def test_item_kembar_dijumlahkan(self):
        m = self.buat_menu()
        self.jadwalkan(m, 5)
        r = self.reservasi("p1", [
            {"tanggal": TGL, "menu_id": m, "jumlah": 3},
            {"tanggal": TGL, "menu_id": m, "jumlah": 3},
        ])
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.sisa(m), 5)

    def test_pelepasan_mengembalikan_kuota(self):
        m = self.buat_menu()
        self.jadwalkan(m, 10)
        self.reservasi("p1", [{"tanggal": TGL, "menu_id": m, "jumlah": 4}])
        r = self.client.post("/v1/kuota/pelepasan", json={"pesanan_id": "p1"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["status"], "DILEPAS")
        self.assertEqual(self.sisa(m), 10)

    def test_pelepasan_idempoten_dan_tanpa_reservasi(self):
        m = self.buat_menu()
        self.jadwalkan(m, 10)
        self.reservasi("p1", [{"tanggal": TGL, "menu_id": m, "jumlah": 4}])
        for _ in range(2):
            r = self.client.post("/v1/kuota/pelepasan", json={"pesanan_id": "p1"})
            self.assertEqual(r.status_code, 200)
        self.assertEqual(self.sisa(m), 10)
        r = self.client.post("/v1/kuota/pelepasan", json={"pesanan_id": "tidak-ada"})
        self.assertEqual(r.status_code, 200)

    def test_reservasi_setelah_dilepas_ditolak(self):
        m = self.buat_menu()
        self.jadwalkan(m, 10)
        item = [{"tanggal": TGL, "menu_id": m, "jumlah": 1}]
        self.reservasi("p1", item)
        self.client.post("/v1/kuota/pelepasan", json={"pesanan_id": "p1"})
        r = self.reservasi("p1", item)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()["kode"], "RESERVASI_SUDAH_DILEPAS")

    def test_kuota_tidak_boleh_di_bawah_terpakai(self):
        m = self.buat_menu()
        self.jadwalkan(m, 10)
        self.reservasi("p1", [{"tanggal": TGL, "menu_id": m, "jumlah": 6}])
        r = self.client.post("/v1/jadwal", json={"tanggal": TGL, "menu_id": m, "kuota": 3})
        self.assertEqual(r.status_code, 409)

    def test_tanpa_oversell_pada_permintaan_bersamaan(self):
        m = self.buat_menu()
        self.jadwalkan(m, 10)
        hasil = []

        def pesan(n):
            klien = self.app.test_client()
            r = self.reservasi(f"p{n}", [{"tanggal": TGL, "menu_id": m, "jumlah": 1}], client=klien)
            hasil.append(r.status_code)

        utas = [threading.Thread(target=pesan, args=(n,)) for n in range(20)]
        for u in utas:
            u.start()
        for u in utas:
            u.join()
        self.assertEqual(hasil.count(200), 10)
        self.assertEqual(hasil.count(409), 10)
        self.assertEqual(self.sisa(m), 0)


if __name__ == "__main__":
    unittest.main()
