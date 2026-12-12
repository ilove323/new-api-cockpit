"""No test in this module makes a real quota mutation."""

from database import DSN, isolated_schema
from session_fixture import fixture_identity, session_auth

import json
from io import BytesIO
import threading
import unittest
from unittest.mock import Mock, patch

from new_api_cockpit import quota
from new_api_cockpit.app import app


class FakeConn:
    def __init__(self, rows):
        self.rows = rows
        self.sql = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, query, params=None):
        self.sql.append((query, params))
        self.current = query
        return self

    def fetchone(self):
        return self.rows["operator"]

    def fetchall(self):
        if "FROM options" in self.current:
            return [
                {"key": key, "value": value}
                for key, value in self.rows.get("options", {}).items()
            ]
        return self.rows["targets"]


class QuotaTest(unittest.TestCase):
    def setUp(self):
        for name in ("begin_quota", "start_quota_wave", "finish_quota"):
            mock = patch.object(quota.operation_records, name)
            mock.start()
            self.addCleanup(mock.stop)
        self.operator = dict(
            id=1, username="admin", role=100, status=1, access_token="secret-pat"
        )
        self.targets = [
            dict(id=2, username="alice", role=1, quota=580000),
            dict(id=3, username="bob", role=1, quota=1160000),
        ]
        self.body = dict(user_ids=[2, 3], mode="add", amount_yuan="380")

    def test_validate_only_increment_or_decrement_and_exact_units(self):
        self.assertEqual(quota.validate_request(self.body)[2], 190000000)
        for change in (
            dict(mode="override"),
            dict(amount_yuan="0"),
            dict(amount_yuan="0.000001"),
            dict(user_ids=[2, 2]),
            dict(user_ids=[True]),
            dict(user_ids=[]),
        ):
            with self.subTest(change=change), self.assertRaises(quota.QuotaError):
                quota.validate_request({**self.body, **change})

    def test_more_than_100_users_can_be_validated_and_previewed(self):
        ids = list(range(2, 203))
        targets = [dict(id=i, username=f"user-{i}", role=1, quota=500000) for i in ids]
        conn = FakeConn({"operator": self.operator, "targets": targets})
        body = {**self.body, "user_ids": ids}
        self.assertEqual(quota.validate_request(body)[0], ids)
        with patch.object(quota, "connect", return_value=conn):
            self.assertEqual(len(quota.preview("admin", body)["users"]), 201)
        with (
            patch.object(quota, "connect", return_value=conn),
            patch.object(quota, "_call_manage") as call,
        ):
            result = quota.apply("admin", body)
        self.assertTrue(result["completed"])
        self.assertEqual(call.call_count, 201)
        self.assertEqual(len(result["results"]), 201)

    def test_preview_is_read_only_and_does_not_overwrite(self):
        conn = FakeConn({"operator": self.operator, "targets": self.targets})
        with patch.object(quota, "connect", return_value=conn):
            result = quota.preview("admin", self.body)
        self.assertEqual(result["users"][0]["before_yuan"], "1.16")
        self.assertEqual(result["users"][0]["estimated_after_yuan"], "381.16")
        self.assertTrue(
            all("SELECT" in query and "UPDATE" not in query for query, _ in conn.sql)
        )

    def user_list(self, conn):
        with (
            patch("new_api_cockpit.app.request_identity", side_effect=fixture_identity),
            patch.object(quota, "connect", return_value=conn),
        ):
            return app.test_client().get(
                "/cockpit/api/users", auth=session_auth("admin")
            )

    def test_list_reads_site_once_and_preserves_legacy_amounts(self):
        targets = [
            dict(
                id=i,
                username=f"user-{i}",
                display_name="",
                user_group="team-a",
                role=1,
                status=1,
                quota=-1,
                used_quota=25_000_000,
            )
            for i in range(2, 203)
        ]
        options = {
            "QuotaPerUnit": "1000000",
            "USDExchangeRate": "7.1",
            "general_setting.quota_display_type": "CNY",
        }
        conn = FakeConn({"targets": targets, "options": options})
        response = self.user_list(conn)
        self.assertEqual(response.status_code, 200)
        data = response.json
        self.assertEqual(len(data["rows"]), len(targets))
        self.assertEqual(sum("FROM options" in sql for sql, _ in conn.sql), 1)
        self.assertLessEqual(len(conn.sql), 2, "no per-user balance queries")
        self.assertEqual(
            data["currency_display"],
            {
                "base_currency": "USD",
                "default_currency": "CNY",
                "quota_per_unit": "1000000",
                "usd_cny_rate": "7.1",
                "rate_source": "USDExchangeRate",
            },
        )
        user = data["rows"][-1]
        self.assertEqual(user["user_group"], "team-a")
        self.assertEqual((user["quota"], user["used_quota"]), (-1, 25_000_000))
        self.assertEqual(
            (user["quota_usd"], user["used_quota_usd"]), ("-0.000001", "25")
        )
        self.assertEqual(
            (user["quota_yuan"], user["used_quota_yuan"]), ("-0.000002", "50")
        )

    def test_empty_user_list_distinguishes_missing_and_invalid_settings(self):
        options = {}
        display = self.user_list(FakeConn({"targets": [], "options": options})).json
        self.assertEqual(display["rows"], [])
        self.assertEqual(display["currency_display"]["default_currency"], "USD")
        self.assertEqual(display["currency_display"]["quota_per_unit"], "500000")
        self.assertEqual(display["currency_display"]["usd_cny_rate"], "7.3")
        options["USDExchangeRate"] = "0"
        invalid_rate = self.user_list(FakeConn({"targets": [], "options": options}))
        self.assertIsNone(invalid_rate.json["currency_display"]["usd_cny_rate"])
        options["QuotaPerUnit"] = "0"
        invalid_unit = self.user_list(FakeConn({"targets": [], "options": options}))
        self.assertEqual(invalid_unit.status_code, 400)
        self.assertIn("QuotaPerUnit", invalid_unit.json["error"])
        self.assertNotIn("rows", invalid_unit.json)

    @unittest.skipUnless(DSN, "Requires a disposable PostgreSQL test database")
    def test_list_selects_account_balances_not_logs_and_reloads_site_options(self):
        with isolated_schema() as connect:
            with connect() as conn:
                conn.execute("""CREATE TABLE users(
                    id bigint, username text, display_name text, "group" text,
                    role int, status int, quota bigint, used_quota bigint, remark text,
                    deleted_at timestamp)""")
                conn.execute(
                    "CREATE TABLE tokens(user_id bigint, deleted_at timestamp)"
                )
                conn.execute("CREATE TABLE options(key text PRIMARY KEY, value text)")
                conn.execute("""INSERT INTO users VALUES
                    (1,'alice',NULL,'dev',1,1,50000000,25000000,NULL,NULL),
                    (2,'bob',NULL,NULL,1,2,-2500000,0,NULL,NULL),
                    (3,'deleted',NULL,NULL,1,1,10,20,NULL,now())""")
                conn.execute("INSERT INTO tokens VALUES (1,NULL),(1,now())")
                conn.execute("""INSERT INTO options VALUES
                    ('general_setting.quota_display_type','CNY'),
                    ('USDExchangeRate','7.3'),('Price','99')""")
            data = self.user_list(connect()).json
            self.assertEqual(data["currency_display"]["default_currency"], "CNY")
            self.assertEqual(data["currency_display"]["usd_cny_rate"], "7.3")
            alice, bob = data["rows"]
            self.assertEqual((alice["user_group"], alice["token_count"]), ("dev", 1))
            self.assertEqual(
                (alice["quota_usd"], alice["used_quota_usd"]), ("100", "50")
            )
            self.assertEqual(
                (bob["user_group"], bob["quota_usd"], bob["used_quota_usd"]),
                ("", "-5", "0"),
            )
            with connect() as conn:
                conn.execute("INSERT INTO options VALUES ('QuotaPerUnit','1000000')")
                conn.execute(
                    "UPDATE options SET value='invalid' WHERE key='USDExchangeRate'"
                )
            latest = self.user_list(connect()).json
            self.assertIsNone(latest["currency_display"]["usd_cny_rate"])
            self.assertEqual(latest["rows"][0]["quota_usd"], "50")
            self.assertEqual(latest["rows"][0]["quota_yuan"], "100")

    def test_apply_calls_new_api_atomic_add_and_stops_after_failure(self):
        conn = FakeConn({"operator": self.operator, "targets": self.targets})

        def mutate(_operator, user_id, _mode, _units):
            if user_id == 3:
                raise quota.QuotaError("失败")

        with (
            patch.object(quota, "connect", return_value=conn),
            patch.object(quota, "_call_manage", side_effect=mutate) as call,
        ):
            result = quota.apply("admin", self.body)
        self.assertFalse(result["completed"])
        self.assertEqual([row["ok"] for row in result["results"]], [True, False])
        self.assertEqual(call.call_count, 2)
        self.assertEqual(call.call_args_list[0].args[2:], ("add", 190000000))
        self.assertTrue(all("UPDATE" not in query for query, _ in conn.sql))

    def test_apply_sends_five_concurrently_and_waits_before_next_wave(self):
        ids = list(range(2, 13))
        targets = [dict(id=i, username=str(i), role=1, quota=1) for i in ids]
        conn = FakeConn({"operator": self.operator, "targets": targets})
        lock = threading.Lock()
        barrier = threading.Barrier(5)
        active = maximum = 0
        finished = []

        def mutate(_operator, user_id, _mode, _units):
            nonlocal active, maximum
            with lock:
                if user_id >= 7:
                    self.assertTrue(set(range(2, 7)).issubset(finished))
                if user_id == 12:
                    self.assertTrue(set(range(2, 12)).issubset(finished))
                active += 1
                maximum = max(maximum, active)
            if user_id != 12:
                barrier.wait(timeout=3)
            with lock:
                active -= 1
                finished.append(user_id)

        with (
            patch.object(quota, "connect", return_value=conn),
            patch.object(quota, "_call_manage", side_effect=mutate) as call,
        ):
            result = quota.apply("admin", {**self.body, "user_ids": ids})
        self.assertTrue(result["completed"])
        self.assertEqual(maximum, 5)
        self.assertEqual(call.call_count, 11)
        self.assertEqual([r["id"] for r in result["results"]], ids)

    def test_failed_wave_reports_all_five_and_never_starts_next_wave(self):
        ids = list(range(2, 13))
        targets = [dict(id=i, username=str(i), role=1, quota=1) for i in ids]
        conn = FakeConn({"operator": self.operator, "targets": targets})

        def mutate(_operator, user_id, _mode, _units):
            if user_id == 3:
                raise quota.QuotaError("失败")

        with (
            patch.object(quota, "connect", return_value=conn),
            patch.object(quota, "_call_manage", side_effect=mutate) as call,
        ):
            result = quota.apply("admin", {**self.body, "user_ids": ids})
        self.assertFalse(result["completed"])
        self.assertEqual(call.call_count, 5)
        self.assertEqual([r["id"] for r in result["results"]], ids[:5])
        self.assertEqual(result["remaining_user_ids"], ids[5:])
        self.assertEqual(sum(r["ok"] for r in result["results"]), 4)

    def test_preview_to_http_uses_site_units_without_overwriting_recent_usage(self):
        conn = FakeConn(
            {
                "targets": [self.targets[0]],
                "operator": self.operator,
                "options": {"USDExchangeRate": "7.3", "QuotaPerUnit": "500000"},
            }
        )
        opener = Mock()
        opener.open.side_effect = lambda *args, **kwargs: BytesIO(b'{"success":true}')
        with (
            patch.object(quota, "connect", return_value=conn),
            patch.object(quota.urllib.request, "build_opener", return_value=opener),
        ):
            for currency, amount, mode, expected in [
                ("CNY", "100", "add", 6849315),
                ("USD", "100", "add", 50000000),
                ("CNY", "730", "subtract", 50000000),
            ]:
                body = dict(user_ids=[2], mode=mode, currency=currency, amount=amount)
                preview = quota.preview("admin", body)
                self.targets[0]["quota"] -= 1000
                result = quota.apply("admin", {**body, "quote": preview["quote"]})
                self.assertTrue(result["completed"])
                request = opener.open.call_args.args[0]
                self.assertEqual(request.get_method(), "POST")
                self.assertTrue(request.full_url.endswith("/api/user/manage"))
                self.assertEqual(
                    json.loads(request.data),
                    {"id": 2, "action": "add_quota", "mode": mode, "value": expected},
                )
                self.assertEqual(
                    request.get_header("Authorization"),
                    "Bearer " + self.operator["access_token"],
                )
        self.assertEqual(opener.open.call_count, 3)

    def test_preview_equivalents_use_integer_delta_and_original_balance_for_each_user(
        self,
    ):
        options = {"USDExchangeRate": "7.3", "QuotaPerUnit": "500000"}
        conn = FakeConn(
            dict(operator=self.operator, targets=self.targets, options=options)
        )
        with (
            patch.object(quota, "connect", return_value=conn),
            patch.object(quota, "_call_manage") as send,
        ):
            result = quota.preview(
                "admin",
                dict(user_ids=[2, 3], mode="subtract", amount="100", currency="CNY"),
            )
            # 6,849,315 raw units per person. Do not multiply a rounded $13.70.
            self.assertEqual(result["equivalent_amount"], "13.69863")
            self.assertEqual(result["equivalent_total_amount"], "27.39726")
            self.assertEqual(
                [
                    (r["equivalent_before"], r["equivalent_after"])
                    for r in result["users"]
                ],
                [("1.16", "-12.53863"), ("2.32", "-11.37863")],
            )
            options["USDExchangeRate"] = "0"
            result = quota.preview(
                "admin", dict(user_ids=[2, 3], mode="add", amount="20", currency="USD")
            )
            self.assertIsNone(result["equivalent_total_amount"])
            self.assertIsNone(result["users"][0]["equivalent_after"])
            self.assertEqual(result["users"][0]["estimated_after"], "21.16")
            send.assert_not_called()

    def test_page_auth_and_mutation_header(self):
        client = app.test_client()
        self.assertEqual(client.get("/cockpit/users/").status_code, 302)
        with (
            patch("new_api_cockpit.app.request_identity", side_effect=fixture_identity),
            patch("new_api_cockpit.app.load_site_name", return_value="Test"),
            patch.object(quota, "preview", return_value={"users": []}) as preview,
        ):
            self.assertEqual(
                client.get("/cockpit/users/", auth=session_auth("admin")).status_code,
                200,
            )
            self.assertIn(
                "用户组",
                client.get("/cockpit/users/", auth=session_auth("admin")).get_data(
                    as_text=True
                ),
            )
            self.assertEqual(
                client.post(
                    "/cockpit/api/users/quota/preview",
                    json=self.body,
                    auth=session_auth("admin"),
                ).status_code,
                403,
            )
            response = client.post(
                "/cockpit/api/users/quota/preview",
                json=self.body,
                headers={"X-Quota-Action": "preview"},
                auth=session_auth("admin"),
            )
            self.assertEqual(response.status_code, 200)
            preview.assert_called_once()


if __name__ == "__main__":
    unittest.main()
