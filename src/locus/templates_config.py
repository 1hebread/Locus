from datetime import date
from functools import lru_cache
import hashlib
from pathlib import Path
from fastapi.templating import Jinja2Templates

from locus.constants import DAY_SHORT_NAMES, SUBGROUP_BADGES, SUBGROUP_LABELS
from locus.instance_settings import get_school_days

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
STATIC_DIR = Path(__file__).resolve().parent / "static"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


def subgroup_badge(val: object) -> str:
    if val is None:
        return ""
    return SUBGROUP_BADGES.get(str(val), str(val))


def subgroup_label(val: object) -> str:
    if val is None:
        return ""
    return SUBGROUP_LABELS.get(str(val), str(val))


def due_meta(due: date, today: date) -> tuple[str, str]:
    """Human due-date label and its text color for homework cards."""
    days_left = (due - today).days
    if days_left < 0:
        return "Просрочено", "text-danger-ink"
    if days_left == 0:
        return "Сегодня", "text-accent-ink font-semibold"
    if days_left == 1:
        return "Завтра", "text-fg-muted"
    return f"{DAY_SHORT_NAMES[due.isoweekday()]}, {due.strftime('%d.%m')}", "text-fg-subtle"


templates.env.filters["subgroup_badge"] = subgroup_badge
templates.env.filters["subgroup_label"] = subgroup_label
templates.env.filters["due_meta"] = due_meta


@lru_cache(maxsize=64)
def _file_version(rel_path: str, mtime_ns: int, size: int) -> int:
    digest = hashlib.sha256((STATIC_DIR / rel_path).read_bytes()).digest()
    return int.from_bytes(digest[:8], "big")


def asset_version(rel_path: str) -> int:
    """Cache-busting version based on file content, rehashed only when the file changes."""
    try:
        st = (STATIC_DIR / rel_path).stat()
        return _file_version(rel_path, st.st_mtime_ns, st.st_size)
    except OSError:
        return 0


templates.env.globals["asset_version"] = asset_version
templates.env.globals["active_school_days"] = get_school_days
