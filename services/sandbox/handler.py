"""The sandbox function (Phase 5, step 5.2): runs the Analyst's code, and nothing else.

It lives in a private network with no internet (infra/modules/network): the only
way out is the S3 endpoint, which allows reading the data bucket and nothing
more. Its role can only read the data. It holds no keys: the model keys stay in
the orchestrator, which calls this function with Lambda's IAM-signed Invoke API.

    event    {"code": "...", "timeout_s": 30, "memory_mb": 1024, "run_id": "..."}
    returns  the SandboxResult as a dict, plus "cold" (first call in this container)
             and "init_ms" (this container's set-up time), for the cold-start
             measurements (5.5)

Inside, the code still runs as a separate process with the time and memory
limits (mcp_servers/sandbox/runner.py): the Lambda is the outer wall, the
process limits the inner one.
"""

import json
import time
from pathlib import Path

from services.common import clients, env

_STARTED = time.monotonic()
_state = {"cold": True, "data_ms": None}


def load_data() -> None:
    """The tables, once per container, from the data bucket (through the S3 endpoint)."""
    target = Path(env("ANALYST_DATA_DIR"))
    prefix = f"{env('DATA_VERSION')}/parquet/"
    target.mkdir(parents=True, exist_ok=True)
    s3 = clients()["s3"]
    for obj in s3.list_objects_v2(Bucket=env("DATA_BUCKET"), Prefix=prefix).get("Contents", []):
        path = target / obj["Key"].removeprefix(prefix)
        if not path.exists() or path.stat().st_size != obj["Size"]:
            s3.download_file(env("DATA_BUCKET"), obj["Key"], str(path))


def handler(event, context=None) -> dict:
    cold = _state["cold"]
    if cold:
        t = time.monotonic()
        load_data()
        _state["data_ms"] = int((time.monotonic() - t) * 1000)
    _state["cold"] = False
    from mcp_servers.sandbox import runner
    code = event.get("code") or ""
    r = runner.run(code, timeout_s=min(float(event.get("timeout_s", runner.TIMEOUT_S)), 60),
                   memory_mb=min(int(event.get("memory_mb", runner.MEMORY_MB)), 1024))
    out = r.to_dict() | {"isolation": "lambda+vpc+" + r.isolation, "cold": cold,
                         "data_ms": _state["data_ms"] if cold else 0,
                         "container_age_s": round(time.monotonic() - _STARTED, 1)}
    trace = (event.get("trace") or {}).get("traceparent", "")       # 00-<trace id>-<span id>-<flags>
    print(json.dumps({"run_id": event.get("run_id"), "event": "sandbox_run", "status": r.status,
                      "trace_id": trace.split("-")[1] if trace.count("-") == 3 else None,
                      "duration_ms": r.duration_ms, "cold": cold, "data_ms": out["data_ms"]}))
    return out
