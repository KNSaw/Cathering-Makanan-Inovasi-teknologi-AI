"""Klien ke Katalog (hanya membaca daftar menu pada suatu tanggal)."""
import requests


class KatalogTidakTersedia(Exception):
    pass


class KlienKatalog:
    def __init__(self, base_url, timeout=2.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def menu_pada(self, tanggal, trace_id=None):
        headers = {"X-Trace-ID": trace_id} if trace_id else {}
        try:
            r = requests.get(self.base_url + "/v1/menu", params={"tanggal": tanggal},
                             headers=headers, timeout=self.timeout)
        except requests.RequestException as e:
            raise KatalogTidakTersedia(str(e)) from e
        if r.status_code != 200:
            raise KatalogTidakTersedia(f"menu -> {r.status_code}")
        return r.json()
