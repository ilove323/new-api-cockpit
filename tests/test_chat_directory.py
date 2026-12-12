"""Directory reads: real journals, independent stores and deterministic races."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from new_api_cockpit.features.chat import storage
from new_api_cockpit.features.chat.fs import canonical_json
from new_api_cockpit.platform.identity import Principal
from test_chat_storage import StorageFixture


class ChatDirectoryTest(StorageFixture):
    def test_stable_pages_are_independent_of_the_eight_journal_cache(self):
        ids = {self.cid}
        for _ in range(12):
            ids.add(self.store.create_conversation(self.a)["id"])
        self.store.rename(self.scope, "应该在最前", 1)
        with patch.object(
            storage,
            "scan",
            side_effect=AssertionError("unchanged conversation replayed"),
        ):
            page = self.store.list_conversations(self.a, limit=5)
            self.assertEqual(page["conversations"][0]["id"], self.cid)
            page["conversations"][0]["title"] = "caller edit"
            seen = [r["id"] for r in page["conversations"]]
            while page["has_more"]:
                page = self.store.list_conversations(
                    self.a, limit=5, cursor=page["next_cursor"]
                )
                seen.extend(r["id"] for r in page["conversations"])
            self.assertCountEqual(seen, ids)
            self.assertEqual(
                self.store.list_conversations(self.a)["conversations"][0]["title"],
                "应该在最前",
            )
        with patch.object(storage, "scan", wraps=storage.scan) as scan:
            second = storage.ChatStore(self.settings)
            self.addCleanup(second.close)
            # Recovery validates originals once, not again on the first page.
            self.assertEqual(scan.call_count, len(ids))
            scan.reset_mock()
            self.assertEqual(second.list_conversations(self.a)["total"], len(ids))
            scan.assert_not_called()
            self.store.rename(self.scope, "另一进程", 2)
            scan.reset_mock()
            self.assertEqual(
                second.list_conversations(self.a)["conversations"][0]["title"],
                "另一进程",
            )
            self.assertEqual(scan.call_count, 1)
            second.list_conversations(self.a)
            self.assertEqual(scan.call_count, 1)

    def test_caller_tampering_stale_owner_index_and_same_size_rewrite(self):
        self.store.rename(self.scope, "hello", 1)
        self.store.create_conversation(self.b, self.cid, "other actor")
        path = f"site-a/users/{self.a.user_id}/index.json"
        fs = self.store.fs
        forged = fs.read_json(path)
        forged["entries"][0]["title"] = "other actor"
        fs.write_json(path, forged)
        for actor, title in [
            (self.a, "hello"),
            (self.b, "other actor"),
            (self.a, "hello"),
        ]:
            self.assertEqual(
                self.store.list_conversations(actor)["conversations"][0]["title"], title
            )
        self.assertEqual(fs.read_json(path)["entries"][0]["title"], "hello")
        self.assert_code(
            "CHAT_SESSION_REQUIRED",
            self.store.list_conversations,
            Principal(42, auth_kind="pat"),
        )
        journal = Path(self.root, self.scope.path, "events.jsonl")
        old = journal.stat()
        journal.write_bytes(journal.read_bytes().replace(b'"hello"', b'"other"'))
        os.utime(journal, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.assertEqual(
            self.store.list_conversations(self.a)["conversations"][0]["title"], "other"
        )
        journal.chmod(0o644)
        self.assert_code(
            "CHAT_STORAGE_UNAVAILABLE", self.store.list_conversations, self.a
        )
        journal.chmod(0o600)
        journal.unlink()
        journal.symlink_to(
            Path(
                self.root,
                "site-a/users",
                str(self.b.user_id),
                "conversations",
                self.cid,
                "events.jsonl",
            )
        )
        self.assert_code(
            "CHAT_STORAGE_UNAVAILABLE", self.store.list_conversations, self.a
        )

    def test_same_timestamp_orders_by_id_and_a_concurrent_delete_cannot_repair_stale_entries(
        self,
    ):
        others = sorted(str(uuid4()) for _ in range(4))
        with patch.object(
            storage, "utcnow", return_value="2099-01-01T00:00:00.123456Z"
        ):
            for cid in others:
                self.store.create_conversation(self.a, cid)
        page = self.store.list_conversations(self.a, 2)
        self.assertEqual([e["id"] for e in page["conversations"]], others[::-1][:2])
        writer = storage.ChatStore(self.settings)
        self.addCleanup(writer.close)
        victim = writer.open_conversation(self.a, others[0])
        index = f"site-a/users/{self.a.user_id}/index.json"
        self.store.fs.unlink(index)
        blocked, release = Event(), Event()
        real = self.store.fs.listdir

        def listed(path=""):
            result = real(path)
            if path.endswith("/conversations") and not blocked.is_set():
                blocked.set()
                self.assertTrue(release.wait(5))
            return result

        with (
            patch.object(self.store.fs, "listdir", side_effect=listed),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            task = pool.submit(
                self.store.list_conversations, self.a, 2, page["next_cursor"]
            )
            try:
                self.assertTrue(blocked.wait(5))
                writer.delete(victim, 1)
            finally:
                release.set()
            page2 = task.result(timeout=5)
        self.assertEqual(
            [r["id"] for r in page2["conversations"]], [others[1], self.cid]
        )
        self.assertEqual(page2["total"], 4)
        self.assertEqual(self.store.list_conversations(self.a)["total"], 4)
        self.assertNotIn(
            others[0], {r["id"] for r in self.store.fs.read_json(index)["entries"]}
        )

    def test_commit_and_tombstone_invalidate_even_when_journal_does_not_change(self):
        self.store.list_conversations(self.a)
        commit = f"{self.scope.path}/commit.json"
        original = self.store.fs.read_json(commit)
        self.store.fs.write_json(commit, dict(original, seq=3))
        self.assertEqual(
            self.store.list_conversations(self.a)["conversations"][0]["storage_state"],
            "corrupt",
        )
        self.store.fs.write_json(commit, original)
        self.assertEqual(
            self.store.list_conversations(self.a)["conversations"][0]["storage_state"],
            "ok",
        )
        marker = f"site-a/users/{self.a.user_id}/deleted/{self.cid}.json"
        self.store.fs.atomic_write(marker, canonical_json(dict(v=1, cid=self.cid)))
        self.assertEqual(self.store.list_conversations(self.a)["total"], 0)

    def test_missing_or_modified_summary_never_controls_title_or_owner(self):
        real = self.store.list_conversations(self.a)["conversations"][0]
        meta = f"{self.scope.path}/meta.json"
        fs = self.store.fs
        fs.write_json(
            meta,
            dict(real, v=1, owner_user_id=43, instance_id="other", title="untrusted"),
        )
        self.assertEqual(self.store.list_conversations(self.a)["conversations"], [real])
        fs.unlink(meta)
        self.assertEqual(self.store.list_conversations(self.a)["conversations"], [real])
        self.assertEqual(fs.read_json(meta)["owner_user_id"], 42)

    def test_unpublished_change_does_not_become_a_cached_list_row(self):
        journal = f"{self.scope.path}/events.jsonl"
        fs = self.store.fs
        self.store.list_conversations(self.a)
        with self.store.lease(self.scope):
            line = dict(
                v=1,
                seq=2,
                type="conversation.renamed",
                conversation_id=self.cid,
                run_id=None,
                at="2026-12-13T00:01:02Z",
                data={"title": "after commit"},
            )
            old = fs.read_bytes(journal)
            fs.atomic_write(journal, old + canonical_json(line) + b"\n")
            self.assertEqual(
                self.store.list_conversations(self.a)["conversations"][0]["last_seq"], 1
            )
        # With the writer gone normal recovery can publish the complete line.
        self.assertEqual(
            self.store.list_conversations(self.a)["conversations"][0]["title"],
            "after commit",
        )

    def test_legacy_cursor_finishes_in_creation_order_and_new_cursors_use_activity(
        self,
    ):
        import base64

        others = [self.store.create_conversation(self.a) for _ in range(2)]
        latest = others[-1]
        after = [latest["created_at"], latest["id"]]
        previous = (
            base64.urlsafe_b64encode(
                canonical_json(dict(v=1, after=after, high_water=after))
            )
            .decode()
            .rstrip("=")
        )
        self.store.rename(self.scope, "recently active", 1)
        self.assertEqual(
            [
                r["id"]
                for r in self.store.list_conversations(self.a, cursor=previous)[
                    "conversations"
                ]
            ],
            [others[0]["id"], self.cid],
        )
        self.assertEqual(
            self.store.list_conversations(self.a, limit=1)["conversations"][0]["id"],
            self.cid,
        )

    def test_directory_is_bounded_and_does_not_retain_deleted_entries(self):
        from new_api_cockpit.features.chat import config

        with patch.object(config, "DIRECTORY_ENTRIES", 3):
            for _ in range(4):
                self.store.create_conversation(self.a)
            self.assertEqual(self.store.list_conversations(self.a)["total"], 5)
            self.assertLessEqual(len(self.store._directory._entries), 3)
        self.store.list_conversations(self.a)
        self.assertIn((42, self.cid), self.store._directory._entries)
        self.store.delete(self.scope, 1)
        self.assertNotIn((42, self.cid), self.store._directory._entries)
        self.assertEqual(self.store.list_conversations(self.a)["total"], 4)
