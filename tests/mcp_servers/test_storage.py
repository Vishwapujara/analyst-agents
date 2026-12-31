"""Step 2.7: report storage. Each run writes only under its own folder."""

import asyncio

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_servers.storage import server, store


def test_save_read_and_list(tmp_path):
    saved = store.save_report("run-1", {"report.md": "# Hi", "chart.png": b"\x89PNG"}, root=tmp_path)
    assert saved.files == ["chart.png", "report.md"] and saved.location == str(tmp_path / "run-1")
    assert store.read_report("run-1", root=tmp_path) == "# Hi"
    assert store.read_report("run-1", "chart.png", root=tmp_path) == b"\x89PNG"
    assert store.list_reports(root=tmp_path) == ["run-1"]


def test_saving_the_same_run_again_replaces_its_report(tmp_path):
    store.save_report("run-1", {"report.md": "old"}, root=tmp_path)
    store.save_report("run-1", {"report.md": "new"}, root=tmp_path)
    assert store.read_report("run-1", root=tmp_path) == "new"


@pytest.mark.parametrize("run_id", ["../escape", "a/b", "..", "", ".hidden", "run 1", "/etc", "a\\b"])
def test_a_run_id_cannot_reach_outside_the_reports_folder(tmp_path, run_id):
    with pytest.raises(store.StorageError):
        store.save_report(run_id, {"report.md": "x"}, root=tmp_path / "reports")
    assert not (tmp_path / "escape").exists()


@pytest.mark.parametrize("name", ["../x.md", "report.exe", ".env", "a/b.md", "report"])
def test_file_names_are_plain_and_checked_before_anything_is_written(tmp_path, name):
    with pytest.raises(store.StorageError):
        store.save_report("run-1", {"report.md": "ok", name: "x"}, root=tmp_path)
    assert not (tmp_path / "run-1").exists()                 # nothing half-written


def test_reading_a_missing_report_says_so(tmp_path):
    with pytest.raises(store.StorageError, match="no report.md"):
        store.read_report("run-9", root=tmp_path)


def test_the_mcp_tool_passes_the_reason_to_the_caller():
    with pytest.raises(ToolError, match="bad run id"):
        server.save_report("../escape", "# x")


def test_the_server_lists_its_tools():
    tools = asyncio.run(server.server.list_tools())
    assert {t.name for t in tools} == {"save_report", "save_report_files", "read_report", "list_reports"}
