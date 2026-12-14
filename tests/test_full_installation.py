"""Configuration and metadata migration without touching any real instance.

For the actual Linux installer, admin setup, live gateway and rollback use
tests/deployment_stack.py with a disposable, loopback-only Docker project.
"""

from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import secrets
import tempfile
from urllib.parse import quote
from uuid import uuid4
import unittest

from cryptography.fernet import Fernet

from new_api_cockpit import receipt_transfer

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "legacy", ROOT / "deploy/full-stack/legacy.py"
)
legacy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(legacy)


def fixture():
    password = secrets.token_hex(12) + ":@%+?&=$ #"
    encoded = quote(password, safe="")
    shared = dict(
        PGHOST="postgres",
        PGPORT="5432",
        PGUSER="cockpit_reader",
        PGPASSWORD=password,
        PGDATABASE="new_api",
        NEW_API_INTERNAL_URL="http://new-api:3000",
        CHAT_DATA_DIR="/app/data/chat",
        CHAT_CAPABILITIES_FILE="/app/config/chat-capabilities.json",
        CHAT_INSTANCE_ID="fixture-id",
        IMAGE_STUDIO_CAPABILITIES_FILE="/app/config/image-studio-capabilities.json",
        MONITOR_DATABASE_URL=f"postgresql://cockpit_monitor:{encoded}@postgres:5432/new_api_cockpit?sslmode=disable",
        IMAGE_STUDIO_REDIS_URL=f"redis://:{encoded}@image-studio-receipts:6379/0",
        TZ="Asia/Shanghai",
        COCKPIT_COOKIE_SECURE="true",
        CHAT_ENABLED="true",
        IMAGE_STUDIO_RECEIPT_TTL="3600",
    )
    return {
        "new-api": dict(
            SQL_DSN=f"postgresql://newapi_owner:{encoded}@postgres:5432/new_api?sslmode=disable",
            REDIS_CONN_STRING=f"redis://:{encoded}@redis:6379/0",
            SESSION_SECRET=secrets.token_hex(32),
            CRYPTO_SECRET=secrets.token_hex(32),
            TZ="Asia/Shanghai",
            TRUSTED_PROXIES="172.28.241.0/24,127.0.0.1/32",
            SESSION_COOKIE_SECURE="true",
            SESSION_COOKIE_TRUSTED_URL="https://gateway.invalid",
            CRITICAL_RATE_LIMIT="31",
        ),
        "postgres": dict(
            POSTGRES_USER="postgres",
            POSTGRES_DB="postgres",
            POSTGRES_PASSWORD=password,
            SOURCE_DB_PASSWORD=password,
            READER_DB_PASSWORD=password,
            MONITOR_DB_PASSWORD=password,
        ),
        "redis": dict(REDISCLI_AUTH=password),
        "image-studio-receipts": dict(REDISCLI_AUTH=password),
        "statistics": dict(
            shared,
            COCKPIT_PROCESS_ROLE="web",
            COCKPIT_PAT_SOURCE_INSTANCE_ID=str(uuid4()),
            COCKPIT_PAT_ENCRYPTION_KEY=Fernet.generate_key().decode(),
            NOTIFICATION_ENCRYPTION_KEY=Fernet.generate_key().decode(),
        ),
        "image-studio": dict(shared, COCKPIT_PROCESS_ROLE="image"),
        "chat": dict(shared, COCKPIT_PROCESS_ROLE="chat"),
    }


class UpgradeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        legacy.ROOT = Path(tmp.name)
        legacy.CHAT = legacy.ROOT / "chat"
        legacy.CHAT.mkdir()
        (legacy.ROOT / "docker-compose.yml").write_text(
            (ROOT / "deploy/full-stack/compose.yml")
            .read_text()
            .replace("172.28.241.", "192.168.26.")
        )
        self.old = fixture()

    def run_config(self, env=None, mode="redirect"):
        return legacy.configuration(env or self.old, "172.28.241.0/24", mode)

    def paired(self):
        env = self.old
        pg = env["postgres"]
        pg.update(POSTGRES_DB="new-api", POSTGRES_USER="legacy_owner")
        gateway = env["new-api"]
        gateway.pop("TRUSTED_PROXIES")
        gateway.pop("CRYPTO_SECRET")
        gateway["SQL_DSN"] = (
            gateway["SQL_DSN"]
            .replace("newapi_owner:", "legacy_owner:")
            .replace("/new_api?", "/new-api?")
            .replace("postgresql:", "postgres:")
        )
        gateway["REDIS_CONN_STRING"] = "redis://redis"
        for role in ("statistics", "chat", "image-studio"):
            pool = env[role]
            pool.pop("NEW_API_INTERNAL_URL")
            pool.update(CHAT_ENABLED="false", PGDATABASE="new-api")
            pool["MONITOR_DATABASE_URL"] = pool["MONITOR_DATABASE_URL"].replace(
                "new_api_cockpit?", "legacy_stats?"
            )
        return dict(
            mode="redirect", address="192.168.26.3", origin="https://gateway.invalid"
        )

    def test_paired_legacy_database_names_and_previous_effective_secrets(self):
        entry = self.paired()
        before = deepcopy(self.old)
        gateway, app, keys, old, ns = legacy.paired_config(
            self.old, entry, accepted=False
        )
        self.assertEqual(self.old, before)
        self.assertEqual(keys["SOURCE_DB"], "new-api")
        self.assertEqual(keys["MONITOR_DB"], "legacy_stats")
        self.assertEqual(keys["SOURCE_USER"], keys["POSTGRES_USER"])
        self.assertNotIn("SOURCE_DB_PASSWORD", keys)
        self.assertEqual(keys["CRYPTO_SECRET"], self.old["new-api"]["SESSION_SECRET"])
        self.assertEqual(
            keys["MONITOR_DB_PASSWORD"], self.old["postgres"]["POSTGRES_PASSWORD"]
        )
        self.assertTrue(keys["REDIS_PASSWORD"])
        self.assertEqual(set(old), set(legacy.OLD_KEYS))
        self.assertEqual(ns, "cockpit:image-receipts:v1")
        self.assertEqual(gateway["CRITICAL_RATE_LIMIT"], "31")
        self.assertEqual(gateway["TRUSTED_PROXIES"], "192.168.26.3/32,127.0.0.1/32")
        self.assertFalse(set(keys) & (set(app) | set(gateway)))

    def test_paired_missing_session_requires_ack_and_reuses_prepared_values(self):
        entry = self.paired()
        self.old["new-api"].pop("SESSION_SECRET")
        with self.assertRaisesRegex(legacy.Stop, "accept-session-reset"):
            legacy.paired_config(self.old, entry, accepted=False)
        initial = legacy.paired_config(self.old, entry, accepted=True)
        keys = initial[2]
        self.assertEqual(
            len(
                {keys[k] for k in ("SESSION_SECRET", "CRYPTO_SECRET", "REDIS_PASSWORD")}
            ),
            3,
        )
        self.assertEqual(
            initial, legacy.paired_config(self.old, entry, accepted=True, prepared=keys)
        )

    def test_paired_does_not_retarget_a_different_database_or_elevate_reader(self):
        entry = self.paired()
        for role, field, value in (
            ("statistics", "PGDATABASE", "other_db"),
            ("statistics", "PGUSER", "legacy_owner"),
            ("statistics", "COCKPIT_COOKIE_SECURE", "false"),
            ("postgres", "POSTGRES_PASSWORD", secrets.token_hex(8)),
            ("new-api", "REDIS_CONN_STRING", "redis://redis/3"),
        ):
            bad = deepcopy(self.old)
            bad[role][field] = value
            with self.subTest(role=role, field=field), self.assertRaises(legacy.Stop):
                legacy.paired_config(bad, entry, accepted=True)

    def test_preserve_live_limits_cookie_material_and_special_characters_without_cross_injection(
        self,
    ):
        before = deepcopy(self.old)
        gateway, app, keys, old, namespace = self.run_config()
        self.assertEqual(before, self.old)
        self.assertEqual(gateway["TRUSTED_PROXIES"], "192.168.26.3/32,127.0.0.1/32")
        self.assertEqual(gateway["CRITICAL_RATE_LIMIT"], "31")
        self.assertEqual(
            gateway["SESSION_COOKIE_TRUSTED_URL"], "https://gateway.invalid"
        )
        self.assertEqual(
            app, {"CHAT_ENABLED": "true", "IMAGE_STUDIO_RECEIPT_TTL": "3600"}
        )
        self.assertEqual(namespace, "cockpit:image-receipts:v1")
        for key in ("SESSION_SECRET", "CRYPTO_SECRET"):
            self.assertEqual(keys[key], self.old["new-api"][key])
        self.assertTrue(set(old) == set(legacy.OLD_KEYS))
        for secret in [*keys.values(), *old.values()]:
            self.assertNotIn(
                secret.encode(), legacy.env_bytes(gateway) + legacy.env_bytes(app)
            )
        self.assertIn(
            self.old["statistics"]["PGPASSWORD"].encode(), legacy.env_bytes(keys)
        )

    def test_conflicting_roles_custom_dsn_and_lost_keys_stop_instead_of_resetting(self):
        for service, name, value in (
            ("new-api", "CRYPTO_SECRET", ""),
            ("new-api", "SQL_DSN", "postgresql://another-db"),
            ("image-studio", "PGUSER", "another-user"),
            ("chat", "CHAT_INSTANCE_ID", "another-store"),
            ("redis", "REDISCLI_AUTH", "different"),
            ("statistics", "COCKPIT_PAT_ENCRYPTION_KEY", "invalid"),
            ("statistics", "UNKNOWN_SETTING", "do-not-discard"),
        ):
            with self.subTest(name=name), self.assertRaises((legacy.Stop, ValueError)):
                env = deepcopy(self.old)
                env[service][name] = value
                self.run_config(env)
        with self.assertRaises(legacy.Stop):
            self.run_config(mode="dual")
        with self.assertRaises(legacy.Stop):
            legacy.env_bytes({"TZ": "OK\nOTHER=1"})

    def test_do_not_adopt_a_different_chat_directory(self):
        (legacy.CHAT / "another-instance").mkdir()
        with self.assertRaises(legacy.Stop):
            self.run_config()

    def test_pin_uses_running_digest_and_refuses_ambiguous_or_moving_images(self):
        digest = "sha256:" + "a" * 64
        ref = "postgres:16-alpine"
        meta = {"RepoDigests": ["postgres@" + digest]}
        pinned = legacy.pin(ref, meta)
        self.assertEqual(pinned, ref + "@" + digest)
        for bad in ("postgres", "postgres:latest", ref + "@sha256:" + "b" * 64):
            with self.assertRaises(legacy.Stop):
                legacy.pin(bad, meta)
        meta["RepoDigests"].append("postgres@sha256:" + "b" * 64)
        with self.assertRaises(legacy.Stop):
            legacy.pin(ref, meta)
        self.assertEqual(legacy.pin(pinned, meta), pinned)
        text = (legacy.ROOT / "docker-compose.yml").read_text()
        rendered = legacy.pin_compose(text, "fixture", {"postgres": pinned})
        self.assertIn("image: " + pinned, rendered)
        self.assertIn("name: fixture\n", rendered)

    def test_hand_off_only_owned_receipts_and_reject_tampered_payloads(self):
        namespace = "test:receipts"
        row = dict(
            owner_id=123,
            started_at=1700000000,
            state="unknown",
            ended_at=1700000002,
            digest="d" * 64,
        )

        def unpack(owner, payload):
            return next(
                legacy.unpack_receipts(
                    json.dumps(
                        [
                            [
                                f"{namespace}:{owner}:" + ("a" * 64),
                                json.dumps(payload),
                                1700000030000,
                            ]
                        ]
                    ),
                    namespace,
                )
            )

        r = unpack(123, row)
        receipt_transfer._validate(r)
        self.assertEqual(r["expires_ms"], 1700000030000)
        with self.assertRaises(legacy.Stop):
            unpack(124, row)
        with self.assertRaises(ValueError):
            receipt_transfer._validate(unpack(123, dict(row, prompt="not metadata")))

    def test_checkpoint_binds_master_to_cluster_or_external_connection(self):
        key = Fernet.generate_key().decode()
        env = self.old["statistics"]
        binding = legacy.batch_binding(key, "external", env)
        self.assertNotEqual(
            binding, legacy.batch_binding(key, "external", {**env, "PGHOST": "another"})
        )
        self.assertNotEqual(
            legacy.batch_binding(key, "1", {}), legacy.batch_binding(key, "2", {})
        )
        self.assertNotEqual(
            legacy.batch_binding(key, "1", {}),
            legacy.batch_binding(Fernet.generate_key().decode(), "1", {}),
        )
