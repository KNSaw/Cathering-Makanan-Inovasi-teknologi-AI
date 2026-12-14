import os
import tempfile
import threading
import time
import unittest

os.environ.setdefault("LOG_LEVEL", "WARNING")

from app.events import PenerbitMemori  # noqa: E402
from app.main import create_app  # noqa: E402


class DasarUji(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.penerbit = PenerbitMemori()
        self.app = create_app(db_path=os.path.join(self.tmp.name, "p.db"), penerbit=self.penerbit)
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def bayar(self, kunci="k1", pesanan_id="p1", jumlah=50000, client=None, **tambahan):
        body = {"pesanan_id": pesanan_id, "jumlah": jumlah, **tambahan}
        headers = {"Idempotency-Key": kunci} if kunci else {}
        return (client or self.client).post("/v1/pembayaran", json=body, headers=headers)

    def atur_mode(self, mode, **kw):
        r = self.client.put("/v1/simulasi", json={"mode": mode, **kw})
        self.assertEqual(r.status_code, 200)

    def tipe_event(self):
        return [e["tipe"] for e in self.penerbit.terkirim]


class UjiBayar(DasarUji):
    def test_health(self):
        self.assertEqual(self.client.get("/health").status_code, 200)

    def test_bayar_berhasil(self):
        r = self.bayar()
        self.assertEqual(r.status_code, 201)
        j = r.get_json()
        self.assertEqual(j["status"], "BERHASIL")
        self.assertTrue(j["id"].startswith("trx-"))
        self.assertEqual(self.tipe_event(), ["pembayaran.berhasil"])
        self.assertEqual(self.penerbit.terkirim[0]["data"]["pesanan_id"], "p1")

    def test_event_membawa_trace_id(self):
        self.client.post("/v1/pembayaran", json={"pesanan_id": "p1", "jumlah": 1},
                         headers={"Idempotency-Key": "k", "X-Trace-ID": "trace-xyz"})
        self.assertEqual(self.penerbit.terkirim[0]["trace_id"], "trace-xyz")

    def test_tanpa_idempotency_key(self):
        r = self.bayar(kunci=None)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["kode"], "IDEMPOTENCY_KEY_WAJIB")

    def test_masukan_tidak_valid(self):
        self.assertEqual(self.bayar(jumlah=0).status_code, 400)
        self.assertEqual(self.bayar(jumlah="100").status_code, 400)
        self.assertEqual(self.bayar(pesanan_id="").status_code, 400)
        self.assertEqual(self.bayar(metode="cek").status_code, 400)

    def test_idempoten_kunci_sama(self):
        a = self.bayar().get_json()
        b = self.bayar().get_json()
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(self.tipe_event(), ["pembayaran.berhasil"])  # event tidak ganda

    def test_kunci_sama_isi_berbeda_ditolak(self):
        self.bayar(jumlah=50000)
        r = self.bayar(jumlah=60000)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()["kode"], "IDEMPOTENCY_KEY_BERBEDA")

    def test_mode_gagal(self):
        self.atur_mode("gagal")
        r = self.bayar()
        self.assertEqual(r.status_code, 402)
        j = r.get_json()
        self.assertEqual(j["kode"], "PEMBAYARAN_DITOLAK")
        self.assertTrue(j["transaksi_id"])
        self.assertEqual(self.tipe_event(), ["pembayaran.gagal"])

    def test_ulang_pembayaran_gagal_tetap_gagal(self):
        self.atur_mode("gagal")
        self.bayar()
        self.atur_mode("berhasil")
        r = self.bayar()  # kunci sama: hasil lama diulang, tidak diproses ulang
        self.assertEqual(r.status_code, 402)
        self.assertEqual(self.tipe_event(), ["pembayaran.gagal"])

    def test_mode_lambat(self):
        self.atur_mode("lambat", detik=0.3)
        mulai = time.perf_counter()
        r = self.bayar()
        self.assertEqual(r.status_code, 201)
        self.assertGreaterEqual(time.perf_counter() - mulai, 0.3)

    def test_simulasi_tidak_valid(self):
        self.assertEqual(self.client.put("/v1/simulasi", json={"mode": "acak"}).status_code, 400)
        self.assertEqual(self.client.put("/v1/simulasi", json={"mode": "lambat", "detik": 99}).status_code, 400)

    def test_kunci_sama_serentak_hanya_satu_transaksi(self):
        hasil = []

        def kirim():
            hasil.append(self.bayar(client=self.app.test_client()).get_json()["id"])

        utas = [threading.Thread(target=kirim) for _ in range(10)]
        for u in utas:
            u.start()
        for u in utas:
            u.join()
        self.assertEqual(len(set(hasil)), 1)
        self.assertEqual(self.tipe_event(), ["pembayaran.berhasil"])


class UjiDetailDanPengembalian(DasarUji):
    def test_detail_transaksi(self):
        trx = self.bayar().get_json()
        r = self.client.get(f"/v1/pembayaran/{trx['id']}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["pesanan_id"], "p1")
        self.assertEqual(self.client.get("/v1/pembayaran/trx-tidak-ada").status_code, 404)

    def test_daftar_by_pesanan(self):
        self.bayar(kunci="a", pesanan_id="pA")
        self.bayar(kunci="b", pesanan_id="pB")
        r = self.client.get("/v1/pembayaran?pesanan_id=pA")
        self.assertEqual([t["pesanan_id"] for t in r.get_json()], ["pA"])
        self.assertEqual(self.client.get("/v1/pembayaran").status_code, 400)
        self.assertEqual(self.client.get("/v1/pembayaran?pesanan_id=tidak-ada").get_json(), [])

    def test_pengembalian(self):
        trx = self.bayar().get_json()
        r = self.client.post(f"/v1/pembayaran/{trx['id']}/pengembalian")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["status"], "DIKEMBALIKAN")
        self.assertEqual(self.tipe_event(), ["pembayaran.berhasil", "pembayaran.dikembalikan"])

    def test_pengembalian_idempoten(self):
        trx = self.bayar().get_json()
        for _ in range(2):
            r = self.client.post(f"/v1/pembayaran/{trx['id']}/pengembalian")
            self.assertEqual(r.status_code, 200)
        self.assertEqual(self.tipe_event().count("pembayaran.dikembalikan"), 1)

    def test_pengembalian_transaksi_gagal_ditolak(self):
        self.atur_mode("gagal")
        trx_id = self.bayar().get_json()["transaksi_id"]
        r = self.client.post(f"/v1/pembayaran/{trx_id}/pengembalian")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()["kode"], "TIDAK_DAPAT_DIKEMBALIKAN")

    def test_pengembalian_tidak_ditemukan(self):
        self.assertEqual(self.client.post("/v1/pembayaran/trx-x/pengembalian").status_code, 404)

    def test_kegagalan_penerbit_tidak_menggagalkan_pembayaran(self):
        class PenerbitRusak:
            def terbitkan(self, *a, **k):
                raise RuntimeError("Redis mati")

        app = create_app(db_path=os.path.join(self.tmp.name, "rusak.db"), penerbit=PenerbitRusak())
        r = app.test_client().post("/v1/pembayaran", json={"pesanan_id": "p", "jumlah": 1},
                                   headers={"Idempotency-Key": "k"})
        self.assertEqual(r.status_code, 201)


if __name__ == "__main__":
    unittest.main()
