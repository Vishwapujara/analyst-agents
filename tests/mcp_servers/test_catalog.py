"""Step 2.4: catalog search (BM25 over the data dictionary) and its MCP server."""

import asyncio

import pytest

from data import dictionary
from mcp_servers.catalog.search import BM25, documents, search, tokenize


# --- tokenizing ---------------------------------------------------------------------

@pytest.mark.parametrize("text, tokens", [
    ("net_revenue", ["net", "revenue"]),                  # names split on _
    ("Which customers spent the most?", ["customer", "spent", "most"]),   # plural, stopwords
    ("sales_lines.invoice_date", ["sale", "line", "invoice", "date"]),
    ("categories", ["category"]),
    ("gross", ["gross"]),                                 # 'ss' is not a plural
])
def test_tokenize(text, tokens):
    assert tokenize(text) == tokens


# --- the BM25 formula ---------------------------------------------------------------

def test_rare_word_counts_more_than_a_common_one():
    index = BM25([["customer", "retention"], ["customer", "country"], ["customer", "id"]])
    common, rare = index.scores(["customer"]), index.scores(["retention"])
    assert rare[0] > common[0] > 0


def test_repeating_a_word_has_diminishing_returns():
    index = BM25([["sale"], ["sale"] * 2, ["sale"] * 10, ["other"]])
    once, twice, ten = index.scores(["sale"])[:3]
    assert once < twice < ten < once * (1 + 1.2)   # never more than (k1 + 1) times


def test_long_documents_are_penalised():
    index = BM25([["return", "x"], ["return"] + ["filler"] * 20, ["other"]])
    short, long_, _ = index.scores(["return"])
    assert short > long_


def test_a_document_without_any_query_word_scores_zero():
    assert BM25([["a"], ["b"]]).scores(["c"]) == [0.0, 0.0]


# --- the catalog -------------------------------------------------------------------

def test_one_document_per_table_column_rule_and_definition():
    d = dictionary.load()
    want = (len(d["tables"]) + sum(len(t["columns"]) for t in d["tables"].values())
            + len(d["rules"]) + len(d["definitions"]))
    assert len(documents()) == want


@pytest.mark.parametrize("query, kinds, top", [
    ("retention", ("definition",), "retention"),
    ("customer spend", ("definition",), "customer_spend"),
    ("average order value", ("definition",), "average_order_value"),
    ("invoice type cancellation", ("column",), "orders.invoice_type"),
    ("stock write-offs", ("column",), "order_lines.quantity"),
    ("postage fees products", ("table",), "products"),
])
def test_search_finds_the_right_document_first(query, kinds, top):
    assert search(query, kinds=kinds)[0].name == top


def test_search_returns_nothing_for_words_the_catalog_never_mentions():
    assert search("weather forecast umbrella") == []


def test_search_respects_kinds_and_limit():
    hits = search("customer", kinds=("column",), limit=3)
    assert len(hits) == 3 and {h.kind for h in hits} == {"column"}
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)


def test_unknown_kind_is_an_error():
    with pytest.raises(ValueError, match="unknown kinds"):
        search("x", kinds=("tables",))


# --- the MCP server ----------------------------------------------------------------

def call_server(tool: str, args: dict | None = None):
    from mcp.client import Client
    from mcp_servers.catalog.server import server

    async def go():
        async with Client(server) as client:
            names = [t.name for t in (await client.list_tools()).tools]
            return names, await client.call_tool(tool, args or {})
    return asyncio.run(go())


def test_server_offers_the_tools():
    names, _ = call_server("search_catalog", {"query": "returns"})
    assert {"search_catalog", "describe_table"} <= set(names)


def test_server_search_returns_structured_hits():
    _, result = call_server("search_catalog", {"query": "retention", "kinds": ["definition"], "limit": 2})
    assert not result.is_error
    hits = result.structured_content["hits"]
    assert hits[0]["name"] == "retention" and hits[0]["score"] > 0 and len(hits) <= 2


def test_server_describes_a_table():
    _, result = call_server("describe_table", {"name": "return_lines"})
    data = result.structured_content
    assert data["name"] == "return_lines" and "returns_value" in data["columns"]


def test_server_refuses_an_unknown_table_and_lists_the_real_ones():
    _, result = call_server("describe_table", {"name": "customer_table"})
    assert result.is_error and "sales_lines" in str(result.content)
