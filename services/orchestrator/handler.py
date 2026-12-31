"""The orchestrator function (steps 4.3, 4.6-4.9): takes one run from the queue
and runs the Phase 2 pipeline on it, safely.

For each message (batch size 1):
  1. read it tolerantly (4.10b); an unreadable message is a poison message: it is
     made visible again quickly and raised, so after 3 receives it lands in the
     dead-letter queue, kept for inspection (4.1)
  2. claim the run (services/runs.py): only one worker at a time; a finished run
     or one another worker holds is skipped, so a duplicate message does nothing
  3. heartbeat: a thread renews the lease every 60 s while the pipeline runs
  4. run the pipeline, resuming from the run's checkpoint if an earlier attempt
     saved one (4.6c); every status line and checkpoint is a fenced write
  5. finish: report to S3, the run marked done | cant_answer | failed, the answer
     cached (4.9)
Errors (4.6b):
  - temporary (the model provider throttling or timing out after its own
    retries; AWS throttling): the run is released to "queued", the message comes
    back after a backoff with jitter, and is retried; the 3rd attempt fails the run
  - permanent (a bug, bad data, a config error): the run fails with the reason, the
    message is deleted (retrying would fail the same way)
  - a crash (timeout, out of memory): nothing here runs; the lease expires and
    the sweeper requeues the run
Lost lease: another worker took over (this one was too slow); stop quietly.

Order on success (design 0.5): report written -> run marked done -> message
deleted (by Lambda, when this returns). Never the other way round.
"""

import json
import os
import random
import threading
import time
import traceback
from pathlib import Path

from observability import tracing
from services import common, runs
from services.common import SCHEMA_VERSION, cache_key, clients, env, now, release

KEY_PROVIDERS = {"groq": "GROQ_API_KEY", "openrouter": "OPENROUTER_API_KEY"}
POISON_RETRY_S = 10           # an unreadable message: back quickly, so it reaches the DLQ in seconds


class PoisonMessage(Exception):
    """A message no worker can ever process."""


class TemporaryFailure(Exception):
    """Released for a retry: raised so Lambda leaves the message in the queue."""


def load_keys() -> list[str]:
    """Read each provider's key from SSM into this process's environment."""
    loaded = []
    for provider, var in KEY_PROVIDERS.items():
        if os.environ.get(var):
            loaded.append(provider)
            continue
        try:
            value = clients()["ssm"].get_parameter(
                Name=f"/analyst-agents/{env('ENV')}/{provider}-api-key", WithDecryption=True)["Parameter"]["Value"]
        except Exception:
            continue                 # a provider without a key just can't be used
        if not value.startswith("placeholder"):
            os.environ[var] = value
            loaded.append(provider)
    return loaded


def load_data() -> Path:
    """Download the tables once per container: s3://<data bucket>/<version>/parquet/ -> /tmp."""
    target = Path(env("ANALYST_DATA_DIR"))
    prefix = f"{env('DATA_VERSION')}/parquet/"
    s3 = clients()["s3"]
    target.mkdir(parents=True, exist_ok=True)
    listing = s3.list_objects_v2(Bucket=env("DATA_BUCKET"), Prefix=prefix).get("Contents", [])
    if not listing:
        raise RuntimeError(f"no tables under s3://{env('DATA_BUCKET')}/{prefix} (run infra/scripts/upload_data.sh)")
    for obj in listing:
        path = target / obj["Key"].removeprefix(prefix)
        if not path.exists() or path.stat().st_size != obj["Size"]:
            s3.download_file(env("DATA_BUCKET"), obj["Key"], str(path))
    return target


def save_to_s3(run_id: str, files: dict):
    """The pipeline's `save`: the report files go to reports/<run_id>/ in the reports bucket,
    through the storage MCP server when STORAGE_URL is set (Phase 5), else directly."""
    if url := os.environ.get("STORAGE_URL"):
        import base64
        from mcp_servers.remote import call_tool
        from mcp_servers.storage.store import Saved
        text = {n: d for n, d in files.items() if isinstance(d, str)}
        binary = {n: base64.b64encode(d).decode() for n, d in files.items() if isinstance(d, bytes)}
        out = call_tool(url, "save_report_files", {"run_id": run_id, "text_files": text,
                                                   "base64_files": binary}, run_id=run_id)
        return Saved(**out)
    from mcp_servers.storage import store
    return store.save_report(run_id, files)


def read_message(body: str) -> dict:
    """Tolerant reader (4.10b): unknown fields are ignored, a missing schema_version
    means 1; only run_id and question are required."""
    try:
        msg = json.loads(body)
    except ValueError:
        raise PoisonMessage("not JSON") from None
    if not isinstance(msg, dict) or not msg.get("run_id") or not msg.get("question"):
        raise PoisonMessage("no run_id or question")
    return {"schema_version": msg.get("schema_version", 1), "run_id": str(msg["run_id"]),
            "question": str(msg["question"]), "chaos": msg.get("chaos")}


def remote_run_code(code: str, run_id: str | None = None):
    """Run the Analyst's code in the sandbox function (Phase 5): its own Lambda, in a
    network with no internet, holding no keys. Same contract as runner.run."""
    from mcp_servers.sandbox.runner import SandboxResult
    r = common.clients()["lambda"].invoke(FunctionName=common.env("SANDBOX_FUNCTION"),
                                          Payload=json.dumps({"code": code, "run_id": run_id,
                                                              "trace": tracing.carrier()}).encode())
    body = json.loads(r["Payload"].read() or b"{}")
    if r.get("FunctionError"):
        # the sandbox function itself failed (out of memory, timed out): the code was too heavy or broke it
        return SandboxResult("crashed", "sandbox", "", error_type=body.get("errorType", "FunctionError"),
                             message=str(body.get("errorMessage", ""))[:500], isolation="lambda+vpc")
    known = set(SandboxResult.__dataclass_fields__)
    return SandboxResult(**{k: v for k, v in body.items() if k in known})


def is_temporary(e: BaseException) -> bool:
    from agents.model_layer.client import ModelError
    if isinstance(e, ModelError):
        return e.retryable           # 429 / 5xx / timeouts, still failing after the model layer's retries
    import urllib.error
    if isinstance(e, urllib.error.HTTPError):
        return e.code == 429 or e.code >= 500     # our MCP servers (Phase 5): busy or broken right now
    if isinstance(e, (urllib.error.URLError, TimeoutError)):
        return True
    code = getattr(e, "response", {}).get("Error", {}).get("Code", "")
    return code in {"ThrottlingException", "ProvisionedThroughputExceededException",
                    "RequestLimitExceeded", "ServiceUnavailable", "InternalServerError",
                    "TooManyRequestsException"}   # the sandbox function at its concurrency limit


def chaos(msg: dict, attempt: int, point: str) -> None:
    """Test hooks for the break-it tests (4.11), dev only (CHAOS_ENABLED=1).
    'crash_after:<checkpoint>' crashes the first attempt right after that checkpoint;
    'crash_always' crashes every attempt as soon as it starts.
    The hook is read from the message or the run record: a requeued message (from
    the sweeper) does not carry it, and the record is what every attempt sees."""
    if os.environ.get("CHAOS_ENABLED") != "1" or not msg.get("chaos"):
        return
    want = msg["chaos"]
    if want == "crash_always" and point == "start" or want == f"crash_after:{point}" and attempt == 1:
        print(json.dumps({"run_id": msg["run_id"], "event": "chaos_crash", "point": point, "attempt": attempt}))
        os._exit(1)                  # a hard crash: no except, no finally, like a timeout or OOM


class Heartbeat:
    """Renews the lease every HEARTBEAT_S in a background thread."""

    def __init__(self, run_id: str, attempt: int):
        self.run_id, self.attempt = run_id, attempt
        self.lost = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._beat, daemon=True)

    def _beat(self):
        while not self._stop.wait(runs.HEARTBEAT_S):
            try:
                runs.renew(self.run_id, self.attempt)
            except runs.LostLease:
                self.lost = True
                return
            except Exception as e:   # a failed renewal: the next one may work; log it
                print(json.dumps({"run_id": self.run_id, "event": "heartbeat_error", "error": repr(e)}))

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()


def models_used(profile: str) -> dict:
    from agents.model_layer.config import resolve
    out = {}
    for agent in ("planner", "analyst", "reviewer", "writer"):
        try:
            s = resolve(agent, profile)
            out[agent] = f"{s.provider}/{s.model}"
        except Exception:
            pass
    return out


def process(msg: dict, receipt=None) -> str:
    run_id, question = msg["run_id"], msg["question"]
    log = lambda event, **kw: print(json.dumps({"run_id": run_id, "event": event, **kw}))  # noqa: E731
    try:
        attempt, item = runs.claim(run_id)
    except runs.NotClaimed as e:
        log("skipped", why=e.why)    # a duplicate, a run another worker holds, or no attempts left
        return f"skipped:{e.why}"
    started = time.time()
    log("claimed", attempt=attempt, resume=(item.get("checkpoint") or {}).get("name"))
    msg = msg | {"chaos": msg.get("chaos") or item.get("chaos")}
    chaos(msg, attempt, "start")
    profile = os.environ.get("MODEL_PROFILE", "cloud")

    with Heartbeat(run_id, attempt) as hb:
        def fenced(**fields):
            if hb.lost:
                raise runs.LostLease(run_id)
            runs.write(run_id, attempt, **fields)

        def keep(name: str, data: dict):
            fenced(checkpoint={"name": name, "data": data})
            chaos(msg, attempt, name)

        try:
            keys = load_keys()
            load_data()
            from agents.pipeline import answer
            remote = {"run_code": lambda code: remote_run_code(code, run_id)} if os.environ.get("SANDBOX_FUNCTION") else {}
            a = answer(question, profile=profile, run_id=run_id, save=save_to_s3, **remote,
                       checkpoint=common.from_dynamo(item.get("checkpoint")) if item.get("checkpoint") else None,
                       on_checkpoint=keep,
                       on_status=lambda u: fenced(stage=u.stage, message=u.message))
        except runs.LostLease:
            log("lost_lease", attempt=attempt)
            return "lost_lease"
        except Exception as e:
            if is_temporary(e):
                retry = runs.release(run_id, attempt, f"{type(e).__name__}: {e}"[:300])
                log("temporary_error", attempt=attempt, error=repr(e)[:300], retry=retry)
                if retry and receipt:
                    # back in the queue after a backoff with jitter (4.6), not the full 15 min
                    delay = min(900, 60 * 2 ** (attempt - 1))
                    receipt(int(delay / 2 + random.uniform(0, delay / 2)))
                    raise TemporaryFailure(run_id) from e
                return "failed" if not retry else "released"
            log("permanent_error", attempt=attempt, error=repr(e), trace=traceback.format_exc()[-2000:])
            runs.finish(run_id, attempt, "failed", reason=f"internal error: {type(e).__name__}: {e}"[:500])
            return "failed"

        from agents.model_layer.calls import call_log
        calls = call_log.for_run(run_id)
        fields = {"used": a.used, "keys": keys, "release": release(), "models": models_used(profile),
                  # retries inside the model layer (429s, timeouts), with backoff and jitter (4.6, 4.11d)
                  "model_retries": sum(max(0, c.attempts - 1) for c in calls)}
        if a.reason:
            fields["reason"] = a.reason
        if a.resumed_from:
            fields["resumed_from"] = a.resumed_from
        if getattr(a, "trace_id", None):
            fields["trace_id"] = a.trace_id      # also in the sandbox's and MCP servers' logs (5.3)
            # where the time went (6.3): from this run's own spans, plus its wait in the queue
            queued_ms = max(0.0, (started - float(item.get("created_at") or started)) * 1000)
            fields["breakdown"] = tracing.breakdown(tracing.collector.pop(a.trace_id), queued_ms)
        if a.report:
            fields.update(common.answer_fields(a.report.sentence))
        if a.saved:
            fields["report_key"] = f"reports/{run_id}/report.md"
            fields["report_files"] = a.saved.files
        try:
            runs.finish(run_id, attempt, a.status, **fields)
        except runs.LostLease:
            log("lost_lease", attempt=attempt, at="finish")
            return "lost_lease"
        if a.status == "done" and a.saved:
            cache_answer(run_id, question, fields)
        log("finished", status=a.status, attempt=attempt, used=a.used, resumed_from=a.resumed_from,
            model_retries=fields["model_retries"], trace_id=fields.get("trace_id"),
            breakdown=fields.get("breakdown"))      # one line per run: the metrics come from it (6.4)
        tracing.flush()                              # Lambda freezes after returning: send the spans now
        return a.status


def cache_answer(run_id: str, question: str, fields: dict) -> None:
    """Remember a done answer for 7 days (4.9). DynamoDB's TTL deletes it afterwards."""
    item = {**cache_key(question), "run_id": run_id, "question": question, "created_at": now(),
            "expires_at": now() + common.CACHE_DAYS * 86400, "release": release(),
            "data_version": os.environ.get("DATA_VERSION", "v1"),
            **{k: fields[k] for k in ("answer", "sentence", "report_key", "report_files") if k in fields}}
    common.table().put_item(Item=common.to_dynamo(item))


def handler(event, context=None) -> dict:
    tracing.setup_cloud()
    for record in event.get("Records", []):           # batch size 1: one run per invocation
        def make_visible_in(seconds: int, handle=record.get("receiptHandle")):  # noqa: B008 (binds this message)
            if handle:
                clients()["sqs"].change_message_visibility(QueueUrl=env("QUEUE_URL"), ReceiptHandle=handle,
                                                           VisibilityTimeout=seconds)
        try:
            msg = read_message(record["body"])
        except PoisonMessage as e:
            print(json.dumps({"event": "poison_message", "why": str(e), "body": record["body"][:200],
                              "receives": record.get("attributes", {}).get("ApproximateReceiveCount")}))
            make_visible_in(POISON_RETRY_S)
            raise
        if msg["schema_version"] > SCHEMA_VERSION:
            print(json.dumps({"run_id": msg["run_id"], "event": "newer_message",
                              "schema_version": msg["schema_version"]}))   # read what we know, carry on
        process(msg, receipt=make_visible_in)
    return {}
