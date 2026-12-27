"""Full local download path: Chromium -> Flask -> disposable SQL -> saved XLSX.

Synthetic login, site and usage; real query and workbook. No live services.
The server accepts requests from the test page on loopback for this run only.
"""

from decimal import Decimal
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
from unittest.mock import patch

from openpyxl import load_workbook
from psycopg.conninfo import conninfo_to_dict
from werkzeug.serving import make_server


def verify(folder):
    # 125 one-dollar requests for A plus one two-dollar request for B.
    # UI is USD, the rate is 7.25, the selected owner spans two pages.
    for filename, count, expected in [
        ("ledger", 126, "920.75"),
        ("filtered", 125, "906.25"),
        ("one", 1, "7.25"),
        ("long", 9, "65.25"),
    ]:
        book = load_workbook(folder / f"{filename}.xlsx")
        try:
            detail = book.active
            assert detail.max_row == count + 3
            # The original fee and optional KEY fields stay at P and Q:R.
            start = 18 if filename in {"one", "long"} else 16
            assert [c.value for c in detail[2][start:]] == [
                "普通缓存写入 Token",
                "计费单位",
                "计费方式",
                "单价说明",
            ]
            assert [c.value for c in detail[3][start:]] == [
                0,
                "Token",
                "倍率计费",
                "已拆分",
            ]
            assert ("整个账本区间" if filename == "ledger" else "筛选明细") in detail[
                "C1"
            ].value
            assert detail[f"P{count + 3}"].value == f"=SUM(P3:P{count + 2})"
            amounts = [
                Decimal(str(detail.cell(row, 16).value)) for row in range(3, count + 3)
            ]
            assert sum(amounts) == Decimal(expected)
            for row in range(3, count + 3):
                assert [detail.cell(row, col).value for col in range(12, 16)] == [
                    14.5,
                    72.5,
                    1.45,
                    18.125,
                ]
            if filename == "one":
                assert detail["D3"].value == "model-84"
                assert detail["Q3"].value == 7
                assert detail["R3"].value == "=test-name"
                assert detail["R3"].data_type == "s"
            print(f"{filename}: {count} rows, RMB {expected}", flush=True)
        finally:
            book.close()


def main():
    if not __debug__:
        raise SystemExit("Checks require normal Python assertions")
    dsn = os.environ["COCKPIT_BROWSER_TEST_DSN"]
    params = conninfo_to_dict(dsn)
    host = params.get("host", "")
    if (
        not (host == "127.0.0.1" or (host.startswith("/") and "," not in host))
        or params.get("dbname") != "cockpit_browser_fixture"
        or {"hostaddr", "service"} & params.keys()
        or os.environ.get("PGHOSTADDR")
        or os.environ.get("PGSERVICE")
    ):
        raise SystemExit(
            "Use an explicit loopback or socket cockpit_browser_fixture database"
        )
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import database
    from new_api_cockpit.app import app
    from new_api_cockpit import balance, report

    stamp, _ = report.period("2026-10-09", "2026-10-09")
    with (
        patch.object(database, "DSN", dsn),
        database.isolated_schema() as connect,
        patch.object(balance, "configured", return_value=False),
        patch.object(report.psycopg, "connect", connect),
        patch(
            "new_api_cockpit.app.request_identity",
            return_value={
                "id": 1,
                "username": "fixture",
                "role": 100,
                "session_id": "export-session",
                "expires_at": 4102444800,
            },
        ),
        patch("new_api_cockpit.app.load_site_name", return_value="离线导出"),
        TemporaryDirectory(prefix="usage-workbooks-") as directory,
    ):
        with connect() as conn:
            conn.execute("""CREATE TABLE options(key text PRIMARY KEY,value text);
                INSERT INTO options VALUES ('QuotaPerUnit','500000'),('USDExchangeRate','7.25'),
                  ('general_setting.quota_display_type','USD');
                CREATE TABLE users(id int PRIMARY KEY,display_name text);
                INSERT INTO users VALUES(1,'A'),(2,'B');""")
            conn.execute(
                """CREATE TABLE logs AS
                SELECT i id,%s::bigint created_at,2 AS type,
                CASE WHEN i=125 THEN 2 ELSE 1 END AS user_id,
                'same'::text username, 7+(i/125) token_id,'=test-name'::text token_name,
                CASE WHEN i BETWEEN 117 AND 124 THEN repeat('长',90)||i
                  ELSE 'model-'||(i%%125) END model_name,'team'::text AS "group",1 channel_id,
                500000*(1+i/125) quota,10 prompt_tokens,2 completion_tokens,
                '{"model_price":-1,"model_ratio":1,"completion_ratio":5,"group_ratio":1,"cache_ratio":0.1,"cache_creation_ratio":1.25}'::text AS other
                FROM generate_series(0,125) g(i)""",
                (stamp,),
            )

        def fixture(environ, start):
            path = environ["PATH_INFO"]
            if path.startswith("/cockpit/static/") or path in {
                "/cockpit/statistics/",
                "/cockpit/api/auth/session",
                "/cockpit/api/statistics/scopes",
                "/cockpit/api/statistics/balance/status",
                "/cockpit/api/statistics/usage",
                "/cockpit/api/statistics/usage/by-token",
                "/cockpit/api/statistics/export",
            }:
                return app(environ, start)
            start("404 Not Found", [])
            return []

        with make_server("127.0.0.1", 0, fixture, threaded=True) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                subprocess.run(
                    [
                        "node",
                        str(Path(__file__).with_suffix(".mjs")),
                        f"http://127.0.0.1:{server.server_port}",
                        directory,
                    ],
                    env={
                        k: v
                        for k, v in os.environ.items()
                        if k
                        in {
                            "PATH",
                            "HOME",
                            "LANG",
                            "TMPDIR",
                            "COCKPIT_BROWSER_EXECUTABLE",
                            "PLAYWRIGHT_BROWSERS_PATH",
                        }
                    },
                    timeout=90,
                    check=True,
                )
            finally:
                server.shutdown()
                thread.join(timeout=3)
        verify(Path(directory))


if __name__ == "__main__":
    main()
