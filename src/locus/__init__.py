"""Locus - Personal school schedule and homework tracker."""

import os
import subprocess
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("locus")
except PackageNotFoundError:
    __version__ = "unknown"


@lru_cache
def get_commit() -> str:
    """Short commit of the running build: hosting env vars, then local git."""
    commit = os.environ.get("RENDER_GIT_COMMIT") or os.environ.get("GIT_COMMIT") or ""
    if not commit:
        try:
            commit = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=os.path.dirname(os.path.abspath(__file__)),
                capture_output=True,
                text=True,
                check=False,
            ).stdout.strip()
        except OSError:
            pass
    return commit[:7] or "unknown"
