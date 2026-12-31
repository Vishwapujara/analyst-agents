"""The catalog and storage MCP servers as Lambdas (Phase 5, step 5.1).

One handler, two functions: MCP_SERVER=catalog or storage picks the server.
Each speaks MCP's Streamable HTTP transport, stateless (no sessions: any
container can answer any request) and with plain JSON replies (a function URL
buffers the response anyway). Mangum turns the function URL's event into an
ASGI request for the SDK's Starlette app.

Who may call: the function URL's auth type is AWS_IAM, so Lambda itself rejects
any request that isn't signed by a role allowed to call it (the orchestrator).
That is why the SDK's DNS-rebinding check (meant for servers on localhost) is
off: the Host header here is always the function URL's.

Each request is logged with the caller's trace ID (from its `traceparent`) and
run ID, so a run's calls can be found in this function's logs (5.3).
"""

import json
import os
from functools import cache

from observability import tracing


def _server():
    name = os.environ["MCP_SERVER"]
    if name == "catalog":
        from mcp_servers.catalog.server import server
    elif name == "storage":
        from mcp_servers.storage.server import server
    else:
        raise RuntimeError(f"MCP_SERVER must be catalog or storage, not {name!r}")
    return name, server


def traced(app, name: str):
    """ASGI wrapper: continue the caller's trace and log the request."""
    from opentelemetry import propagate

    async def wrapped(scope, receive, send):
        if scope["type"] != "http":
            return await app(scope, receive, send)
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        with tracing.tracer.start_as_current_span(f"mcp {name}", context=propagate.extract(headers)) as span:
            print(json.dumps({"event": "mcp_request", "server": name, "path": scope.get("path"),
                              "run_id": headers.get("x-run-id"), "trace_id": tracing.trace_id(span)}))
            await app(scope, receive, send)
    return wrapped


@cache
def _loaded():
    tracing.setup_cloud()
    return _server()


def _handler():
    """A fresh app per request. Mangum runs the app's startup on every invocation,
    and the SDK's session manager can be started only once per instance: one app
    per container worked for the first call and failed every later one (found in
    dev: 502 on the second call). The server and its tools are built once."""
    from mangum import Mangum
    from mcp.server.transport_security import TransportSecuritySettings
    name, server = _loaded()
    app = server.streamable_http_app(stateless_http=True, json_response=True,
                                     transport_security=TransportSecuritySettings(
                                         enable_dns_rebinding_protection=False))
    return Mangum(traced(app, name), lifespan="auto")


def handler(event, context):
    try:
        return _handler()(event, context)
    finally:
        tracing.flush()          # Lambda freezes after returning: send this request's span now
