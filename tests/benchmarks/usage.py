"""Reproducible local PostgreSQL benchmark. Never creates objects in the source schema.

COCKPIT_BENCH_DSN must be a disposable *Unix socket* PostgreSQL cluster. Only
the randomly named benchmark schema is populated, queried and dropped.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
from decimal import Decimal
import json
from hashlib import sha256
import math
import os
import statistics
from time import perf_counter
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

from new_api_cockpit import report
from new_api_cockpit.features.account_mcp import service

DAY = 86400
END = 90 * DAY
UNIT = 500000
COLUMNS = (
    "request_count",
    "total_tokens",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "amount",
)


def connection():
    value = os.environ.get("COCKPIT_BENCH_DSN", "")
    params = conninfo_to_dict(value)
    host = params.get("host", "")
    if (
        not host.startswith("/")
        or "," in host
        or "hostaddr" in params
        or "service" in params
    ):
        raise RuntimeError(
            "COCKPIT_BENCH_DSN must explicitly select a disposable local Unix socket"
        )
    conn = psycopg.connect(
        value, row_factory=dict_row, autocommit=True, connect_timeout=5
    )
    if not conn.execute(
        """SELECT inet_server_addr() IS NULL
           AND current_setting('listen_addresses') = '' AS isolated"""
    ).fetchone()["isolated"]:
        conn.close()
        raise RuntimeError(
            "Benchmark requires a socket-only disposable PostgreSQL instance"
        )
    return conn


@contextmanager
def fixture(size, owners, *, varied=True, owner_time_index=False):
    name = "usage_benchmark_" + uuid4().hex
    schema = sql.Identifier(name)
    with connection() as setup:
        setup.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        try:
            setup.execute(sql.SQL("SET search_path TO {}").format(schema))
            setup.execute(
                """CREATE UNLOGGED TABLE logs AS
                WITH sample AS (SELECT i, i %% %(owners)s + 1 AS uid,
                (i / %(owners)s) %% 16 AS m, i %% 7 AS tid
                FROM generate_series(0,%(size)s-1) AS g(i))
                SELECT i+1 AS id, (i::bigint*7776000/%(size)s) AS created_at,
                2 AS type, uid AS user_id, 'user-'||uid username,
                uid*10+tid token_id,'token-'||tid AS token_name,
                (CASE WHEN m<4 THEN 'claude-' ELSE 'test-' END)||m model_name,
                'grp-'||(uid %% 3) AS "group", i %% 51+1 AS channel_id,
                i %% 97+1 AS quota, i %% 173+400 AS prompt_tokens, i %% 29+70 AS completion_tokens,
                '{"model_price":-1,"model_ratio":2,"completion_ratio":5,"cache_ratio":0.1,"cache_tokens":32,"cache_creation_tokens":12,"cache_creation_ratio":1.25,"group_ratio":0.85,"request_id":'||
                  (CASE WHEN %(varied)s THEN i ELSE 0 END)||'}' AS other
                FROM sample""",
                dict(size=size, owners=owners, varied=varied),
            )
            setup.execute(
                "CREATE INDEX ON logs(created_at); CREATE INDEX ON logs(user_id)"
            )
            if owner_time_index:
                # Only the newly generated fixture, never the site's source tables.
                setup.execute("CREATE INDEX ON logs(user_id,created_at)")
            setup.execute("VACUUM ANALYZE logs")
            yield name
        finally:
            setup.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def reader(schema):
    conn = connection()
    # Production opens one connection per report. Do not let repeated use
    # here switch to a generic prepared plan after the first five samples.
    conn.prepare_threshold = None
    try:
        conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        conn.execute(
            "SET work_mem='4MB'; SET statement_timeout='300s'; SET default_transaction_read_only=on"
        )
        return conn
    except BaseException:
        conn.close()
        raise


def parameters(days, kind="report", scope="all"):
    return dict(
        start=END - DAY * days,
        end=END,
        by_token=kind == "split",
        quota_per_unit=UNIT,
        user_id=1,
        limit=service.MAX_MODELS + 2,
        channel_ids={"all": None, "empty": [], "wide": list(range(1, 50))}[scope],
        groups=None,
        token_ids=None,
    )


def statement(kind, params):
    if kind == "account":
        return service.USAGE_SQL
    return report.scoped_sql(report.SITE_USAGE_SQL, params["channel_ids"])


def expected(conn, params, kind):
    query = """SELECT count(*) request_count, COALESCE(sum(prompt_tokens+completion_tokens+
                 CASE WHEN model_name LIKE 'claude-%%' THEN 44 ELSE 0 END),0) total_tokens,
                 COALESCE(sum(prompt_tokens-CASE WHEN model_name LIKE 'claude-%%' THEN 0 ELSE 44 END),0) input_tokens,
                 COALESCE(sum(completion_tokens),0) output_tokens,
                 count(*)*32 cache_read_tokens, count(*)*12 cache_write_tokens,
                 COALESCE(sum(quota),0)/500000::numeric amount
                 FROM logs WHERE type=2 AND created_at >= %(start)s AND created_at < %(end)s"""
    if kind == "account":
        query += " AND user_id=%(user_id)s"
    elif params["channel_ids"] is not None:
        query += " AND channel_id=ANY(%(channel_ids)s::bigint[])"
    return conn.execute(query, params).fetchone()


def measured(conn, query, params, kind):
    start = perf_counter()
    rows = conn.execute(query, params).fetchall()
    ms = (perf_counter() - start) * 1000

    def sum_rows(part):
        return {
            key: sum((Decimal(r[key]) for r in part), Decimal(0)) for key in COLUMNS
        }

    if kind == "account":
        # The fixture has at most 16 models, below the public limit of 20.
        detail = [r for r in rows if not r["is_total"]]
        rows = [r for r in rows if r["is_total"]]
        assert len(rows) == 1 and len(detail) == len({r["model_name"] for r in detail})
        assert sum_rows(detail) == sum_rows(rows)
    return ms, sum_rows(rows)


def plan_stats(conn, query, params):
    info = conn.execute(
        "EXPLAIN (ANALYZE, BUFFERS, SETTINGS, FORMAT JSON) " + query, params
    ).fetchone()["QUERY PLAN"][0]
    plan = info["Plan"]
    return dict(
        actual=plan["Actual Rows"],
        estimate=plan["Plan Rows"],
        temp_read=plan.get("Temp Read Blocks", 0),
        temp_write=plan.get("Temp Written Blocks", 0),
        shared_hit=plan.get("Shared Hit Blocks", 0),
        shared_read=plan.get("Shared Read Blocks", 0),
        server_ms=info["Execution Time"],
        work_mem=conn.execute("SHOW work_mem").fetchone()["work_mem"],
    )


def benchmark(schema, kind, days, workers, runs, scope="all", query=None):
    params = parameters(days, kind, scope)
    statement_sql = query or statement(kind, params)
    with ExitStack() as stack:
        connections = [stack.enter_context(reader(schema)) for _ in range(workers)]
        first, totals = measured(connections[0], statement_sql, params, kind)
        reference = expected(connections[0], params, kind)
        assert totals == reference, (totals, reference)
        samples = []
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for _ in range(runs):
                pending = [
                    pool.submit(measured, conn, statement_sql, params, kind)
                    for conn in connections
                ]
                for result in pending:
                    ms, totals = result.result()
                    assert totals == reference, (totals, reference)
                    samples.append(ms)
        stat = plan_stats(connections[0], statement_sql, params)
        return dict(
            pg=connections[0].info.server_version,
            kind=kind,
            days=days,
            scope=scope,
            workers=workers,
            samples=len(samples),
            first_ms=round(first, 2),
            median_ms=round(statistics.median(samples), 2),
            p95_ms=round(sorted(samples)[math.ceil(len(samples) * 0.95) - 1], 2),
            matched=reference["request_count"],
            sha256_totals=sha256(
                "|".join(
                    format(Decimal(reference[k]).normalize(), "f") for k in COLUMNS
                ).encode()
            ).hexdigest(),
            **stat,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=100000, choices=(100000, 1000000))
    parser.add_argument("--users", type=int, default=100, choices=(1, 100, 1000))
    parser.add_argument("--repeated", action="store_true")
    parser.add_argument(
        "--owner-time-index",
        action="store_true",
        help="Model a compound user/time index on the synthetic account table only.",
    )
    parser.add_argument("--days", type=int, default=7, choices=(1, 7, 31, 90))
    parser.add_argument(
        "--kind", choices=("account", "report", "split"), default="report"
    )
    parser.add_argument("--scope", choices=("all", "empty", "wide"), default="all")
    parser.add_argument("--workers", type=int, choices=(1, 8, 32), default=1)
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.runs <= 100:
        parser.error("Choose 1–100 runs.")
    if args.kind == "account" and args.days > 31:
        parser.error("Account usage is limited to 31 days.")
    if args.workers > 1 and args.days * args.rows > 8000000:
        parser.error("Use short or medium ranges for the concurrency sweep.")
    if args.scope != "all" and args.kind == "account":
        parser.error("Only the report supports channel scope.")
    if args.owner_time_index and args.kind != "account":
        parser.error("Use --owner-time-index only with --kind account.")
    with fixture(
        args.rows,
        args.users,
        varied=not args.repeated,
        owner_time_index=args.owner_time_index,
    ) as schema:
        print(
            json.dumps(
                dict(
                    rows=args.rows,
                    users=args.users,
                    repeated=args.repeated,
                    owner_time_index=args.owner_time_index,
                    **benchmark(
                        schema,
                        args.kind,
                        args.days,
                        args.workers,
                        args.runs,
                        args.scope,
                    ),
                )
            )
        )
