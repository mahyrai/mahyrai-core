"""Test data per run — diisi dashboard, fallback ke default saat run dari CLI.

Dashboard menyuntikkan env saat start run:
  TC_VARS   = JSON {"nomor": "...", "otp_salah": "...", ...}
  TC_<KEY>  = nilai per key (mis. TC_NOMOR)

Contoh di test:
    import tcdata
    PHONE = tcdata.get("nomor", "083825494574")
"""
import json
import os

_cache = None


def _all():
    global _cache
    if _cache is None:
        raw = os.environ.get("TC_VARS")
        try:
            _cache = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            _cache = {}
    return _cache


def get(key, default=None):
    """Nilai test data `key` dari dashboard; `default` kalau kosong/tidak ada."""
    val = _all().get(key)
    if val in (None, ""):
        val = os.environ.get("TC_" + key.upper())
    return default if val in (None, "") else val


LOCK_SERVICES = ("Telepon", "SMS", "Data Internet", "M-Banking")
LOCK_ALWAYS = "Data Internet"      # app selalu mengunci ini (checkbox disabled)
LOCK_EDITABLE = tuple(s for s in LOCK_SERVICES if s != LOCK_ALWAYS)


def lock_services(key="layanan"):
    """Layanan lock yang dicentang di panel Test Data (checkbox dashboard).

    Nilai disimpan sebagai daftar dipisah koma. Nilai lama yang bukan daftar
    layanan (mis. "4 layanan") atau kosong dianggap semua layanan.
    """
    raw = get(key) or ""
    picked = {s.strip().lower() for s in raw.split(",") if s.strip()}
    known = [s for s in LOCK_SERVICES if s.lower() in picked]
    return known or list(LOCK_SERVICES)


def lock_editable(key="layanan"):
    """Layanan yang boleh dipilih user — Data Internet selalu terkunci app."""
    return [s for s in lock_services(key) if s != LOCK_ALWAYS]
