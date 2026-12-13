"""Two content-versioned assets for the statistics page. No user data."""

import gzip
import hashlib
from functools import lru_cache
from pathlib import Path

from flask import Response, request, url_for

ROOT = Path(__file__).with_name("static")
# Keep the stylesheet cascade and the dependencies of the classic scripts.
SOURCES = {
    "css": ("ui", "app", "balance", "channel", "navigation"),
    "js": (
        "auth",
        "presets",
        "report-currency",
        "money-tooltip",
        "tabs",
        "scopes",
        "channel-flow",
        "app",
        "balance",
        "navigation",
        "dropdowns",
    ),
}


@lru_cache(maxsize=2)
def bundle(ext):
    separator = b"\n;\n" if ext == "js" else b"\n"
    raw = separator.join((ROOT / f"{name}.{ext}").read_bytes() for name in SOURCES[ext])
    return hashlib.sha256(raw).hexdigest()[:24], raw, gzip.compress(raw, mtime=0)


def asset_url(ext):
    version, _, _ = bundle(ext)
    return url_for("statistics_asset", ext=ext, v=version)


def statistics_asset(ext):
    version, raw, compressed = bundle(ext)
    use_gzip = request.accept_encodings["gzip"] > 0
    response = Response(
        compressed if use_gzip else raw,
        mimetype="text/javascript" if ext == "js" else "text/css",
    )
    if use_gzip:
        response.headers["Content-Encoding"] = "gzip"
    response.vary.add("Accept-Encoding")
    response.set_etag(version + ("-gzip" if use_gzip else ""))
    if request.args.get("v") == version:
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        # A request may hit another worker during a rolling restart.
        response.headers["Cache-Control"] = "no-store"
    return response.make_conditional(request)
