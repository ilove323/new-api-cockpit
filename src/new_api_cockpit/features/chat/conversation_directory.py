"""Bounded metadata for the owner's list, never an authorization source.

Only successful journal validation or publication can populate this process
cache. A filename, disk index or projection alone is not evidence of ownership.
"""

import base64
from collections import OrderedDict
import hashlib
import json
import os
import re
import threading

from . import config, file_deletions
from .errors import ChatError
from .fs import canonical_json, strict_json
from .recovery import STAMP
from .schemas import identifier, object_fields


def identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def signature(store, scope):
    """Check private objects, commit version and independent deletion controls.

    Do not open the journal for reading. A changed inode or ctime (including
    a replacement of identical length and mtime) forces the normal read path.
    """
    fs = store.fs
    try:
        with fs.directory(scope.path) as fd:
            files = []
            for name in (
                "events.jsonl",
                "commit.json",
                "meta.json",
                "files.json",
                "runs.json",
            ):
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                files.append(identity(fs.private_regular(info)))
        commit = fs.read_json(f"{scope.path}/commit.json", 1024)
        if (
            not isinstance(commit, dict)
            or set(commit) != {"v", "seq", "byte_offset"}
            or any(type(v) is not int for v in commit.values())
            or commit["v"] != 1
            or commit["byte_offset"] != files[0][2]
        ):
            return None
        controls = file_deletions.signature(store, scope)
    except FileNotFoundError:
        return None
    digest = hashlib.sha256(canonical_json((files, commit)))
    digest.update(controls)
    return commit.get("seq"), digest.digest()


class ConversationDirectory:
    """Only small serialized summaries. No open files, principals or messages."""

    def __init__(self):
        self._lock = threading.Lock()
        self._entries = OrderedDict()
        self._bytes = 0

    def clear(self):
        with self._lock:
            self._entries.clear()
            self._bytes = 0

    def forget(self, scope):
        with self._lock:
            self._drop((scope.user_id, scope.cid))

    def _drop(self, key):
        previous = self._entries.pop(key, None)
        if previous:
            self._bytes -= len(previous[1])

    def get(self, scope, stamp):
        key = scope.user_id, scope.cid
        with self._lock:
            match = self._entries.get(key)
            if match is None or stamp is None or match[0] != stamp:
                self._drop(key)
                return None
            self._entries.move_to_end(key)
        return json.loads(match[1])

    def remember(self, store, scope, meta, before=None):
        if meta["storage_state"] != "ok" or meta["active_run_id"]:
            self.forget(scope)
            return
        try:
            stamp = signature(store, scope)
        except (OSError, ChatError):
            # Cache maintenance must never turn a committed operation into a failure.
            self.forget(scope)
            return
        if not stamp or stamp[0] != meta["last_seq"] or (before and before != stamp):
            return
        key = scope.user_id, scope.cid
        data = canonical_json(meta)
        with self._lock:
            self._drop(key)
            self._entries[key] = stamp, data
            self._bytes += len(data)
            while (
                len(self._entries) > config.DIRECTORY_ENTRIES
                or self._bytes > config.DIRECTORY_BYTES
            ):
                self._drop(next(iter(self._entries)))


def page(entries, limit, cursor, warnings):
    # Finish open v1 creation-order cursors without applying a new sort midway.
    version, high, after = decode(cursor) if cursor is not None else (2, None, None)
    field = "updated_at" if version == 2 else "created_at"

    def key(entry):
        stamp = entry[field]
        if version == 2:
            # An older journal can have timestamps with no fractional seconds.
            stamp = stamp[:19] + "." + stamp[20:-1].ljust(6, "0") + "Z"
        return stamp, entry["id"]

    ordered = sorted(entries, key=key, reverse=True)
    if high is None and ordered:
        high = key(ordered[0])
    visible = [e for e in ordered if key(e) <= high]
    rows = [e for e in visible if after is None or key(e) < after]
    more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = None
    if more:
        raw = canonical_json({"v": version, "high_water": high, "after": key(rows[-1])})
        next_cursor = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    return dict(
        conversations=rows,
        next_cursor=next_cursor,
        has_more=more,
        total=len(visible),
        warnings=warnings,
    )


def decode(value):
    try:
        if not isinstance(value, str) or not re.fullmatch(
            r"[A-Za-z0-9_-]{1,1024}", value
        ):
            raise ValueError()
        raw = base64.b64decode(
            value + "=" * (-len(value) % 4), altchars=b"-_", validate=True
        )
        body = strict_json(raw.decode())
        object_fields(body, {"v", "high_water", "after"})
        if type(body["v"]) is not int or body["v"] not in (1, 2):
            raise ValueError()
        for field in ("high_water", "after"):
            pair = body[field]
            if (
                not isinstance(pair, list)
                or len(pair) != 2
                or not isinstance(pair[0], str)
                or not STAMP.fullmatch(pair[0])
            ):
                raise ValueError()
            identifier(pair[1])
        if tuple(body["after"]) > tuple(body["high_water"]):
            raise ValueError()
        return body["v"], tuple(body["high_water"]), tuple(body["after"])
    except (ChatError, ValueError, TypeError, KeyError, UnicodeError):
        raise ChatError("分页位置无效。", 400, "CHAT_INVALID_CURSOR") from None
