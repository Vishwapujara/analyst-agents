"""The accuracy gate (Phase 7, step 7.4): may this release go further?

    uv run python infra/scripts/gate.py dev [--min 0.8]

Runs the deployed evaluator (the same function as the nightly evaluation, 6.6)
right now: the 5 smoke questions through the cloud path, judged against the gold
answers. Below --min, the exit code is 1 and CI stops: the release doesn't reach
prod. Prompts, prompt modules and rules are part of the image, so a change to any
of them goes through this gate like a code change does.

The model keys never leave AWS: the evaluator reads them from SSM, CI only gets
the score.
"""

import argparse
import json
import sys

import boto3
from botocore.config import Config


def gate(env: str, minimum: float, lam=None) -> int:
    lam = lam or boto3.client("lambda", config=Config(read_timeout=900, retries={"max_attempts": 1}))
    r = lam.invoke(FunctionName=f"analyst-agents-{env}-evaluator", Payload=b"{}")
    out = json.loads(r["Payload"].read() or b"{}")
    if r.get("FunctionError"):
        print(f"gate: the evaluator failed: {json.dumps(out)[:400]}")
        return 1
    for row in out["rows"]:
        print(f"gate: {row['id']:4s} {'ok ' if row['correct'] else 'BAD'} {row['seconds']:5.1f}s  {row['detail']}")
    ok = out["accuracy"] >= minimum
    print(f"gate: accuracy {out['accuracy']:.2f} ({out['correct']}/{out['total']}), "
          f"minimum {minimum:.2f}: {'PASS' if ok else 'BLOCKED'} (release {out['release']})")
    return 0 if ok else 1


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("env")
    p.add_argument("--min", type=float, default=0.8)
    a = p.parse_args()
    sys.exit(gate(a.env, a.min))
