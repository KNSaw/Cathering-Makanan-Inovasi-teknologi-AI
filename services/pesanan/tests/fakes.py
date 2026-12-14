"""Klien palsu untuk menguji Saga tanpa jaringan."""
import threading
import time

from app.clients import (
    KatalogTidakTersedia,
    PembayaranDitolak,
    PembayaranTidakPasti,
    PembayaranTidakTersedia,
)

T1, T2 = "2026-12-14", "2026-12-15"


class KatalogPalsu:
    def __init__(self):
        self.menu = {
            T1: [{"id": "menu-a", "harga": 25000, "sisa_kuota": 10}, {"id": "menu-b", "harga": 20000, "sisa_kuota": 10}],
            T2: [{"id": "menu-a", "harga": 25000, "sisa_kuota": 10}],
        }
        self.menu_turun = False
        self.galat_reservasi = None
        self.pelepasan_gagal = False
        self.tunda_reservasi = 0.0
        self.panggilan = []
        self._kunci = threading.Lock()

    def jumlah(self, nama):
        return sum(1 for p in self.panggilan if p[0] == nama)

    def menu_pada(self, tanggal, trace_id=None):
        if self.menu_turun:
            raise KatalogTidakTersedia("mati")
        return self.menu.get(tanggal, [])

    def reservasi(self, pesanan_id, item, trace_id=None):
        with self._kunci:
            self.panggilan.append(("reservasi", pesanan_id))
        if self.tunda_reservasi:
            time.sleep(self.tunda_reservasi)
        if self.galat_reservasi:
            raise self.galat_reservasi

    def pelepasan(self, pesanan_id, trace_id=None):
        with self._kunci:
            self.panggilan.append(("pelepasan", pesanan_id))
        if self.pelepasan_gagal:
            raise KatalogTidakTersedia("mati")


class PembayaranPalsu:
    def __init__(self):
        self.mode = "berhasil"  # berhasil, ditolak, tidak_pasti, tidak_tersedia
        self.transaksi = []
        self.cari_gagal = False
        self.pengembalian_gagal = False
        self.panggilan = []

    def jumlah(self, nama):
        return sum(1 for p in self.panggilan if p[0] == nama)

    def bayar(self, pesanan_id, jumlah, kunci, trace_id=None):
        self.panggilan.append(("bayar", pesanan_id, jumlah, kunci))
        if self.mode == "berhasil":
            t = {"id": f"trx-{len(self.transaksi) + 1}", "pesanan_id": pesanan_id, "jumlah": jumlah, "status": "BERHASIL"}
            self.transaksi.append(t)
            return t
        if self.mode == "ditolak":
            raise PembayaranDitolak("ditolak")
        if self.mode == "tidak_pasti":
            raise PembayaranTidakPasti("timeout")
        raise PembayaranTidakTersedia("sirkuit terbuka")

    def cari(self, pesanan_id, trace_id=None):
        self.panggilan.append(("cari", pesanan_id))
        if self.cari_gagal:
            raise PembayaranTidakTersedia("mati")
        return [t for t in self.transaksi if t["pesanan_id"] == pesanan_id]

    def pengembalian(self, trx_id, trace_id=None):
        self.panggilan.append(("pengembalian", trx_id))
        if self.pengembalian_gagal:
            raise PembayaranTidakTersedia("mati")
        for t in self.transaksi:
            if t["id"] == trx_id:
                t["status"] = "DIKEMBALIKAN"
                return t
        raise PembayaranDitolak("tidak ada")
