"""Report storage as an MCP server (step 2.7): tools any agent or framework can call.

Run it: uv run python -m mcp_servers.storage.server   (speaks MCP over stdio)

Our pipeline calls mcp_servers.storage.store directly (same process); the
server puts storage behind the same standard interface as the catalog and the
sandbox, so in Phase 4 only store.py changes (S3) and every caller stays.
"""

from dataclasses import dataclass

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from mcp_servers.storage import store

server = MCPServer("storage", instructions="Saves and reads analysis reports, one folder per run.")


@dataclass
class Reports:
    run_ids: list[str]


@server.tool(structured_output=True)
def save_report(run_id: str, report_markdown: str) -> store.Saved:
    """Save a run's report (Markdown). The run ID names its folder: letters,
    digits, '-' and '_' only. Saving the same run again replaces its report."""
    try:
        return store.save_report(run_id, {"report.md": report_markdown})
    except store.StorageError as e:
        raise ToolError(str(e)) from e      # the message reaches the caller (2.4)


@server.tool(structured_output=True)
def save_report_files(run_id: str, text_files: dict[str, str],
                      base64_files: dict[str, str] | None = None) -> store.Saved:
    """Save all of a run's files at once: Markdown/JSON/CSV as text, charts (PNG) as
    base64. File names: a plain name ending .md, .png, .json or .csv."""
    import base64
    import binascii
    try:
        files: dict[str, str | bytes] = dict(text_files)
        for name, data in (base64_files or {}).items():
            files[name] = base64.b64decode(data, validate=True)
        return store.save_report(run_id, files)
    except (store.StorageError, binascii.Error) as e:
        raise ToolError(str(e)) from e


@server.tool()
def read_report(run_id: str) -> str:
    """A saved run's report, as Markdown."""
    try:
        return store.read_report(run_id, "report.md")
    except store.StorageError as e:
        raise ToolError(str(e)) from e


@server.tool(structured_output=True)
def list_reports(limit: int = 20) -> Reports:
    """The run IDs that have a saved report, newest first."""
    return Reports(store.list_reports(limit=max(1, min(limit, 100))))


if __name__ == "__main__":
    server.run("stdio")
