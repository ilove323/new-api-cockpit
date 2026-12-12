"""Offline cost of immutable report details; same local DB guard as usage.py."""

import json
from statistics import median
from time import perf_counter
from unittest.mock import patch

from psycopg import sql

from usage import fixture, connection
from new_api_cockpit import (
    balance,
    report_snapshots as snapshots,
    report,
    metadata_fallback,
)


def sample(index):
    return dict(
        id=index,
        created_at=index,
        user_id=index // 15 + 1,
        username="user-" + str(index // 15),
        token_id=index,
        token_name="demo",
        model_name="model-" + str(index % 15),
        group_name="regular",
        quota=50 + index,
        prompt_tokens=145,
        completion_tokens=10,
        other='{"model_ratio":1,"cache_tokens":40,"cache_creation_ratio":1.25,"cache_creation_tokens":5,"cache_ratio":0.1,"completion_ratio":5}',
    )


def benchmark(size=2400, runs=10):
    rows = report.decorate(
        metadata_fallback.aggregate((sample(i) for i in range(size)), False), {}
    )
    assert len(rows) == size
    with fixture(1, 1) as schema:

        def connect():
            conn = connection()
            conn.execute(
                sql.SQL("SET search_path TO {}").format(sql.Identifier(schema))
            )
            conn.autocommit = False
            return conn

        with patch.object(balance, "connect", connect):
            balance.initialize()
            samples = []
            snapshots.create(rows, "benchmark", 1)
            for _ in range(runs):
                start = perf_counter()
                slim = snapshots.create(rows, "benchmark", 1)
                samples.append((perf_counter() - start) * 1000)
            one = dict(report_id=slim[0]["report_id"], row_ids=[0, size - 1])
            start = perf_counter()
            detail = snapshots.fetch(one, "benchmark", 1)
            read_ms = (perf_counter() - start) * 1000
            assert len(slim) == size
            assert len(detail) == 2 and {r["row_id"] for r in detail} == {0, size - 1}
            assert not any(snapshots.HEAVY_FIELDS.intersection(r) for r in slim)
            for r in detail:
                assert r["detail"]["cost_formula"] == json.loads(
                    snapshots.dumps(rows[r["row_id"]]["cost_formula"])
                )

            def nbytes(records):
                return len(snapshots.dumps(records).encode())

            assert nbytes(slim) < nbytes(rows)
            return dict(
                rows=size,
                runs=runs,
                median_ms=round(median(samples), 1),
                max_ms=round(max(samples), 1),
                two_rows_ms=round(read_ms, 1),
                full_bytes=nbytes(rows),
                lazy_bytes=nbytes(slim),
            )


if __name__ == "__main__":
    print(json.dumps(benchmark()))
