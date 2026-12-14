"""Klien HTTP dari Gateway ke layanan internal."""
import requests


class HuluTidakTersedia(Exception):
    pass


class HuluHttp:
    def __init__(self, urls, timeout=2.0):
        self.urls = {k: v.rstrip("/") for k, v in urls.items()}
        self.timeout = timeout

    def panggil(self, layanan, metode, path, trace_id=None, params=None, json=None, headers=None):
        """Mengembalikan (status, isi_json). Galat jaringan atau 5xx tanpa format galat -> HuluTidakTersedia."""
        h = dict(headers or {})
        if trace_id:
            h["X-Trace-ID"] = trace_id
        try:
            r = requests.request(metode, self.urls[layanan] + path, params=params, json=json,
                                 headers=h, timeout=self.timeout)
        except requests.RequestException as e:
            raise HuluTidakTersedia(f"{layanan}: {e}") from e
        try:
            isi = r.json()
        except ValueError:
            isi = None
        if r.status_code >= 500 and not (isinstance(isi, dict) and "kode" in isi):
            raise HuluTidakTersedia(f"{layanan} -> {r.status_code}")
        return r.status_code, isi
