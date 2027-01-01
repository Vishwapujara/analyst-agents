"""The accuracy gate (Phase 7, step 7.4): may this release go further?

    uv run python infra/scripts/gate.py dev [--min 1.0]

Runs the deployed evaluator (the same function as the nightly evaluation, 6.6)
right now: the 5 smoke questions through the cloud path, judged against the gold
answers. Below --min, the exit code is 1 and CI stops: the release doesn't reach
prod. Prompts, prompt modules and rules are part of the image, so a change to any
of them goes through this gate like a code change does.

The model keys never leave AWS: the evaluator reads them from SSM, CI only gets
the score.

The evaluator is started asynchronously and its result is read from its log
line: a synchronous call held one connection open for 8 minutes with nothing on
it, something on the way dropped it, and the gate hung (found in 7.4's test).
"""

import argparse
import json
import sys
import time

import boto3


def wait_for_result(logs, fn: str, since_ms: int, sleep=time.sleep, tries: int = 100) -> dict | None:
    """The evaluator's eval_finished line (or None after ~16 minutes: it's dead)."""
    for _ in range(tries):
        sleep(10)
        for e in logs.filter_log_events(logGroupName=f"/aws/lambda/{fn}", filterPattern='"eval_finished"',
                                        startTime=since_ms).get("events", []):
            message = e["message"]
            return json.loads(message[message.index("{"):])
    return None


def gate(env: str, minimum: float, lam=None, logs=None, sleep=time.sleep) -> int:
    lam, logs = lam or boto3.client("lambda"), logs or boto3.client("logs")
    fn = f"analyst-agents-{env}-evaluator"
    since = int(time.time() * 1000)
    lam.invoke(FunctionName=fn, InvocationType="Event", Payload=b"{}")
    out = wait_for_result(logs, fn, since, sleep)
    if out is None:
        print("gate: no result from the evaluator (it crashed or timed out): BLOCKED")
        return 1
    for row in out["rows"]:
        print(f"gate: {row['id']:4s} {'ok ' if row['correct'] else 'BAD'} {row['seconds']:5.1f}s  {row['detail']}")
    ok = out["accuracy"] >= minimum
    errors = sum(1 for r in out["rows"] if r.get("status") == "error")
    why = "" if ok else (f": {errors} question(s) couldn't be measured (model or system errors, e.g. a rate "
                         "limit), which blocks too: an unmeasured release isn't a good one" if errors else
                         ": wrong answers")
    print(f"gate: accuracy {out['accuracy']:.2f} ({out['correct']}/{out['total']}), "
          f"minimum {minimum:.2f}: {'PASS' if ok else 'BLOCKED'} (release {out['release']}){why}")
    return 0 if ok else 1


def parse(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("env")
    # 1.0, not 0.8 (Jan 1, 2027): good code scored 5/5 in every run, and two deliberately
    # bad changes scored 4/5, which 0.8 let through. One miss now blocks: rerun if it's noise.
    p.add_argument("--min", type=float, default=1.0)
    return p.parse_args(argv)


if __name__ == "__main__":
    a = parse()
    sys.exit(gate(a.env, a.min))
