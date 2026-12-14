"""Offline handoff for the split v0.5 stack. No Docker socket or gateway writes."""

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit, unquote
from uuid import UUID

from cryptography.fernet import Fernet
from new_api_cockpit import balance, key_migration, model_settings, receipt_transfer
from new_api_cockpit.features.chat.capabilities import Capabilities
from new_api_cockpit.features.image_studio import catalog

ROOT = Path("/site")
BATCH = Path("/batch")
CHAT = Path("/chat")
FILES = Path("/config")
POOLS = ("statistics", "image-studio", "chat")
BASE = ("new-api", "redis", "postgres")
OLD_KEYS = (
    "COCKPIT_PAT_SOURCE_INSTANCE_ID",
    "COCKPIT_PAT_ENCRYPTION_KEY",
    "NOTIFICATION_ENCRYPTION_KEY",
)


class Stop(Exception):
    """Only constant, secret-free error descriptions reach the operator."""


def require(condition, message):
    if not condition:
        raise Stop(message)


def read(path, limit=1048576):
    require(
        path.is_file() and not path.is_symlink() and path.stat().st_size <= limit,
        "文件不存在、过大或是链接。",
    )
    return path.read_bytes()


def write(path, data):
    if isinstance(data, str):
        data = data.encode()
    with path.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def env_bytes(values):
    require(
        all(
            re.fullmatch(r"[A-Z][A-Z0-9_]*", k)
            and isinstance(v, str)
            and not set("\0\r\n").intersection(v)
            for k, v in values.items()
        ),
        "存在非标准或多行环境变量，请人工核对。",
    )
    return "".join(f"{key}={v}\n" for key, v in sorted(values.items())).encode()


def check_url(url, scheme, host, port, path, user, password):
    parts = urlsplit(url)
    require(
        (
            parts.scheme,
            parts.hostname,
            parts.port,
            parts.path,
            parts.username or "",
            unquote(parts.password or ""),
            parts.query,
            parts.fragment,
        )
        == (
            scheme,
            host,
            port,
            path,
            user,
            password,
            "sslmode=disable" if scheme == "postgresql" else "",
            "",
        ),
        "自定义数据库或缓存连接，不能用标准全量模板直接改写。",
    )


def pin(ref, image):
    tag, _, digest = ref.partition("@")
    name, sep, version = tag.rpartition(":")
    require(
        sep and version not in ("", "latest") and "/" not in version,
        "底座镜像缺少版本。",
    )
    matches = {
        r.split("@")[1] for r in image["RepoDigests"] or [] if r.split("@")[0] == name
    }
    if not digest and len(matches) == 1:
        digest = next(iter(matches))
    require(
        digest in matches and re.fullmatch(r"sha256:[0-9a-f]{64}", digest),
        "底座镜像摘要不明确，不能自动选择。",
    )
    return f"{tag}@{digest}"


def inventory(src, oldroot, require_stopped, paired=None):
    config, containers, images, cockpit = src
    services = config["services"]
    if paired:
        require(
            set(services) == set(BASE)
            and set(cockpit["services"]) == set((*POOLS, "image-studio-receipts")),
            "两套 Compose 的服务组成与标准拓扑不一致。",
        )
        services = {**services, **cockpit["services"]}
    project = config["name"]
    require(re.fullmatch("[a-z0-9][a-z0-9_-]*", project), "项目名无效。")
    require(
        set(services) == set(POOLS + BASE + ("image-studio-receipts",)),
        "仅支持旧版标准七服务全量栈，外接系统请按接入手册操作。",
    )
    env = {}
    pins = {}
    for c, i in zip(containers, images, strict=True):
        original = c["Config"]
        labels = original["Labels"]
        name = labels["com.docker.compose.service"]
        separate = paired and name not in BASE
        require(
            labels["com.docker.compose.project"]
            == (cockpit["name"] if separate else project)
            and labels["com.docker.compose.project.working_dir"]
            == (paired["root"] if separate else oldroot)
            and name not in env
            and c["Image"] == i["Id"],
            "容器与当前项目、路径或镜像不一致。",
        )
        env[name] = services[name].get("environment", {})
        active = dict(pair.split("=", 1) for pair in original["Env"])
        require(
            all(active.get(k) == v for k, v in env[name].items()),
            "运行中的环境与 Compose 有差异，请先核对未应用配置。",
        )
        if require_stopped and (name in POOLS or (paired and name == "new-api")):
            require(not c["State"]["Running"], "请先停止对应站点的旧版写入进程。")
        if name in BASE:
            ref = original["Image"]
            if paired and name in ("redis", "new-api"):
                tag, _, digest = ref.partition("@")
                repo = tag.rsplit(":", 1)[0] if ":" in tag.rsplit("/", 1)[-1] else tag
                version = paired[name]
                require(
                    re.fullmatch(
                        r"v?[0-9]+\.[0-9]+\.[0-9]+(?:[-.][a-zA-Z0-9]+)*", version
                    ),
                    "无法确定实际网关或缓存版本。",
                )
                ref = f"{repo}:{version}" + (f"@{digest}" if digest else "")
            pins[name] = pin(ref, i)
        mounts = {m["Destination"]: m["Source"] for m in c["Mounts"]}
        if paired:
            if name == "postgres":
                require(
                    "/var/lib/postgresql/data" in mounts
                    and active.get("PGDATA") == "/var/lib/postgresql/data",
                    "需先核对实际 PostgreSQL 持久数据目录。",
                )
            if name in ("chat", "new-api"):
                expected = "/app/data/chat" if name == "chat" else "/data"
                require(
                    mounts.get(expected)
                    == (
                        paired["root"] + "/data/chat"
                        if name == "chat"
                        else oldroot + "/data"
                    ),
                    "旧站文件目录不符合合并条件。",
                )
            continue
        if name in (*BASE, "chat", "image-studio-receipts"):
            expected = {
                "chat": "/app/data/chat",
                "postgres": "/var/lib/postgresql/data",
            }.get(name, "/data")
            require(
                mounts.get(expected) == f"{oldroot}/data/{name}",
                "数据挂载不符合全量模板。",
            )
        if name in POOLS:
            for f in ("chat-capabilities.json", "image-studio-capabilities.json"):
                if f"/app/config/{f}" in mounts:
                    require(
                        mounts[f"/app/config/{f}"] == f"{oldroot}/config/{f}",
                        "能力文件另有挂载。",
                    )
    require(set(env) == set(services), "存在缺失或重复容器，停止迁移。")
    return project, env, pins


def check_chat(expected):
    roots = [p for p in CHAT.iterdir() if p.name != ".identity.lock"]
    require(re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", expected), "旧聊天标记无效。")
    if roots:
        require(
            len(roots) == 1
            and roots[0].name == expected
            and not roots[0].is_symlink()
            and roots[0].stat().st_uid == 10001
            and json.loads(read(roots[0] / "storage.json", 2048))
            == {"v": 1, "instance_id": expected},
            "聊天实例标记或归属不一致，不能创建空目录替代。",
        )


def pin_compose(text, project, pins):
    text = text.replace("name: new-api\n", f"name: {project}\n", 1)
    for service, ref in pins.items():
        text, n = re.subn(
            rf"(?m)^(  {service}:\n(?:    <<: \*app\n)?    image: )\S+",
            lambda m: m[1] + ref,
            text,
        )
        require(n == 1, "找不到需要固定版本的服务。")
    return text


def configuration(env, subnet, mode):
    pg = env["postgres"]
    gateway = env["new-api"].copy()
    require(
        pg.get("POSTGRES_USER") == "postgres" and pg.get("POSTGRES_DB") == "postgres",
        "非标准数据库角色。",
    )
    keys = {
        k: pg[k]
        for k in (
            "POSTGRES_PASSWORD",
            "SOURCE_DB_PASSWORD",
            "READER_DB_PASSWORD",
            "MONITOR_DB_PASSWORD",
        )
    }
    keys.update(
        REDIS_PASSWORD=env["redis"]["REDISCLI_AUTH"],
        SESSION_SECRET=gateway.pop("SESSION_SECRET"),
        CRYPTO_SECRET=gateway.pop("CRYPTO_SECRET"),
    )
    require(all(keys.values()), "旧站密码或生效密钥缺失，禁止自动生成替代值。")
    check_url(
        gateway.pop("SQL_DSN"),
        "postgresql",
        "postgres",
        5432,
        "/new_api",
        "newapi_owner",
        keys["SOURCE_DB_PASSWORD"],
    )
    check_url(
        gateway.pop("REDIS_CONN_STRING"),
        "redis",
        "redis",
        6379,
        "/0",
        "",
        keys["REDIS_PASSWORD"],
    )
    old = gateway["TRUSTED_PROXIES"].split(",")
    require(
        len(old) == 2 and old[-1] == "127.0.0.1/32" and old[0] == subnet,
        "非标准代理信任范围，请单独核对。",
    )
    # Trust only the new container proxy, not every process on the edge network.
    new_prefix = re.search(
        r"(?m)^\s+ipv4_address: ([0-9.]+)$", (ROOT / "docker-compose.yml").read_text()
    )
    require(new_prefix, "模板中缺少代理地址。")
    gateway["TRUSTED_PROXIES"] = new_prefix[1] + "/32,127.0.0.1/32"
    secure = gateway["SESSION_COOKIE_SECURE"]
    require(
        secure == ("true" if mode in ("redirect", "https") else "false"),
        "请保持现有 HTTPS/Cookie 策略，切换后再更改。",
    )
    shared = {}
    for role, name in zip(("web", "image", "chat"), POOLS):
        own = env[name].copy()
        require(
            own.pop("COCKPIT_PROCESS_ROLE") == role
            and all(shared.get(k, v) == v for k, v in own.items()),
            "旧应用池存在冲突的公共配置。",
        )
        shared.update(own)
    for k, v in dict(
        NEW_API_INTERNAL_URL="http://new-api:3000",
        PGHOST="postgres",
        PGPORT="5432",
        PGDATABASE="new_api",
        PGUSER="cockpit_reader",
        PGPASSWORD=keys["READER_DB_PASSWORD"],
        CHAT_DATA_DIR="/app/data/chat",
        CHAT_CAPABILITIES_FILE="/app/config/chat-capabilities.json",
        IMAGE_STUDIO_CAPABILITIES_FILE="/app/config/image-studio-capabilities.json",
        TZ=gateway["TZ"],
        COCKPIT_COOKIE_SECURE=secure,
    ).items():
        require(
            shared.pop(k, None) == v, "旧应用池有非标准路径、角色或连接参数，请核对。"
        )
    check_url(
        shared.pop("MONITOR_DATABASE_URL"),
        "postgresql",
        "postgres",
        5432,
        "/new_api_cockpit",
        "cockpit_monitor",
        keys["MONITOR_DB_PASSWORD"],
    )
    check_url(
        shared.pop("IMAGE_STUDIO_REDIS_URL"),
        "redis",
        "image-studio-receipts",
        6379,
        "/0",
        "",
        env["image-studio-receipts"]["REDISCLI_AUTH"],
    )
    namespace = shared.pop(
        "IMAGE_STUDIO_RECEIPT_NAMESPACE", "cockpit:image-receipts:v1"
    )
    require(re.fullmatch("[A-Za-z0-9:_-]{8,96}", namespace), "旧回执命名空间无效。")
    check_chat(shared.pop("CHAT_INSTANCE_ID"))
    old_keys = {k: shared.pop(k) for k in OLD_KEYS}
    UUID(old_keys[OLD_KEYS[0]])
    for k in OLD_KEYS[1:]:
        Fernet(old_keys[k].encode())
    require(
        set(shared)
        <= {
            "COCKPIT_INTELLIGENCE_PROFILES",
            "COCKPIT_MCP_ENABLED",
            "CHAT_ENABLED",
            "CHAT_MAX_CONCURRENT_RUNS",
            "CHAT_TOTAL_STORAGE_BYTES",
            "CHAT_WEB_SEARCH_BACKEND",
            "CHAT_WEB_SEARXNG_URL",
            "IMAGE_STUDIO_RECEIPT_TTL",
        },
        "存在未识别的私有配置，禁止静默删除。",
    )
    return gateway, shared, keys, old_keys, namespace


def _db_parts(url):
    parts = urlsplit(url)
    require(
        parts.scheme in ("postgresql", "postgres")
        and parts.hostname == "postgres"
        and parts.port in (None, 5432)
        and parts.query in ("", "sslmode=disable")
        and not parts.fragment
        and parts.username
        and parts.password,
        "仅能自动合并同一 PostgreSQL 服务上的标准连接；有其他连接选项请人工核对。",
    )
    return unquote(parts.username), unquote(parts.password), unquote(parts.path[1:])


def paired_config(env, entry, *, accepted, prepared=None):
    """Normalize the old official gateway and a separate Cockpit project.

    Never create an account, derive a password from host names, or substitute
    defaults for an existing database. Normalize client URI syntax, not data.
    """
    import secrets

    pg = env["postgres"]
    gateway = env["new-api"].copy()
    app, legacy, ns, web = old_app(env)
    source_user, source_password, source = _db_parts(gateway.pop("SQL_DSN"))
    monitor_user, monitor_password, monitor = _db_parts(web["MONITOR_DATABASE_URL"])
    admin = pg.get("POSTGRES_USER", "postgres")
    require(
        source == app.pop("SOURCE_DB") == pg["POSTGRES_DB"]
        and source != monitor
        and app.pop("SOURCE_HOST") == "postgres"
        and str(app.pop("SOURCE_PORT")) == "5432"
        and app.pop("GATEWAY_URL").rstrip("/") == "http://new-api:3000",
        "网关和旧 Cockpit 的库名或内部地址不匹配。",
    )
    names = dict(
        POSTGRES_USER=admin,
        SOURCE_USER=source_user,
        SOURCE_DB=source,
        READER_USER=app.pop("READER_USER"),
        MONITOR_USER=monitor_user,
        MONITOR_DB=monitor,
    )
    require(
        all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,62}", n) for n in names.values())
        and names["READER_USER"] not in (admin, source_user, monitor_user)
        and monitor_user not in (admin, source_user),
        "请核对源库、监控库与角色名称。",
    )
    keys = dict(
        **names,
        POSTGRES_PASSWORD=pg["POSTGRES_PASSWORD"],
        READER_DB_PASSWORD=web["PGPASSWORD"],
        MONITOR_DB_PASSWORD=monitor_password,
    )
    if source_user == admin:
        require(
            keys["POSTGRES_PASSWORD"] == source_password,
            "旧网关的数据库凭据与初始化参数不一致。",
        )
    else:
        keys["SOURCE_DB_PASSWORD"] = source_password
    redis = urlsplit(gateway.pop("REDIS_CONN_STRING"))
    require(
        redis.hostname == "redis"
        and redis.scheme == "redis"
        and redis.port in (None, 6379)
        and redis.username in (None, "", "default")
        and redis.path in ("", "/", "/0")
        and not redis.query
        and not redis.fragment,
        "原缓存使用了其他数据库、主机或认证形式。",
    )

    def stable(field):
        if prepared is not None:
            return prepared[field]
        return secrets.token_hex(32)

    keys["REDIS_PASSWORD"] = (
        unquote(redis.password) if redis.password else stable("REDIS_PASSWORD")
    )
    session = gateway.pop("SESSION_SECRET", "")
    crypto = gateway.pop("CRYPTO_SECRET", "")
    require(
        session or accepted,
        "旧网关没有固定 SESSION_SECRET。重建后需重新登录，确认后加 --accept-session-reset。",
    )
    keys["SESSION_SECRET"] = session or stable("SESSION_SECRET")
    # In rc.52 CRYPTO_SECRET defaults to the *effective* SESSION_SECRET.
    keys["CRYPTO_SECRET"] = crypto or session or stable("CRYPTO_SECRET")
    require(all(keys.values()), "缺少旧站必要凭据。")
    old_secure = app.pop("SESSION_COOKIE_SECURE")
    tz = app.pop("TZ")
    require(gateway.get("TZ", tz) == tz, "两套服务的时区配置冲突。")
    gateway["TZ"] = tz
    tls = entry["mode"] in ("redirect", "https")
    require(
        "COCKPIT_COOKIE_SECURE" not in web or old_secure.lower() == str(tls).lower(),
        "旧 Cockpit Cookie 策略与新入口冲突。",
    )
    require(not gateway.get("TRUSTED_PROXIES"), "原网关另有代理信任设置，不自动覆盖。")
    if tls:
        require(
            gateway.get("SESSION_COOKIE_TRUSTED_URL", entry["origin"]).rstrip("/")
            == entry["origin"],
            "原网关登录地址与计划入口不同。",
        )
        gateway["SESSION_COOKIE_TRUSTED_URL"] = entry["origin"]
    require(
        gateway.get("SESSION_COOKIE_SECURE", str(tls).lower()) == str(tls).lower(),
        "原 Cookie 策略与新入口冲突。",
    )
    gateway.update(
        SESSION_COOKIE_SECURE=str(tls).lower(),
        TRUSTED_PROXIES=entry["address"] + "/32,127.0.0.1/32",
    )
    return gateway, app, keys, legacy, ns


def stage(command, oldroot, mode, db):
    src = json.load(sys.stdin)
    paired = (
        json.loads(read(BATCH / "pair.json"))
        if (BATCH / "pair.json").exists()
        else None
    )
    project, env, pins = inventory(src, oldroot, command == "capture", paired)
    if not paired:
        gateway, app, keys, legacy, namespace = configuration(
            env, src[0]["networks"]["backend"]["ipam"]["config"][0]["subnet"], mode
        )
    else:
        prepared = None
        if command == "capture":
            prepared = dict(
                line.split("=", 1)
                for line in read(ROOT / "config/secrets.env").decode().splitlines()
            )
        entry = {"mode": mode, "origin": paired["origin"], "address": paired["address"]}
        gateway, app, keys, legacy, namespace = paired_config(
            env, entry, accepted=paired["accept"], prepared=prepared
        )
    chat = read(FILES / "chat-capabilities.json")
    image = read(FILES / "image-studio-capabilities.json")
    models = {
        "chat": len(Capabilities.legacy(chat)),
        "image": len(catalog.legacy(image)["models"]),
    }
    compose = ROOT / "docker-compose.yml"
    cfg = ROOT / "config"
    if command == "prepare":
        compose.write_text(pin_compose(compose.read_text(), project, pins))
        write(cfg / "new-api.env", env_bytes(gateway))
        write(cfg / "cockpit.env", env_bytes(app))
        write(
            cfg / "secrets.env",
            env_bytes({**keys, "COCKPIT_MASTER_KEY": Fernet.generate_key().decode()}),
        )
    expected = pin_compose(compose.read_text(), project, pins)
    require(
        compose.read_text() == expected and f"name: {project}\n" in expected,
        "底座版本或项目名发生变化。",
    )
    for name, values in (("new-api", gateway), ("cockpit", app)):
        require(
            read(cfg / f"{name}.env") == env_bytes(values), "暂存配置与现场不再匹配。"
        )
    current = dict(
        line.split("=", 1) for line in read(cfg / "secrets.env").decode().splitlines()
    )
    master = current.pop("COCKPIT_MASTER_KEY")
    Fernet(master.encode())
    require(current == keys, "旧站关键密码或新站暂存密钥发生变化。")
    material = json.dumps(
        [project, db, env, pins, chat.decode(), image.decode(), keys, paired],
        sort_keys=True,
    ).encode()
    fingerprint = hmac.new(master.encode(), material, hashlib.sha256).hexdigest()
    if command == "prepare":
        write(BATCH / "fingerprint", fingerprint)
        write(BATCH / "namespace", namespace)
    else:
        require(
            hmac.compare_digest(read(BATCH / "fingerprint").decode(), fingerprint)
            and read(BATCH / "namespace").decode() == namespace,
            "准备后环境已变动，请重新准备。",
        )
        for name, value in (
            ("legacy.json", json.dumps(legacy).encode()),
            ("chat.json", chat),
            ("image.json", image),
            ("cluster", db.encode()),
            ("target", batch_binding(master, db, {}).encode()),
        ):
            path = BATCH / name
            if not path.exists():
                write(path, value)
            require(read(path) == value, "检查点与旧站不一致。")
    print(
        json.dumps(
            {
                "step": command,
                "project": project,
                "models": models,
                "base": list(pins),
                "settings": sorted(app),
            }
        )
    )


def unpack_receipts(raw, namespace):
    rows = json.loads(raw)
    require(isinstance(rows, list), "无法导出旧回执。")
    for key, value, expires in rows:
        prefix, owner, request = key.rsplit(":", 2)
        rec = json.loads(value)
        require(
            prefix == namespace
            and str(rec["owner_id"]) == owner
            and "expires_ms" not in rec
            and "request_hash" not in rec,
            "回执归属或格式无效。",
        )
        rec.update(request_hash=request, expires_ms=expires)
        yield rec


def batch_binding(master, cluster, values):
    """Bind the handoff to both the already-persisted key and the intended target."""
    fields = (
        "PGHOST",
        "PGPORT",
        "PGUSER",
        "PGDATABASE",
        "NEW_API_INTERNAL_URL",
        "MONITOR_DATABASE_URL",
    )
    message = (
        [cluster] if cluster != "external" else [cluster] + [values[k] for k in fields]
    )
    return hmac.new(
        master.encode(), json.dumps(message).encode(), hashlib.sha256
    ).hexdigest()


def external():
    containers = json.load(sys.stdin)
    old = {
        c["Config"]["Labels"]["com.docker.compose.service"]: dict(
            v.split("=", 1) for v in c["Config"]["Env"]
        )
        for c in containers
    }
    require(
        "statistics" in old
        and "image-studio" in old
        and all(not c["State"]["Running"] for c in containers),
        "请先停止外接站的应用池。",
    )
    return external_files(*old_app(old))


def old_app(old):
    web = old["statistics"].copy()
    image = old["image-studio"]
    chat = old.get("chat", web)
    # Match the effective defaults used by pre-configuration deployments.
    web.setdefault("NEW_API_INTERNAL_URL", "http://new-api:3000")
    web.setdefault("PGPORT", "5432")
    require(web["NEW_API_INTERNAL_URL"] and web["PGPORT"], "旧网关连接不完整。")
    require(
        web.get("PGPASSWORD")
        and web.get("MONITOR_DATABASE_URL")
        and web["MONITOR_DATABASE_URL"] == image.get("MONITOR_DATABASE_URL"),
        "外接站需要原监控库和只读账号。",
    )
    # The standard old Compose service uses a local, dedicated Redis db 0.
    redis = urlsplit(image.get("IMAGE_STUDIO_REDIS_URL", ""))
    require(
        redis.hostname == "image-studio-receipts"
        and redis.path == "/0"
        and redis.port == 6379
        and redis.scheme == "redis",
        "外接站回执不在标准旧服务，请先核对原始来源。",
    )
    ns = image.get("IMAGE_STUDIO_RECEIPT_NAMESPACE") or "cockpit:image-receipts:v1"
    require(re.fullmatch("[A-Za-z0-9:_-]{8,96}", ns), "无效的旧回执命名空间。")
    if chat.get("CHAT_ENABLED", "false").lower() == "true":
        require(
            "chat" in old
            and (CHAT / chat.get("CHAT_INSTANCE_ID", "") / "storage.json").is_file(),
            "请先把停写后的聊天目录原样复制到新站。",
        )
        check_chat(chat.get("CHAT_INSTANCE_ID", ""))
    legacy = {k: web[k] for k in OLD_KEYS if web.get(k)}
    if legacy.get(OLD_KEYS[0]):
        UUID(legacy[OLD_KEYS[0]])
    require(
        (OLD_KEYS[0] in legacy) == (OLD_KEYS[1] in legacy),
        "旧站 PAT 实例和加密配置不完整。",
    )
    for k in OLD_KEYS[1:]:
        if k in legacy:
            Fernet(legacy[k].encode())
    app = {
        "TZ": web.get("TZ") or "Asia/Shanghai",
        "SESSION_COOKIE_SECURE": web.get("COCKPIT_COOKIE_SECURE") or "true",
        "GATEWAY_URL": web["NEW_API_INTERNAL_URL"],
        "SOURCE_HOST": web["PGHOST"],
        "SOURCE_PORT": web.get("PGPORT") or "5432",
        "SOURCE_DB": web["PGDATABASE"],
        "READER_USER": web["PGUSER"],
        "CHAT_ENABLED": chat.get("CHAT_ENABLED") or "false",
    }
    for env, opts in (
        (web, ("COCKPIT_INTELLIGENCE_PROFILES", "COCKPIT_MCP_ENABLED")),
        (image, ("IMAGE_STUDIO_RECEIPT_TTL",)),
        (
            chat,
            (
                "CHAT_MAX_CONCURRENT_RUNS",
                "CHAT_TOTAL_STORAGE_BYTES",
                "CHAT_WEB_SEARCH_BACKEND",
                "CHAT_WEB_SEARXNG_URL",
            ),
        ),
    ):
        app.update({k: env[k] for k in opts if env.get(k)})
    return app, legacy, ns, web


def external_files(app, legacy, ns, web):
    cfg = ROOT / "config"
    secrets = dict(
        line.split("=", 1) for line in read(cfg / "secrets.env").decode().splitlines()
    )
    require(
        secrets.get("MONITOR_DATABASE_URL") == secrets.get("READER_DB_PASSWORD") == "",
        "仅允许写入刚创建的空白接入模板。",
    )
    master = secrets["COCKPIT_MASTER_KEY"]
    Fernet(master.encode())
    secrets.update(
        READER_DB_PASSWORD=web["PGPASSWORD"],
        MONITOR_DATABASE_URL=web["MONITOR_DATABASE_URL"],
    )
    Capabilities.legacy(read(BATCH / "chat.json"))
    catalog.legacy(read(BATCH / "image.json"))
    write(BATCH / "legacy.json", json.dumps(legacy))
    write(BATCH / "cluster", "external")
    write(
        BATCH / "target",
        batch_binding(master, "external", {**web, "PGPORT": app["SOURCE_PORT"]}),
    )
    write(BATCH / "namespace", ns)
    for name, values in (("cockpit", app), ("secrets", secrets)):
        target = cfg / (name + ".env")
        pending = cfg / (name + ".next")
        write(pending, env_bytes(values))
        pending.replace(target)
    print("已核对外接站连接、旧凭据配置及模型规则，未启动应用。")


def handoff(command):
    cluster = read(BATCH / "cluster").decode()
    signature = read(BATCH / "target").decode()
    require(
        hmac.compare_digest(
            signature,
            batch_binding(os.environ["COCKPIT_MASTER_KEY"], cluster, os.environ),
        ),
        "检查点不属于当前实例，或迁移主密钥已变动。",
    )
    old = json.loads(read(BATCH / "legacy.json"))
    if command == "forward":
        balance.initialize()
    with balance.connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(513017860122)")
        if command == "reverse":
            # Persist the metadata before removing the binding. Re-running after
            # a commit interruption must not rotate credentials twice.
            if not conn.execute("SELECT 1 FROM cockpit_site_identity").fetchone():
                require((BATCH / "return.json").is_file(), "找不到逆向交接记录。")
                print("已回退。")
                return
            rows = list(receipt_transfer.export_active(conn))
            pending = BATCH / "return.tmp"
            pending.unlink(missing_ok=True)
            write(pending, json.dumps(rows, separators=(",", ":")))
            pending.replace(BATCH / "return.json")
            counts = key_migration.initialize(conn, old, reverse=True)
            counts["receipts"] = len(rows)
        else:
            counts = key_migration.initialize(conn, old)
            if counts.get("already_initialized"):
                row = conn.execute(
                    "SELECT legacy_binding FROM cockpit_site_identity"
                ).fetchone()
                require(
                    row
                    and row["legacy_binding"]
                    and hmac.compare_digest(
                        row["legacy_binding"], key_migration._legacy_binding(old)
                    ),
                    "当前实例不是本批旧站迁移结果。",
                )
            for feature in ("chat", "image"):
                counts[feature] = model_settings.import_legacy(
                    conn, feature, read(BATCH / f"{feature}.json")
                )
            active = unpack_receipts(
                read(BATCH / "receipts.json", 128 << 20),
                read(BATCH / "namespace").decode(),
            )
            counts["receipts"] = receipt_transfer.import_active(conn, active)
    print(json.dumps({"step": command, **counts}))


if __name__ == "__main__":
    os.umask(0o077)
    try:
        if sys.argv[1] in ("prepare", "capture"):
            stage(*sys.argv[1:])
        elif sys.argv[1:] == ["external"]:
            external()
        elif sys.argv[1:] in (["forward"], ["reverse"]):
            handoff(sys.argv[1])
        else:
            raise Stop("未知交接命令。")
    except Stop as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit(
            f"交接失败（{type(exc).__name__}），请核对版本、连接、权限、凭据、回执及原始配置，勿覆盖检查点。"
        )
