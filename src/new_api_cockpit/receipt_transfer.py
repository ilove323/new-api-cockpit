"""Offline, metadata-only handoff for upgrades and rollback; no Redis dependency."""

import re
from uuid import uuid4

STATES = {"dispatched", "succeeded", "failed", "unknown"}


def _validate(record):
    if not isinstance(record, dict) or not (
        set(record)
        == {"owner_id", "request_hash", "digest", "started_at", "state", "expires_ms"}
        | ({"ended_at"} if record.get("state") != "dispatched" else set())
        and type(record["owner_id"]) is int
        and 1 <= record["owner_id"] <= 2147483647
        and all(
            isinstance(record[k], str) and re.fullmatch(r"[0-9a-f]{64}", record[k])
            for k in ("request_hash", "digest")
        )
        and isinstance(record["state"], str)
        and record["state"] in STATES
        and all(
            type(record[k]) is int and 0 < record[k] < 10**13
            for k in record
            if k.endswith(("_at", "_ms"))
        )
        and record["started_at"] * 1000 < record["expires_ms"]
    ):
        raise ValueError("回执字段无效，暂停切换。")


def export_active(conn):
    rows = conn.execute("""
        SELECT owner_id,request_hash,input_hash AS digest,state,
          floor(extract(epoch FROM started_at))::bigint AS started_at,
          floor(extract(epoch FROM finished_at))::bigint AS ended_at,
          floor(extract(epoch FROM expires_at)*1000)::bigint AS expires_ms
        FROM image_generation_receipts JOIN cockpit_site_identity USING(source_id)
        WHERE expires_at>statement_timestamp() ORDER BY owner_id,request_hash
        """)
    for row in rows:
        if row["ended_at"] is None:
            del row["ended_at"]
        _validate(row)
        yield row


def import_active(conn, records):
    """Require one transaction, preserve original absolute expiry, never replay."""
    if conn.autocommit:
        raise ValueError("必须在事务中导入回执。")
    conn.execute("LOCK TABLE image_generation_receipts IN SHARE ROW EXCLUSIVE MODE")
    site = conn.execute(
        "SELECT source_id FROM cockpit_site_identity WHERE singleton"
    ).fetchone()
    if site is None:
        raise ValueError("请先完成实例初始化。")
    total = 0
    expected = {}
    now = conn.execute(
        "SELECT floor(extract(epoch FROM clock_timestamp())*1000)::bigint AS ms"
    ).fetchone()["ms"]
    for record in records:
        _validate(record)
        if record["expires_ms"] <= now:
            continue
        key = (record["owner_id"], record["request_hash"])
        if key in expected and expected[key] != record:
            raise ValueError("同一回执存在两个版本。")
        expected[key] = record
        total += conn.execute(
            """INSERT INTO image_generation_receipts AS r
               (source_id,owner_id,request_hash,input_hash,generation,state,started_at,finished_at,expires_at)
               VALUES (%s,%s,%s,%s,%s,%s,to_timestamp(%s),to_timestamp(%s),to_timestamp(%s/1000.0))
               ON CONFLICT(source_id,owner_id,request_hash) DO UPDATE SET
                generation=excluded.generation, input_hash=excluded.input_hash,
                state=excluded.state, started_at=excluded.started_at,
                finished_at=excluded.finished_at, expires_at=excluded.expires_at
               WHERE r.expires_at<=statement_timestamp()""",
            (
                site["source_id"],
                *key,
                record["digest"],
                uuid4(),
                record["state"],
                record["started_at"],
                record.get("ended_at"),
                record["expires_ms"],
            ),
        ).rowcount
    for row in export_active(conn):
        key = (row["owner_id"], row["request_hash"])
        if expected.pop(key, row) != row:
            raise ValueError("回执状态或有效期不符。")
    end = conn.execute(
        "SELECT floor(extract(epoch FROM clock_timestamp())*1000)::bigint AS ms"
    ).fetchone()["ms"]
    if any(r["expires_ms"] > end for r in expected.values()):
        raise ValueError("未到期回执未完整导入。")
    return total
