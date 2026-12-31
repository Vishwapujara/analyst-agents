"""The MCP servers as Lambdas (5.1) and the calls to them (5.3)."""

import base64
import io
import json

import boto3
import pytest
from moto import mock_aws

from mcp_servers import remote
from mcp_servers.catalog import search as catalog
from mcp_servers.storage import store
from services.mcp_http import handler as mcp_http

TRACE = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"


def url_event(body: dict, headers: dict | None = None) -> dict:
    """What a Lambda function URL sends (payload format 2.0)."""
    return {"version": "2.0", "rawPath": "/mcp", "rawQueryString": "", "routeKey": "$default",
            "headers": {"content-type": "application/json", "accept": "application/json, text/event-stream",
                        "host": "abc.lambda-url.us-east-1.on.aws", "mcp-protocol-version": "2025-06-18",
                        **(headers or {})},
            "requestContext": {"http": {"method": "POST", "path": "/mcp", "protocol": "HTTP/1.1",
                                        "sourceIp": "10.0.0.1", "userAgent": "test"},
                               "accountId": "123", "apiId": "abc", "domainName": "abc.lambda-url.us-east-1.on.aws",
                               "requestId": "r", "stage": "$default", "timeEpoch": 0},
            "body": json.dumps(body), "isBase64Encoded": False}


def call(name: str, arguments: dict) -> dict:
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}


@pytest.fixture
def server(monkeypatch):
    def use(name):
        monkeypatch.setenv("MCP_SERVER", name)
        mcp_http._loaded.cache_clear()
        return lambda body, headers=None: mcp_http.handler(url_event(body, headers), None)
    yield use
    mcp_http._loaded.cache_clear()


def test_the_catalog_answers_one_stateless_call_and_logs_the_callers_trace(server, capsys):
    out = server("catalog")(call("search_catalog", {"query": "customer spend", "limit": 2}),
                            {"traceparent": TRACE, "x-run-id": "r1"})
    assert out["statusCode"] == 200
    hits = json.loads(out["body"])["result"]["structuredContent"]["hits"]
    assert hits[0]["name"] == "customer_spend"
    logged = [json.loads(line) for line in capsys.readouterr().out.splitlines() if "mcp_request" in line]
    assert logged[0]["trace_id"] == TRACE.split("-")[1] and logged[0]["run_id"] == "r1"


def test_a_warm_container_answers_more_than_one_request(server):
    # found in dev: the second call in a container failed (502), the session
    # manager can only start once and Mangum starts the app on every call
    call_server = server("catalog")
    for _ in range(3):
        assert call_server(call("search_catalog", {"query": "revenue", "limit": 1}))["statusCode"] == 200


def test_a_tool_error_reaches_the_caller(server):
    out = server("catalog")(call("describe_table", {"name": "nope"}))
    result = json.loads(out["body"])["result"]
    assert result["isError"] and "tables:" in result["content"][0]["text"]


@mock_aws
def test_storage_saves_text_and_charts_to_s3(server, monkeypatch):
    monkeypatch.setenv("REPORTS_BUCKET", "reports")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket="reports")
    png = b"\x89PNG fake"
    out = server("storage")(call("save_report_files", {"run_id": "r1", "text_files": {"report.md": "# Hi"},
                                                       "base64_files": {"chart.png": base64.b64encode(png).decode()}}))
    saved = json.loads(out["body"])["result"]["structuredContent"]
    assert saved == {"run_id": "r1", "files": ["chart.png", "report.md"], "location": "s3://reports/reports/r1/"}
    assert s3.get_object(Bucket="reports", Key="reports/r1/chart.png")["Body"].read() == png
    assert store.read_report("r1") == "# Hi" and store.list_reports() == ["r1"]


@mock_aws
def test_storage_still_refuses_paths_outside_the_run(server, monkeypatch):
    monkeypatch.setenv("REPORTS_BUCKET", "reports")
    out = server("storage")(call("save_report_files", {"run_id": "../x", "text_files": {"report.md": "x"}}))
    assert json.loads(out["body"])["result"]["isError"]


def test_the_client_signs_sends_the_trace_and_reads_the_result(monkeypatch):
    sent = {}

    def urlopen(req, timeout):
        sent.update(url=req.full_url, headers={k.lower(): v for k, v in req.header_items()},
                    body=json.loads(req.data))
        reply = {"jsonrpc": "2.0", "id": 1, "result": {"content": [], "structuredContent": {"hits": []}}}
        return io.BytesIO(json.dumps(reply).encode())
    monkeypatch.setattr(remote.urllib.request, "urlopen", urlopen)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setattr(remote.tracing, "carrier", lambda: {"traceparent": TRACE})
    assert remote.call_tool("https://abc.lambda-url.us-east-1.on.aws/", "search_catalog", {"query": "x"}, "r1") == {"hits": []}
    assert sent["url"] == "https://abc.lambda-url.us-east-1.on.aws/mcp"
    assert sent["headers"]["authorization"].startswith("AWS4-HMAC-SHA256") and "/lambda/aws4_request" in sent["headers"]["authorization"]
    assert sent["headers"]["traceparent"] == TRACE and sent["headers"]["x-run-id"] == "r1"
    assert sent["body"]["method"] == "tools/call"


def test_the_retriever_uses_the_cloud_catalog_only_when_told(monkeypatch):
    from agents.retriever import retriever
    calls = []
    monkeypatch.setattr(remote, "call_tool", lambda url, name, args, run_id=None: calls.append((name, args))
                        or {"hits": [{"kind": "table", "name": "orders", "table": "orders", "score": 1.0, "text": "t"}]})
    monkeypatch.delenv("CATALOG_URL", raising=False)
    local = retriever.search("orders in 2010", kinds=("table",), limit=1)
    assert calls == [] and local and isinstance(local[0], catalog.Hit)
    monkeypatch.setenv("CATALOG_URL", "https://abc.lambda-url.us-east-1.on.aws/")
    hits = retriever.search("orders in 2010", kinds=("table",), limit=1)
    assert hits == [catalog.Hit("table", "orders", "orders", 1.0, "t")]
    assert calls == [("search_catalog", {"query": "orders in 2010", "kinds": ["table"], "limit": 1})]
