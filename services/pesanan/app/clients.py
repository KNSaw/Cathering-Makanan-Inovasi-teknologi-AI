"""Klien HTTP ke Katalog dan Pembayaran: timeout, retry terbatas, dan circuit breaker."""
import threading
import time

import requests


class KatalogTidakTersedia(Exception):
    pass


class KuotaDitolak(Exception):
    def __init__(self, kode, pesan):
        super().__init__(pesan)
        self.kode = kode


class PembayaranDitolak(Exception):
    pass


class PembayaranTidakPasti(Exception):
    """Permintaan sudah dikirim tetapi hasilnya tidak diketahui (timeout/galat server)."""


class PembayaranTidakTersedia(Exception):
    """Permintaan pasti belum diproses (sirkuit terbuka) atau layanan tidak terjangkau."""


class GalatServer(Exception):
    pass


class SirkuitPemutus:
    """Circuit breaker sederhana: tertutup -> terbuka -> setengah_terbuka (satu percobaan)."""

    def __init__(self, ambang=3, jeda=15.0, waktu=time.monotonic):
        self.ambang = ambang
        self.jeda = jeda
        self.waktu = waktu
        self.keadaan = "tertutup"
        self.gagal_beruntun = 0
        self.dibuka_pada = 0.0
        self.sedang_uji = False
        self._kunci = threading.Lock()

    def boleh_lewat(self):
        with self._kunci:
            if self.keadaan == "tertutup":
                return True
            if self.keadaan == "terbuka" and self.waktu() - self.dibuka_pada >= self.jeda:
                self.keadaan = "setengah_terbuka"
                self.sedang_uji = False
            if self.keadaan == "setengah_terbuka" and not self.sedang_uji:
                self.sedang_uji = True
                return True
            return False

    def catat_sukses(self):
        with self._kunci:
            self.keadaan = "tertutup"
            self.gagal_beruntun = 0
            self.sedang_uji = False

    def catat_gagal(self):
        with self._kunci:
            self.gagal_beruntun += 1
            if self.keadaan == "setengah_terbuka" or self.gagal_beruntun >= self.ambang:
                self.keadaan = "terbuka"
                self.dibuka_pada = self.waktu()
            self.sedang_uji = False


class KlienHttp:
    def __init__(self, base_url, timeout=2.0, percobaan=3, jeda=0.2, tidur=time.sleep):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.percobaan = percobaan
        self.jeda = jeda
        self.tidur = tidur

    def _kirim(self, metode, path, trace_id=None, tambahan_header=None, **kw):
        """Mengirim dengan retry untuk timeout, galat koneksi, dan respons 5xx."""
        headers = {"X-Trace-ID": trace_id} if trace_id else {}
        headers.update(tambahan_header or {})
        terakhir = None
        for i in range(self.percobaan):
            try:
                r = requests.request(metode, self.base_url + path, headers=headers,
                                     timeout=self.timeout, **kw)
                if r.status_code >= 500:
                    raise GalatServer(f"{path} -> {r.status_code}")
                return r
            except (requests.Timeout, requests.ConnectionError, GalatServer) as e:
                terakhir = e
                if i < self.percobaan - 1:
                    self.tidur(self.jeda * (2 ** i))
        raise terakhir


class KlienKatalog(KlienHttp):
    def menu_pada(self, tanggal, trace_id=None):
        try:
            r = self._kirim("GET", "/v1/menu", trace_id, params={"tanggal": tanggal})
        except (requests.RequestException, GalatServer) as e:
            raise KatalogTidakTersedia(str(e)) from e
        if r.status_code != 200:
            raise KatalogTidakTersedia(f"menu -> {r.status_code}")
        return r.json()

    def reservasi(self, pesanan_id, item, trace_id=None):
        try:
            r = self._kirim("POST", "/v1/kuota/reservasi", trace_id,
                            json={"pesanan_id": pesanan_id, "item": item})
        except (requests.RequestException, GalatServer) as e:
            raise KatalogTidakTersedia(str(e)) from e
        if r.status_code == 200:
            return
        if r.status_code == 409:
            j = r.json()
            raise KuotaDitolak(j.get("kode", "KUOTA_DITOLAK"), j.get("pesan", ""))
        raise KatalogTidakTersedia(f"reservasi -> {r.status_code}")

    def pelepasan(self, pesanan_id, trace_id=None):
        try:
            r = self._kirim("POST", "/v1/kuota/pelepasan", trace_id, json={"pesanan_id": pesanan_id})
        except (requests.RequestException, GalatServer) as e:
            raise KatalogTidakTersedia(str(e)) from e
        if r.status_code != 200:
            raise KatalogTidakTersedia(f"pelepasan -> {r.status_code}")


class KlienPembayaran(KlienHttp):
    def __init__(self, base_url, pemutus=None, **kw):
        super().__init__(base_url, **kw)
        self.pemutus = pemutus or SirkuitPemutus()

    def bayar(self, pesanan_id, jumlah, kunci, trace_id=None):
        if not self.pemutus.boleh_lewat():
            raise PembayaranTidakTersedia("sirkuit terbuka: Pembayaran dianggap tidak sehat")
        try:
            r = self._kirim("POST", "/v1/pembayaran", trace_id,
                            tambahan_header={"Idempotency-Key": kunci},
                            json={"pesanan_id": pesanan_id, "jumlah": jumlah})
        except (requests.RequestException, GalatServer) as e:
            self.pemutus.catat_gagal()
            raise PembayaranTidakPasti(str(e)) from e
        self.pemutus.catat_sukses()  # layanan menjawab, apa pun hasil bisnisnya
        if r.status_code == 201:
            return r.json()
        raise PembayaranDitolak(f"pembayaran -> {r.status_code}")

    def cari(self, pesanan_id, trace_id=None):
        try:
            r = self._kirim("GET", "/v1/pembayaran", trace_id, params={"pesanan_id": pesanan_id})
        except (requests.RequestException, GalatServer) as e:
            raise PembayaranTidakTersedia(str(e)) from e
        if r.status_code != 200:
            raise PembayaranTidakTersedia(f"cari -> {r.status_code}")
        return r.json()

    def pengembalian(self, trx_id, trace_id=None):
        try:
            r = self._kirim("POST", f"/v1/pembayaran/{trx_id}/pengembalian", trace_id)
        except (requests.RequestException, GalatServer) as e:
            raise PembayaranTidakTersedia(str(e)) from e
        if r.status_code == 200:
            return r.json()
        if r.status_code in (404, 409):
            raise PembayaranDitolak(f"pengembalian -> {r.status_code}")
        raise PembayaranTidakTersedia(f"pengembalian -> {r.status_code}")
