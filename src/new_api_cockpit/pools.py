"""One Cockpit container; separate non-root gunicorn masters for each workload.

Run with Docker init to reap orphaned grandchildren. A master restart never
executes database initialization, replays work or restarts the other pools.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import http.client
import logging
import os
import secrets
import signal
import subprocess
import sys
from threading import Event
import time


@dataclass(frozen=True)
class Role:
    uid: int
    port: int
    threads: int
    timeout: int
    drain: int


ROLES = {
    "web": Role(10002, 8091, 2, 90, 90),
    "image": Role(10003, 8092, 1, 360, 350),
    "chat": Role(10001, 8093, 8, 210, 40),
}
_COMMON = {
    "PATH",
    "LANG",
    "LC_ALL",
    "TZ",
    "PYTHONUNBUFFERED",
    "PYTHONDONTWRITEBYTECODE",
    "NEW_API_INTERNAL_URL",
    "COCKPIT_COOKIE_SECURE",
}
_DB = {
    "PGHOST",
    "PGPORT",
    "PGDATABASE",
    "PGUSER",
    "PGPASSWORD",
    "PGSSLMODE",
    "PGSSLROOTCERT",
    "MONITOR_DATABASE_URL",
}
_ALLOW = {
    "web": _COMMON
    | _DB
    | {
        "COCKPIT_MASTER_KEY",
        "COCKPIT_INTELLIGENCE_PROFILES",
        "COCKPIT_MCP_ENABLED",
        "CHAT_ENABLED",
    },
    "image": _COMMON | _DB | {"IMAGE_STUDIO_RECEIPT_TTL"},
    "chat": _COMMON
    | {
        "CHAT_ENABLED",
        "CHAT_DATA_DIR",
        "CHAT_MAX_CONCURRENT_RUNS",
        "CHAT_TOTAL_STORAGE_BYTES",
        "CHAT_WEB_SEARCH_BACKEND",
        "CHAT_WEB_SEARXNG_URL",
    },
}


def environment(role, parent, bridge):
    child = {k: parent[k] for k in _ALLOW[role] if k in parent}
    child.update(COCKPIT_PROCESS_ROLE=role, HOME="/tmp")
    if role in {"web", "chat"}:
        child["COCKPIT_LOCAL_BRIDGE"] = bridge
    return child


def enabled(parent):
    pools = ["web"]
    if parent.get("MONITOR_DATABASE_URL"):
        pools.append("image")
    if parent.get("CHAT_ENABLED", "false").lower() == "true":
        pools.append("chat")
    return pools


def probe(name):
    """A saturated worker is not proof of a crash. Never kill a paid POST on timeout."""
    conn = http.client.HTTPConnection("127.0.0.1", ROLES[name].port, timeout=3)
    try:
        conn.request("GET", "/healthz")
        with conn.getresponse() as response:
            return response.status
    except (OSError, http.client.HTTPException):
        return 0
    finally:
        conn.close()


def check():
    names = enabled(os.environ)
    with ThreadPoolExecutor(max_workers=len(names)) as health:
        statuses = dict(zip(names, health.map(probe, names)))
    print(
        " ".join(
            f"{name}={result or 'unreachable'}" for name, result in statuses.items()
        )
    )
    return int(any(result != 200 for result in statuses.values()))


def _identity(uid):
    # In the published Compose service only this supervisor has SETUID, SETGID
    # and KILL. Workers have separate identities and no supplementary groups.
    if os.geteuid() == 0:
        return {"user": uid, "group": uid, "extra_groups": []}
    return {}


def _command(role):
    cfg = ROLES[role]
    return [
        sys.executable,
        "-m",
        "gunicorn",
        "--config",
        "python:new_api_cockpit.gunicorn_conf",
        "--bind",
        f"0.0.0.0:{cfg.port}",
        "--worker-class",
        "gthread",
        "--workers",
        "2",
        "--threads",
        str(cfg.threads),
        "--timeout",
        str(cfg.timeout),
        "--access-logfile",
        "-",
        "new_api_cockpit.app:app",
    ]


def _terminate_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _drain(active):
    start = time.monotonic()
    for p in active.values():
        if p.poll() is None:
            p.terminate()
    while active:
        for name, p in list(active.items()):
            if p.poll() is None and time.monotonic() - start < ROLES[name].drain:
                continue
            _terminate_group(p)
            p.wait()
            del active[name]
        if active:
            time.sleep(0.2)


def serve():
    names = enabled(os.environ)
    if len(names) > 1 and os.geteuid() != 0:
        raise SystemExit(
            "Combined service requires the published Compose process settings."
        )
    if "image" in names and not os.environ.get("COCKPIT_MASTER_KEY"):
        raise SystemExit(
            "Missing site master key; complete the offline initialization first."
        )
    if "chat" in names and "image" not in names:
        raise SystemExit("The combined chat service needs the Cockpit database.")
    bridge = secrets.token_urlsafe(32)
    stop = Event()
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGQUIT):
        signal.signal(sig, lambda *_: stop.set())
    if "image" in names:
        # Only the web identity performs migrations. No web listener or timer
        # starts until its transaction and site-key verification have succeeded.
        task = subprocess.run(
            [sys.executable, "-m", "new_api_cockpit.runtime"],
            env=environment("web", os.environ, bridge),
            **_identity(ROLES["web"].uid),
        )
        if task.returncode:
            raise SystemExit(
                "Cockpit database initialization failed; no services started."
            )
    active = {}
    backoff = {n: 1 for n in names}
    restart_at = {n: 0 for n in names}
    started = {}
    check_image = time.monotonic() + 45
    unavailable = 0
    try:
        while not stop.is_set():
            now = time.monotonic()
            for name in names:
                p = active.get(name)
                if p is not None and p.poll() is not None:
                    # Reap remaining workers if their master was killed.
                    _terminate_group(p)
                    del active[name]
                    if now - started[name] > 60:
                        backoff[name] = 1
                    restart_at[name] = now + backoff[name]
                    logging.warning(
                        "Cockpit %s exited (%s), restarting in %ss",
                        name,
                        p.returncode,
                        backoff[name],
                    )
                    backoff[name] = min(30, backoff[name] * 2)
                if name not in active and now >= restart_at[name] and not stop.is_set():
                    active[name] = subprocess.Popen(
                        _command(name),
                        start_new_session=True,
                        env=environment(name, os.environ, bridge),
                        **_identity(ROLES[name].uid),
                    )
                    started[name] = now
            # A database epoch change permanently closes the old capacity leases.
            # Gracefully replace only the affected master after repeated explicit
            # failures. Timeouts when both workers are busy never trigger a signal.
            if "image" in active and now >= check_image:
                check_image = now + 30
                unavailable = unavailable + 1 if probe("image") == 503 else 0
                if unavailable >= 3:
                    active["image"].terminate()
                    check_image = now + ROLES["image"].drain
                    unavailable = 0
            stop.wait(0.4)
    finally:
        _drain(active)


if __name__ == "__main__":
    raise SystemExit(check() if sys.argv[1:] == ["check"] else serve())
