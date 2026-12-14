import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.clients import (
    KatalogTidakTersedia,
    KlienKatalog,
    KlienPembayaran,
    KuotaDitolak,
    PembayaranDitolak,
    PembayaranTidakPasti,
    PembayaranTidakTersedia,
    SirkuitPemutus,
)


class ServerPalsu:
    """Server HTTP kecil dengan respons yang dapat diatur, untuk menguji klien sungguhan."""

    def __init__(self):
        self.status = 200
        self.body = {}
        self.tunda = 0.0
        self.permintaan = []
        palsu = self

        class Handler(BaseHTTPRequestHandler):
            def _layani(self):
                panjang = int(self.headers.get("Content-Length", 0))
                self.rfile.read(panjang)
                palsu.permintaan.append((self.command, self.path, {k.lower(): v for k, v in self.headers.items()}))
                if palsu.tunda:
                    time.sleep(palsu.tunda)
                isi = json.dumps(palsu.body).encode()
                self.send_response(palsu.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(isi)))
                self.end_headers()
                try:
                    self.wfile.write(isi)
                except OSError:
                    pass

            do_GET = do_POST = do_PUT = _layani

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tutup(self):
        self.server.shutdown()
        self.server.server_close()


class DasarKlien(unittest.TestCase):
    def setUp(self):
        self.srv = ServerPalsu()
        self.addCleanup(self.srv.tutup)


class UjiKlienKatalog(DasarKlien):
    def klien(self, **kw):
        return KlienKatalog(self.srv.url, timeout=kw.pop("timeout", 1.0), percobaan=3, jeda=0, tidur=lambda s: None)

    def test_menu_pada(self):
        self.srv.body = [{"id": "menu-a", "harga": 1}]
        self.assertEqual(self.klien().menu_pada("2026-12-14")[0]["id"], "menu-a")

    def test_reservasi_ok_dan_header_trace(self):
        self.klien().reservasi("p1", [], trace_id="abc")
        self.assertEqual(self.srv.permintaan[0][2].get("x-trace-id"), "abc")

    def test_reservasi_ditolak_409(self):
        self.srv.status, self.srv.body = 409, {"kode": "KUOTA_HABIS", "pesan": "habis"}
        with self.assertRaises(KuotaDitolak) as cm:
            self.klien().reservasi("p1", [])
        self.assertEqual(cm.exception.kode, "KUOTA_HABIS")
        self.assertEqual(len(self.srv.permintaan), 1)  # 409 tidak diulang

    def test_galat_server_diulang_lalu_menyerah(self):
        self.srv.status = 500
        with self.assertRaises(KatalogTidakTersedia):
            self.klien().pelepasan("p1")
        self.assertEqual(len(self.srv.permintaan), 3)

    def test_timeout(self):
        self.srv.tunda = 0.5
        with self.assertRaises(KatalogTidakTersedia):
            self.klien(timeout=0.1).pelepasan("p1")

    def test_tidak_terjangkau(self):
        klien = KlienKatalog("http://127.0.0.1:1", timeout=0.2, percobaan=2, jeda=0, tidur=lambda s: None)
        with self.assertRaises(KatalogTidakTersedia):
            klien.menu_pada("2026-12-14")


class UjiKlienPembayaran(DasarKlien):
    def klien(self, pemutus=None, timeout=1.0):
        return KlienPembayaran(self.srv.url, pemutus=pemutus, timeout=timeout, percobaan=3, jeda=0,
                               tidur=lambda s: None)

    def test_bayar_berhasil_membawa_idempotency_key(self):
        self.srv.status, self.srv.body = 201, {"id": "trx-1", "status": "BERHASIL"}
        self.assertEqual(self.klien().bayar("p1", 100, "kunci-1")["id"], "trx-1")
        self.assertEqual(self.srv.permintaan[0][2].get("idempotency-key"), "kunci-1")

    def test_bayar_ditolak_402_tidak_diulang(self):
        self.srv.status = 402
        with self.assertRaises(PembayaranDitolak):
            self.klien().bayar("p1", 100, "k")
        self.assertEqual(len(self.srv.permintaan), 1)

    def test_bayar_galat_server_menjadi_tidak_pasti(self):
        self.srv.status = 500
        with self.assertRaises(PembayaranTidakPasti):
            self.klien().bayar("p1", 100, "k")
        self.assertEqual(len(self.srv.permintaan), 3)  # retry dengan kunci yang sama

    def test_bayar_timeout_menjadi_tidak_pasti(self):
        self.srv.tunda = 0.5
        with self.assertRaises(PembayaranTidakPasti):
            self.klien(timeout=0.1).bayar("p1", 100, "k")

    def test_sirkuit_terbuka_setelah_gagal_beruntun_dan_tidak_memanggil_server(self):
        self.srv.status = 500
        pemutus = SirkuitPemutus(ambang=2, jeda=60)
        klien = self.klien(pemutus)
        for _ in range(2):
            with self.assertRaises(PembayaranTidakPasti):
                klien.bayar("p1", 100, "k")
        sebelum = len(self.srv.permintaan)
        with self.assertRaises(PembayaranTidakTersedia):
            klien.bayar("p1", 100, "k")
        self.assertEqual(len(self.srv.permintaan), sebelum)  # gagal cepat, tidak ada panggilan

    def test_cari_dan_pengembalian(self):
        self.srv.body = [{"id": "trx-1", "status": "BERHASIL"}]
        self.assertEqual(self.klien().cari("p1")[0]["id"], "trx-1")
        self.srv.body = {"id": "trx-1", "status": "DIKEMBALIKAN"}
        self.assertEqual(self.klien().pengembalian("trx-1")["status"], "DIKEMBALIKAN")
        self.srv.status = 409
        with self.assertRaises(PembayaranDitolak):
            self.klien().pengembalian("trx-1")
        self.srv.status = 500
        with self.assertRaises(PembayaranTidakTersedia):
            self.klien().cari("p1")


class UjiSirkuitPemutus(unittest.TestCase):
    def setUp(self):
        self.t = 0.0
        self.cb = SirkuitPemutus(ambang=3, jeda=10, waktu=lambda: self.t)

    def test_buka_setelah_ambang(self):
        for _ in range(2):
            self.cb.catat_gagal()
        self.assertTrue(self.cb.boleh_lewat())
        self.cb.catat_gagal()
        self.assertFalse(self.cb.boleh_lewat())

    def test_sukses_mereset_hitungan(self):
        self.cb.catat_gagal()
        self.cb.catat_gagal()
        self.cb.catat_sukses()
        self.cb.catat_gagal()
        self.assertTrue(self.cb.boleh_lewat())

    def test_setengah_terbuka_satu_percobaan_lalu_tutup_bila_sukses(self):
        for _ in range(3):
            self.cb.catat_gagal()
        self.t = 11
        self.assertTrue(self.cb.boleh_lewat())   # percobaan uji
        self.assertFalse(self.cb.boleh_lewat())  # yang lain ditahan
        self.cb.catat_sukses()
        self.assertTrue(self.cb.boleh_lewat())

    def test_setengah_terbuka_gagal_membuka_lagi(self):
        for _ in range(3):
            self.cb.catat_gagal()
        self.t = 11
        self.assertTrue(self.cb.boleh_lewat())
        self.cb.catat_gagal()
        self.assertFalse(self.cb.boleh_lewat())
        self.t = 22
        self.assertTrue(self.cb.boleh_lewat())


if __name__ == "__main__":
    unittest.main()
