"""Metrik format Prometheus minimal (hanya pustaka standar): jumlah dan durasi permintaan per rute.

Dipasang dengan pasang_metrik(app, nama_layanan). Endpoint: GET /metrics.
"""
import threading
import time

from flask import Response, g, request

BUCKET = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


class Metrik:
    def __init__(self, layanan):
        self.layanan = layanan
        self._kunci = threading.Lock()
        self._jumlah = {}
        self._hist = {}

    def catat(self, metode, rute, status, durasi):
        with self._kunci:
            k = (metode, rute, str(status))
            self._jumlah[k] = self._jumlah.get(k, 0) + 1
            h = self._hist.setdefault((metode, rute), {"bucket": [0] * len(BUCKET), "sum": 0.0, "count": 0})
            for i, batas in enumerate(BUCKET):
                if durasi <= batas:
                    h["bucket"][i] += 1
            h["sum"] += durasi
            h["count"] += 1

    def teks(self, ekstra=None):
        n = self.layanan
        baris = ["# HELP kateringku_permintaan_total Jumlah permintaan HTTP",
                 "# TYPE kateringku_permintaan_total counter"]
        with self._kunci:
            for (metode, rute, status), v in sorted(self._jumlah.items()):
                baris.append(f'kateringku_permintaan_total{{layanan="{n}",metode="{metode}",rute="{rute}",status="{status}"}} {v}')
            baris += ["# HELP kateringku_durasi_detik Durasi pemrosesan permintaan HTTP",
                      "# TYPE kateringku_durasi_detik histogram"]
            for (metode, rute), h in sorted(self._hist.items()):
                dasar = f'layanan="{n}",metode="{metode}",rute="{rute}"'
                for batas, c in zip(BUCKET, h["bucket"]):
                    baris.append(f'kateringku_durasi_detik_bucket{{{dasar},le="{batas}"}} {c}')
                baris.append(f'kateringku_durasi_detik_bucket{{{dasar},le="+Inf"}} {h["count"]}')
                baris.append(f'kateringku_durasi_detik_sum{{{dasar}}} {h["sum"]:.6f}')
                baris.append(f'kateringku_durasi_detik_count{{{dasar}}} {h["count"]}')
        if ekstra:
            baris += list(ekstra())
        return "\n".join(baris) + "\n"


def pasang_metrik(app, layanan, ekstra=None):
    metrik = Metrik(layanan)
    app.config["METRIK"] = metrik

    @app.before_request
    def mulai_ukur():
        g.metrik_mulai = time.perf_counter()

    @app.after_request
    def catat_ukur(respons):
        if request.path != "/metrics" and "metrik_mulai" in g:
            rute = request.url_rule.rule if request.url_rule else "tidak_dikenal"
            metrik.catat(request.method, rute, respons.status_code, time.perf_counter() - g.metrik_mulai)
        return respons

    @app.get("/metrics")
    def metrics():
        return Response(metrik.teks(ekstra), mimetype="text/plain; version=0.0.4")

    return metrik
