"""Run a real release-kit install in a disposable Linux Docker project.

Usage (root on a disposable host):
  python3 tests/deployment_stack.py /path/to/unpacked/install --mode redirect

Never accepts a running service, an existing installation, or user credentials.
Uses a loopback-only gateway with no channels, no model invocation or upstream.
"""

import argparse
import hashlib
import http.cookiejar
import json
import os
from pathlib import Path
import pty
import secrets
import select
import shutil
import socket
import ssl
import subprocess
import tempfile
import urllib.error
import urllib.request
from uuid import uuid4


def unused_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run(root, *args, expect=0):
    p = subprocess.run(
        ["./ctl", *args],
        cwd=root,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=400,
    )
    if (p.returncode == 0) != (expect == 0):
        raise AssertionError(f"Unexpected status for {args[0]}: {p.returncode}")
    return p.stdout


def bootstrap(root, flags, login, password):
    """Supply a private synthetic credential via a real terminal, never argv."""
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(root)
        os.execv("./ctl", ["./ctl", "install", *flags])
    prompts = [
        ("管理员用户名", login),
        ("管理员密码", password),
        ("再次输入", password),
    ]
    output = b""
    try:
        while True:
            if not select.select([fd], [], [], 185)[0]:
                os.kill(pid, 15)
                raise AssertionError("Installation timed out")
            try:
                data = os.read(fd, 16384)
            except OSError:
                break
            if not data:
                break
            output += data
            if (
                prompts
                and prompts[0][0].encode() in output
                and "：".encode() in output[output.find(prompts[0][0].encode()) :]
            ):
                os.write(fd, prompts.pop(0)[1].encode() + b"\n")
                output = b""
        if os.waitpid(pid, 0)[1] or prompts:
            raise AssertionError("Interactive installation did not complete")
    finally:
        os.close(fd)


def client_for(base, root):
    ctx = (
        ssl.create_default_context(cafile=str(root / "config/nginx/ssl/fullchain.pem"))
        if base.startswith("https:")
        else ssl.create_default_context()
    )
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        urllib.request.HTTPSHandler(context=ctx),
    )
    headers = {"Origin": base}

    def call(path, data=None, extra=None, status=(200,)):
        h = {**headers, **(extra or {})}
        if isinstance(data, dict):
            data = json.dumps(data).encode()
            h["Content-Type"] = "application/json"
        try:
            r = opener.open(
                urllib.request.Request(base + path, data=data, headers=h), timeout=60
            )
        except urllib.error.HTTPError as exc:
            r = exc
        with r:
            if r.status not in status:
                raise AssertionError(f"{path} status {r.status}, expected {status}")
            return r.read(), r.headers

    return call, headers


def browser(root, base, user, password, base_only, large):
    call, headers = client_for(base, root)
    result = json.loads(
        call("/api/user/login", dict(username=user, password=password))[0]
    )
    assert result["success"] is True
    print("New API administrator initialized and signed in", flush=True)
    if base_only:
        call("/cockpit", status=(404,))
        return
    call("/cockpit/_chat-preferences", status=(404,))
    call("/cockpit/api/chat/conversations", status=(401,))
    for path in ("generations", "edits"):
        call("/cockpit/api/image-studio/" + path, {}, status=(401,))
    data = result["data"]
    session = json.loads(
        call(
            "/cockpit/api/auth/session",
            dict(access_token=data["access_token"]),
            {"X-Cockpit-Auth": "1"},
        )[0]
    )
    assert session["session_id"] == data["session"]["sid"]
    headers["X-Cockpit-Session"] = session["session_id"]
    call("/cockpit/api/statistics/scopes")
    assert (
        "创建一个 HTML，内容是 SVG 绘制一个鹈鹕骑自行车的 2D 动画".encode()
        in call("/cockpit/intelligence/")[0]
    )
    doc = '<html><body><svg viewBox="0 0 100 10"><circle r="5"><animate attributeName="cx" values="0;90;0" dur="1s" repeatCount="indefinite"/></circle></svg></body></html>'
    body, meta = call(
        "/cockpit/api/intelligence/preview",
        dict(html=doc),
        {"X-Intelligence-Request": "1"},
    )
    assert b"<animate" in body and "sandbox" in meta["Content-Security-Policy"]
    headers["X-Cockpit-Chat"] = "1"
    cid = str(uuid4())
    chat = "/cockpit/api/chat/conversations"
    call(chat, {"conversation_id": cid, "title": "setup check"}, status=(200, 201))
    file_id = str(uuid4())
    length = 50 * 1024 * 1024 if large else 1024 * 1024
    message = (
        (
            f'--cktest\r\nContent-Disposition: form-data; name="client_file_id"\r\n\r\n{file_id}\r\n'
            '--cktest\r\nContent-Disposition: form-data; name="file"; filename="sample.txt"\r\nContent-Type: text/plain\r\n\r\n'
        ).encode()
        + b"Z" * length
        + b"\r\n--cktest--\r\n"
    )
    obj = json.loads(
        call(
            f"{chat}/{cid}/files",
            message,
            {"Content-Type": "multipart/form-data; boundary=cktest"},
            status=(200, 201),
        )[0]
    )
    assert obj["file"]
    print(
        "Logged-in statistics, HTML preview, chat attachment bytes:", length, flush=True
    )
    run(root, "restart", "cockpit")
    run(root, "check")
    assert b"sample.txt" in call(f"{chat}/{cid}/files")[0]
    print("Chat file and login survived restart", flush=True)


def exercise(args):
    if not __debug__ or os.getuid() != 0 or not Path("/proc").exists():
        raise SystemExit("Requires a disposable Linux Docker host; do not use -O.")
    project = "cktest" + secrets.token_hex(5)
    login = "cksmoke"
    password = "Test!" + secrets.token_hex(12) + "Q6"
    hp, sp = unused_port(), unused_port()
    assert hp != sp
    folder = Path(tempfile.mkdtemp(prefix=project + "-"))
    try:
        for name in ("ctl", "docker-compose.yml", "cockpit.yml"):
            shutil.copy2(args.kit / name, folder / name)
        primary = folder / "docker-compose.yml"
        assert primary.read_text().count("name: new-api\n") == 1
        primary.write_text(
            primary.read_text().replace("name: new-api\n", "name: " + project + "\n")
        )
        flags = [
            "--host",
            "127.0.0.1",
            "--mode",
            args.mode,
            "--bind",
            "127.0.0.1",
            "--http-port",
            str(hp),
            "--https-port",
            str(sp),
            "--subnet",
            args.subnet,
        ]
        if args.base_only:
            flags += ["--base-only"]
        bootstrap(folder, flags, login, password)
        names = {"config", "data", "backups", "ctl", "docker-compose.yml"}
        if not args.base_only:
            names.add("cockpit.yml")
        assert set(p.name for p in folder.iterdir()) == names
        secrets_file = folder / "config/secrets.env"
        fingerprint = hashlib.sha256(secrets_file.read_bytes()).digest()
        assert all(
            password.encode() not in p.read_bytes()
            for p in (folder / "config").rglob("*")
            if p.is_file()
        )
        run(folder, "install", *flags, expect=1)
        assert fingerprint == hashlib.sha256(secrets_file.read_bytes()).digest()
        run(folder, "check")
        assert len(run(folder, "compose", "ps", "-q").splitlines()) == (
            4 if args.base_only else 5
        )
        base = (
            f"http://127.0.0.1:{hp}"
            if args.mode == "http"
            else f"https://127.0.0.1:{sp}"
        )
        browser(folder, base, login, password, args.base_only, args.large)
        run(folder, "backup")
        batch = next((folder / "backups").iterdir())
        assert (batch / "SHA256SUMS").is_file()
        subprocess.run(
            [str(args.kit / "verify-backup"), str(batch)],
            check=True,
            timeout=240,
            stdin=subprocess.DEVNULL,
        )
        # A modified dump must be rejected before any attempt to restore.
        archive = batch / "database/new_api.dump"
        pristine = archive.read_bytes()
        archive.write_bytes(pristine + b"corrupted")
        run(folder, "rollback", batch.name, "nginx", expect=1)
        archive.write_bytes(pristine)
        cfg = folder / "config/nginx/nginx.conf"
        correct = cfg.read_bytes()
        cfg.write_bytes(b"invalid directive;")
        run(folder, "nginx-reload", expect=1)
        assert (
            json.loads(client_for(base, folder)[0]("/api/status")[0])["success"] is True
        )
        run(folder, "rollback", batch.name, "nginx")
        assert cfg.read_bytes() == correct
        run(folder, "check")
        print("Backup, failed reload, configuration rollback and health OK", flush=True)
    finally:
        # Guard every cleanup with our random project, never a global Docker prune.
        if (folder / "config/secrets.env").exists():
            run(folder, "compose", "down", "--timeout", "40")
        ids = subprocess.check_output(
            [
                "docker",
                "ps",
                "-aq",
                "--filter",
                "label=com.docker.compose.project=" + project,
            ]
        )
        if ids:
            raise AssertionError(f"Fixture containers still running: {project}")
        shutil.rmtree(folder)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kit", type=Path)
    parser.add_argument(
        "--mode", choices=["redirect", "http", "https", "dual"], default="redirect"
    )
    parser.add_argument("--subnet", default="172.28.249.0/24")
    parser.add_argument("--large", action="store_true")
    parser.add_argument("--base-only", action="store_true")
    exercise(parser.parse_args())
