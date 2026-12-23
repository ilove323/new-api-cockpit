"""Reproduce a pinned install kit from a miniature public checkout."""

import hashlib
import importlib.util
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "build_release_bundle", ROOT / "deploy/build_release_bundle.py"
)
bundle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bundle)
DIGEST = "sha256:" + "1" * 64


class ReleaseBundleTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "checkout"
        self.root.mkdir()
        (self.root / "pyproject.toml").write_text('[project]\nversion = "9.8.7"\n')
        for relative in bundle.PUBLIC_FILES.values():
            target = self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / relative, target)
        self.migrations = self.root / "src/new_api_cockpit/migrations"
        self.migrations.mkdir(parents=True)
        (self.migrations / "001_first.sql").write_text("-- fixture")

    def build(self, directory="out", tag="v9.8.7", digest=DIGEST):
        return bundle.build(
            self.root, tag, Path(self.temp.name) / directory, digest=digest
        )

    def test_kit_contains_only_public_runtime_templates_and_separate_one_time_tools(
        self,
    ):
        for secret in (
            ".env",
            "private.local.md",
            "config/secrets.env",
            "deploy/full-stack/other",
        ):
            file = self.root / secret
            file.parent.mkdir(exist_ok=True, parents=True)
            file.write_text("PRIVATE_FIXTURE_DO_NOT_PACKAGE")
        archive, checksum = self.build()
        self.assertEqual(
            checksum.read_text(),
            hashlib.sha256(archive.read_bytes()).hexdigest()
            + "  "
            + archive.name
            + "\n",
        )
        with tarfile.open(archive) as tar:
            names = {
                "docker-compose.yml",
                "cockpit.yml",
                "ctl",
                "migrate",
                "legacy.py",
                "nginx.conf.example",
                "verify-backup",
            }
            self.assertEqual(set(tar.getnames()), {"install/" + n for n in names})
            for name in names:
                member = tar.getmember("install/" + name)
                self.assertTrue(member.isfile())
                self.assertEqual(
                    member.mode,
                    0o755 if name in ("migrate", "ctl", "verify-backup") else 0o644,
                )
                data = tar.extractfile(member).read()
                self.assertNotIn(b"PRIVATE_FIXTURE_DO_NOT_PACKAGE", data)
                if name in ("ctl", "migrate", "verify-backup"):
                    subprocess.run(["bash", "-n"], input=data, check=True)
            cockpit = tar.extractfile("install/cockpit.yml").read().decode()
            self.assertIn("ghcr.io/ilove323/new-api-cockpit:9.8.7@" + DIGEST, cockpit)

    def test_packaged_proxies_buffer_uploads_and_stream_compressed_responses(self):
        archive, _ = self.build()
        with tarfile.open(archive) as tar:
            ctl = tar.extractfile("install/ctl").read().decode()
            external = tar.extractfile("install/nginx.conf.example").read().decode()

        def check(block):
            for directive, expected in (
                ("proxy_buffering", "off"),
                ("proxy_request_buffering", "on"),
            ):
                values = re.findall(rf"(?m)^\s*{directive}\s+(\w+)\s*;", block)
                self.assertEqual(values, [expected], directive)

        # Full and base-only installs share the http defaults. Do not let a
        # child location turn buffering back on for /v1/ or Cockpit streams.
        nginx = ctl.split("<<'NGINX_TEMPLATE'\n", 1)[1].split("\nNGINX_TEMPLATE", 1)[0]
        defaults, _, servers = nginx.partition("server {")
        check(defaults)
        self.assertIn("proxy_pass http://gateway;", servers)
        self.assertNotRegex(servers, r"\bproxy_buffering\s+on\s*;")

        # The same gzip policy must cover the whole gateway, not only /v1/.
        # External installs include the example directly inside their server.
        def gzip_policy(config):
            return re.findall(r"(?m)^[ \t]*(gzip\w*)\s+([^;]+);", config)

        policy = gzip_policy(defaults)
        self.assertEqual(gzip_policy(nginx), policy)
        self.assertEqual(gzip_policy(external.partition("location ")[0]), policy)
        self.assertEqual(gzip_policy(external), policy)
        settings = dict(policy)
        self.assertEqual(len(settings), len(policy))
        self.assertEqual(settings["gzip"], "on")
        self.assertEqual(settings["gzip_vary"], "on")
        self.assertEqual(settings["gzip_comp_level"], "1")
        self.assertEqual(settings["gzip_min_length"], "256")
        self.assertEqual(settings["gzip_proxied"], "any")
        self.assertTrue(
            {"application/json", "text/event-stream"}
            <= set(settings["gzip_types"].split())
        )

        # An external server may have the opposite defaults. Every generated
        # proxy location must work without inheriting the host's values.
        locations = [part for part in external.split("}") if "proxy_pass " in part]
        self.assertTrue(locations)
        for location in locations:
            check(location)

    def test_same_inputs_reproduce_and_refuse_overwrite(self):
        first, _ = self.build()
        before = first.read_bytes()
        second, _ = self.build("another")
        self.assertEqual(before, second.read_bytes())
        with self.assertRaises(FileExistsError):
            self.build()
        self.assertEqual(before, first.read_bytes())

    def test_unpinned_references_and_wrong_versions_rejected_before_writing(self):
        for tag, digest in (
            ("v9.8.6", DIGEST),
            ("v9.8.7-rc.1", DIGEST),
            ("../v9.8.7", DIGEST),
            ("v9.8.7", ""),
            ("v9.8.7", "latest"),
            ("v9.8.7", "sha256:abcd"),
        ):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                self.build(tag=tag, digest=digest)
        self.assertFalse((Path(self.temp.name) / "out").exists())
        with self.assertRaises(ValueError):
            bundle.render(
                self.root, "v9.8.7", digest=DIGEST, local_image="cockpit-local:qa"
            )

    def test_source_build_cannot_masquerade_as_a_release(self):
        path, _ = bundle.build(
            self.root,
            "v9.8.7",
            Path(self.temp.name) / "out",
            local_image="cockpit-local:dev1",
        )
        self.assertTrue(path.name.endswith("-local.tar.gz"))
        with tarfile.open(path) as kit:
            self.assertIn(
                b"image: cockpit-local:dev1\n",
                kit.extractfile("install/cockpit.yml").read(),
            )

    def test_ctl_detects_sql_or_migration_content_change_not_just_file_names(self):
        def script():
            return bundle.render(self.root, "v9.8.7", digest=DIGEST)["ctl"]

        original = script()
        (self.migrations / "001_first.sql").write_text("-- another fixture")
        changed = script()
        self.assertNotEqual(original, changed)
        (self.root / "deploy/full-stack/source-grants.sql").write_text("-- test")
        self.assertNotEqual(changed, script())
        shutil.rmtree(self.migrations)
        with self.assertRaises(ValueError):
            script()

    def test_resource_symlink_cannot_package_external_files(self):
        path = self.root / "deploy/full-stack/nginx.conf.in"
        path.unlink()
        path.symlink_to(ROOT / "deploy/full-stack/nginx.conf.in")
        with self.assertRaises(ValueError):
            self.build()
