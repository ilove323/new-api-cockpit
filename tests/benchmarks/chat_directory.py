"""Synthetic owner-local history benchmark; no uploads, model requests or live storage.

Seed directly so the 500/5000 stress cases do not raise the actual product limit.
Run as PYTHONPATH=src python tests/benchmarks/chat_directory.py.
"""

import argparse
import json
from pathlib import Path
import resource
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from new_api_cockpit.features.chat import config, storage, recovery
from new_api_cockpit.features.chat.fs import canonical_json
from new_api_cockpit.platform.identity import Principal


def _write(path, value):
    payload = value if isinstance(value, bytes) else canonical_json(value)
    with path.open("xb") as f:
        path.chmod(0o600)
        f.write(payload)


def seed(store, user, count):
    root = Path(store.settings.data_dir) / store._user_dirs(user)
    entries = []
    for i in range(count):
        cid = f"00000000-0000-4000-8000-{i:012x}"
        scope = store._scope(user, cid)
        folder = root / "conversations" / cid
        folder.mkdir(mode=0o700)
        for child in (
            "control",
            "uploads",
            "outputs",
            "contexts",
            ".tmp",
            ".quarantine",
        ):
            (folder / child).mkdir(mode=0o700)
        event = dict(
            v=1,
            seq=1,
            conversation_id=cid,
            run_id=None,
            type="conversation.created",
            at=f"2026-01-01T10:00:00.{i:06d}Z",
            data=dict(
                owner_user_id=user.user_id, instance_id=store.prefix, title=f"历史 {i}"
            ),
        )
        raw = canonical_json(event) + b"\n"
        _write(folder / "events.jsonl", raw)
        _write(folder / "commit.json", dict(v=1, seq=1, byte_offset=len(raw)))
        meta = recovery.project(scope, [event])[0]
        entries.append(meta)
        _write(
            folder / "meta.json",
            dict(v=1, owner_user_id=user.user_id, instance_id=store.prefix, **meta),
        )
        for name in ("files", "runs"):
            _write(folder / (name + ".json"), dict(v=1, last_seq=1, entries=[]))
    _write(root / "index.json", dict(v=1, entries=entries))


def run(count, *, restart=True):
    records = {}
    scans = 0

    def counted(*args):
        nonlocal scans
        scans += 1
        return recovery.scan(*args)

    with TemporaryDirectory() as root, patch.object(storage, "scan", counted):
        settings = config.Settings(
            data_dir=str(Path(root).resolve()), instance_id="bench", enabled=True
        )
        user = Principal(1)
        store = storage.ChatStore(settings)
        try:
            seed(store, user, count)

            def measure(name, op):
                before = scans
                start = perf_counter()
                result = op()
                records[name] = dict(
                    ms=round((perf_counter() - start) * 1000, 2), scans=scans - before
                )
                return result

            def read(cursor=None):
                page = store.list_conversations(user, cursor=cursor)
                assert page["total"] == count and not page["warnings"]
                return page

            first = measure("cold", read)
            assert len(first["conversations"]) == min(count, config.LIST_PAGE_DEFAULT)
            if first["has_more"]:
                second = measure("next", lambda: read(first["next_cursor"]))
                assert not {r["id"] for r in first["conversations"]} & {
                    r["id"] for r in second["conversations"]
                }
            assert first == measure("repeat", read)
            if restart:
                store.close()
                store = measure("restart", lambda: storage.ChatStore(settings))
                assert first == measure("first_after_restart", read)
        finally:
            store.close()
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return dict(
            conversations=count,
            **records,
            process_peak_mib=round(
                rss / (1024**2 if sys.platform == "darwin" else 1024), 1
            ),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("counts", nargs="*", type=int, default=[50, 500, 5000])
    parser.add_argument(
        "--baseline",
        action="store_true",
        help="Measure a pre-optimization checkout, without startup recovery.",
    )
    args = parser.parse_args()
    for count in args.counts:
        if not 1 <= count <= 5000:
            parser.error("Choose 1–5000 conversations.")
        result = run(count, restart=not args.baseline)
        print(json.dumps(result), flush=True)
        if not args.baseline:
            for key in ("next", "repeat", "first_after_restart"):
                if key in result:
                    assert result[key]["scans"] == 0, (key, result[key])
