"""Catalog search as an MCP server (step 2.4): tools any agent or framework can call.

Run it: uv run python -m mcp_servers.catalog.server   (speaks MCP over stdio)

Our own Retriever calls mcp_servers.catalog.search directly (same process, no
model, nothing to gain from a network hop). The server exists so the catalog
is behind the same standard interface as the sandbox: a model-based agent,
a framework or Claude Desktop can search the data dictionary without our code.
"""

from dataclasses import dataclass

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from data import dictionary
from mcp_servers.catalog import search as catalog

server = MCPServer(
    "catalog",
    instructions="Searches the data dictionary of the Online Retail II dataset: "
                 "tables, columns, data rules and approved definitions.",
)


@dataclass
class SearchResult:
    hits: list[catalog.Hit]


@dataclass
class TableInfo:
    name: str
    grain: str
    description: str
    columns: dict[str, dict]


@server.tool(structured_output=True)
def search_catalog(query: str, kinds: list[str] | None = None, limit: int = 5) -> SearchResult:
    """Find the tables, columns, data rules and definitions that match a query.

    query: plain words, e.g. "customer spend" or "returns by month".
    kinds: limit to some of: table, column, rule, definition (default: all).
    Results are best first, with a BM25 score; no result means no document
    shares a word with the query (the data may not have it).
    """
    return SearchResult(catalog.search(query, kinds=tuple(kinds) if kinds else None,
                                       limit=max(1, min(limit, 20))))


@server.tool(structured_output=True)
def describe_table(name: str) -> TableInfo:
    """A table's grain, description and every column with its type and meaning."""
    tables = dictionary.tables()
    if name not in tables:
        # ToolError: its message reaches the caller. Any other exception is
        # hidden behind "Error executing tool", and the caller never learns
        # the real table names (found by a test in 2.4)
        raise ToolError(f"no table {name!r}; tables: {', '.join(tables)}")
    t = tables[name]
    return TableInfo(name, t["grain"], " ".join(str(t.get("description", t.get("use_for", ""))).split()),
                     t["columns"])


if __name__ == "__main__":
    server.run("stdio")
