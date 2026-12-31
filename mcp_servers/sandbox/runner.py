"""Step 2.1: run untrusted analysis code in a separate process, with limits.

    from mcp_servers.sandbox.runner import run
    r = run("result = load_table('sales_lines').revenue.sum()")
    r.status   # ok | error | timeout | memory_limit | output_limit | crashed
    r.kind     # None | "bug" (fix the code) | "too_heavy" (use a lighter approach)

What protects us, locally:
  - a separate process: a crash or exit() can't take down the agent
  - a time limit and a memory limit (a watchdog kills the process; macOS
    can't enforce memory limits with setrlimit, Linux/Lambda can)
  - an output limit, so a print loop can't fill the disk
  - a clean environment: no API keys or other variables are passed in
  - a fresh, empty working folder, deleted afterwards
  - on macOS, sandbox-exec: no network, no writes outside the working folder,
    no reading the project (except the data) or common secret folders

This is NOT a full security boundary: the real one is the sandbox Lambda in a
VPC with no internet (ADR-5, Phase 5). Locally it gives the same interface
and limits, so the Analyst doesn't change when the sandbox moves to the cloud.
"""

import json
import os
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import psutil

from data.paths import OUT_DIR as DATA_DIR

ROOT = Path(__file__).resolve().parents[2]
HARNESS = Path(__file__).with_name("harness.py")

TIMEOUT_S = 30
MEMORY_MB = 1024           # same as the planned Lambda (estimates.md, section 1)
MAX_OUTPUT_BYTES = 1_000_000
MAX_STDOUT_CHARS = 20_000  # what is returned; the Analyst trims further (step 2.2)
POLL_S = 0.05

HOME = Path.home()
SECRET_DIRS = [".ssh", ".aws", ".config", ".gnupg", ".netrc", ".docker", ".kube"]


@dataclass
class SandboxResult:
    status: str                      # ok | error | timeout | memory_limit | output_limit | crashed
    kind: str | None                 # None | bug | too_heavy | sandbox
    stdout: str
    result: dict | None = None       # the `result` variable, as data
    error_type: str | None = None
    message: str | None = None
    line: int | None = None
    source_line: str | None = None
    traceback: str | None = None
    duration_ms: int = 0
    peak_memory_mb: float = 0.0
    isolation: str = "process"       # "process" or "process+macos-sandbox"

    def to_dict(self) -> dict:
        return asdict(self)


def _real(p: Path | str) -> str:
    # sandbox-exec matches real paths: /var/folders is a link to /private/var/folders
    return os.path.realpath(p)


def _macos_profile(workdir: str) -> str:
    root, data, venv = _real(ROOT), _real(DATA_DIR), _real(ROOT / ".venv")
    secrets = " ".join(f'(subpath "{_real(HOME / d)}")' for d in SECRET_DIRS)
    return f"""
(version 1)
(allow default)
(deny network*)
(deny file-write*)
(allow file-write* (subpath "{workdir}") (literal "/dev/null") (literal "/dev/dtracehelper"))
(deny file-read* (subpath "{root}") {secrets})
(allow file-read* (literal "{root}") (subpath "{data}") (subpath "{venv}"))
"""


def _command(workdir: str) -> tuple[list[str], str]:
    python = [sys.executable, "-I", "harness.py", workdir, _real(DATA_DIR)]
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        return ["sandbox-exec", "-p", _macos_profile(workdir), *python], "process+macos-sandbox"
    return python, "process"


# The real limit is the watchdog's, on memory actually used (RSS), checked every
# POLL_S. RLIMIT_AS caps *reserved address space*, which libraries reserve far
# beyond what they use: pyarrow aborted (SIGABRT, exit -6) loading a 30 MB table
# under a 1x cap while using 430 MB (found in AWS Lambda, Phase 4; it needed ~4x).
# So it's only a backstop against a runaway allocation between two polls.
ADDRESS_SPACE_FACTOR = 8


def _limit_memory(memory_mb: int):
    def apply():
        try:  # works on Linux; macOS refuses, and the watchdog covers it
            limit = memory_mb * ADDRESS_SPACE_FACTOR * 2**20
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        except (ValueError, OSError):
            pass
    return apply


def _rss_mb(proc: psutil.Process) -> float:
    try:
        procs = [proc, *proc.children(recursive=True)]
        return sum(p.memory_info().rss for p in procs) / 2**20
    except psutil.Error:
        return 0.0


def _kill(p: subprocess.Popen) -> None:
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    p.wait()


def _read_stdout(path: Path) -> str:
    text = path.read_text(errors="replace") if path.exists() else ""
    if len(text) > MAX_STDOUT_CHARS:
        text = f"[... {len(text) - MAX_STDOUT_CHARS} characters cut ...]\n" + text[-MAX_STDOUT_CHARS:]
    return text


def run(code: str, timeout_s: float = TIMEOUT_S, memory_mb: int = MEMORY_MB) -> SandboxResult:
    workdir = _real(tempfile.mkdtemp(prefix="sandbox-"))
    try:
        wd = Path(workdir)
        (wd / "code.py").write_text(code)
        shutil.copy(HARNESS, wd / "harness.py")
        out_path, err_path = wd / "stdout.txt", wd / "stderr.txt"
        cmd, isolation = _command(workdir)
        env = {"PATH": "/usr/bin:/bin", "HOME": workdir, "TMPDIR": workdir,
               "MPLBACKEND": "Agg", "LANG": "C.UTF-8"}  # nothing else: no keys

        start = time.monotonic()
        with out_path.open("w") as out, err_path.open("w") as err:
            p = subprocess.Popen(cmd, cwd=workdir, env=env, stdout=out, stderr=err,
                                 stdin=subprocess.DEVNULL, start_new_session=True,
                                 preexec_fn=_limit_memory(memory_mb))
            proc = psutil.Process(p.pid)
            peak, stopped = 0.0, None
            while p.poll() is None:
                peak = max(peak, _rss_mb(proc))
                if time.monotonic() - start > timeout_s:
                    stopped = "timeout"
                elif peak > memory_mb:
                    stopped = "memory_limit"
                elif out_path.stat().st_size + err_path.stat().st_size > MAX_OUTPUT_BYTES:
                    stopped = "output_limit"
                if stopped:
                    _kill(p)
                    break
                time.sleep(POLL_S)
        duration = int((time.monotonic() - start) * 1000)
        common = {"stdout": _read_stdout(out_path), "duration_ms": duration,
                  "peak_memory_mb": round(peak, 1), "isolation": isolation}

        if stopped == "timeout":
            return SandboxResult("timeout", "too_heavy", message=f"stopped after {timeout_s:g} s", **common)
        if stopped == "memory_limit":
            return SandboxResult("memory_limit", "too_heavy",
                                 message=f"used more than {memory_mb} MB of memory", **common)
        if stopped == "output_limit":
            return SandboxResult("output_limit", "bug",
                                 message=f"printed more than {MAX_OUTPUT_BYTES // 1000} KB; print less", **common)

        result_path = wd / "result.json"
        if not result_path.exists():
            stderr = err_path.read_text(errors="replace")[-2000:]
            return SandboxResult("crashed", "sandbox", error_type="Crash",
                                 message=f"the process ended without a result (exit code {p.returncode})",
                                 traceback=stderr, **common)

        info = json.loads(result_path.read_text())
        if info["status"] == "ok":
            return SandboxResult("ok", None, result=info.get("result"), **common)
        if info.get("error_type") == "MemoryError":
            # Same answer on every OS: Linux enforces the memory limit itself, so
            # Python raises MemoryError; macOS ignores it and the watchdog stops
            # the process. Both are "memory_limit" (found by the first CI run, 2.4b)
            return SandboxResult("memory_limit", "too_heavy", error_type="MemoryError",
                                 message=f"used more than {memory_mb} MB of memory",
                                 line=info.get("line"), source_line=info.get("source_line"),
                                 **common)
        return SandboxResult("error", "bug", error_type=info.get("error_type"),
                             message=info.get("message"), line=info.get("line"),
                             source_line=info.get("source_line"),
                             traceback=info.get("traceback"), **common)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
