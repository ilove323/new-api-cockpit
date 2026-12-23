"""Reproducible, pinned Linux deployment kit. The installed root needs three files."""

import argparse
import gzip
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import runpy
import tarfile
import textwrap
import tomllib

PUBLIC_FILES = {
    name: "deploy/full-stack/" + name
    for name in (
        "compose.yml",
        "cockpit.yml",
        "ctl",
        "nginx.conf.in",
        "gzip.conf",
        "locations.conf",
        "postgres-init.sql",
        "source-grants.sql",
        "maintenance.py",
        "legacy.py",
        "migrate",
        "snapshot.sh",
        "verify-backup",
    )
} | {"source_pat_function.sql": "sql/source_pat_function.sql"}


def existing_routes(routes, compression):
    """Host Nginx inherits timeouts, but needs proxy headers per location."""
    headers = """
    proxy_set_header Host $http_host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header Forwarded "";
    proxy_set_header Connection "";
    proxy_request_buffering on;
    proxy_buffering off;
    proxy_next_upstream off;"""
    for name, port in (("web", 8091), ("image", 8092), ("chat", 8093)):
        routes = routes.replace(
            f"proxy_pass http://{name};",
            f"proxy_pass http://127.0.0.1:{port};" + headers,
        )
    return (
        "# Include once in the gateway server. Merge any existing gzip settings first.\n"
        f"{compression}\n\n"
        "# Only /cockpit locations are defined below.\n"
        "# For the existing New API proxy (including /v1/), set in server or location:\n"
        "#   proxy_buffering off;\n"
        "#   proxy_request_buffering on;\n" + routes
    )


def render(root, tag, *, digest=None, local_image=None):
    root = Path(root).resolve()
    version = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    if not re.fullmatch(r"v\d+\.\d+\.\d+", tag) or tag != "v" + version:
        raise ValueError("Stable release tag must match pyproject.toml")
    if local_image:
        if digest or not re.fullmatch(
            r"cockpit-local:[a-zA-Z0-9_.-]{1,100}", local_image
        ):
            raise ValueError("Provide only a local cockpit-local:TAG")
        image = local_image
    else:
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest or ""):
            raise ValueError("A published image digest is required")
        image = f"ghcr.io/ilove323/new-api-cockpit:{version}@{digest}"
    sources = {name: root / rel for name, rel in PUBLIC_FILES.items()}
    migrations = root / "src/new_api_cockpit/migrations"
    for source in (*sources.values(), migrations):
        if source.resolve() != source:
            raise ValueError("Symlink in public install resources")
    signature = runpy.run_path(str(sources["maintenance.py"]))["manifest"](
        version, migrations, sources
    )
    template = sources["cockpit.yml"].read_text().replace("@COCKPIT_IMAGE@", image)
    compression = sources["gzip.conf"].read_text().strip()
    routes = sources["locations.conf"].read_text()
    nginx = (
        sources["nginx.conf.in"]
        .read_text()
        .replace("    #@gzip", textwrap.indent(compression, "    "))
        .replace(
            "        #@routes",
            "        #@start-routes\n"
            + textwrap.indent(routes, "        ")
            + "        #@end-routes",
        )
    )
    snapshot = sources["snapshot.sh"].read_text()
    ctl = (
        sources["ctl"]
        .read_text()
        .replace("#@nginx\n", nginx)
        .replace("#@snapshot", snapshot)
        .replace("@MANIFEST@", signature)
        .replace("@TEMPLATE_HASH@", hashlib.sha256(template.encode()).hexdigest())
    )
    return {
        "docker-compose.yml": sources["compose.yml"].read_bytes(),
        "cockpit.yml": template.encode(),
        "ctl": ctl.encode(),
        "legacy.py": sources["legacy.py"].read_bytes(),
        "migrate": sources["migrate"]
        .read_text()
        .replace("#@snapshot", snapshot)
        .encode(),
        "verify-backup": sources["verify-backup"].read_bytes(),
        "nginx.conf.example": existing_routes(routes, compression).encode(),
    }


def build(root, tag, output, *, digest=None, local_image=None):
    files = render(root, tag, digest=digest, local_image=local_image)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    kind = "local" if local_image else "deploy"
    archive = output / f"new-api-cockpit-{tag}-{kind}.tar.gz"
    with archive.open("xb") as raw:
        with gzip.GzipFile(fileobj=raw, filename="", mode="wb", mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w") as tar:
                for name, body in sorted(files.items()):
                    info = tarfile.TarInfo("install/" + name)
                    info.size, info.mode, info.mtime = (
                        len(body),
                        0o755 if name in {"ctl", "migrate", "verify-backup"} else 0o644,
                        0,
                    )
                    tar.addfile(info, BytesIO(body))
    checksum = archive.with_name(archive.name + ".sha256")
    with checksum.open("x") as stream:
        stream.write(
            hashlib.sha256(archive.read_bytes()).hexdigest()
            + "  "
            + archive.name
            + "\n"
        )
    return archive, checksum


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--image-digest", default=os.getenv("IMAGE_DIGEST"))
    parser.add_argument("--local-image")
    parser.add_argument("--output-dir", type=Path, default=Path("dist"))
    args = parser.parse_args()
    archive, checksum = build(
        Path(__file__).resolve().parents[1],
        args.tag,
        args.output_dir,
        digest=args.image_digest,
        local_image=args.local_image,
    )
    print(json.dumps({"archive": str(archive), "checksum": str(checksum)}))


if __name__ == "__main__":
    main()
