"""Report storage (step 2.7): a local folder now, S3 in Phase 4 (design 0.4 #11).

    save_report("run-20261226-1503-ab12cd", {"report.md": "...", "chart.png": b"..."})
        -> Saved("run-...", ["chart.png", "report.md"])
    read_report(run_id, "report.md") -> str or bytes
    list_reports() -> newest first

Each run writes ONLY under its own folder, reports/<run_id>/ (the S3 design
gives each run its own prefix, NFR-11). So run IDs and file names are checked
before any path is built: no slashes, no "..", only plain characters. A run's
files are never overwritten by another run; saving the same run again
replaces its own files (a retried run gives the same report, design 0.5).
"""

import re
from dataclasses import dataclass
from pathlib import Path

from data.paths import ROOT

REPORTS_DIR = ROOT / "reports"
SAFE_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$")
SAFE_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,60}\.(md|png|json|csv)$")


class StorageError(ValueError):
    """A run ID or file name that could reach outside the run's folder."""


@dataclass
class Saved:
    run_id: str
    files: list[str]
    location: str           # a folder now; an s3:// prefix in Phase 4


def _run_dir(run_id: str, root: Path) -> Path:
    if not SAFE_RUN_ID.match(run_id or ""):
        raise StorageError(f"bad run id {run_id!r}: letters, digits, '-' and '_' only")
    path = (root / run_id).resolve()
    if path.parent != root.resolve():           # belt and braces: never outside the root
        raise StorageError(f"run id {run_id!r} points outside the reports folder")
    return path


def _file(name: str) -> str:
    if not SAFE_FILE.match(name or ""):
        raise StorageError(f"bad file name {name!r}: a plain name ending .md, .png, .json or .csv")
    return name


def save_report(run_id: str, files: dict[str, str | bytes], *, root: Path = REPORTS_DIR) -> Saved:
    folder = _run_dir(run_id, root)
    names = [_file(n) for n in files]                # check every name before writing any
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        data = files[name]
        (folder / name).write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    return Saved(run_id, sorted(names), str(folder))


def read_report(run_id: str, name: str = "report.md", *, root: Path = REPORTS_DIR) -> str | bytes:
    path = _run_dir(run_id, root) / _file(name)
    if not path.exists():
        raise StorageError(f"no {name} for run {run_id!r}")
    data = path.read_bytes()
    return data if name.endswith(".png") else data.decode("utf-8")


def list_reports(*, root: Path = REPORTS_DIR, limit: int = 50) -> list[str]:
    if not root.exists():
        return []
    runs = [p for p in root.iterdir() if p.is_dir() and (p / "report.md").exists()]
    return [p.name for p in sorted(runs, key=lambda p: p.stat().st_mtime, reverse=True)[:limit]]
