"""Calling our MCP servers in the cloud (Phase 5, steps 5.1 and 5.3).

Each server is a Lambda behind a function URL that only accepts requests signed
with AWS credentials (SigV4, auth type AWS_IAM): the caller's IAM role is its
identity, there is no shared secret to leak or rotate.

One tool call = one HTTP request: the servers are stateless (no session, no
`initialize` handshake needed; checked against the SDK), and answer in plain
JSON rather than a stream. The caller's trace context goes along as a
`traceparent` header, so the server's logs carry the run's trace ID.
"""

import json
import os
import urllib.request

from observability import tracing

PROTOCOL = "2025-06-18"
TIMEOUT_S = 30


class RemoteToolError(RuntimeError):
    """The server ran the tool and it failed (its message is the server's ToolError)."""


def _signed(url: str, body: bytes, headers: dict) -> dict:
    import boto3
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest
    session = boto3.Session()
    request = AWSRequest(method="POST", url=url, data=body, headers=headers)
    SigV4Auth(session.get_credentials().get_frozen_credentials(), "lambda",
              session.region_name or os.environ.get("AWS_REGION", "us-east-1")).add_auth(request)
    return dict(request.headers)


def call_tool(url: str, name: str, arguments: dict, run_id: str | None = None) -> dict:
    """Call one tool; returns its structured result."""
    url = url.rstrip("/") + "/mcp"
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}}).encode()
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "MCP-Protocol-Version": PROTOCOL, **tracing.carrier(),
               **({"X-Run-Id": run_id} if run_id else {})}
    req = urllib.request.Request(url, data=body, method="POST", headers=_signed(url, body, headers))
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        reply = json.loads(r.read())
    if "error" in reply:
        raise RemoteToolError(f"{name}: {reply['error'].get('message')}")
    result = reply["result"]
    if result.get("isError"):
        raise RemoteToolError(f"{name}: {' '.join(c.get('text', '') for c in result.get('content', []))}")
    if result.get("structuredContent") is not None:
        return result["structuredContent"]
    return json.loads(result["content"][0]["text"])
