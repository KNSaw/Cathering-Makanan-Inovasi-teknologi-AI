"""JWT HS256 minimal (hanya pustaka standar). Untuk produksi gunakan PyJWT."""
import base64
import hashlib
import hmac
import json
import time


class TokenTidakValid(Exception):
    kode = "TOKEN_TIDAK_VALID"


class TokenKedaluwarsa(TokenTidakValid):
    kode = "TOKEN_KEDALUWARSA"


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _tak_b64(teks):
    return base64.urlsafe_b64decode(teks + "=" * (-len(teks) % 4))


def _tanda(bagian, rahasia):
    return _b64(hmac.new(rahasia.encode(), bagian.encode(), hashlib.sha256).digest())


def buat_token(muatan, rahasia, berlaku_detik=3600, sekarang=time.time):
    header = {"alg": "HS256", "typ": "JWT"}
    isi = dict(muatan)
    isi["iat"] = int(sekarang())
    isi["exp"] = int(sekarang() + berlaku_detik)
    bagian = _b64(json.dumps(header, sort_keys=True).encode()) + "." + _b64(json.dumps(isi, sort_keys=True).encode())
    return bagian + "." + _tanda(bagian, rahasia)


def baca_token(token, rahasia, sekarang=time.time):
    try:
        h64, p64, tanda = token.split(".")
        header = json.loads(_tak_b64(h64))
        if not isinstance(header, dict) or header.get("alg") != "HS256":  # tolak alg lain, termasuk "none"
            raise TokenTidakValid("algoritma tidak didukung")
        if not hmac.compare_digest(_tanda(h64 + "." + p64, rahasia), tanda):
            raise TokenTidakValid("tanda tangan salah")
        isi = json.loads(_tak_b64(p64))
    except TokenTidakValid:
        raise
    except Exception as e:
        raise TokenTidakValid("token rusak") from e
    exp = isi.get("exp") if isinstance(isi, dict) else None
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        raise TokenTidakValid("token tanpa masa berlaku")
    if sekarang() >= exp:
        raise TokenKedaluwarsa("token kedaluwarsa")
    return isi
