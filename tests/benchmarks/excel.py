"""Synthetic, offline workbook benchmark. Run with the checkout's src on PYTHONPATH."""

import argparse
from decimal import Decimal
import gc
from hashlib import sha256
import json
import resource
import statistics
import sys
from time import perf_counter

from openpyxl import load_workbook
from new_api_cockpit.report import export_excel


def sample(index, repeat=1):
    user = index // repeat
    tariff = Decimal("1.005") if index % 5 else None
    return dict(
        user_id=user + 1,
        username=f"=user-{user}",
        display_name=f"名字{user}",
        token_id=user + 20,
        token_name=f"=token-{index}",
        model_name=f"=model-{index % 15}",
        tier_name="短" if index % 2 else "长",
        request_count=1,
        group_ratio=Decimal("0.85"),
        total_tokens=101,
        input_tokens=80,
        output_tokens=10,
        cache_read_tokens=6,
        cache_write_tokens=5,
        input_price=tariff,
        output_price=Decimal(4),
        cache_price=Decimal("0.2"),
        write_price=None,
        amount=Decimal(index % 523) / 500000,
    )


def generate(rows):
    return export_excel(rows, "2026-10-01", "2026-10-31", usd_cny_rate=Decimal("7.3"))


def check(stream, rows):
    workbook = load_workbook(stream)
    detail = workbook.active
    assert detail.max_row == len(rows) + 3
    assert detail["P" + str(detail.max_row)].value == (
        f"=SUM(P3:P{len(rows) + 2})" if rows else 0
    )
    digest = sha256()

    def add(values):
        digest.update(repr(values).encode())

    for sheet in workbook:
        add(
            (
                sheet.title,
                sheet.dimensions,
                sheet.auto_filter.ref,
                sheet.freeze_panes,
                sorted(str(r) for r in sheet.merged_cells.ranges),
            )
        )
        add([(key, value.width) for key, value in sheet.column_dimensions.items()])
        for line, cells in enumerate(sheet, 1):
            if sheet == detail and 3 <= line <= len(rows) + 2:
                item = rows[line - 3]
                assert (
                    cells[3].value == item["model_name"] and cells[3].data_type == "s"
                )
                assert Decimal(str(cells[15].value)) == item["amount"] * Decimal("7.3")
                assert cells[5].value == 101
            add(
                [
                    (
                        c.value,
                        c.data_type,
                        c.number_format,
                        c.alignment.vertical,
                        c.font.bold,
                        c.fill.patternType,
                    )
                    for c in cells
                ]
            )
    return digest.hexdigest()


def run(count, repeats, user_rows):
    rows = [sample(i, user_rows) for i in range(count)]
    generate(rows[:100])
    elapsed = []
    for _ in range(repeats):
        gc.collect()
        start = perf_counter()
        book = generate(rows)
        elapsed.append(round(1000 * (perf_counter() - start), 3))
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return dict(
        rows=count,
        per_user=user_rows,
        median_ms=statistics.median(elapsed),
        times_ms=elapsed,
        peak_mib=round(rss / (1024**2 if sys.platform == "darwin" else 1024), 1),
        bytes=book.getbuffer().nbytes,
        sha256_cells=check(book, rows),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=1200)
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--per-user", type=int, default=1)
    args = parser.parse_args()
    print(json.dumps(run(args.rows, args.runs, args.per_user)))
