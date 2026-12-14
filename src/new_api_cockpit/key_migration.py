"""One-time monitoring DB migration. Run offline with the old writers stopped.

The caller owns the transaction and must persist the new secret separately
before invoking this module. Do not log row contents, keys or connection data.
"""

import hmac
import json
from uuid import UUID, uuid4

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from psycopg import sql

from . import site_keys

_NOTIFICATION_FIELDS = (
    ("notification_feishu_settings", "secret_encrypted"),
    ("notification_dingtalk_webhook_settings", "webhook_encrypted"),
    ("notification_dingtalk_webhook_settings", "secret_encrypted"),
    ("notification_email_settings", "secret_encrypted"),
    ("notification_wecom_webhook_settings", "webhook_encrypted"),
)


def _legacy_binding(old):
    return site_keys._mac(
        b"migration",
        json.dumps(
            [
                old.get(name, "")
                for name in (
                    "COCKPIT_PAT_SOURCE_INSTANCE_ID",
                    "COCKPIT_PAT_ENCRYPTION_KEY",
                    "NOTIFICATION_ENCRYPTION_KEY",
                )
            ]
        ),
    )


def _rotate(value, old_key, purpose, reverse):
    try:
        original = Fernet(old_key.encode("ascii"))
        current = site_keys.cipher(purpose)
        before, after = (current, original) if reverse else (original, current)
        raw = value.encode("ascii")
        rotated = MultiFernet([after, before]).rotate(raw)
        if not hmac.compare_digest(before.decrypt(raw), after.decrypt(rotated)):
            raise ValueError()
        return rotated.decode("ascii")
    except (InvalidToken, ValueError, TypeError):
        raise ValueError("无法校验旧凭据，请使用原站密钥和匹配的数据库备份。") from None


def _convert(conn, source, old, reverse):
    from . import user_pat

    counts = {"pat": 0, "notifications": 0}
    for table, field in _NOTIFICATION_FIELDS:
        parts = (sql.Identifier(field), sql.Identifier(table))
        current = conn.execute(
            sql.SQL(
                "SELECT {0} AS value FROM {1} WHERE id=1 AND {0}<>'' FOR UPDATE"
            ).format(*parts)
        ).fetchone()
        if current is None:
            continue
        value = _rotate(
            current["value"],
            old.get("NOTIFICATION_ENCRYPTION_KEY", ""),
            "notifications",
            reverse,
        )
        updated = conn.execute(
            sql.SQL("UPDATE {1} SET {0}=%s WHERE id=1 RETURNING {0} AS value").format(
                *parts
            ),
            (value,),
        ).fetchone()
        if not updated or updated["value"] != value:
            raise ValueError("通知凭据回读不一致。")
        counts["notifications"] += 1
    for row in conn.execute(
        "SELECT * FROM cockpit_admin_pats ORDER BY user_id FOR UPDATE"
    ):
        if str(row["source_instance_id"]) != source:
            raise ValueError("存在不同来源的凭据，请核对站点绑定。")
        old_key = old.get("COCKPIT_PAT_ENCRYPTION_KEY", "")
        new = _rotate(row["ciphertext"], old_key, "pat", reverse)
        updated = conn.execute(
            """UPDATE cockpit_admin_pats SET ciphertext=%s
               WHERE source_instance_id=%s AND user_id=%s RETURNING *""",
            (new, source, row["user_id"]),
        ).fetchone()
        if not updated or updated["ciphertext"] != new:
            raise ValueError("凭据回读不一致。")
        cipher = Fernet(old_key.encode("ascii")) if reverse else site_keys.cipher("pat")
        # Reuse the existing row-binding validation. Never issue or call a PAT.
        user_pat._decode_stored(updated, source, row["user_id"], cipher)
        counts["pat"] += 1
    return counts


def initialize(conn, legacy=None, *, reverse=False):
    """Initialize once; never reinterpret a partial site as an empty one."""
    if conn.autocommit:
        raise ValueError("身份迁移需要事务。")
    conn.execute("LOCK TABLE cockpit_site_identity IN SHARE ROW EXCLUSIVE MODE")
    row = conn.execute("SELECT * FROM cockpit_site_identity WHERE singleton").fetchone()
    old = legacy or {}
    supplied = old.get("COCKPIT_PAT_SOURCE_INSTANCE_ID")
    if row:
        source = site_keys.verified_source(row)
        if supplied and str(UUID(supplied)) != source:
            raise ValueError("原 PAT 来源标识与监控库不匹配。")
        if not reverse:
            return {"already_initialized": True}
        if not row["legacy_binding"] or not hmac.compare_digest(
            row["legacy_binding"], _legacy_binding(old)
        ):
            raise ValueError("回滚所需的原密钥不匹配。")
    elif reverse:
        raise ValueError("找不到可回退的实例绑定。")
    else:
        source = str(UUID(supplied)) if supplied else str(uuid4())
    # Only one-time initialization locks credential tables. Ordinary startup
    # with a valid identity never touches unrelated accounts.
    conn.execute(
        "LOCK TABLE cockpit_admin_pats, notification_feishu_settings, notification_wecom_webhook_settings, notification_dingtalk_webhook_settings, notification_email_settings IN SHARE ROW EXCLUSIVE MODE"
    )
    counts = _convert(conn, source, old, reverse)
    if reverse:
        conn.execute("DELETE FROM cockpit_site_identity WHERE singleton")
    else:
        conn.execute(
            """INSERT INTO cockpit_site_identity(source_id,key_version,verifier,legacy_binding)
               VALUES (%s,1,%s,%s)""",
            (
                source,
                site_keys.verifier(source),
                _legacy_binding(old) if legacy is not None else None,
            ),
        )
    site_keys._read_identity.cache_clear()
    return counts
