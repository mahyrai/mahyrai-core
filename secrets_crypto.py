"""Zero-dependency authenticated encryption (Encrypt-then-MAC) for sensitive test_vars."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import socket
from pathlib import Path
from typing import Optional

_ENC_PREFIX = "enc:v1:"
_SENSITIVE_TOKENS = (
    "password", "passwd", "pass", "secret", "token",
    "api_key", "apikey", "pin", "private_key", "auth_key",
)
_ROOT = Path(__file__).resolve().parent
_DEFAULT_KEY_FILE = _ROOT / "data" / ".data_key"


def is_sensitive_key(key: str) -> bool:
    """Return True if a non-reserved test_var key holds credential/secret data."""
    k = str(key or "").strip().lower()
    if not k or k.startswith("_"):
        return False
    return any(tok in k for tok in _SENSITIVE_TOKENS)


def _key_file_path() -> Path:
    from config.environments import get_data_dir, resolve_env

    env_key_file = get_data_dir() / ".data_key"
    if resolve_env() == "production" and not env_key_file.is_file() and _DEFAULT_KEY_FILE.is_file():
        return _DEFAULT_KEY_FILE
    return env_key_file


def _master_secret() -> bytes:
    env_key = (os.environ.get("MAHYRA_DATA_KEY") or "").strip()
    if env_key:
        return hashlib.sha256(env_key.encode("utf-8")).digest()
    key_file = _key_file_path()
    key_file.parent.mkdir(parents=True, exist_ok=True)
    if key_file.is_file():
        raw = key_file.read_text().strip()
        if raw:
            return hashlib.sha256(raw.encode("utf-8")).digest()
    generated = secrets.token_urlsafe(48)
    key_file.write_text(generated + "\n")
    try:
        os.chmod(key_file, 0o600)
    except OSError:
        pass
    return hashlib.sha256(generated.encode("utf-8")).digest()


def _derive_keys(master: bytes) -> tuple[bytes, bytes]:
    enc_key = hmac.new(master, b"mahyra-enc-v1", hashlib.sha256).digest()
    mac_key = hmac.new(master, b"mahyra-mac-v1", hashlib.sha256).digest()
    return enc_key, mac_key


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    blocks = bytearray()
    counter = 0
    while len(blocks) < length:
        blocks.extend(
            hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest()
        )
        counter += 1
    return bytes(blocks[:length])


def encrypt_value(plaintext: str) -> str:
    """Encrypt a string with a random 16-byte nonce and HMAC-SHA256 authentication."""
    if plaintext.startswith(_ENC_PREFIX):
        return plaintext
    master = _master_secret()
    enc_key, mac_key = _derive_keys(master)
    nonce = secrets.token_bytes(16)
    pt = plaintext.encode("utf-8")
    ks = _keystream(enc_key, nonce, len(pt))
    ct = bytes(a ^ b for a, b in zip(pt, ks))
    tag = hmac.new(mac_key, b"v1" + nonce + ct, hashlib.sha256).digest()
    blob = base64.urlsafe_b64encode(nonce + ct + tag).decode("ascii")
    return _ENC_PREFIX + blob


def decrypt_value(stored: Optional[str]) -> str:
    """Decrypt an enc:v1 value; legacy plaintext values pass through unchanged."""
    if stored is None:
        return ""
    text = str(stored)
    if not text.startswith(_ENC_PREFIX):
        return text
    raw = base64.urlsafe_b64decode(text[len(_ENC_PREFIX):].encode("ascii"))
    if len(raw) < 16 + 32:
        raise ValueError("Corrupted encrypted value")
    nonce, ct, tag = raw[:16], raw[16:-32], raw[-32:]
    master = _master_secret()
    enc_key, mac_key = _derive_keys(master)
    expected = hmac.new(mac_key, b"v1" + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("Encrypted value failed integrity check")
    ks = _keystream(enc_key, nonce, len(ct))
    pt = bytes(a ^ b for a, b in zip(ct, ks))
    return pt.decode("utf-8")


def encrypt_var(key: str, value: Optional[str]) -> str:
    """Encrypt value at rest if key is sensitive; otherwise return string as-is."""
    val = "" if value is None else str(value)
    if not val or not is_sensitive_key(key):
        return val
    return encrypt_value(val)


def decrypt_var(value: Optional[str]) -> str:
    """Decrypt stored test_var value if encrypted, returning plaintext."""
    return decrypt_value(value)


def mask_vars(data: Optional[dict]) -> Optional[dict]:
    """Return a copy of test_vars with non-empty sensitive values replaced by '***'."""
    if data is None:
        return None
    out = {}
    for k, v in data.items():
        if is_sensitive_key(k) and str(v or ""):
            out[k] = "***"
        else:
            out[k] = v
    return out


_HOME_USER_RE = re.compile(r"/(?:Users|home)/[^/\s'\"<>]+")
_XML_HOST_RE = re.compile(r'hostname="[^"]+"')
_INTERNAL_WS_SLASH_RE = re.compile(r"dashboard/ai_workspaces/[^/\s'\"<>]+/")
_INTERNAL_WS_BARE_RE = re.compile(r"dashboard/ai_workspaces/[^/\s'\"<>]+")
_SITE_PACKAGES_RE = re.compile(r"(?:[^\s'\"<>]*/)?(?:\.venv|venv)/lib/python[\d.]+/site-packages/")
_VENV_PYTHON_RE = re.compile(r"(?:[^\s'\"<>]*/)?(?:\.venv|venv)/bin/python[\d.]*")
_PYTEST_BANNER_RE = re.compile(
    r"^[ \t]*(?:\[\d{2}:\d{2}:\d{2}\]\s+)?(?:platform\s+\S+\s+--\s+Python\s+|metadata:\s*\{|rootdir:\s*|configfile:\s*|plugins:\s*|cachedir:\s*)[^\n]*\n?",
    re.MULTILINE,
)
_OS_FINGERPRINT_RE = re.compile(r"(?:Linux-\d+\.\d+[^\s'\",}]+|generic-x86_64|with-glibc[\d.]+)")


def sanitize_paths(text: Optional[str], root_dir: Optional[Path] = None) -> str:
    """Strip host/internal paths, pytest env banners, venv/site-packages, usernames, and hostnames."""
    if not text:
        return "" if text is None else text
    out = str(text)
    root = (root_dir or _ROOT)
    root_variants: list[str] = []
    for candidate in (root, root.resolve()):
        s = str(candidate).rstrip("/")
        if s and s not in root_variants:
            root_variants.append(s)
    # Sort longest first so nested resolved paths match completely
    root_variants.sort(key=len, reverse=True)
    for prefix in root_variants:
        out = out.replace(prefix + "/", "")
        out = out.replace(prefix, "<workspace>")

    home = Path.home()
    home_variants: list[str] = []
    for candidate in (home, home.resolve()):
        s = str(candidate).rstrip("/")
        if s and s not in home_variants:
            home_variants.append(s)
    home_variants.sort(key=len, reverse=True)
    for prefix in home_variants:
        out = out.replace(prefix, "~")

    out = _HOME_USER_RE.sub("~", out)
    out = _PYTEST_BANNER_RE.sub("", out)
    out = _INTERNAL_WS_SLASH_RE.sub("", out)
    out = _INTERNAL_WS_BARE_RE.sub("<workspace>", out)
    out = _SITE_PACKAGES_RE.sub("<pkg>/", out)
    out = _VENV_PYTHON_RE.sub("python", out)
    out = _OS_FINGERPRINT_RE.sub("linux", out)
    os_user = home.name.strip()
    if os_user and len(os_user) >= 4:
        out = re.sub(rf"(?<=\s){re.escape(os_user)}(?=\s)", "mahyra", out)
    out = _XML_HOST_RE.sub('hostname="mahyrai-runner"', out)
    try:
        host = socket.gethostname().strip()
        if host and len(host) >= 4:
            out = out.replace(host, "mahyrai-runner")
    except OSError:
        pass
    return out


def sanitize_file(path: Path, root_dir: Optional[Path] = None) -> bool:
    """Sanitize a text log/XML/report file in place. Returns True if modified."""
    if not path.is_file():
        return False
    orig = path.read_text(encoding="utf-8", errors="replace")
    cleaned = sanitize_paths(orig, root_dir)
    if cleaned != orig:
        path.write_text(cleaned, encoding="utf-8")
        return True
    return False
