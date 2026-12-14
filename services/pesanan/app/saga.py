"""Orkestrasi Saga pemesanan: reservasi kuota -> pembayaran -> konfirmasi, dengan kompensasi."""
from datetime import datetime, timezone

from .clients import (
    KatalogTidakTersedia,
    KuotaDitolak,
    PembayaranDitolak,
    PembayaranTidakPasti,
    PembayaranTidakTersedia,
)
from .events import terbitkan_aman

URUTAN_PENGANTARAN = ["TERKONFIRMASI", "DIKEMAS", "DIANTAR", "DITERIMA"]


class Konteks:
    def __init__(self, katalog, pembayaran, penerbit):
        self.katalog = katalog
        self.pembayaran = pembayaran
        self.penerbit = penerbit

    def terbit(self, tipe, data, trace_id):
        terbitkan_aman(self.penerbit, tipe, data, trace_id)


def sekarang():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ambil_pesanan(db, pesanan_id):
    p = db.execute("SELECT * FROM pesanan WHERE id = ?", (pesanan_id,)).fetchone()
    if p is None:
        return None
    item = db.execute(
        "SELECT tanggal, menu_id, jumlah, harga_satuan FROM item_pesanan "
        "WHERE pesanan_id = ? ORDER BY urutan", (pesanan_id,)
    ).fetchall()
    return {
        "id": p["id"],
        "pelanggan_id": p["pelanggan_id"],
        "status": p["status"],
        "item": [dict(i) for i in item],
        "total": p["total"],
        "alasan_gagal": p["alasan_gagal"],
        "dibuat_pada": p["dibuat_pada"],
    }


def _item_untuk_katalog(psn):
    return [{"tanggal": i["tanggal"], "menu_id": i["menu_id"], "jumlah": i["jumlah"]} for i in psn["item"]]


def _gagal(k, db, psn_id, alasan, trace_id, perlu_rekonsiliasi=False, perlu_lepas=False):
    db.execute(
        "UPDATE pesanan SET status = 'GAGAL', alasan_gagal = ?, perlu_rekonsiliasi = ?, perlu_lepas = ? "
        "WHERE id = ?",
        (alasan, int(perlu_rekonsiliasi), int(perlu_lepas), psn_id),
    )
    k.terbit("pesanan.gagal", {"pesanan_id": psn_id, "alasan": alasan}, trace_id)


def _lepas_kuota(k, db, psn_id, trace_id):
    """Transaksi kompensasi. Mengembalikan True bila berhasil. Bila gagal, ditandai untuk diulang."""
    try:
        k.katalog.pelepasan(psn_id, trace_id)
        return True
    except KatalogTidakTersedia:
        return False


def _konfirmasi(k, db, psn_id, transaksi_id, trace_id):
    db.execute(
        "UPDATE pesanan SET status = 'TERKONFIRMASI', transaksi_id = ? WHERE id = ?",
        (transaksi_id, psn_id),
    )
    psn = ambil_pesanan(db, psn_id)
    k.terbit("pesanan.dikonfirmasi",
             {"pesanan_id": psn_id, "pelanggan_id": psn["pelanggan_id"],
              "item": _item_untuk_katalog(psn), "total": psn["total"]}, trace_id)


def jalankan_saga(k, db, psn_id, trace_id=None):
    psn = ambil_pesanan(db, psn_id)

    # Langkah 1: reservasi kuota di Katalog
    try:
        k.katalog.reservasi(psn_id, _item_untuk_katalog(psn), trace_id)
    except KuotaDitolak as e:
        _gagal(k, db, psn_id, e.kode, trace_id)  # belum ada yang perlu dikompensasi
        return
    except KatalogTidakTersedia:
        # Hasil reservasi tidak diketahui: lepaskan untuk berjaga-jaga (idempoten).
        ok = _lepas_kuota(k, db, psn_id, trace_id)
        _gagal(k, db, psn_id, "KATALOG_TIDAK_TERSEDIA", trace_id, perlu_lepas=not ok)
        return
    db.execute("UPDATE pesanan SET status = 'KUOTA_DIRESERVASI' WHERE id = ?", (psn_id,))

    # Langkah 2: pembayaran (kunci idempotensi diturunkan dari id pesanan, sehingga retry aman)
    try:
        trx = k.pembayaran.bayar(psn_id, psn["total"], f"bayar-{psn_id}", trace_id)
    except PembayaranDitolak:
        ok = _lepas_kuota(k, db, psn_id, trace_id)
        _gagal(k, db, psn_id, "PEMBAYARAN_DITOLAK", trace_id, perlu_lepas=not ok)
        return
    except PembayaranTidakTersedia:
        ok = _lepas_kuota(k, db, psn_id, trace_id)
        _gagal(k, db, psn_id, "PEMBAYARAN_TIDAK_TERSEDIA", trace_id, perlu_lepas=not ok)
        return
    except PembayaranTidakPasti:
        _tangani_tidak_pasti(k, db, psn_id, trace_id)
        return
    _konfirmasi(k, db, psn_id, trx["id"], trace_id)


def _tangani_tidak_pasti(k, db, psn_id, trace_id):
    """Hasil pembayaran tidak diketahui: tanyakan ke Pembayaran sebelum memutuskan."""
    try:
        daftar = k.pembayaran.cari(psn_id, trace_id)
    except PembayaranTidakTersedia:
        daftar = None

    if daftar is not None:
        berhasil = [t for t in daftar if t["status"] == "BERHASIL"]
        if berhasil:
            _konfirmasi(k, db, psn_id, berhasil[0]["id"], trace_id)
            return
        if any(t["status"] == "GAGAL" for t in daftar):
            ok = _lepas_kuota(k, db, psn_id, trace_id)
            _gagal(k, db, psn_id, "PEMBAYARAN_DITOLAK", trace_id, perlu_lepas=not ok)
            return
    # Belum ada catatan, atau Pembayaran tidak terjangkau: batalkan pesanan, tandai untuk rekonsiliasi.
    ok = _lepas_kuota(k, db, psn_id, trace_id)
    _gagal(k, db, psn_id, "PEMBAYARAN_TIDAK_PASTI", trace_id,
           perlu_rekonsiliasi=True, perlu_lepas=not ok)


def rekonsiliasi(k, db, umur_min_detik=300.0, trace_id=None):
    """Menyelesaikan kompensasi yang tertunda dan memeriksa pembayaran yang hasilnya tidak pasti.

    - perlu_lepas: ulangi pelepasan kuota.
    - perlu_rekonsiliasi: bila ternyata ada pembayaran BERHASIL untuk pesanan yang sudah GAGAL,
      kembalikan dananya. Bila tidak ada catatan setelah umur_min_detik, tandai selesai.
    """
    hasil = {"diperiksa": 0, "dana_dikembalikan": 0, "kuota_dilepas": 0, "selesai": 0}
    baris = db.execute(
        "SELECT id, dibuat_pada, perlu_rekonsiliasi, perlu_lepas FROM pesanan "
        "WHERE perlu_rekonsiliasi = 1 OR perlu_lepas = 1"
    ).fetchall()
    for b in baris:
        hasil["diperiksa"] += 1
        if b["perlu_lepas"] and _lepas_kuota(k, db, b["id"], trace_id):
            db.execute("UPDATE pesanan SET perlu_lepas = 0 WHERE id = ?", (b["id"],))
            hasil["kuota_dilepas"] += 1
        if not b["perlu_rekonsiliasi"]:
            continue
        try:
            daftar = k.pembayaran.cari(b["id"], trace_id)
        except PembayaranTidakTersedia:
            continue
        berhasil = [t for t in daftar if t["status"] == "BERHASIL"]
        if berhasil:
            try:
                for t in berhasil:
                    k.pembayaran.pengembalian(t["id"], trace_id)
                    hasil["dana_dikembalikan"] += 1
            except (PembayaranTidakTersedia, PembayaranDitolak):
                continue
            db.execute("UPDATE pesanan SET perlu_rekonsiliasi = 0 WHERE id = ?", (b["id"],))
            hasil["selesai"] += 1
            continue
        umur = (datetime.now(timezone.utc) - datetime.fromisoformat(b["dibuat_pada"])).total_seconds()
        if umur >= umur_min_detik:
            db.execute("UPDATE pesanan SET perlu_rekonsiliasi = 0 WHERE id = ?", (b["id"],))
            hasil["selesai"] += 1
    return hasil
