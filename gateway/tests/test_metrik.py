import threading
import unittest

from flask import Flask

from app.metrik import pasang_metrik


def buat(ekstra=None):
    app = Flask(__name__)
    pasang_metrik(app, "uji", ekstra)

    @app.get("/x/<int:n>")
    def x(n):
        return {"n": n}

    return app


class UjiMetrik(unittest.TestCase):
    def test_hitung_per_rute_dan_status(self):
        c = buat().test_client()
        for n in (1, 2, 3):
            c.get(f"/x/{n}")
        c.get("/tidak-ada")
        teks = c.get("/metrics").get_data(as_text=True)
        self.assertIn('kateringku_permintaan_total{layanan="uji",metode="GET",rute="/x/<int:n>",status="200"} 3', teks)
        self.assertIn('rute="tidak_dikenal",status="404"} 1', teks)  # rute dinormalkan, tidak meledakkan label

    def test_histogram_kumulatif_dan_inf_sama_dengan_count(self):
        c = buat().test_client()
        for _ in range(5):
            c.get("/x/1")
        teks = c.get("/metrics").get_data(as_text=True)
        baris = [b for b in teks.splitlines() if b.startswith("kateringku_durasi_detik_bucket") and 'rute="/x/<int:n>"' in b]
        nilai = [int(b.rsplit(" ", 1)[1]) for b in baris]
        self.assertEqual(nilai, sorted(nilai))  # kumulatif: tidak pernah turun
        self.assertEqual(nilai[-1], 5)
        self.assertIn('kateringku_durasi_detik_count{layanan="uji",metode="GET",rute="/x/<int:n>"} 5', teks)

    def test_endpoint_metrics_tidak_dihitung(self):
        c = buat().test_client()
        c.get("/metrics")
        c.get("/metrics")
        self.assertNotIn('rute="/metrics"', c.get("/metrics").get_data(as_text=True))

    def test_baris_ekstra(self):
        c = buat(lambda: ["# TYPE kateringku_uji gauge", 'kateringku_uji{layanan="uji"} 1']).test_client()
        self.assertIn('kateringku_uji{layanan="uji"} 1', c.get("/metrics").get_data(as_text=True))

    def test_content_type(self):
        r = buat().test_client().get("/metrics")
        self.assertTrue(r.headers["Content-Type"].startswith("text/plain"))

    def test_hitungan_serentak_konsisten(self):
        app = buat()

        def kerja():
            c = app.test_client()
            for _ in range(25):
                c.get("/x/1")

        utas = [threading.Thread(target=kerja) for _ in range(8)]
        for u in utas:
            u.start()
        for u in utas:
            u.join()
        self.assertIn('status="200"} 200', app.test_client().get("/metrics").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
