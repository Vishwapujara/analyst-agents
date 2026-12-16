"""The sandbox as an MCP server (step 2.1): tools any agent or framework can call.

Run it: uv run python -m mcp_servers.sandbox.server   (speaks MCP over stdio)
"""

from mcp.server.mcpserver import MCPServer

from mcp_servers.sandbox import runner

server = MCPServer(
    "sandbox",
    instructions="Runs Python (pandas) analysis code on the Online Retail II tables, with limits.",
)


@server.tool(structured_output=True)  # typed data with a schema, not just JSON text
def run_python(code: str) -> runner.SandboxResult:
    """Run pandas analysis code and return its output or its error.

    Available in the code: pd (pandas), np (numpy), load_table(name) -> DataFrame,
    TABLES (table names). Set a variable named `result` to return a table or a
    number as data; anything printed is returned as stdout.

    Limits: 30 s, 1 GB of memory, no network, no files outside a temporary folder.
    The returned `kind` says what to do on failure: "bug" = fix the code;
    "too_heavy" = use a lighter approach (e.g. aggregate first, load fewer columns).
    """
    return runner.run(code)


@server.tool()
def list_tables() -> list[str]:
    """The tables load_table() can load."""
    return sorted(p.stem for p in runner.DATA_DIR.glob("*.parquet")
                  if not p.stem.startswith("online_retail_raw"))


if __name__ == "__main__":
    server.run("stdio")
