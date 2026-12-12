"""Real SQL against isolated fixture schemas; upstream mutations are ALWAYS mocked."""

import multiprocessing
import os
import threading
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from cryptography.fernet import Fernet

from new_api_cockpit import balance, locks, notifications, quota, operation_records
from new_api_cockpit import quota_timer
from new_api_cockpit import (
    quota_schedule as schedules,
    quota_schedule_executor as executor,
)
from new_api_cockpit.report import TZ

DSN = os.environ.get("TEST_SCHEDULE_DATABASE_URL") or os.environ.get(
    "MONITOR_DATABASE_URL"
)


def _interruptible_leader(schema, now, ready):
    """Use a fresh process/connection so process death releases a real leader lock."""

    def connect():
        return psycopg.connect(
            DSN, row_factory=dict_row, options="-c search_path=" + schema
        )

    sent = []
    check_wave = executor._check_wave

    def pause_between_batches(ids, groups, admin):
        if sent:
            ready.send(sorted(sent))
            threading.Event().wait(30)
            raise InterruptedError("timed out waiting for test parent")
        return check_wave(ids, groups, admin)

    with (
        patch.object(balance, "connect", connect),
        patch.object(balance, "configured", return_value=True),
        patch.object(quota, "connect", connect),
        patch.object(quota.user_pat, "configured", return_value=False),
        patch.object(
            quota, "_call_manage", side_effect=lambda _, uid, *args: sent.append(uid)
        ),
        patch.object(executor, "_check_wave", side_effect=pause_between_batches),
        patch.object(executor, "datetime") as execution_clock,
        patch.object(quota_timer, "datetime") as timer_clock,
    ):
        timer_clock.now.return_value = execution_clock.now.return_value = now
        quota_timer.serve(threading.Event())


@unittest.skipUnless(
    DSN, "Schedule SQL integration needs an isolated PostgreSQL test database"
)
class ScheduleDatabaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = "quota_schedule_test_" + uuid.uuid4().hex
        with psycopg.connect(DSN) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))

    @classmethod
    def tearDownClass(cls):
        with psycopg.connect(DSN) as conn:
            conn.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(cls.schema))
            )

    def connect(self):
        return psycopg.connect(
            DSN, row_factory=dict_row, options="-c search_path=" + self.schema
        )

    def run_state(self, run_id):
        # Inspect internal execution state directly, not a redundant public API.
        with self.connect() as conn:
            run = conn.execute(
                "SELECT * FROM quota_schedule_runs WHERE id=%s", (run_id,)
            ).fetchone()
            if not run:
                raise ValueError("执行记录不存在。")
            rows = conn.execute(
                "SELECT * FROM quota_schedule_run_items WHERE run_id=%s ORDER BY user_id",
                (run_id,),
            ).fetchall()
        for row in rows:
            row["amount_yuan"] = str(
                Decimal(row["amount_units"]) / quota.QUOTA_PER_YUAN
            )
        return {"run": run, "rows": rows}

    def source_connect(self):
        return psycopg.connect(
            DSN,
            row_factory=dict_row,
            options="-c search_path="
            + self.schema
            + " -c default_transaction_read_only=on",
        )

    def setUp(self):
        self.patches = [
            patch.object(balance, "configured", return_value=True),
            patch.object(balance, "connect", self.connect),
            patch.object(quota, "connect", self.source_connect),
        ]
        for mocked in self.patches:
            mocked.start()
            self.addCleanup(mocked.stop)
        balance.initialize()
        with self.connect() as conn:
            conn.execute("TRUNCATE user_management_operations CASCADE")
            conn.execute(
                "TRUNCATE quota_schedule_run_targets,quota_schedule_run_items,quota_schedule_runs,quota_schedule_rule_groups,quota_schedule_rules RESTART IDENTITY"
            )
            conn.execute("""CREATE TABLE IF NOT EXISTS users (id bigint PRIMARY KEY,username text,display_name text,
                "group" text,role integer,status integer,access_token text,quota bigint,deleted_at timestamptz);
                CREATE TABLE IF NOT EXISTS options (key text PRIMARY KEY,value text)""")
            conn.execute("TRUNCATE users,options")
            conn.execute("""INSERT INTO users VALUES (1,'admin','Administrator','admins',100,1,'fixture-pat',0,NULL),
                (20,'manager','','admins',10,1,'fixture-manager-pat',0,NULL);
                INSERT INTO options VALUES ('GroupRatio','{"team-a":1,"empty":1,"admins":1}')""")
            for user_id in range(2, 14):
                conn.execute(
                    "INSERT INTO users VALUES (%s,%s,'Display','team-a',1,1,'',0,NULL)",
                    (user_id, f"user-{user_id}"),
                )
            conn.execute(
                "INSERT INTO users VALUES (14,'disabled','','team-a',1,2,'',0,NULL),(15,'deleted','','team-a',1,1,'',0,now()),(16,'other','','TEAM-A',1,1,'',0,NULL)"
            )
        self.now = datetime(2026, 10, 2, tzinfo=TZ)
        self.clock = self.enterContext(patch.object(executor, "datetime"))
        self.clock.now.return_value = self.now
        self.body = {
            "enabled": True,
            "period": "daily",
            "operation": "add",
            "amount_yuan": "100.01",
            "groups": ["team-a"],
        }

    def rule(self):
        return schedules.save_rule(
            "admin", self.body, now=self.now - timedelta(hours=1)
        )["id"]

    def queued(self):
        self.rule()
        return schedules.claim_due(self.now)[0]

    def test_create_save_version_pause_delete_history_and_secret_boundaries(self):
        rule_id = self.rule()
        response = schedules.list_rules("admin")
        rule = response["rows"][0]
        self.assertEqual(rule["amount_yuan"], "100.01")
        self.assertEqual(rule["next_run_at"], self.now)
        self.assertNotIn("fixture-pat", str(response))
        with self.assertRaises(schedules.ScheduleConflict):
            schedules.save_rule("admin", {**self.body, "version": 0}, rule_id, self.now)
        with self.assertRaises(schedules.ScheduleForbidden):
            schedules.save_rule(
                "manager", {**self.body, "version": 1}, rule_id, self.now
            )
        schedules.set_enabled("admin", rule_id, {"version": 1, "enabled": False})
        self.assertFalse(schedules.list_rules("admin")["rows"][0]["enabled"])
        with self.connect() as conn:
            conn.execute("UPDATE users SET access_token='' WHERE id=1")
        schedules.delete_rule("admin", rule_id, {"version": 2})
        self.assertEqual(schedules.list_rules("admin")["rows"], [])

    def test_claim_is_unique_under_concurrent_workers_and_advances_calendar(self):
        self.rule()
        with ThreadPoolExecutor(max_workers=2) as pool:
            claimed = list(pool.map(schedules.claim_due, [self.now, self.now]))
        self.assertEqual(sum(len(ids) for ids in claimed), 1)
        self.assertEqual(schedules.claim_due(self.now), [])
        self.assertEqual(schedules.next_due(), self.now + timedelta(days=1))

    def test_start_deadline_applies_to_queued_rules_not_later_waves(self):
        # All three are claimed on time. The second run crosses the deadline
        # while it is already sending, and the third is too late to start.
        for _ in range(3):
            self.rule()
        runs = schedules.claim_due(self.now)
        self.assertEqual(len(runs), 3)
        for run_id, delay in zip(runs, (299, 300, 301), strict=True):
            self.clock.now.return_value = self.now + timedelta(seconds=delay)

            def advance_clock(admin, uid, *args):
                if uid == 2:
                    self.clock.now.return_value = self.now + timedelta(
                        seconds=delay + 1
                    )

            with patch.object(quota, "_call_manage", side_effect=advance_clock) as call:
                executor.execute(run_id, lambda: None)
            if delay <= 300:
                self.assertCountEqual(
                    [c.args[1] for c in call.call_args_list], range(2, 14)
                )
                self.assertEqual(self.run_state(run_id)["run"]["status"], "success")
            else:
                call.assert_not_called()
                self.assert_no_record(run_id)
        self.assertEqual(schedules.claim_due(self.now + timedelta(minutes=8)), [])
        self.assertEqual(schedules.next_due(), self.now + timedelta(days=1))

    def test_standby_recovers_only_committed_first_wave_after_leader_death(self):
        self.rule()
        ctx = multiprocessing.get_context("spawn")
        reader, writer = ctx.Pipe(duplex=False)
        leader = ctx.Process(
            target=_interruptible_leader, args=(self.schema, self.now, writer)
        )
        leader.start()
        writer.close()
        try:
            with reader, self.connect() as standby:
                standby.autocommit = True
                self.assertTrue(reader.poll(15), "first wave not completed")
                self.assertEqual(reader.recv(), list(range(2, 12)))
                lock_sql = "SELECT pg_try_advisory_lock(%s) AS acquired"
                self.assertFalse(
                    standby.execute(lock_sql, (schedules.LEADER_LOCK,)).fetchone()[
                        "acquired"
                    ]
                )
                row = standby.execute(
                    "SELECT id,status FROM quota_schedule_runs"
                ).fetchone()
                self.assertEqual(row["status"], "running")
                leader.terminate()
                leader.join(timeout=5)
                self.assertFalse(leader.is_alive())
                deadline = time.monotonic() + 5
                while not standby.execute(
                    lock_sql, (schedules.LEADER_LOCK,)
                ).fetchone()["acquired"]:
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)
                run_id = row["id"]
                with patch.object(quota, "_call_manage") as api:
                    schedules.recover_interrupted()
                    self.assertEqual(schedules.claim_due(self.now), [])
                    executor.execute(run_id, lambda: None)
                    schedules.recover_interrupted()
                    api.assert_not_called()
                header = self.header(run_id)
                self.assertEqual(header["state"], "partial")
                self.assertEqual(
                    header["counts"],
                    dict(
                        planned=12,
                        total=10,
                        success=10,
                        failed=0,
                        uncertain=0,
                        skipped=0,
                        unsent=2,
                    ),
                )
                self.assertIn("中断", header["message"])
                self.assert_plans_empty(run_id)
        finally:
            if leader.is_alive():
                leader.kill()
                leader.join(timeout=5)
            leader.close()

    def test_all_rule_actions_identify_groups_and_never_target_the_executor(self):
        rule_id = self.rule()
        schedules.save_rule(
            "admin",
            {**self.body, "groups": ["team-a", "empty"], "version": 1},
            rule_id,
            self.now,
        )
        schedules.set_enabled("admin", rule_id, {"version": 2, "enabled": False})
        schedules.set_enabled("admin", rule_id, {"version": 3, "enabled": True})
        schedules.delete_rule("admin", rule_id, {"version": 4})
        with patch.object(quota, "connect", wraps=self.source_connect) as source:
            rows = operation_records.list_records("admin", {"kind": "schedule"})["rows"]
            self.assertEqual(
                source.call_count, 1
            )  # Actor only; a rule doesn't freeze group members.
        self.assertEqual(
            {r["action"] for r in rows},
            {
                "schedule.create",
                "schedule.edit",
                "schedule.enable",
                "schedule.disable",
                "schedule.delete",
            },
        )
        for row in rows:
            groups = (
                ["team-a"]
                if row["action"] == "schedule.create"
                else ["empty", "team-a"]
            )
            self.assertEqual(row["target_rule"], {"id": rule_id, "groups": groups})
            self.assertEqual(row["target_users"], [])
            self.assertEqual(row["target_user_count"], 0)
            item = operation_records.detail("admin", "management", row["id"])["rows"][0]
            self.assertIsNone(item["user_id"])
            self.assertEqual(item["target_rule"], row["target_rule"])

        # Legacy delete records lack group snapshots and incorrectly stored the actor ID.
        deleted = next(r for r in rows if r["action"] == "schedule.delete")
        with self.connect() as conn:
            conn.execute(
                "UPDATE user_management_operation_items SET user_id=1,before_data=before_data-'groups' WHERE operation_id=%s",
                (deleted["id"],),
            )
        legacy = operation_records.list_records("admin", {"kind": "schedule"})["rows"][
            0
        ]
        self.assertEqual(
            legacy["target_rule"], {"id": rule_id, "groups": ["empty", "team-a"]}
        )
        self.assertIsNone(
            operation_records.detail("admin", "management", deleted["id"])["rows"][0][
                "user_id"
            ]
        )

    def test_schedule_targets_keep_frozen_names_and_count_only_initiated_users(self):
        run_id = self.queued()
        with patch.object(quota, "_call_manage", return_value=None):
            executor.execute(run_id, lambda: None)
        with self.connect() as conn:
            conn.execute("UPDATE users SET username='renamed' WHERE id=2")
            conn.execute("DELETE FROM users WHERE id=3")
        header = next(
            r
            for r in operation_records.list_records("admin", {"kind": "schedule"})[
                "rows"
            ]
            if r["source"] == "schedule"
        )
        self.assertEqual(header["target_user_count"], 12)
        self.assertEqual(
            header["target_users"],
            [{"id": n, "username": f"user-{n}"} for n in range(2, 5)],
        )
        items = operation_records.detail("admin", "schedule", str(run_id))["rows"]
        self.assertEqual(
            [r["target_user"] for r in items],
            [{"id": n, "username": f"user-{n}"} for n in range(2, 14)],
        )
        with self.assertRaises(ValueError):
            operation_records.detail("manager", "schedule", str(run_id))

    def test_missed_cycles_have_no_operation_record_and_are_never_replayed(self):
        self.rule()
        self.assertEqual(schedules.claim_due(self.now + timedelta(days=40)), [])
        rows = [
            r
            for r in operation_records.list_records("admin", {"kind": "schedule"})[
                "rows"
            ]
            if r["source"] == "schedule"
        ]
        self.assertEqual(rows, [])
        with self.connect() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) AS n FROM quota_schedule_runs"
                ).fetchone()["n"],
                0,
            )
        self.assertEqual(schedules.next_due(), self.now + timedelta(days=41))

    def test_live_members_enabled_filter_ten_concurrency_and_durable_sending_state(
        self,
    ):
        run_id = self.queued()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO users VALUES (17,'new-user','','team-a',1,1,'',0,NULL)"
            )
        lock = threading.Lock()
        barrier = threading.Barrier(10)
        active = maximum = 0
        calls = []

        def mutate(admin, user_id, operation, units):
            nonlocal active, maximum
            with self.connect() as conn:
                state = conn.execute(
                    "SELECT status FROM quota_schedule_run_items WHERE run_id=%s AND user_id=%s",
                    (run_id, user_id),
                ).fetchone()
                self.assertEqual(state["status"], "sending")
            with lock:
                active += 1
                maximum = max(maximum, active)
                calls.append(user_id)
            if user_id < 12:
                barrier.wait(timeout=5)
            with lock:
                active -= 1
            self.assertEqual((operation, units), ("add", 50005000))

        with patch.object(quota, "_call_manage", side_effect=mutate):
            executor.execute(run_id, lambda: None)
        self.assertEqual(maximum, 10)
        self.assertCountEqual(calls[:10], range(2, 12))
        self.assertCountEqual(calls[10:], [12, 13, 17])
        detail = self.run_state(run_id)
        self.assertEqual(detail["run"]["status"], "success")
        self.assertEqual(detail["run"]["success_count"], 13)
        self.assertEqual(len(detail["rows"]), 13)
        self.assertTrue(all(item["amount_yuan"] == "100.01" for item in detail["rows"]))
        with self.connect() as conn:
            self.assertEqual(
                conn.execute("SELECT sum(quota) AS n FROM users").fetchone()["n"], 0
            )

    def test_failure_or_uncertain_result_stops_future_waves_and_preserves_success(self):
        for error, status in [
            (quota.QuotaError("rejected"), "partial"),
            (quota.QuotaRequestUncertain("timeout"), "unknown"),
        ]:
            with self.subTest(status=status):
                # A new due occurrence is explicit test setup, not retry logic.
                run_id = self.queued()

                def mutate(admin, user_id, operation, units):
                    if user_id == 3:
                        raise error

                with patch.object(quota, "_call_manage", side_effect=mutate) as call:
                    executor.execute(run_id, lambda: None)
                    self.assertCountEqual(
                        [entry.args[1] for entry in call.call_args_list], range(2, 12)
                    )
                detail = self.run_state(run_id)
                self.assertEqual(detail["run"]["status"], status)
                self.assertEqual(detail["run"]["success_count"], 9)
                self.assertEqual(detail["run"]["total_count"], 10)
                self.assertEqual(len(detail["rows"]), 10)
                self.assertEqual(self.header(run_id)["counts"]["unsent"], 2)
                self.assertEqual(self.header(run_id)["counts"]["skipped"], 0)
                self.assert_plans_empty(run_id)
                with patch.object(quota, "_call_manage") as call:
                    executor.execute(run_id, lambda: None)
                    call.assert_not_called()

    def test_disabled_executor_or_missing_pat_fails_without_mutation(self):
        run_id = self.queued()
        with self.connect() as conn:
            conn.execute("UPDATE users SET status=2 WHERE id=1")
        with patch.object(quota, "_call_manage") as call:
            executor.execute(run_id, lambda: None)
            call.assert_not_called()
        self.assert_no_record(run_id)

    def test_admin_pat_is_reread_between_waves_and_not_saved_in_history(self):
        run_id = self.queued()
        tokens = []

        def mutate(admin, user_id, operation, units):
            tokens.append(admin["access_token"])
            if user_id == 6:
                with self.connect() as conn:
                    conn.execute(
                        "UPDATE users SET access_token='fixture-rotated-pat' WHERE id=1"
                    )

        with patch.object(quota, "_call_manage", side_effect=mutate):
            executor.execute(run_id, lambda: None)
        self.assertEqual(tokens[:10], ["fixture-pat"] * 10)
        self.assertEqual(tokens[10:], ["fixture-rotated-pat"] * 2)
        self.assertNotIn("fixture-rotated-pat", str(self.run_state(run_id)))

    def test_rule_edits_do_not_change_existing_run_snapshot(self):
        run_id = self.queued()
        schedules.save_rule(
            "admin", {**self.body, "amount_yuan": "200", "version": 1}, 1, self.now
        )
        with patch.object(quota, "_call_manage") as call:
            executor.execute(run_id, lambda: None)
        self.assertTrue(all(c.args[3] == 50005000 for c in call.call_args_list))
        self.assertEqual(schedules.list_rules("admin")["rows"][0]["amount_yuan"], "200")

    def test_pause_before_execution_and_permission_preflight_fail_closed(self):
        run_id = self.queued()
        schedules.set_enabled("admin", 1, {"enabled": False, "version": 1})
        with patch.object(quota, "_call_manage") as call:
            executor.execute(run_id, lambda: None)
            call.assert_not_called()
        self.assert_no_record(run_id)
        with self.connect() as conn:
            conn.execute(
                "UPDATE quota_schedule_rules SET enabled=true,next_run_at=%s WHERE id=1",
                (self.now,),
            )
            conn.execute("UPDATE users SET role=10 WHERE id=1")
            conn.execute("UPDATE users SET role=10 WHERE id=2")
        run_id = schedules.claim_due(self.now)[0]
        with patch.object(quota, "_call_manage") as call:
            executor.execute(run_id, lambda: None)
            call.assert_not_called()
        self.assert_no_record(run_id)

    def test_interrupted_sending_is_unknown_and_pending_is_never_resumed(self):
        run_id = self.queued()
        with self.connect() as conn:
            conn.execute(
                "UPDATE quota_schedule_runs SET status='running' WHERE id=%s", (run_id,)
            )
            conn.execute(
                """INSERT INTO quota_schedule_run_items(run_id,user_id,username,group_name,operation,amount_units,status)
                VALUES (%s,2,'sent','team-a','add',500000,'sending')""",
                (run_id,),
            )
            conn.execute(
                """INSERT INTO quota_schedule_run_targets(run_id,user_id,username,group_name,operation,amount_units)
                VALUES (%s,3,'pending','team-a','add',500000)""",
                (run_id,),
            )
        schedules.recover_interrupted()
        detail = self.run_state(run_id)
        self.assertEqual(detail["run"]["status"], "unknown")
        self.assertEqual([item["status"] for item in detail["rows"]], ["unknown"])
        # This legacy snapshot had no frozen count; it is not a one-person plan.
        self.assertEqual(
            self.header(run_id)["counts"],
            {"total": 1, "success": 0, "failed": 0, "uncertain": 1},
        )
        self.assert_plans_empty(run_id)
        with patch.object(quota, "_call_manage") as call:
            executor.execute(run_id, lambda: None)
            call.assert_not_called()

    def test_two_session_leader_lock_and_distinct_transaction_locks(self):
        with self.connect() as first, self.connect() as second:
            self.assertTrue(
                first.execute(
                    "SELECT pg_try_advisory_lock(%s) AS ok", (schedules.LEADER_LOCK,)
                ).fetchone()["ok"]
            )
            self.assertFalse(
                second.execute(
                    "SELECT pg_try_advisory_lock(%s) AS ok", (schedules.LEADER_LOCK,)
                ).fetchone()["ok"]
            )
            for lock in (locks.BALANCE_LOCK, locks.NOTIFICATION_LOCK):
                self.assertTrue(
                    second.execute(
                        "SELECT pg_try_advisory_xact_lock(%s) AS ok", (lock,)
                    ).fetchone()["ok"]
                )

    def test_both_notification_channels_send_while_quota_leader_lock_is_held(self):
        with self.connect() as conn:
            conn.execute("""INSERT INTO options VALUES ('SystemName','Fixture Gateway'),
                ('general_setting.quota_display_type','CNY'),('USDExchangeRate','6.8'),
                ('QuotaPerUnit','500000')""")
            conn.execute("DELETE FROM balance_alerts")
            conn.execute("UPDATE balance_settings SET enabled=true WHERE scope_id=1")
            conn.execute(
                """INSERT INTO balance_alerts(scope_id,remaining,threshold,spent,budget)
                VALUES (1,5,10,95,100)"""
            )

        def delivery_connect():
            conn = self.connect()
            # A regression must fail quickly instead of hanging on the session lock.
            conn.execute("SET lock_timeout='250ms'")
            return conn

        configs = {
            "feishu_app": {
                "app_id": "cli_fixture",
                "app_secret": "fixture-secret",
                "receive_id_type": "chat_id",
                "receive_id": "oc_fixture",
            },
            "dingtalk_webhook": {
                "webhook_url": "https://oapi.dingtalk.com/robot/send?access_token=fixture-token",
                "signing_enabled": False,
                "signing_secret": "",
            },
        }
        with (
            patch.dict(
                os.environ,
                {"NOTIFICATION_ENCRYPTION_KEY": Fernet.generate_key().decode()},
            ),
            patch.object(
                notifications, "load_site_name", return_value="Fixture Gateway"
            ),
            patch.object(notifications.ledger_money, "psycopg") as source,
            self.connect() as leader,
        ):
            # The live alert (unlike the connection test) reads the site quote.
            # Exercise that query against the same isolated options as the timer.
            source.connect.side_effect = lambda **kwargs: self.source_connect()
            leader.autocommit = True
            self.assertTrue(
                leader.execute(
                    "SELECT pg_try_advisory_lock(%s) AS ok", (schedules.LEADER_LOCK,)
                ).fetchone()["ok"]
            )
            for name, config in configs.items():
                with self.subTest(channel=name):
                    with self.connect() as conn:
                        conn.execute("UPDATE notification_settings SET enabled=false")
                    notifications.save(
                        {
                            "enabled": True,
                            "channel": name,
                            "version": notifications.snapshot(name)["version"],
                            **config,
                        },
                        "admin",
                    )
                    version = notifications.snapshot(name)["version"]
                    with (
                        patch.object(balance, "connect", delivery_connect),
                        patch.object(notifications.CHANNELS[name], "send") as send,
                    ):
                        notifications.deliver(
                            test=True, expected_version=version, channel=name
                        )
                        notifications.deliver(scope_id=1)
                    self.assertEqual(send.call_count, 2)
                    self.assertIn("余额监控测试", send.call_args_list[0].args[2])
                    self.assertIn("余额不足报警", send.call_args_list[1].args[2])
                    self.assertIn("总额度：¥680.00", send.call_args_list[1].args[2])
                    state = notifications.snapshot(name)
                    self.assertIsNotNone(state["last_success_at"])
                    self.assertIsNone(state["last_error"])
            with self.connect() as other:
                self.assertFalse(
                    other.execute(
                        "SELECT pg_try_advisory_lock(%s) AS ok",
                        (schedules.LEADER_LOCK,),
                    ).fetchone()["ok"]
                )

    def test_worker_executes_once_and_is_woken_via_notify(self):
        self.rule()
        stopped = threading.Event()
        errors = []

        def run():
            try:
                quota_timer.serve(stopped)
            except Exception as exc:
                if not stopped.is_set():
                    errors.append(type(exc).__name__)

        with (
            patch.object(quota_timer, "datetime") as clock,
            patch.object(quota, "_call_manage") as call,
        ):
            clock.now.return_value = self.now
            thread = threading.Thread(target=run, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 5
                finished = False
                while time.monotonic() < deadline:
                    with self.connect() as conn:
                        row = conn.execute(
                            "SELECT status FROM quota_schedule_runs ORDER BY id DESC LIMIT 1"
                        ).fetchone()
                    if row and row["status"] == "success":
                        finished = True
                        break
                    time.sleep(0.02)
                self.assertTrue(finished, errors)
                self.assertEqual(call.call_count, 12)
            finally:
                stopped.set()
                with self.connect() as conn:
                    conn.execute("SELECT pg_notify(%s,'')", (schedules.NOTIFY_CHANNEL,))
                thread.join(timeout=3)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])

    def test_disabling_does_not_require_pat_or_working_group_configuration(self):
        rule_id = self.rule()
        with self.connect() as conn:
            conn.execute("UPDATE users SET access_token='' WHERE id=1")
            conn.execute("UPDATE options SET value='invalid' WHERE key='GroupRatio'")
        schedules.set_enabled("admin", rule_id, {"enabled": False, "version": 1})
        with self.connect() as conn:
            self.assertFalse(
                conn.execute(
                    "SELECT enabled FROM quota_schedule_rules WHERE id=%s", (rule_id,)
                ).fetchone()["enabled"]
            )

    def test_lost_executor_pat_stops_remaining_waves_without_marking_recipients_ineligible(
        self,
    ):
        run_id = self.queued()

        def mutate(admin, user_id, operation, units):
            if user_id == 6:
                with self.connect() as conn:
                    conn.execute("UPDATE users SET access_token='' WHERE id=1")

        with patch.object(quota, "_call_manage", side_effect=mutate) as call:
            executor.execute(run_id, lambda: None)
            self.assertEqual(call.call_count, 10)
        detail = self.run_state(run_id)
        self.assertEqual(detail["run"]["status"], "partial")
        self.assertEqual(detail["run"]["success_count"], 10)
        self.assertEqual(detail["run"]["total_count"], 10)
        record = self.header(run_id)
        self.assertEqual(
            (record["counts"]["unsent"], record["counts"]["skipped"]), (2, 0)
        )
        self.assertIn("管理员", record["message"])
        self.assert_plans_empty(run_id)

    def test_promoted_recipient_is_skipped_but_other_authorized_users_continue(self):
        schedules.save_rule("manager", self.body, now=self.now - timedelta(hours=1))
        run_id = schedules.claim_due(self.now)[0]

        def promote_recipient(admin, user_id, operation, units):
            if user_id == 2:
                with self.connect() as conn:
                    conn.execute("UPDATE users SET role=10 WHERE id=12")

        with patch.object(quota, "_call_manage", side_effect=promote_recipient) as call:
            executor.execute(run_id, lambda: None)
        self.assertCountEqual(
            [c.args[1] for c in call.call_args_list], [*range(2, 12), 13]
        )
        self.assertEqual(self.header(run_id)["counts"]["skipped"], 1)
        self.assertEqual(self.header(run_id)["state"], "partial")

    def header(self, run_id):
        return next(
            r
            for r in operation_records.list_records("admin", {"kind": "schedule"})[
                "rows"
            ]
            if r["source"] == "schedule" and int(r["id"]) == run_id
        )

    def test_individual_changes_skip_only_the_affected_users_and_continue(self):
        with self.connect() as conn:
            conn.execute("""INSERT INTO users SELECT n,'added-'||n,'','team-a',1,1,'',0,NULL
                            FROM generate_series(30,40) n""")
        run_id = self.queued()

        def mutate(admin, user_id, operation, units):
            if user_id == 6:
                with self.connect() as conn:
                    conn.execute("""UPDATE users SET status=2 WHERE id=12;
                        UPDATE users SET deleted_at=now() WHERE id=13;
                        UPDATE users SET "group"='other' WHERE id=30;
                        INSERT INTO users VALUES(41,'late','','team-a',1,1,'',0,NULL)""")

        with patch.object(quota, "_call_manage", side_effect=mutate) as call:
            executor.execute(run_id, lambda: None)
        expected = [*range(2, 12), *range(31, 41)]
        self.assertCountEqual([c.args[1] for c in call.call_args_list], expected)
        detail = self.run_state(run_id)
        self.assertEqual([item["user_id"] for item in detail["rows"]], expected)
        self.assertEqual(detail["run"]["status"], "partial")
        record = self.header(run_id)
        self.assertEqual(record["target_user_count"], 20)
        self.assertEqual(
            record["counts"],
            dict(
                planned=23,
                total=20,
                success=20,
                failed=0,
                uncertain=0,
                skipped=3,
                unsent=3,
            ),
        )
        self.assertEqual(
            operation_records.detail("admin", "schedule", run_id)["counts"],
            record["counts"],
        )
        self.assert_plans_empty(run_id)

    def test_entire_middle_wave_ineligible_is_not_a_stop_or_success(self):
        with self.connect() as conn:
            conn.execute("""INSERT INTO users SELECT n,'added-'||n,'','team-a',1,1,'',0,NULL
                            FROM generate_series(30,39) n""")
        run_id = self.queued()

        def change_team(admin, uid, *args):
            if uid == 2:
                with self.connect() as conn:
                    conn.execute("""UPDATE users SET "group"='other'
                                    WHERE id IN (12,13) OR id BETWEEN 30 AND 37""")

        with patch.object(quota, "_call_manage", side_effect=change_team) as call:
            executor.execute(run_id, lambda: None)
        self.assertCountEqual(
            [c.args[1] for c in call.call_args_list], [*range(2, 12), 38, 39]
        )
        header = self.header(run_id)
        self.assertEqual(header["state"], "partial")
        self.assertEqual(
            header["counts"],
            dict(
                planned=22,
                total=12,
                success=12,
                failed=0,
                uncertain=0,
                skipped=10,
                unsent=10,
            ),
        )
        self.assert_plans_empty(run_id)

    def test_no_eligible_final_wave_does_not_turn_ten_of_twelve_into_success(self):
        run_id = self.queued()

        def disable_tail(admin, uid, *args):
            if uid == 2:
                with self.connect() as conn:
                    conn.execute("UPDATE users SET status=2 WHERE id IN (12,13)")

        with patch.object(quota, "_call_manage", side_effect=disable_tail) as call:
            executor.execute(run_id, lambda: None)
        self.assertCountEqual([c.args[1] for c in call.call_args_list], range(2, 12))
        header = self.header(run_id)
        self.assertEqual(header["state"], "partial")
        self.assertEqual(header["counts"]["skipped"], 2)
        self.assertEqual(header["counts"]["unsent"], 2)
        self.assertEqual(header["counts"]["success"], 10)

    def test_first_wave_skipped_then_eligible_tail_or_zero_requests(self):
        check = executor._check_wave
        for last in (11, 13):
            with self.connect() as conn:
                conn.execute("UPDATE users SET status=1 WHERE id BETWEEN 2 AND 13")
            run_id = self.queued()

            def check_after_disable(ids, groups, admin):
                if 2 in ids:
                    with self.connect() as conn:
                        conn.execute(
                            "UPDATE users SET status=2 WHERE id BETWEEN 2 AND %s",
                            (last,),
                        )
                return check(ids, groups, admin)

            with (
                patch.object(executor, "_check_wave", side_effect=check_after_disable),
                patch.object(quota, "_call_manage") as call,
            ):
                executor.execute(run_id, lambda: None)
            if last == 11:
                self.assertCountEqual(
                    [c.args[1] for c in call.call_args_list], [12, 13]
                )
                self.assertEqual(self.header(run_id)["counts"]["skipped"], 10)
                self.assertEqual(self.header(run_id)["state"], "partial")
            else:
                call.assert_not_called()
                self.assert_no_record(run_id)

    def test_skips_do_not_mask_an_uncertain_write_or_lump_in_unattempted_users(self):
        with self.connect() as conn:
            conn.execute("""INSERT INTO users SELECT n,'added-'||n,'','team-a',1,1,'',0,NULL
                            FROM generate_series(30,39) n""")
        run_id = self.queued()

        def change_then_disconnect(admin, uid, *args):
            if uid == 2:
                with self.connect() as conn:
                    conn.execute("UPDATE users SET status=2 WHERE id=12")
            if uid == 13:
                raise quota.QuotaRequestUncertain("fixture lost response")

        with patch.object(
            quota, "_call_manage", side_effect=change_then_disconnect
        ) as call:
            executor.execute(run_id, lambda: None)
            schedules.recover_interrupted()
            executor.execute(run_id, lambda: None)
        self.assertCountEqual(
            [c.args[1] for c in call.call_args_list],
            [*range(2, 12), 13, *range(30, 38)],
        )
        record = self.header(run_id)
        self.assertEqual(record["state"], "unknown")
        self.assertEqual(
            record["counts"],
            dict(
                planned=22,
                total=19,
                success=18,
                failed=0,
                uncertain=1,
                skipped=1,
                unsent=3,
            ),
        )

    def test_queued_and_preparation_interruptions_are_not_reported_as_success(self):
        first = self.queued()
        second = self.queued()
        with self.connect() as conn:
            conn.execute(
                "UPDATE quota_schedule_runs SET status='running' WHERE id=%s", (second,)
            )
        schedules.recover_interrupted()
        self.assert_no_record(first)
        self.assert_no_record(second)

    def assert_plans_empty(self, run_id):
        with self.connect() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) AS n FROM quota_schedule_run_targets WHERE run_id=%s",
                    (run_id,),
                ).fetchone()["n"],
                0,
            )

    def assert_no_record(self, run_id):
        with self.connect() as conn:
            self.assertIsNone(
                conn.execute(
                    "SELECT id FROM quota_schedule_runs WHERE id=%s", (run_id,)
                ).fetchone()
            )
        with self.assertRaisesRegex(ValueError, "不存在"):
            self.run_state(run_id)
        self.assert_plans_empty(run_id)

    def test_no_eligible_users_produces_no_operation_record(self):
        run_id = self.queued()
        with self.connect() as conn:
            conn.execute("UPDATE users SET status=2 WHERE role=1")
        with patch.object(quota, "_call_manage") as call:
            executor.execute(run_id, lambda: None)
            call.assert_not_called()
        self.assert_no_record(run_id)

    def test_plan_is_not_a_record_and_inflight_count_is_uncertain(self):
        from new_api_cockpit import operation_records

        run_id = self.queued()
        self.assertFalse(
            [
                r
                for r in operation_records.list_records("admin", {"kind": "schedule"})[
                    "rows"
                ]
                if r["source"] == "schedule"
            ]
        )

        def mutate(admin, user_id, operation, units):
            if user_id == 2:
                rows = operation_records.list_records("admin", {"kind": "schedule"})[
                    "rows"
                ]
                record = next(
                    row for row in rows if row["action"] == "schedule.execute"
                )
                self.assertEqual(record["counts"]["uncertain"], 10)
                self.assertEqual(record["counts"]["total"], 10)
                self.assertEqual(record["counts"]["planned"], 12)
                self.assertEqual(record["counts"]["unsent"], 2)
                self.assertEqual(record["target_user_count"], 10)
                self.assertEqual(
                    record["target_users"],
                    [{"id": n, "username": f"user-{n}"} for n in range(2, 5)],
                )

        with patch.object(quota, "_call_manage", side_effect=mutate):
            executor.execute(run_id, lambda: None)
        self.assertEqual(self.run_state(run_id)["run"]["success_count"], 12)


if __name__ == "__main__":
    unittest.main()
