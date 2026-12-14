"""Apply monitoring migrations once before starting the application process.

Docker's entrypoint and non-Docker deployments use the same startup boundary.
Normal requests never execute DDL. No New API source writes are performed.
"""

import logging
import os
import sys

from new_api_cockpit import balance, key_migration, site_keys


def main():
    if sys.argv[1:] == ["serve"]:
        from .pools import serve

        return serve()
    role = os.environ.get("COCKPIT_PROCESS_ROLE", "web")
    if role not in {"web", "image", "chat"}:
        logging.error("Unknown process role")
        raise SystemExit(1)
    if role == "web" and balance.configured():
        try:
            balance.initialize()
            if site_keys.MASTER in os.environ:
                with balance.connect() as conn:
                    key_migration.initialize(conn)
            elif any(
                k in os.environ
                for k in (
                    "COCKPIT_PAT_ENCRYPTION_KEY",
                    "COCKPIT_PAT_SOURCE_INSTANCE_ID",
                    "NOTIFICATION_ENCRYPTION_KEY",
                )
            ):
                raise ValueError("旧站密钥尚未迁移。")
        except Exception as exc:
            logging.error("Monitoring schema startup failed (%s)", type(exc).__name__)
            raise SystemExit(1) from None
    if len(sys.argv) > 1:
        command = sys.argv[1:]
        if os.path.basename(command[0]) == "gunicorn" and not any(
            arg in {"-c", "--config"} or arg.startswith("--config=")
            for arg in command[1:]
        ):
            command = [
                command[0],
                "--config",
                "python:new_api_cockpit.gunicorn_conf",
                *command[1:],
            ]
        os.execvp(command[0], command)


if __name__ == "__main__":
    main()
