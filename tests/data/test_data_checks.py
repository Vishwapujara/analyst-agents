"""Step 1.6: data checks on the built tables.

Skipped until `uv run python -m data.build` has run. Groups:
  1. the build is complete (row counts, the sheet overlap)
  2. keys: no duplicate invoices, codes, customers or lines; every line joins
  3. totals add up between tables
  4. cancellations and other invoice types are flagged correctly
  5. sales_lines matches the base tables filtered by hand (pandas, not SQL)
"""

import pandas as pd
import pytest

from data.build_tables import SHEET_1, SHEET_2, SHEET_2_REAL_START
from data.paths import RAW_PARQUET, TABLES, table_path

pytestmark = pytest.mark.skipif(
    not all(table_path(t).exists() for t in TABLES) or not RAW_PARQUET.exists(),
    reason="data not built: run `uv run python -m data.build`",
)

RAW_COLS = ["Invoice", "StockCode", "Description", "Quantity",
            "InvoiceDate", "Price", "CustomerID", "Country"]


@pytest.fixture(scope="module")
def raw():
    return pd.read_parquet(RAW_PARQUET)


@pytest.fixture(scope="module")
def t():
    return {name: pd.read_parquet(table_path(name)) for name in TABLES}


@pytest.fixture(scope="module")
def lines(t):
    """order_lines with the order and product columns joined on."""
    return (
        t["order_lines"]
        .merge(t["orders"], on="invoice", how="left", validate="many_to_one")
        .merge(t["products"][["stock_code", "is_product"]], on="stock_code",
               how="left", validate="many_to_one")
    )


# 1. The build is complete ---------------------------------------------------

def test_raw_row_count_matches_uci(raw):
    assert len(raw) == 1_067_371


def test_sheet_overlap_is_an_exact_copy(raw):
    """Dropping sheet 2's 1-9 Dec 2010 rows is only safe if they repeat sheet 1."""
    a = raw[(raw.source_sheet == SHEET_1) & (raw.InvoiceDate >= "2010-12-01")][RAW_COLS]
    b = raw[(raw.source_sheet == SHEET_2) & (raw.InvoiceDate < SHEET_2_REAL_START)][RAW_COLS]
    assert len(a) == len(b) == 22_523
    sort = lambda df: df.sort_values(RAW_COLS).reset_index(drop=True)
    assert sort(a).equals(sort(b))


OVERLAP_ROWS = 22_523
DUPLICATE_ROWS = 11_812


def test_order_lines_is_raw_minus_overlap_and_duplicates(t):
    assert len(t["order_lines"]) == 1_067_371 - OVERLAP_ROWS - DUPLICATE_ROWS


def test_no_exact_duplicate_lines_left(raw, t):
    """order_lines keeps only the order's first timestamp, so lines entered at
    different minutes of one invoice can look identical. Those are allowed;
    any other repeated line means de-duplication failed."""
    content = ["invoice", "stock_code", "description", "quantity", "unit_price"]
    ol = t["order_lines"]
    repeated = ol[ol.duplicated(content, keep=False)]
    minutes = raw.groupby("Invoice").InvoiceDate.nunique()
    multi_minute_invoices = set(minutes[minutes > 1].index)
    assert set(repeated.invoice.astype(str)) <= multi_minute_invoices


def test_raw_total_minus_removed_rows_equals_order_lines_total(raw, t):
    overlap = (raw.source_sheet == SHEET_2) & (raw.InvoiceDate < SHEET_2_REAL_START)
    kept = raw[~overlap]
    dup = kept.duplicated(RAW_COLS, keep="first")
    assert dup.sum() == DUPLICATE_ROWS
    kept = kept[~dup]
    assert (kept.Quantity * kept.Price).sum() == pytest.approx(t["order_lines"].line_amount.sum())


# 2. Keys ----------------------------------------------------------------------

@pytest.mark.parametrize("table, key", [
    ("orders", "invoice"), ("order_lines", "line_id"), ("products", "stock_code"),
    ("customers", "customer_id"), ("sales_lines", "line_id"),
])
def test_no_duplicate_keys(t, table, key):
    assert t[table][key].is_unique


def test_every_line_has_an_order_and_a_product(lines):
    assert lines.invoice_type.notna().all()
    assert lines.is_product.notna().all()


def test_invoice_has_one_customer_and_country(raw):
    """build_orders takes the 'first' customer and country, so they must not vary."""
    per_invoice = raw.groupby("Invoice").agg(
        c=("CustomerID", lambda s: s.nunique(dropna=False)),
        k=("Country", "nunique"),
    )
    assert (per_invoice.c == 1).all()
    assert (per_invoice.k == 1).all()


def test_customers_match_orders(t):
    in_orders = set(t["orders"].customer_id.dropna())
    assert in_orders == set(t["customers"].customer_id)


# 3. Totals add up -------------------------------------------------------------

def test_order_line_counts_add_up(t):
    assert t["orders"].line_count.sum() == len(t["order_lines"])


def test_line_amount_is_quantity_times_price(t):
    ol = t["order_lines"]
    assert (ol.line_amount - ol.quantity * ol.unit_price).abs().max() < 1e-9


def test_amounts_by_invoice_type_add_up_to_the_total(lines):
    by_type = lines.groupby("invoice_type").line_amount.sum()
    assert by_type.sum() == pytest.approx(lines.line_amount.sum())
    assert by_type["sale"] > 0 and by_type["cancellation"] < 0


# 4. Invoice types and cancellations -------------------------------------------

def test_invoice_type_matches_prefix(t):
    o = t["orders"]
    inv = o.invoice.astype(str)
    assert ((o.invoice_type == "cancellation") == inv.str.startswith("C")).all()
    assert ((o.invoice_type == "adjustment") == inv.str.startswith("A")).all()
    assert inv[o.invoice_type == "sale"].str.fullmatch(r"\d{6}").all()


def test_cancellation_product_lines_are_negative(lines):
    """Every returned product line takes units back. (The one positive line on a
    C-invoice is a manual 'M' entry, not a product.)"""
    c = lines[lines.invoice_type == "cancellation"]
    assert (c[c.is_product].quantity < 0).all()
    assert (c[~c.is_product].quantity > 0).sum() == 1


def test_negative_quantity_on_sales_is_a_write_off(lines):
    """Negative lines on normal invoices have price 0 and no customer: stock
    write-offs, not returns. If this fails, the returns definition needs another look."""
    w = lines[(lines.invoice_type == "sale") & (lines.quantity < 0)]
    assert len(w) > 0
    assert (w.unit_price == 0).all()
    assert w.customer_id.isna().all()


def test_adjustments_are_bad_debt_only(lines):
    a = lines[lines.invoice_type == "adjustment"]
    assert set(a.stock_code) == {"B"}


def test_data_covers_the_expected_dates(t):
    d = t["orders"].invoice_date
    assert d.min() >= pd.Timestamp("2009-12-01")
    assert d.max() < pd.Timestamp("2011-12-10")


# 5. sales_lines matches the base tables filtered by hand --------------------

@pytest.fixture(scope="module")
def expected_sales(lines):
    return lines[
        (lines.invoice_type == "sale")
        & lines.is_product
        & (lines.quantity > 0)
        & (lines.unit_price > 0)
    ]


def test_sales_lines_has_the_same_lines(t, expected_sales):
    assert set(t["sales_lines"].line_id) == set(expected_sales.line_id)


def test_sales_lines_totals_match(t, expected_sales):
    s = t["sales_lines"]
    assert s.revenue.sum() == pytest.approx(expected_sales.line_amount.sum())
    assert s.quantity.sum() == expected_sales.quantity.sum()
    assert s.invoice.nunique() == expected_sales.invoice.nunique()
    assert s.customer_id.nunique() == expected_sales.customer_id.nunique()


def test_sales_lines_monthly_totals_match(t, expected_sales):
    s = t["sales_lines"]
    got = s.groupby(s.invoice_date.dt.to_period("M")).revenue.sum()
    exp = expected_sales.groupby(expected_sales.invoice_date.dt.to_period("M")).line_amount.sum()
    pd.testing.assert_series_equal(got, exp, check_names=False)


# 6. return_lines matches the base tables filtered by hand -------------------

@pytest.fixture(scope="module")
def expected_returns(lines):
    return lines[(lines.invoice_type == "cancellation") & lines.is_product]


def test_return_lines_has_the_same_lines(t, expected_returns):
    assert set(t["return_lines"].line_id) == set(expected_returns.line_id)


def test_return_lines_are_positive(t):
    r = t["return_lines"]
    assert (r.returned_quantity > 0).all()
    assert (r.returns_value > 0).all()


def test_return_lines_totals_match(t, expected_returns):
    r = t["return_lines"]
    assert r.returns_value.sum() == pytest.approx(-expected_returns.line_amount.sum())
    assert r.returned_quantity.sum() == -expected_returns.quantity.sum()


def test_sales_and_returns_never_share_a_line(t):
    assert not set(t["sales_lines"].line_id) & set(t["return_lines"].line_id)


def test_net_revenue_is_gross_minus_returns(t, lines):
    """Net revenue from the two views equals the product lines of sales and
    cancellation invoices (minus write-offs and price-0 lines) in order_lines."""
    s, r = t["sales_lines"], t["return_lines"]
    p = lines[lines.is_product]
    sale_part = p[(p.invoice_type == "sale") & (p.quantity > 0) & (p.unit_price > 0)]
    cancel_part = p[p.invoice_type == "cancellation"]
    expected = sale_part.line_amount.sum() + cancel_part.line_amount.sum()
    assert s.revenue.sum() - r.returns_value.sum() == pytest.approx(expected)
