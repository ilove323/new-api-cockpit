"""Version-locked setup resources. Runs as one-off commands; no Docker socket."""

import hashlib
from importlib import metadata
from pathlib import Path
import sys

SETUP = (
    "postgres-init.sql",
    "source-grants.sql",
    "source_pat_function.sql",
    "maintenance.py",
)


def manifest(version, migrations, resources):
    files = sorted(migrations.glob("[0-9]*.sql"))
    if not files:
        raise ValueError("Missing migration inventory")
    digest = hashlib.sha256(version.encode())
    for path in files + [resources[name] for name in SETUP]:
        if path.is_symlink() or not path.is_file():
            raise ValueError("Unexpected migration or installation resource")
        digest.update(
            path.name.encode() + b":" + hashlib.sha256(path.read_bytes()).digest()
        )
    return digest.hexdigest()


def check():
    import new_api_cockpit
    from new_api_cockpit import balance, quota, site_keys

    balance.require_schema()
    site_keys.source_id()
    with balance.connect() as conn:
        applied = {
            r["version"] for r in conn.execute("SELECT version FROM schema_migrations")
        }
        expected = {
            p.name
            for p in (Path(new_api_cockpit.__file__).parent / "migrations").glob(
                "[0-9]*.sql"
            )
        }
        if applied != expected:
            raise ValueError("Unexpected monitoring migration")
    with quota.connect() as conn:
        for stmt in (
            "SELECT 1 FROM users, tokens, logs, channels, options WHERE false",
            'SELECT "group", model, enabled, channel_id, priority, weight FROM abilities WHERE false',
        ):
            conn.execute(stmt)
        if conn.execute(
            "SELECT to_regclass('public.user_access_tokens') AS t"
        ).fetchone()["t"]:
            conn.execute(
                "SELECT token_hash,user_id,scopes,expires_at FROM user_access_tokens WHERE false"
            )
        if conn.execute("""SELECT 1 FROM pg_roles WHERE rolname=current_user AND
              (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication)""").fetchone():
            raise ValueError("Source role must not be an administrator")
        if conn.execute("""SELECT 1 FROM unnest(ARRAY['users','tokens','logs','options','channels','abilities']) AS t
              WHERE has_table_privilege(t,'INSERT,UPDATE,DELETE,TRUNCATE')""").fetchone():
            raise ValueError("Source role must not have direct write access")
    print(f"监控库 {len(expected)} 项迁移、实例绑定、源库读取权限正常。")


def main():
    if sys.argv[1:] == ["manifest"]:
        import new_api_cockpit

        print(
            manifest(
                metadata.version("new-api-cockpit"),
                Path(new_api_cockpit.__file__).parent / "migrations",
                {name: Path(__file__).parent / name for name in SETUP},
            )
        )
    elif sys.argv[1:] == ["check"]:
        check()
    else:
        raise ValueError("Unknown command")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        sys.exit(
            f"检查失败（{type(error).__name__}），请核对数据库、权限、实例密钥与版本。"
        )
