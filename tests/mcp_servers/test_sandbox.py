"""Step 2.1: the sandbox. Each test starts a real sandbox process (~0.3 s)."""

import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

from data.paths import TABLES, table_path
from mcp_servers.sandbox import runner
from mcp_servers.sandbox.runner import ROOT, run
from tests.markers import needs_data
macos_sandbox = pytest.mark.skipif(not (sys.platform == "darwin" and shutil.which("sandbox-exec")),
                                   reason="file and network isolation uses macOS sandbox-exec")
GOLD = json.loads((ROOT / "evals" / "gold_answers.json").read_text())


# --- normal use ---------------------------------------------------------------

def test_scalar_result_and_stdout():
    r = run("print('hello')\nresult = 6 * 7")
    assert (r.status, r.kind) == ("ok", None)
    assert r.result == {"type": "scalar", "value": 42}
    assert r.stdout.strip() == "hello"


def test_numpy_scalars_become_plain_numbers():
    r = run("result = np.int64(5)")
    assert r.result == {"type": "scalar", "value": 5}


def test_dataframe_result_with_dates_and_truncation():
    code = ("df = pd.DataFrame({'day': pd.date_range('2011-01-01', periods=1500), 'x': range(1500)})\n"
            "result = df")
    r = run(code)
    assert r.result["type"] == "dataframe" and r.result["shape"] == [1500, 2]
    assert r.result["columns"] == ["index", "day", "x"]
    assert len(r.result["rows"]) == 1000 and r.result["truncated"]
    assert r.result["rows"][0][1].startswith("2011-01-01")


@needs_data
def test_load_table_matches_the_gold_answers():
    """The sandbox sees the same data the gold answers were computed from."""
    r = run("result = load_table('sales_lines').revenue.sum()")
    assert r.result["value"] == pytest.approx(GOLD["q01"]["facts"]["gross_sales"], abs=0.01)


@needs_data
def test_text_columns_are_plain_strings_not_categories():
    # Found in 2.2: the model's fillna(0) / groupby().sum() broke on 'category' columns.
    r = run("s = load_table('sales_lines')\n"
            "result = sorted({str(t) for t in s.dtypes if str(t) == 'category'})")
    assert r.status == "ok", r.message
    assert r.result["value"] == []


@needs_data
def test_tables_listed_without_the_raw_file():
    r = run("result = TABLES")
    assert r.result["value"] == sorted(TABLES)


# --- the code's own mistakes -> kind "bug" ------------------------------------------

@needs_data
def test_unknown_table_is_a_bug_with_a_helpful_message():
    r = run("df = load_table('sales')")
    assert (r.status, r.kind, r.error_type) == ("error", "bug", "ValueError")
    assert "sales_lines" in r.message  # lists what exists


@needs_data
def test_wrong_column_reports_line_and_source():
    r = run("df = load_table('sales_lines')\nx = df['revnue']")
    assert (r.kind, r.error_type, r.line) == ("bug", "KeyError", 2)
    assert r.source_line == "x = df['revnue']"
    assert "<analysis>" in r.traceback


def test_syntax_error():
    r = run("result = (1 +")
    assert (r.status, r.kind, r.error_type, r.line) == ("error", "bug", "SyntaxError", 1)


def test_exit_is_reported_not_a_crash():
    r = run("import sys; sys.exit(0)")
    assert (r.status, r.error_type) == ("error", "SystemExit")


def test_hard_exit_is_a_crash():
    r = run("import os; os._exit(3)")
    assert (r.status, r.kind) == ("crashed", "sandbox")
    assert "exit code 3" in r.message


def test_inf_in_a_dataframe_is_reported_not_turned_into_a_blank():
    """pandas' to_json writes inf as null; the check must still see the division by zero (2.5)."""
    r = run("result = pd.DataFrame({'m': ['a', 'b'], 'v': [1.0, float('inf')]})")
    assert r.result["infinite"] is True and r.result["rows"][1][2] is None
    assert run("result = pd.DataFrame({'v': [1.0, 2.0]})").result["infinite"] is False


# --- too heavy -> kind "too_heavy" ------------------------------------------------------

def test_infinite_loop_is_stopped_by_the_time_limit():
    r = run("while True: pass", timeout_s=2)
    assert (r.status, r.kind) == ("timeout", "too_heavy")
    assert r.duration_ms < 4000


def test_memory_hog_is_stopped_by_the_memory_limit():
    code = "chunks = []\nwhile True:\n    chunks.append(bytearray(50 * 2**20))"
    r = run(code, memory_mb=400, timeout_s=20)
    assert (r.status, r.kind) == ("memory_limit", "too_heavy")


def test_print_flood_is_stopped_by_the_output_limit():
    r = run("while True: print('x' * 1000)", timeout_s=20)
    assert r.status == "output_limit"
    assert len(r.stdout) <= runner.MAX_STDOUT_CHARS + 100


# --- attacks: the code must not reach secrets, files or the network --------------------------

def test_no_environment_variables_leak_in(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-secret-value")
    r = run("import os; result = dict(os.environ)")
    env = r.result["value"]
    assert "OPENROUTER_API_KEY" not in env
    assert "sk-secret-value" not in json.dumps(env)


def test_working_folder_is_deleted_afterwards():
    r = run("import os; result = os.getcwd()")
    assert not Path(r.result["value"]).exists()


@macos_sandbox
def test_cannot_read_project_files():
    r = run(f"result = open({str(ROOT / 'pyproject.toml')!r}).read()")
    assert (r.status, r.error_type) == ("error", "PermissionError")


@macos_sandbox
def test_cannot_read_the_env_file(tmp_path):
    secret = ROOT / ".env.sandboxtest"
    secret.write_text("OPENROUTER_API_KEY=sk-secret")
    try:
        r = run(f"result = open({str(secret)!r}).read()")
        assert r.status == "error" and r.error_type == "PermissionError"
    finally:
        secret.unlink()


@macos_sandbox
def test_cannot_write_outside_the_working_folder():
    target = Path(tempfile.gettempdir()) / "sandbox-escape.txt"
    r = run(f"open({str(target)!r}, 'w').write('x')")
    assert r.error_type == "PermissionError"
    assert not target.exists()


@macos_sandbox
@needs_data
def test_cannot_change_the_data():
    r = run(f"open({str(table_path('sales_lines'))!r}, 'ab').write(b'x')")
    assert r.error_type == "PermissionError"


@macos_sandbox
def test_cannot_use_the_network():
    r = run("import socket; socket.create_connection(('example.com', 80), timeout=3)")
    assert r.status == "error" and r.error_type in {"gaierror", "PermissionError", "OSError"}


@macos_sandbox
def test_can_write_scratch_files_in_its_own_folder():
    r = run("open('scratch.csv', 'w').write('a,b'); result = open('scratch.csv').read()")
    assert r.result["value"] == "a,b"


# --- the MCP server --------------------------------------------------------------------------

def call_server(tool: str, args: dict | None = None):
    from mcp.client import Client
    from mcp_servers.sandbox.server import server

    async def go():
        async with Client(server) as client:
            names = [t.name for t in (await client.list_tools()).tools]
            result = await client.call_tool(tool, args or {})
            return names, result
    return asyncio.run(go())


def test_server_offers_the_tools():
    names, _ = call_server("list_tables")
    assert {"run_python", "list_tables"} <= set(names)


def test_server_runs_code():
    _, result = call_server("run_python", {"code": "result = 1 + 1"})
    assert not result.is_error
    data = result.structured_content
    assert data is not None, "the tool must return structured data, not only text"
    data = data.get("result", data) if "status" not in data else data
    assert data["status"] == "ok" and data["result"]["value"] == 2
