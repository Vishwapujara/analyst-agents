"""The orchestrator's canary release (7.6): check, shift, watch, promote or roll back."""

import importlib.util
import io
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location("canary", Path(__file__).parents[1] / "infra/scripts/canary.py")
canary = importlib.util.module_from_spec(spec)
spec.loader.exec_module(canary)


class Lam:
    def __init__(self, live="3", published=("1", "2", "3", "4"), raises=False):
        self.live, self.published, self.raises, self.routing = live, published, raises, {}
        self.updates = []

    def get_alias(self, FunctionName, Name):
        return {"FunctionVersion": self.live}

    def get_paginator(self, name):
        published = self.published
        return type("P", (), {"paginate": lambda self, FunctionName: [
            {"Versions": [{"Version": "$LATEST"}] + [{"Version": v} for v in published]}]})()

    def update_alias(self, FunctionName, Name, FunctionVersion, RoutingConfig):
        self.live, self.routing = FunctionVersion, RoutingConfig["AdditionalVersionWeights"]
        self.updates.append((FunctionVersion, dict(self.routing)))

    def invoke(self, FunctionName, Qualifier, Payload):
        self.invoked = (Qualifier, json.loads(Payload))
        if self.raises:
            return {"FunctionError": "Unhandled", "Payload": io.BytesIO(b'{"errorMessage": "boom"}')}
        return {"Payload": io.BytesIO(b"{}")}


class Table:
    def __init__(self, status="done"):
        self.status, self.items = status, {}

    def put_item(self, Item):
        self.items[Item["pk"]] = Item

    def get_item(self, Key, ConsistentRead):
        return {"Item": {**self.items[Key["pk"]], "status": self.status}}


class CW:
    def __init__(self, states):
        self.states = list(states)

    def describe_alarms(self, AlarmNames):
        return {"MetricAlarms": [{"StateValue": self.states.pop(0) if self.states else "OK"}]}


def run(lam, table, cw, wait=60):
    return canary.release("dev", wait, 0.1, lam=lam, cw=cw, ddb=table, sleep=lambda s: None)


def test_a_healthy_version_is_checked_shifted_then_promoted():
    lam = Lam()
    assert run(lam, Table(), CW(["OK"] * 4)) == 0
    assert lam.invoked[0] == "4"                                   # the check ran on the NEW version
    assert lam.updates == [("3", {"4": 0.1}), ("4", {})]           # 10% first, then all
    assert lam.live == "4" and lam.routing == {}


def test_a_version_that_breaks_the_check_never_gets_traffic():
    lam = Lam(raises=True)
    assert run(lam, Table(), CW([])) == 1
    assert lam.updates == [] and lam.live == "3"


def test_a_check_run_that_fails_stops_the_release_too():
    lam = Lam()
    assert run(lam, Table(status="failed"), CW([])) == 1
    assert lam.updates == []


def test_the_alarm_during_the_canary_rolls_back():
    lam = Lam()
    assert run(lam, Table(), CW(["OK", "ALARM"])) == 1
    assert lam.updates == [("3", {"4": 0.1}), ("3", {})]           # back to the old version alone
    assert lam.live == "3" and lam.routing == {}


def test_nothing_to_release():
    lam = Lam(live="4")
    assert run(lam, Table(), CW([])) == 0 and lam.updates == []


gate_spec = importlib.util.spec_from_file_location("gate", Path(__file__).parents[1] / "infra/scripts/gate.py")
gate = importlib.util.module_from_spec(gate_spec)
gate_spec.loader.exec_module(gate)


class EvalLam:
    def __init__(self, out=None, error=False):
        self.out, self.error = out, error

    def invoke(self, FunctionName, Payload):
        r = {"Payload": io.BytesIO(json.dumps(self.out or {"errorMessage": "x"}).encode())}
        return r | ({"FunctionError": "Unhandled"} if self.error else {})


def evaluation(correct):
    rows = [{"id": f"q{i}", "correct": i < correct, "seconds": 1.0, "detail": "d"} for i in range(5)]
    return {"rows": rows, "accuracy": correct / 5, "correct": correct, "total": 5, "release": "abc"}


def test_the_gate_passes_at_the_minimum_and_blocks_below_it():
    assert gate.gate("dev", 0.8, lam=EvalLam(evaluation(4))) == 0
    assert gate.gate("dev", 0.8, lam=EvalLam(evaluation(3))) == 1


def test_a_broken_evaluator_blocks_too():
    assert gate.gate("dev", 0.8, lam=EvalLam(error=True)) == 1
