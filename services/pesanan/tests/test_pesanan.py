import os
import tempfile
import threading
import unittest

os.environ.setdefault("LOG_LEVEL", "WARNING")

from app.clients import KuotaDitolak  # noqa: E402
from app.events import PenerbitMemori  # noqa: E402
from app.main import create_app  # noqa: E402

from .fakes import T1, T2, KatalogPalsu, PembayaranPalsu  # noqa: E402

ITEM = [{"tanggal": T1, "menu_id": "menu-a", "jumlah": 2}, {"tanggal": T2, "menu_id": "menu-a", "jumlah": 1}]
TOTAL = 25000 * 2 + 25000  # 75000


class Dasar(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.katalog = KatalogPalsu()
        self.bayar_palsu = PembayaranPalsu()
        self.penerbit = PenerbitMemori()
        self.app = create_app(db_path=os.path.join(self.tmp.name, "p.db"), katalog=self.katalog,
                              pembayaran=self.bayar_palsu, penerbit=self.penerbit, recon_umur=0)
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def pesan(self, kunci="k1", pelanggan="u1", item=None, client=None):
        headers = {"Idempotency-Key": kunci} if kunci else {}
        return (client or self.client).post(
            "/v1/pesanan", json={"pelanggan_id": pelanggan, "item": item or ITEM}, headers=headers)

    def tipe_event(self):
        return [e["tipe"] for e in self.penerbit.terkirim]


class UjiSaga(Dasar):
    def test_sukses(self):
        r = self.pesan()
        self.assertEqual(r.status_code, 201)
        j = r.get_json()
        self.assertEqual(j["status"], "TERKONFIRMASI")
        self.assertEqual(j["total"], TOTAL)
        self.assertEqual(j["item"][0]["harga_satuan"], 25000)
        self.assertEqual(self.katalog.jumlah("reservasi"), 1)
        self.assertEqual(self.katalog.jumlah("pelepasan"), 0)
        self.assertEqual(self.bayar_palsu.panggilan[0][2:], (TOTAL, f"bayar-{j['id']}"))
        self.assertEqual(self.tipe_event(), ["pesanan.dikonfirmasi"])

    def test_kuota_habis(self):
        self.katalog.galat_reservasi = KuotaDitolak("KUOTA_HABIS", "habis")
        j = self.pesan().get_json()
        self.assertEqual(j["status"], "GAGAL")
        self.assertEqual(j["alasan_gagal"], "KUOTA_HABIS")
        self.assertEqual(self.bayar_palsu.jumlah("bayar"), 0)
        self.assertEqual(self.katalog.jumlah("pelepasan"), 0)
        self.assertEqual(self.tipe_event(), ["pesanan.gagal"])

    def test_pembayaran_ditolak_melepas_kuota(self):
        self.bayar_palsu.mode = "ditolak"
        j = self.pesan().get_json()
        self.assertEqual(j["status"], "GAGAL")
        self.assertEqual(j["alasan_gagal"], "PEMBAYARAN_DITOLAK")
        self.assertEqual(self.katalog.jumlah("pelepasan"), 1)
        self.assertEqual(self.tipe_event(), ["pesanan.gagal"])

    def test_sirkuit_terbuka_gagal_cepat_tanpa_rekonsiliasi(self):
        self.bayar_palsu.mode = "tidak_tersedia"
        j = self.pesan().get_json()
        self.assertEqual(j["status"], "GAGAL")
        self.assertEqual(j["alasan_gagal"], "PEMBAYARAN_TIDAK_TERSEDIA")
        self.assertEqual(self.katalog.jumlah("pelepasan"), 1)
        self.assertEqual(self.bayar_palsu.jumlah("cari"), 0)

    def test_tidak_pasti_dan_ternyata_berhasil(self):
        self.bayar_palsu.mode = "tidak_pasti"
        self.bayar_palsu.transaksi.append({"id": "trx-x", "pesanan_id": None, "status": "BERHASIL"})

        original = self.bayar_palsu.bayar

        def bayar_lalu_timeout(pesanan_id, jumlah, kunci, trace_id=None):
            # Pembayaran sebenarnya terproses, tetapi jawabannya tidak sampai.
            self.bayar_palsu.transaksi[0]["pesanan_id"] = pesanan_id
            return original(pesanan_id, jumlah, kunci, trace_id)

        self.bayar_palsu.bayar = bayar_lalu_timeout
        j = self.pesan().get_json()
        self.assertEqual(j["status"], "TERKONFIRMASI")
        self.assertEqual(self.katalog.jumlah("pelepasan"), 0)

    def test_tidak_pasti_dan_tercatat_gagal(self):
        self.bayar_palsu.mode = "tidak_pasti"

        original = self.bayar_palsu.bayar

        def bayar_gagal_tercatat(pesanan_id, jumlah, kunci, trace_id=None):
            self.bayar_palsu.transaksi.append({"id": "trx-g", "pesanan_id": pesanan_id, "status": "GAGAL"})
            return original(pesanan_id, jumlah, kunci, trace_id)

        self.bayar_palsu.bayar = bayar_gagal_tercatat
        j = self.pesan().get_json()
        self.assertEqual(j["status"], "GAGAL")
        self.assertEqual(j["alasan_gagal"], "PEMBAYARAN_DITOLAK")
        self.assertEqual(self.katalog.jumlah("pelepasan"), 1)

    def test_tidak_pasti_tanpa_catatan_lalu_rekonsiliasi_mengembalikan_dana(self):
        self.bayar_palsu.mode = "tidak_pasti"
        j = self.pesan().get_json()
        self.assertEqual(j["status"], "GAGAL")
        self.assertEqual(j["alasan_gagal"], "PEMBAYARAN_TIDAK_PASTI")
        self.assertEqual(self.katalog.jumlah("pelepasan"), 1)
        # Pembayaran ternyata terproses terlambat.
        self.bayar_palsu.transaksi.append(
            {"id": "trx-terlambat", "pesanan_id": j["id"], "jumlah": TOTAL, "status": "BERHASIL"})
        hasil = self.client.post("/v1/rekonsiliasi").get_json()
        self.assertEqual(hasil["dana_dikembalikan"], 1)
        self.assertEqual(self.bayar_palsu.transaksi[0]["status"], "DIKEMBALIKAN")
        # Rekonsiliasi kedua tidak mengulang pekerjaan.
        hasil = self.client.post("/v1/rekonsiliasi").get_json()
        self.assertEqual(hasil["diperiksa"], 0)

    def test_rekonsiliasi_selesai_bila_tidak_ada_catatan_setelah_umur(self):
        self.bayar_palsu.mode = "tidak_pasti"
        self.pesan()
        hasil = self.client.post("/v1/rekonsiliasi").get_json()  # recon_umur=0
        self.assertEqual(hasil["selesai"], 1)
        self.assertEqual(hasil["dana_dikembalikan"], 0)

    def test_rekonsiliasi_menunggu_bila_pembayaran_masih_mati(self):
        self.bayar_palsu.mode = "tidak_pasti"
        self.bayar_palsu.cari_gagal = True
        self.pesan()
        hasil = self.client.post("/v1/rekonsiliasi").get_json()
        self.assertEqual(hasil["selesai"], 0)
        self.bayar_palsu.cari_gagal = False
        self.assertEqual(self.client.post("/v1/rekonsiliasi").get_json()["selesai"], 1)

    def test_pelepasan_gagal_diulang_oleh_rekonsiliasi(self):
        self.bayar_palsu.mode = "ditolak"
        self.katalog.pelepasan_gagal = True
        j = self.pesan().get_json()
        self.assertEqual(j["status"], "GAGAL")
        self.katalog.pelepasan_gagal = False
        hasil = self.client.post("/v1/rekonsiliasi").get_json()
        self.assertEqual(hasil["kuota_dilepas"], 1)
        self.assertEqual(self.client.post("/v1/rekonsiliasi").get_json()["diperiksa"], 0)

    def test_katalog_mati_saat_harga_dihitung(self):
        self.katalog.menu_turun = True
        r = self.pesan()
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.get_json()["kode"], "KATALOG_TIDAK_TERSEDIA")
        self.assertEqual(self.client.get("/v1/pesanan?pelanggan_id=u1").get_json(), [])
        # Tidak ada pesanan tersimpan, jadi kunci yang sama aman dipakai lagi.
        self.katalog.menu_turun = False
        self.assertEqual(self.pesan().get_json()["status"], "TERKONFIRMASI")

    def test_hasil_reservasi_tidak_pasti_melepas_kuota(self):
        from app.clients import KatalogTidakTersedia
        self.katalog.galat_reservasi = KatalogTidakTersedia("timeout")
        j = self.pesan().get_json()
        self.assertEqual(j["alasan_gagal"], "KATALOG_TIDAK_TERSEDIA")
        self.assertEqual(self.katalog.jumlah("pelepasan"), 1)
        self.assertEqual(self.bayar_palsu.jumlah("bayar"), 0)

    def test_menu_tidak_terjadwal(self):
        j = self.pesan(item=[{"tanggal": T1, "menu_id": "menu-zzz", "jumlah": 1}]).get_json()
        self.assertEqual(j["status"], "GAGAL")
        self.assertEqual(j["alasan_gagal"], "MENU_TIDAK_TERJADWAL")
        self.assertEqual(self.katalog.jumlah("reservasi"), 0)


class UjiIdempotensiDanValidasi(Dasar):
    def test_kunci_sama_isi_sama(self):
        a = self.pesan().get_json()
        b = self.pesan().get_json()
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(self.katalog.jumlah("reservasi"), 1)
        self.assertEqual(self.bayar_palsu.jumlah("bayar"), 1)

    def test_kunci_sama_isi_berbeda(self):
        self.pesan()
        r = self.pesan(item=[{"tanggal": T1, "menu_id": "menu-b", "jumlah": 1}])
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()["kode"], "IDEMPOTENCY_KEY_BERBEDA")

    def test_tanpa_kunci(self):
        r = self.pesan(kunci=None)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["kode"], "IDEMPOTENCY_KEY_WAJIB")

    def test_masukan_tidak_valid(self):
        for item in ([], "x", [{"tanggal": "14-12-2026", "menu_id": "a", "jumlah": 1}],
                     [{"tanggal": T1, "menu_id": "", "jumlah": 1}],
                     [{"tanggal": T1, "menu_id": "a", "jumlah": 0}],
                     [{"tanggal": "2026-13-45", "menu_id": "a", "jumlah": 1}]):
            r = self.client.post("/v1/pesanan", json={"pelanggan_id": "u1", "item": item},
                                 headers={"Idempotency-Key": "k"})
            self.assertEqual(r.status_code, 400, item)
        r = self.client.post("/v1/pesanan", json={"item": ITEM}, headers={"Idempotency-Key": "k"})
        self.assertEqual(r.status_code, 400)

    def test_kunci_sama_serentak_hanya_satu_pesanan(self):
        self.katalog.tunda_reservasi = 0.2
        hasil = []

        def kirim():
            hasil.append(self.pesan(client=self.app.test_client()).get_json()["id"])

        utas = [threading.Thread(target=kirim) for _ in range(5)]
        for u in utas:
            u.start()
        for u in utas:
            u.join()
        self.assertEqual(len(set(hasil)), 1)
        self.assertEqual(self.katalog.jumlah("reservasi"), 1)
        self.assertEqual(len(self.client.get("/v1/pesanan?pelanggan_id=u1").get_json()), 1)


class UjiPesananLain(Dasar):
    def test_detail_dan_daftar(self):
        j = self.pesan().get_json()
        self.assertEqual(self.client.get(f"/v1/pesanan/{j['id']}").get_json()["id"], j["id"])
        self.assertEqual(self.client.get("/v1/pesanan/psn-tidak-ada").status_code, 404)
        self.pesan(kunci="k2", pelanggan="u2")
        self.assertEqual(len(self.client.get("/v1/pesanan?pelanggan_id=u1").get_json()), 1)
        self.assertEqual(self.client.get("/v1/pesanan").status_code, 400)
        self.assertEqual(self.client.get("/v1/pesanan?pelanggan_id=u1&status=GAGAL").get_json(), [])
        self.assertEqual(self.client.get("/v1/pesanan?pelanggan_id=u1&status=ASAL").status_code, 400)

    def test_batal_pesanan_terkonfirmasi(self):
        j = self.pesan().get_json()
        r = self.client.post(f"/v1/pesanan/{j['id']}/batal")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["status"], "DIBATALKAN")
        self.assertEqual(self.katalog.jumlah("pelepasan"), 1)
        self.assertEqual(self.bayar_palsu.transaksi[0]["status"], "DIKEMBALIKAN")
        self.assertIn("pesanan.status_berubah", self.tipe_event())
        # idempoten
        self.assertEqual(self.client.post(f"/v1/pesanan/{j['id']}/batal").status_code, 200)
        self.assertEqual(self.katalog.jumlah("pelepasan"), 1)

    def test_batal_pesanan_gagal_ditolak(self):
        self.bayar_palsu.mode = "ditolak"
        j = self.pesan().get_json()
        r = self.client.post(f"/v1/pesanan/{j['id']}/batal")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()["kode"], "TIDAK_DAPAT_DIBATALKAN")

    def test_batal_saat_layanan_mati_tidak_mengubah_status(self):
        j = self.pesan().get_json()
        self.bayar_palsu.pengembalian_gagal = True
        r = self.client.post(f"/v1/pesanan/{j['id']}/batal")
        self.assertEqual(r.status_code, 503)
        self.assertEqual(self.client.get(f"/v1/pesanan/{j['id']}").get_json()["status"], "TERKONFIRMASI")
        self.bayar_palsu.pengembalian_gagal = False
        self.assertEqual(self.client.post(f"/v1/pesanan/{j['id']}/batal").status_code, 200)

    def test_batal_tidak_ditemukan(self):
        self.assertEqual(self.client.post("/v1/pesanan/psn-x/batal").status_code, 404)

    def test_transisi_status_pengantaran(self):
        j = self.pesan().get_json()
        url = f"/v1/pesanan/{j['id']}/status"
        self.assertEqual(self.client.patch(url, json={"status": "DIANTAR"}).status_code, 409)  # loncat
        for s in ("DIKEMAS", "DIANTAR", "DITERIMA"):
            r = self.client.patch(url, json={"status": s})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.get_json()["status"], s)
        self.assertEqual(self.client.patch(url, json={"status": "DITERIMA"}).status_code, 409)
        self.assertEqual(self.client.patch(url, json={"status": "GAGAL"}).status_code, 400)
        self.assertEqual(self.tipe_event().count("pesanan.status_berubah"), 3)

    def test_batal_setelah_dikemas_ditolak(self):
        j = self.pesan().get_json()
        self.client.patch(f"/v1/pesanan/{j['id']}/status", json={"status": "DIKEMAS"})
        self.assertEqual(self.client.post(f"/v1/pesanan/{j['id']}/batal").status_code, 409)

    def test_trace_id_diteruskan(self):
        r = self.client.get("/v1/pesanan/psn-x", headers={"X-Trace-ID": "t-1"})
        self.assertEqual(r.headers["X-Trace-ID"], "t-1")
        self.assertEqual(r.get_json()["trace_id"], "t-1")

    def test_kegagalan_penerbit_tidak_menggagalkan_pesanan(self):
        class Rusak:
            def terbitkan(self, *a, **k):
                raise RuntimeError("Redis mati")

        app = create_app(db_path=os.path.join(self.tmp.name, "r.db"), katalog=self.katalog,
                         pembayaran=self.bayar_palsu, penerbit=Rusak())
        r = app.test_client().post("/v1/pesanan", json={"pelanggan_id": "u", "item": ITEM},
                                   headers={"Idempotency-Key": "k"})
        self.assertEqual(r.get_json()["status"], "TERKONFIRMASI")


if __name__ == "__main__":
    unittest.main()
