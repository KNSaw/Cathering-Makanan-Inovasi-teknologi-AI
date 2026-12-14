import logging
import os
import tempfile
import threading
import unittest

os.environ.setdefault("LOG_LEVEL", "WARNING")

from app.konsumen import proses_pesan, satu_putaran  # noqa: E402
from app.main import create_app  # noqa: E402
from app.pemroses import proses_event, rupiah, susun_pesan  # noqa: E402


def event(tipe, eid="e1", **data):
    return {"event_id": eid, "tipe": tipe, "versi": 1, "waktu": "2026-12-11T10:00:00+00:00",
            "trace_id": "t-1", "data": data}


class Dasar(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "n.db")
        self.app = create_app(db_path=self.db)
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def daftar(self, pesanan_id=None):
        url = "/v1/notifikasi" + (f"?pesanan_id={pesanan_id}" if pesanan_id else "")
        return self.client.get(url).get_json()


class UjiPemroses(Dasar):
    def test_health(self):
        self.assertEqual(self.client.get("/health").status_code, 200)

    def test_rupiah(self):
        self.assertEqual(rupiah(1250000), "Rp1.250.000")

    def test_semua_tipe_event_dikenal(self):
        for tipe in ("pesanan.dikonfirmasi", "pesanan.gagal", "pesanan.status_berubah",
                     "pembayaran.berhasil", "pembayaran.gagal", "pembayaran.dikembalikan"):
            self.assertIsNotNone(susun_pesan(event(tipe, pesanan_id="p1")), tipe)
        self.assertIsNone(susun_pesan(event("tipe.asing")))

    def test_konfirmasi_menyimpan_notifikasi(self):
        self.assertTrue(proses_event(self.db, event("pesanan.dikonfirmasi", pesanan_id="p1", total=75000)))
        n = self.daftar("p1")
        self.assertEqual(len(n), 1)
        self.assertEqual(n[0]["jenis"], "KONFIRMASI_PESANAN")
        self.assertIn("Rp75.000", n[0]["pesan"])

    def test_idempoten_event_sama(self):
        e = event("pesanan.gagal", pesanan_id="p1", alasan="KUOTA_HABIS")
        self.assertTrue(proses_event(self.db, e))
        self.assertFalse(proses_event(self.db, e))
        self.assertEqual(len(self.daftar("p1")), 1)

    def test_event_tak_dikenal_atau_tanpa_id_diabaikan(self):
        self.assertFalse(proses_event(self.db, event("tipe.asing")))
        e = event("pesanan.gagal", pesanan_id="p1")
        e["event_id"] = None
        self.assertFalse(proses_event(self.db, e))
        self.assertEqual(self.daftar(), [])

    def test_filter_per_pesanan(self):
        proses_event(self.db, event("pembayaran.berhasil", eid="a", pesanan_id="pA"))
        proses_event(self.db, event("pembayaran.berhasil", eid="b", pesanan_id="pB"))
        self.assertEqual(len(self.daftar()), 2)
        self.assertEqual(len(self.daftar("pA")), 1)

    def test_endpoint_event_manual(self):
        r = self.client.post("/v1/event", json=event("pesanan.status_berubah", pesanan_id="p1", status="DIANTAR"))
        self.assertEqual(r.get_json(), {"diproses": True})
        r = self.client.post("/v1/event", json=event("pesanan.status_berubah", pesanan_id="p1", status="DIANTAR"))
        self.assertEqual(r.get_json(), {"diproses": False})
        self.assertEqual(self.client.post("/v1/event", json={"x": 1}).status_code, 400)

    def test_pemrosesan_serentak_event_sama(self):
        e = event("pembayaran.berhasil", pesanan_id="p1")
        hasil = []

        def kerja():
            hasil.append(proses_event(self.db, e))

        utas = [threading.Thread(target=kerja) for _ in range(8)]
        for u in utas:
            u.start()
        for u in utas:
            u.join()
        self.assertEqual(hasil.count(True), 1)
        self.assertEqual(len(self.daftar("p1")), 1)


class RedisPalsu:
    def __init__(self, pesan):
        self.pesan = list(pesan)
        self.acked = []

    def xreadgroup(self, grup, nama, streams, count=10, block=0):
        batch, self.pesan = self.pesan[:count], self.pesan[count:]
        return [("kateringku.events", batch)] if batch else []

    def xack(self, stream, grup, msg_id):
        self.acked.append(msg_id)


class UjiKonsumen(Dasar):
    log = logging.getLogger("notifikasi")

    def test_pesan_valid_diproses_dan_di_ack(self):
        import json
        klien = RedisPalsu([("1-0", {"event": json.dumps(event("pesanan.gagal", pesanan_id="p1", alasan="X"))})])
        n = satu_putaran(klien, "g", "c", lambda ev: proses_event(self.db, ev), self.log)
        self.assertEqual(n, 1)
        self.assertEqual(klien.acked, ["1-0"])
        self.assertEqual(len(self.daftar("p1")), 1)

    def test_pesan_rusak_di_ack_tanpa_diproses(self):
        klien = RedisPalsu([("1-0", {"event": "bukan json"}), ("2-0", {})])
        satu_putaran(klien, "g", "c", lambda ev: self.fail("tidak boleh dipanggil"), self.log)
        self.assertEqual(klien.acked, ["1-0", "2-0"])

    def test_penangan_gagal_tidak_di_ack(self):
        import json

        def rusak(_ev):
            raise RuntimeError("DB mati")

        klien = RedisPalsu([])
        ok = proses_pesan(klien, "s", "g", "1-0", {"event": json.dumps(event("pesanan.gagal"))}, rusak, self.log)
        self.assertFalse(ok)
        self.assertEqual(klien.acked, [])

    def test_stream_kosong(self):
        self.assertEqual(satu_putaran(RedisPalsu([]), "g", "c", lambda ev: None, self.log), 0)


if __name__ == "__main__":
    unittest.main()
