"""Shared application container: no role inherits the full parent environment."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from new_api_cockpit import pools


class PoolTest(unittest.TestCase):
    def test_workloads_receive_different_identities_and_only_needed_secrets(self):
        env = dict(
            PATH="/bin",
            COCKPIT_MASTER_KEY="synthetic",
            NEW_API_INTERNAL_URL="http://fixture",
            MONITOR_DATABASE_URL="db",
            PGPASSWORD="read",
            PGUSER="reader",
            CHAT_ENABLED="true",
            CHAT_DATA_DIR="/app/data/chat",
            CHAT_MAX_CONCURRENT_RUNS="2",
            IMAGE_STUDIO_RECEIPT_TTL="86400",
            SESSION_SECRET="never",
            REDISCLI_AUTH="never",
            POSTGRES_PASSWORD="never",
            SOME_NEW_SECRET="never",
        )
        with patch.object(pools.os, "geteuid", return_value=0):
            self.assertEqual(
                len({pools._identity(r.uid)["user"] for r in pools.ROLES.values()}), 3
            )
        self.assertEqual(pools.enabled({}), ["web"])
        self.assertEqual(pools.enabled(env), ["web", "image", "chat"])
        for name, cfg in pools.ROLES.items():
            child = pools.environment(name, env, "ephemeral")
            self.assertNotIn("never", child.values())
            self.assertEqual("COCKPIT_MASTER_KEY" in child, name == "web")
            self.assertEqual("PGPASSWORD" in child, name != "chat")
            self.assertEqual("MONITOR_DATABASE_URL" in child, name != "chat")
            self.assertEqual("CHAT_DATA_DIR" in child, name == "chat")
            self.assertEqual("COCKPIT_LOCAL_BRIDGE" in child, name != "image")
            self.assertEqual("IMAGE_STUDIO_RECEIPT_TTL" in child, name == "image")
            self.assertIn(f"0.0.0.0:{cfg.port}", pools._command(name))

    def test_only_failed_master_restarts_and_schema_runs_once(self):
        started = []

        def spawn(cmd, **kwargs):
            p = Mock(pid=100 + len(started))
            failed = (
                kwargs["env"]["COCKPIT_PROCESS_ROLE"] == "chat" and len(started) == 2
            )
            p.poll.return_value = 1 if failed else None
            p.terminate.side_effect = lambda: setattr(p.poll, "return_value", 0)
            started.append((kwargs["env"]["COCKPIT_PROCESS_ROLE"], p))
            return p

        stop = Mock()
        stop.is_set.side_effect = lambda: len(started) >= 4
        env = {
            "MONITOR_DATABASE_URL": "db",
            "COCKPIT_MASTER_KEY": "test",
            "CHAT_ENABLED": "true",
        }
        with (
            patch.dict(pools.os.environ, env, clear=True),
            patch.object(pools.os, "geteuid", return_value=0),
            patch.object(pools.os, "killpg") as kill,
            patch.object(pools.signal, "signal"),
            patch.object(pools, "Event", return_value=stop),
            patch.object(pools.time, "monotonic", side_effect=iter(range(0, 60, 2))),
            patch.object(pools.subprocess, "Popen", side_effect=spawn),
            patch.object(
                pools.subprocess, "run", return_value=SimpleNamespace(returncode=0)
            ) as migrate,
        ):
            pools.serve()
        self.assertEqual(
            [name for name, _ in started], ["web", "image", "chat", "chat"]
        )
        migrate.assert_called_once()
        self.assertEqual(migrate.call_args.kwargs["env"]["COCKPIT_PROCESS_ROLE"], "web")
        self.assertEqual(kill.call_args_list[0].args[0], 102)
        for _, p in (started[0], started[1], started[3]):
            p.terminate.assert_called_once()

    def test_no_workers_on_schema_failure(self):
        with (
            patch.dict(
                pools.os.environ,
                {"MONITOR_DATABASE_URL": "db", "COCKPIT_MASTER_KEY": "test"},
                clear=True,
            ),
            patch.object(pools.os, "geteuid", return_value=0),
            patch.object(pools.signal, "signal"),
            patch.object(pools.subprocess, "Popen") as spawn,
            patch.object(
                pools.subprocess, "run", return_value=SimpleNamespace(returncode=1)
            ),
            self.assertRaises(SystemExit),
        ):
            pools.serve()
        spawn.assert_not_called()
