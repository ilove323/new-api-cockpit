"""A paid submission requires a committed receipt in the Cockpit database."""

from dataclasses import dataclass
import hashlib
import json
import logging
import os
import re
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from .capacity import _monitor_connection
from .ports import StudioError

LOG = logging.getLogger(__name__)


class ReceiptError(ValueError):
    def __init__(
        self,
        message,
        *,
        code="IMAGE_RECEIPTS_UNAVAILABLE",
        status=503,
        uncertain=False,
        details=None,
    ):
        super().__init__(message)
        self.code = code
        self.status = status
        self.uncertain = uncertain
        self.details = details or {"category": "receipts"}


def _ttl():
    try:
        ttl = int(os.environ.get("IMAGE_STUDIO_RECEIPT_TTL", "86400"))
        if not 3600 <= ttl <= 604800:
            raise ValueError()
    except ValueError:
        raise ReceiptError("图片回执保留时间配置无效。") from None
    return ttl


def health():
    try:
        _ttl()
        with _monitor_connection() as conn:
            return bool(
                conn.execute(
                    """SELECT 1 FROM cockpit_site_identity WHERE singleton
                   AND has_table_privilege('image_generation_receipts', 'SELECT')
                   AND has_table_privilege('image_generation_receipts', 'INSERT')
                   AND has_table_privilege('image_generation_receipts', 'UPDATE')
                   AND NOT pg_is_in_recovery()"""
                ).fetchone()
            )
    except (ReceiptError, StudioError, psycopg.Error, OSError, ValueError):
        return False


def expire(conn):
    """Bound each cleanup; late pruning never extends the deduplication window."""
    return conn.execute(
        """DELETE FROM image_generation_receipts WHERE ctid IN (
           SELECT ctid FROM image_generation_receipts
           WHERE expires_at <= statement_timestamp()
           ORDER BY expires_at LIMIT 500 FOR UPDATE SKIP LOCKED
        )"""
    ).rowcount


def digest_request(body, *, images=None, mask=None):
    """Canonical input identity; hash file bytes without retaining another copy."""
    digest = hashlib.sha256()

    def add(value):
        digest.update(len(value).to_bytes(8, "big"))
        digest.update(value)

    add(
        json.dumps(
            body,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    )
    add(b"edit" if images is not None else b"generate")
    for image in images or []:
        add(image["data"])
    add(b"mask" if mask is not None else b"no-mask")
    if mask is not None:
        add(mask["data"])
    return digest.hexdigest()


@dataclass(frozen=True, repr=False)
class Receipt:
    source_id: UUID
    owner_id: int
    request_hash: str
    generation: UUID

    def finish(self, state):
        if state not in {"succeeded", "failed", "unknown"}:
            raise ValueError("Invalid receipt state")
        try:
            with _monitor_connection() as conn:
                result = conn.execute(
                    """UPDATE image_generation_receipts SET state=%s,finished_at=clock_timestamp()
                       WHERE source_id=%s AND owner_id=%s AND request_hash=%s
                         AND generation=%s AND state='dispatched' AND expires_at > clock_timestamp()""",
                    (
                        state,
                        self.source_id,
                        self.owner_id,
                        self.request_hash,
                        self.generation,
                    ),
                )
                if result.rowcount == 1:
                    return True
        except (psycopg.Error, StudioError, OSError, ValueError):
            pass
        # Never lose a successful image or retry a charged request on DB failure.
        LOG.warning("Studio receipt finalization unavailable")
        return False


def claim(user_id, request_id, digest):
    if (
        type(user_id) is not int
        or not 1 <= user_id <= 2147483647
        or not isinstance(request_id, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", request_id)
        or not isinstance(digest, str)
        or not re.fullmatch(r"[0-9a-f]{64}", digest)
    ):
        raise ReceiptError("请求回执标识无效。", status=400)
    ttl = _ttl()
    key = hashlib.sha256(request_id.encode()).hexdigest()
    try:
        with (
            _monitor_connection() as conn,
            conn.transaction(),
            conn.cursor(row_factory=dict_row) as cur,
        ):
            cur.execute("SET LOCAL synchronous_commit = on")
            cur.execute(
                """INSERT INTO image_generation_receipts AS r
                   (source_id,owner_id,request_hash,input_hash,state,expires_at)
                   SELECT source_id,%s,%s,%s,'dispatched',statement_timestamp()+%s * interval '1 second'
                   FROM cockpit_site_identity WHERE singleton
                   ON CONFLICT (source_id,owner_id,request_hash) DO UPDATE SET
                     generation=excluded.generation,input_hash=excluded.input_hash,
                     state='dispatched',started_at=excluded.started_at,
                     finished_at=NULL,expires_at=excluded.expires_at
                   WHERE r.expires_at <= statement_timestamp()
                   RETURNING source_id,generation""",
                (user_id, key, digest, ttl),
            )
            row = cur.fetchone()
            if row is None:
                # ON CONFLICT keeps the conflicting row locked until commit.
                cur.execute(
                    """SELECT state,input_hash FROM image_generation_receipts
                       JOIN cockpit_site_identity USING(source_id)
                       WHERE owner_id=%s AND request_hash=%s""",
                    (user_id, key),
                )
                previous = cur.fetchone()
                if previous is None:
                    raise ReceiptError("图片回执存储尚未初始化，未发送图片请求。")
                if previous["input_hash"] != digest:
                    raise ReceiptError(
                        "此请求 ID 已用于其他输入，请重新发起。",
                        status=409,
                        code="IMAGE_REQUEST_CONFLICT",
                    )
                state = previous["state"]
                raise ReceiptError(
                    "此请求已提交，不会重复生成。",
                    status=409,
                    code="IMAGE_REQUEST_DUPLICATE",
                    uncertain=state in {"dispatched", "unknown"},
                    details={"category": "duplicate", "receipt_state": state},
                )
        return Receipt(row["source_id"], user_id, key, row["generation"])
    except ReceiptError:
        raise
    except (psycopg.Error, StudioError, OSError, ValueError):
        raise ReceiptError("图片请求回执暂不可用，未发送图片请求。") from None
