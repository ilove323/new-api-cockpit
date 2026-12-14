"""Per-site key separation and identity. No directory, DNS or role in the KDF."""

import base64
import hashlib
import hmac
import os
from functools import lru_cache

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MASTER = "COCKPIT_MASTER_KEY"


def _subkey(purpose):
    try:
        raw = base64.b64decode(
            os.environ[MASTER].encode("ascii"), altchars=b"-_", validate=True
        )
        if len(raw) != 32:
            raise ValueError()
    except (KeyError, ValueError):
        raise ValueError(
            "Cockpit 主密钥缺失或格式无效，不能重新生成已有站点的密钥。"
        ) from None
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"new-api-cockpit/v1",
        info=purpose,
    ).derive(raw)


def _mac(purpose, message):
    return hmac.new(_subkey(purpose), message.encode(), hashlib.sha256).hexdigest()


def verifier(source_id):
    return _mac(b"instance", str(source_id))


def cipher(purpose):
    if purpose not in ("pat", "notifications"):
        raise ValueError("未知的密钥用途。")
    return Fernet(base64.urlsafe_b64encode(_subkey(purpose.encode("ascii"))))


def verified_source(row):
    if (
        not row
        or row["key_version"] != 1
        or not hmac.compare_digest(row["verifier"], verifier(row["source_id"]))
    ):
        raise ValueError("Cockpit 主密钥与实例不匹配，请核对原站配置。")
    return str(row["source_id"])


@lru_cache(maxsize=1)
def _read_identity(binding):
    # A changed DSN or master key invalidates the cache. No plaintext cache keys.
    from . import balance

    with balance.connect() as conn:
        return verified_source(
            conn.execute(
                "SELECT source_id,key_version,verifier FROM cockpit_site_identity WHERE singleton"
            ).fetchone()
        )


def source_id():
    return _read_identity(_mac(b"worker", os.environ.get("MONITOR_DATABASE_URL", "")))
