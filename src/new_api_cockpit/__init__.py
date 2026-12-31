"""new-api-cockpit application package."""

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import tomllib


def _package_version():
    # Source checkouts (including editable installs) can have stale wheel metadata.
    src = Path(__file__).resolve().parent.parent
    project = src.parent / "pyproject.toml"
    if src.name == "src" and project.is_file():
        with project.open("rb") as stream:
            return tomllib.load(stream)["project"]["version"]
    try:
        return version("new-api-cockpit")
    except PackageNotFoundError:
        return "development"


__version__ = _package_version()
