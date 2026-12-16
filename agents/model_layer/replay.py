"""Record real model responses once, replay them in tests forever (step 2.0).

    with recordings("tests/fixtures/llm", mode="record"):   # real call, saved
        complete("analyst", messages)
    with recordings("tests/fixtures/llm"):                  # replay: no network
        complete("analyst", messages)

A recording is keyed by the request body (model, messages, tools, settings),
so the same request always gets the same saved response: tests are fast,
free and repeatable. Only the body is saved, never headers, so API keys
are never written to disk.
"""

import hashlib
import json
from contextlib import contextmanager
from pathlib import Path

import httpx2

from agents.model_layer import client


class MissingRecording(Exception):
    fatal = True  # the model layer must not retry this


def request_key(request: httpx2.Request) -> str:
    body = json.loads(request.content or b"{}")
    canonical = json.dumps({"path": request.url.path, "body": body}, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


class RecordingTransport(httpx2.BaseTransport):
    def __init__(self, directory: Path, mode: str):
        if mode not in ("replay", "record"):
            raise ValueError("mode must be 'replay' or 'record'")
        self.directory, self.mode = Path(directory), mode
        self.real = httpx2.HTTPTransport() if mode == "record" else None

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        key = request_key(request)
        path = self.directory / f"{key}.json"
        if self.mode == "replay":
            if not path.exists():
                raise MissingRecording(
                    f"no recording {path.name} for this request. Record it once with "
                    f"recordings(..., mode='record') and a real provider.")
            saved = json.loads(path.read_text())
            return httpx2.Response(saved["status"], json=saved["response"])

        response = self.real.handle_request(request)
        response.read()
        if response.status_code >= 400:
            # Don't save failures as recordings: return them so the caller sees the error.
            return httpx2.Response(response.status_code, content=response.content,
                                   headers={"content-type": "application/json"})
        self.directory.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "request": json.loads(request.content or b"{}"),
            "status": response.status_code,
            "response": response.json(),
        }, indent=2) + "\n")
        return httpx2.Response(response.status_code, content=response.content,
                               headers={"content-type": "application/json"})


@contextmanager
def recordings(directory: str | Path, mode: str = "replay"):
    previous = client.TRANSPORT
    client.TRANSPORT = RecordingTransport(Path(directory), mode)
    try:
        yield
    finally:
        client.TRANSPORT = previous
