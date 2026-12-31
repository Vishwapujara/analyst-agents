"""Report storage (step 2.7): a local folder, or S3 when REPORTS_BUCKET is set (the cloud).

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

import os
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


TYPES = {"md": "text/markdown; charset=utf-8", "png": "image/png", "json": "application/json", "csv": "text/csv"}


def _bucket() -> str | None:
    return os.environ.get("REPORTS_BUCKET")


def _s3():
    import boto3
    return boto3.client("s3")


def save_report(run_id: str, files: dict[str, str | bytes], *, root: Path = REPORTS_DIR) -> Saved:
    folder = _run_dir(run_id, root)                  # the same checks for S3: no '/', no '..'
    names = [_file(n) for n in files]                # check every name before writing any
    if bucket := _bucket():
        for name in names:
            data = files[name]
            _s3().put_object(Bucket=bucket, Key=f"reports/{run_id}/{name}",
                             Body=data if isinstance(data, bytes) else data.encode("utf-8"),
                             ContentType=TYPES[name.rsplit(".", 1)[1]])
        return Saved(run_id, sorted(names), f"s3://{bucket}/reports/{run_id}/")
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        data = files[name]
        (folder / name).write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    return Saved(run_id, sorted(names), str(folder))


def read_report(run_id: str, name: str = "report.md", *, root: Path = REPORTS_DIR) -> str | bytes:
    path = _run_dir(run_id, root) / _file(name)
    if bucket := _bucket():
        try:
            data = _s3().get_object(Bucket=bucket, Key=f"reports/{run_id}/{name}")["Body"].read()
        except Exception as e:
            if getattr(e, "response", {}).get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                raise StorageError(f"no {name} for run {run_id!r}") from None
            raise
        return data if name.endswith(".png") else data.decode("utf-8")
    if not path.exists():
        raise StorageError(f"no {name} for run {run_id!r}")
    data = path.read_bytes()
    return data if name.endswith(".png") else data.decode("utf-8")


def list_reports(*, root: Path = REPORTS_DIR, limit: int = 50) -> list[str]:
    if bucket := _bucket():
        found = []
        for page in _s3().get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="reports/"):
            found += [(o["LastModified"], o["Key"].split("/")[1]) for o in page.get("Contents", [])
                      if o["Key"].endswith("/report.md")]
        return [run for _, run in sorted(found, reverse=True)[:limit]]
    if not root.exists():
        return []
    runs = [p for p in root.iterdir() if p.is_dir() and (p / "report.md").exists()]
    return [p.name for p in sorted(runs, key=lambda p: p.stat().st_mtime, reverse=True)[:limit]]
