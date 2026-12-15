"""Checks on the real built tables. Skipped until `uv run python -m data.build` has run.

These check the facts the build relies on. The full data checks are step 1.6.
"""

import pandas as pd
import pytest

from data.build_tables import SHEET_1, SHEET_2, SHEET_2_REAL_START
from data.paths import RAW_PARQUET, TABLES, table_path

pytestmark = pytest.mark.skipif(
    not all(table_path(t).exists() for t in TABLES) or not RAW_PARQUET.exists(),
    reason="data not built: run `uv run python -m data.build`",
)


@pytest.fixture(scope="module")
def t():
    return {name: pd.read_parquet(table_path(name)) for name in TABLES}


def test_raw_row_count_matches_uci():
    assert len(pd.read_parquet(RAW_PARQUET)) == 1_067_371


def test_sheet_overlap_is_an_exact_copy():
    """Dropping sheet 2's 1-9 Dec 2010 rows is only safe if they repeat sheet 1."""
    raw = pd.read_parquet(RAW_PARQUET)
    cols = ["Invoice", "StockCode", "Description", "Quantity",
            "InvoiceDate", "Price", "CustomerID", "Country"]
    a = raw[(raw.source_sheet == SHEET_1) & (raw.InvoiceDate >= "2010-12-01")][cols]
    b = raw[(raw.source_sheet == SHEET_2) & (raw.InvoiceDate < SHEET_2_REAL_START)][cols]
    key = cols
    assert len(a) == len(b) == 22_523
    assert a.sort_values(key).reset_index(drop=True).equals(b.sort_values(key).reset_index(drop=True))


def test_order_lines_after_overlap_removed(t):
    assert len(t["order_lines"]) == 1_067_371 - 22_523


def test_invoice_has_one_customer_and_country(t):
    """build_orders takes the 'first' customer and country, so they must not vary."""
    raw = pd.read_parquet(RAW_PARQUET)
    per_invoice = raw.groupby("Invoice").agg(
        c=("CustomerID", lambda s: s.nunique(dropna=False)),
        k=("Country", "nunique"),
    )
    assert (per_invoice.c == 1).all()
    assert (per_invoice.k == 1).all()


def test_every_line_has_an_order_and_a_product(t):
    lines = t["order_lines"]
    assert set(lines.invoice) <= set(t["orders"].invoice)
    assert set(lines.stock_code) <= set(t["products"].stock_code)


def test_sales_lines_follow_the_rules(t):
    s = t["sales_lines"]
    orders = t["orders"].set_index("invoice")
    products = t["products"].set_index("stock_code")
    assert (s.quantity > 0).all()
    assert (s.unit_price > 0).all()
    assert (orders.loc[s.invoice.unique(), "invoice_type"] == "sale").all()
    assert products.loc[s.stock_code.unique(), "is_product"].all()
    assert not s.invoice.astype(str).str.startswith(("C", "A")).any()
