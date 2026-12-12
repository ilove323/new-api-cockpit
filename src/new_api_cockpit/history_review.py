"""Read-only, expiring reviews for replacing closed-month channel totals.

The monitor's seal authenticates a review, never an account. The normal admin
gate and the requesting account's permissions are required for both operations.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import hashlib
import hmac
import json

from psycopg.types.json import Jsonb

from . import balance, ledger_money, scopes
from .report import TZ

LIFETIME = 15 * 60


def _canon(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), default=str, allow_nan=False
    ).encode()


def _mac(conn, payload):
    key = conn.execute("SELECT secret FROM balance_history_seal WHERE id").fetchone()[
        "secret"
    ]
    return hmac.digest(bytes(key), _canon(payload), "sha256").hex()


def _money(ledger, month, before, after, **fields):
    difference = after - before if before is not None and after is not None else None
    return ledger.view(
        dict(
            month=month.strftime("%Y-%m"),
            before=None if before is None else str(before),
            after=None if after is None else str(after),
            difference=difference,
            **fields,
        ),
        "before",
        "after",
        "difference",
    )


@dataclass
class Review:
    response: dict
    digest: str
    changes: list
    affected: set
    current: dict
    settings: dict
    totals: dict


def _review(conn, body, scope_id, now, *, confirm=False):
    ledger = ledger_money.load()
    values = balance.validate_settings(body, now.date(), ledger=ledger)
    current = now.date().replace(day=1)
    months = balance.month_list(values["start_month"], current)
    if not months:
        raise ValueError("当前起始月份没有可追溯的历史归档。")
    settings = {
        s["scope_id"]: s
        for s in conn.execute(
            """SELECT b.scope_id,b.version,b.start_month,b.enabled,b.threshold,b.budget,
                  s.kind,s.tag_value,s.is_visible
             FROM balance_settings b JOIN balance_scopes s ON s.id=b.scope_id"""
        )
    }
    if not settings.get(scope_id) or settings[scope_id]["version"] != values["version"]:
        raise balance.SettingsConflict()
    archived = {
        r["month"]: r["amount"]
        for r in conn.execute(
            """SELECT m.month,b.amount FROM balance_channel_archive_months m
           LEFT JOIN balance_months b USING(month) WHERE m.month=ANY(%s)""",
            (months,),
        )
    }
    old = defaultdict(dict)
    for r in conn.execute(
        """SELECT month,channel_id,channel_name,amount
                           FROM balance_month_channels WHERE month=ANY(%s)""",
        (months,),
    ):
        old[r["month"]][r["channel_id"]] = r
    inventory = {
        r["channel_id"]: r
        for r in conn.execute(
            "SELECT channel_id,scope_id,channel_name FROM balance_channel_inventory"
        )
    }
    live = {r["channel_id"]: r for r in balance.source_channels()}
    # Read the logs once. During confirmation the very same rows are used for
    # checking, writing and updating local balance/alert state. Open-month
    # consumption is live and must not invalidate a closed-month comparison.
    details = balance.source_channel_amounts(
        months + ([current] if confirm else []), now
    )
    if not any(details.get(m) for m in months):
        raise balance.ArchiveDataMissing()
    rows, ledgers, changes, exact = [], [], [], []
    involved = {1, scope_id}
    affected = set()
    blocked = set()
    totals = {}

    def ownership(channel_id):
        record = inventory.get(channel_id)
        owner = record["scope_id"] if record else 2
        if channel_id in live:
            tag = (
                (live[channel_id].get("tag_value") or "").strip() if channel_id else ""
            )
            if tag != settings[owner]["tag_value"]:
                blocked.add("渠道归属已变化，请刷新账本后重新核对。")
        return owner

    for month in months:
        before = old[month]
        after = {r["channel_id"]: r for r in details.get(month, [])}
        has_archive = archived.get(month) is not None
        if not has_archive or (not after and before):
            blocked.add("缺少历史归档或日志，不能覆盖。")
        old_totals = defaultdict(Decimal)
        new_totals = defaultdict(Decimal)
        incomplete = set()
        for cid in sorted(before.keys() | after.keys(), key=lambda k: (k is None, k)):
            owner = ownership(cid)
            involved.add(owner)
            name = (
                inventory.get(cid) or live.get(cid) or after.get(cid) or before[cid]
            ).get("channel_name") or "未标记渠道"
            prev = (
                before[cid]["amount"]
                if cid in before
                else Decimal(0)
                if has_archive
                else None
            )
            value = after[cid]["amount"] if cid in after else None
            if value is None:
                incomplete.update((1, owner))
            if value is None or value < 0 or (prev is not None and value < prev):
                blocked.add("有渠道缺少日志或金额减少，请先核对源数据。")
            # Include even unchanged rows, zeroes and missing dimensions. Order
            # is canonical so two equivalent SQL result orders cannot conflict.
            exact.append((month, cid, owner, name, cid in before, prev, value))
            for sid in (1, owner):
                old_totals[sid] += prev or 0
                new_totals[sid] += value or 0
            if prev != value:
                changes.append(
                    _money(
                        ledger,
                        month,
                        prev,
                        value,
                        channel_id=cid,
                        channel_name=name,
                        scope_id=owner,
                        scope_name=scopes.scope_name(settings[owner]),
                    )
                )
                affected.update((1, owner))
        if has_archive and archived[month] != old_totals[1]:
            blocked.add("原归档合计与渠道明细不一致，不能覆盖。")
        totals[month] = new_totals[1]
        for sid in sorted(set(old_totals) | set(new_totals) | {1, scope_id}):
            comparison = _money(
                ledger,
                month,
                old_totals[sid] if has_archive else None,
                new_totals[sid] if after and sid not in incomplete else None,
            )
            if sid == scope_id:
                rows.append(comparison)
            if comparison["difference"] != 0 and (after or before):
                ledgers.append(
                    dict(
                        comparison,
                        scope_id=sid,
                        scope_name=scopes.scope_name(settings[sid]),
                    )
                )
    current_amounts = defaultdict(Decimal)
    if confirm:
        for d in details.get(current, []):
            current_amounts[1] += d["amount"]
            current_amounts[ownership(d["channel_id"])] += d["amount"]
    digest = hashlib.sha256(
        _canon(
            [
                scope_id,
                body,
                months,
                ledger.display,
                [settings[sid] for sid in sorted(involved)],
                [(m, archived.get(m)) for m in months],
                exact,
            ]
        )
    ).hexdigest()
    reason = " ".join(sorted(blocked))
    if not changes and not reason:
        reason = "归档与日志一致，无需更新。"
    response = dict(
        version=values["version"],
        scope_id=scope_id,
        currency_display=ledger.display,
        rows=rows,
        ledgers=ledgers,
        channels=changes,
        reason=reason,
        read_at=now.isoformat(timespec="seconds"),
    )
    return Review(
        response, digest, changes, affected, current_amounts, settings, totals
    )


def preview(body, now, scope_id, operator_id):
    with balance.connect() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        scope_id = scopes.get_scope(scope_id, conn)["id"]
        review = _review(conn, body, scope_id, now)
        result = review.response
        if not result["reason"] and operator_id is not None:
            issued = int(now.timestamp())
            signature = _mac(conn, [operator_id, issued, review.digest])
            result["review_token"] = f"{issued}.{review.digest}.{signature}"
            result["expires_at"] = issued + LIFETIME
    return result


def _write(conn, review, scope_id, now, issued, operator_id, username):
    changes = review.changes
    changed_months = {
        datetime.strptime(row["month"], "%Y-%m").date() for row in changes
    }
    with conn.cursor() as cur:
        discovered = {
            row["channel_id"]: row["channel_name"]
            for row in changes
            if row["channel_id"] is not None
        }
        if discovered:
            cur.executemany(
                """INSERT INTO balance_channel_inventory(channel_id,channel_name)
                   VALUES(%s,%s) ON CONFLICT(channel_id) DO NOTHING""",
                list(discovered.items()),
            )
        cur.executemany(
            """INSERT INTO balance_month_channels (month,channel_id,channel_name,amount)
               VALUES (%s,%s,%s,%s) ON CONFLICT(month,channel_id)
               DO UPDATE SET amount=EXCLUDED.amount,archived_at=now(),channel_name=EXCLUDED.channel_name""",
            [
                (
                    row["month"] + "-01",
                    row["channel_id"],
                    row["channel_name"],
                    Decimal(row["after"]),
                )
                for row in changes
            ],
        )
        cur.executemany(
            "UPDATE balance_months SET amount=%s,archived_at=now() WHERE month=%s",
            [(review.totals[m], m) for m in changed_months],
        )
    conn.execute(
        "UPDATE balance_channel_archive_months SET archived_at=now() WHERE month=ANY(%s)",
        (list(changed_months),),
    )
    audit = [
        {
            k: row[k]
            for k in (
                "month",
                "channel_id",
                "channel_name",
                "scope_id",
                "before",
                "after",
            )
        }
        for row in changes
    ]
    revision = conn.execute(
        """INSERT INTO balance_history_revisions(reviewed_at,operator_id,username,scope_id,changes)
           VALUES(to_timestamp(%s),%s,%s,%s,%s) RETURNING id""",
        (issued, operator_id, username, scope_id, Jsonb(audit)),
    ).fetchone()["id"]
    current = now.date().replace(day=1)
    for sid in sorted(review.affected):
        config = review.settings[sid]
        if not config["enabled"] or not config["is_visible"]:
            conn.execute("DELETE FROM balance_state WHERE scope_id=%s", (sid,))
            conn.execute("DELETE FROM balance_alerts WHERE scope_id=%s", (sid,))
        elif config["start_month"] <= max(changed_months):
            # Reconcile only local state. A history review never sends a
            # notification, consumes the daily slot or edits the budget.
            balance.persist_state(conn, sid, config, current, review.current[sid], now)
    return dict(revision_id=revision, months=len(changed_months), channels=len(changes))


def apply(body, token, username, now, scope_id, operator_id):
    if (
        operator_id is None
        or not isinstance(token, str)
        or not token.isascii()
        or len(token) > 160
    ):
        raise balance.HistoryPreviewChanged()
    try:
        text, digest, signature = token.split(".")
        issued = int(text)
    except ValueError:
        raise balance.HistoryPreviewChanged() from None
    with balance.connect() as conn:
        if not hmac.compare_digest(
            signature, _mac(conn, [operator_id, issued, digest])
        ):
            raise balance.HistoryPreviewChanged()
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (balance.BALANCE_LOCK,))
        started = (now or datetime.now(TZ)).astimezone(TZ)
        if not 0 <= started.timestamp() - issued < LIFETIME:
            raise balance.HistoryPreviewChanged()
        scope_id = scopes.get_scope(scope_id, conn)["id"]
        review = _review(conn, body, scope_id, started, confirm=True)
        if (
            review.response["reason"]
            or not hmac.compare_digest(digest, review.digest)
            or (now or datetime.now(TZ)).timestamp() >= issued + LIFETIME
        ):
            raise balance.HistoryPreviewChanged()
        return _write(conn, review, scope_id, started, issued, operator_id, username)
