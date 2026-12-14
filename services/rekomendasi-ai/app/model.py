"""Model rekomendasi: aturan statistik sederhana (bukan pembelajaran mesin).

Skor = 0,7 x porsi pilihan pribadi + 0,3 x porsi popularitas seluruh pelanggan.
Pelanggan tanpa riwayat memakai popularitas saja (cold start). Tanpa data sama sekali,
menu diurutkan berdasarkan sisa kuota terbanyak.
Bobot dan versi dibaca dari berkas model berversi di folder model/. Versi dicantumkan pada setiap respons (VERSI_MODEL)
dan dinaikkan setiap bobot atau aturan berubah.
Keterbatasan: tidak memahami selera di luar riwayat, tidak mempertimbangkan kategori,
alergen, atau musim, dan data awal sedikit sehingga hasil kasar.
"""

import json
import os

DIR_MODEL = os.environ.get("MODEL_DIR", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "model"))
BERKAS_MODEL = os.environ.get("MODEL_FILE", "aturan-statistik-1.0.0.json")


def muat_model(path=None):
    """Membaca berkas model berversi dan memvalidasi bobotnya."""
    path = path or os.path.join(DIR_MODEL, BERKAS_MODEL)
    with open(path, encoding="utf-8") as f:
        m = json.load(f)
    for kunci in ("versi", "bobot_pribadi", "bobot_populer"):
        if kunci not in m:
            raise ValueError(f"berkas model tanpa field '{kunci}'")
    bp, bg = m["bobot_pribadi"], m["bobot_populer"]
    if not (0 <= bp <= 1 and 0 <= bg <= 1) or abs(bp + bg - 1) > 1e-9:
        raise ValueError("bobot_pribadi dan bobot_populer harus bernilai 0 sampai 1 dan berjumlah 1")
    return m


MODEL = muat_model()
VERSI_MODEL = MODEL["versi"]
BOBOT_PRIBADI = MODEL["bobot_pribadi"]
BOBOT_POPULER = MODEL["bobot_populer"]


def beri_peringkat(menu_tersedia, pribadi, populer, limit=3):
    """menu_tersedia: daftar dict dari Katalog (id, nama, sisa_kuota). pribadi/populer: {menu_id: jumlah}."""
    total_pribadi = sum(pribadi.values())
    total_populer = sum(populer.values())
    if total_pribadi:
        metode = "riwayat_pilihan"
    elif total_populer:
        metode = "populer"
    else:
        metode = "tanpa_data"

    hasil = []
    for m in menu_tersedia:
        if m.get("sisa_kuota", 0) <= 0:
            continue
        sp = pribadi.get(m["id"], 0) / total_pribadi if total_pribadi else 0.0
        sg = populer.get(m["id"], 0) / total_populer if total_populer else 0.0
        skor = BOBOT_PRIBADI * sp + BOBOT_POPULER * sg if total_pribadi else sg
        if sp > 0:
            alasan = "Mirip dengan menu yang sering Anda pilih"
        elif sg > 0:
            alasan = "Populer di pelanggan lain"
        else:
            alasan = "Tersedia pada tanggal ini"
        hasil.append({"menu_id": m["id"], "nama": m.get("nama", ""), "skor": round(skor, 3),
                      "alasan": alasan, "_sisa": m.get("sisa_kuota", 0)})
    hasil.sort(key=lambda x: (-x["skor"], -x["_sisa"], x["nama"]))
    for h in hasil:
        del h["_sisa"]
    return metode, hasil[:limit]
