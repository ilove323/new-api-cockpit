"""A real ledger lock, two workers and a fast clock; no outgoing messages."""

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from database import MonitorTestCase
from new_api_cockpit import balance, scopes, timers
from new_api_cockpit.locks import BALANCE_LOCK


class DailyDeliveryTest(MonitorTestCase):
    def setUp(self):
        super().setUp()
        self.due = datetime.now(balance.TZ).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        month = self.due.date().replace(day=1)
        with self.connect() as conn:
            conn.execute(
                "UPDATE balance_settings SET enabled=true, threshold=2,budget=1,start_month=%s WHERE scope_id=1",
                (month,),
            )
        self.query = self.enterContext(
            patch.object(
                balance,
                "source_channel_amounts",
                return_value={
                    month: [
                        dict(channel_id=1, channel_name="fixture", amount=Decimal(2))
                    ]
                },
            )
        )

    def runs(self):
        with self.connect() as conn:
            return conn.execute(
                "SELECT scope_id,day FROM balance_daily_runs"
            ).fetchall()

    def test_settings_transaction_collides_with_daily_inventory_no_early_send_or_duplicate(
        self,
    ):
        stopped = threading.Event()
        waits = []
        with self.connect() as edit:
            edit.execute("SELECT pg_advisory_xact_lock(%s)", (BALANCE_LOCK,))

            def release(seconds):
                waits.append(seconds)
                self.assertEqual(self.runs(), [])
                self.query.assert_not_called()
                self.notify.assert_not_called()
                edit.commit()
                return False

            with (
                patch.object(stopped, "wait", side_effect=release),
                patch.object(timers, "datetime") as clock,
            ):
                clock.now.return_value = self.due + timedelta(seconds=10)
                timers.check_due(self.due, self.due, stopped)
        self.assertEqual(len(waits), 1)
        self.assertEqual(self.runs(), [dict(scope_id=1, day=self.due.date())])
        self.assertEqual(balance.check_once(self.due), balance.DailyStatus.COMPLETE)
        self.assertEqual(self.notify.call_count, 1)
        self.assertEqual(self.query.call_count, 1)

    def test_simultaneous_workers_only_one_real_check_and_no_manual_silent_skip(self):
        entered, release = threading.Event(), threading.Event()

        def block(*args):
            entered.set()
            if not release.wait(6):
                raise AssertionError("source not released")
            return self.query.return_value

        self.query.side_effect = block
        with ThreadPoolExecutor(2) as workers:
            leader = workers.submit(balance.check_all_enabled, self.due)
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(
                    workers.submit(balance.check_once, self.due).result(2),
                    balance.DailyStatus.BUSY,
                )
                with self.assertRaises(balance.CheckBusy):
                    balance.check_once(self.due, daily=False)
            finally:
                release.set()
            self.assertEqual(leader.result(2), {1: balance.DailyStatus.CHECKED})
        self.assertEqual(balance.check_once(self.due), balance.DailyStatus.COMPLETE)
        self.assertEqual(self.query.call_count, 1)
        self.assertEqual(len(self.runs()), 1)
        self.assertEqual(self.notify.call_count, 1)

    def test_busy_retries_only_busy_scopes_and_never_crosses_date_or_shutdown(self):
        stopped = threading.Event()
        busy = {
            1: balance.DailyStatus.CHECKED,
            2: balance.DailyStatus.BUSY,
            3: balance.DailyStatus.FAILED,
            4: balance.DailyStatus.DISABLED,
        }
        for kind in ("released", "midnight", "shutdown", "exhausted"):
            with (
                self.subTest(kind=kind),
                patch.object(stopped, "wait", return_value=kind == "shutdown") as wait,
                patch.object(timers, "datetime") as clock,
                patch.object(balance, "check_all_enabled") as dispatch,
            ):
                clock.now.return_value = self.due + timedelta(
                    days=int(kind == "midnight")
                )
                if kind == "exhausted":
                    dispatch.return_value = busy
                else:
                    dispatch.side_effect = [busy, {2: balance.DailyStatus.COMPLETE}]
                if kind == "exhausted":
                    with self.assertLogs(timers.LOG, level="WARNING"):
                        timers.check_due(self.due, self.due, stopped)
                    self.assertGreater(wait.call_count, 0)
                    self.assertLessEqual(wait.call_count, 5)
                    self.assertEqual(dispatch.call_count, wait.call_count + 1)
                else:
                    timers.check_due(self.due, self.due, stopped)
                    self.assertEqual(
                        dispatch.call_count, 2 if kind == "released" else 1
                    )
                for retry in dispatch.call_args_list[1:]:
                    self.assertEqual(retry.kwargs["only"], {2})

    def test_one_ledger_failure_is_rolled_back_others_commit_and_do_not_repeat(self):
        scopes.refresh_scopes()
        with self.connect() as conn:
            conn.execute(
                "UPDATE balance_settings SET enabled=true,threshold=2,budget=1 WHERE scope_id=2"
            )
        persist = balance.persist_state

        def fail_first(conn, scope_id, *args):
            event = persist(conn, scope_id, *args)
            if scope_id == 1:
                raise RuntimeError("rollback first ledger")
            return event

        with (
            patch.object(balance, "persist_state", side_effect=fail_first),
            self.assertLogs(level="ERROR"),
        ):
            outcomes = balance.check_all_enabled(self.due)
        self.assertEqual(
            outcomes, {1: balance.DailyStatus.FAILED, 2: balance.DailyStatus.CHECKED}
        )
        self.assertEqual(self.runs(), [dict(scope_id=2, day=self.due.date())])
        self.assertEqual(self.notify.call_count, 1)
        self.assertEqual(self.notify.call_args.kwargs["scope_id"], 2)
        self.assertEqual(
            balance.check_all_enabled(self.due),
            {1: balance.DailyStatus.CHECKED, 2: balance.DailyStatus.COMPLETE},
        )
        self.assertEqual(self.notify.call_count, 2)
