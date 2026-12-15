"""Unit tests for the cleaning rules, on tiny hand-made data (no files needed)."""

import pandas as pd
import pytest

from data.build_tables import (
    build_customers,
    drop_exact_duplicates,
    build_order_lines,
    build_orders,
    build_products,
    invoice_type,
    product_type,
)


@pytest.mark.parametrize(
    "invoice, expected",
    [("489434", "sale"), ("C489449", "cancellation"), ("A506401", "adjustment")],
)
def test_invoice_type(invoice, expected):
    assert invoice_type(invoice) == expected


@pytest.mark.parametrize(
    "code, expected",
    [
        ("85123A", "product"),
        ("DCGS0058", "product"),     # dotcom gift shop items are real products
        ("POST", "postage"),
        ("BANK CHARGES", "fee"),
        ("M", "manual"),
        ("gift_0001_20", "voucher"),
        ("TEST001", "test"),
        ("B", "adjustment"),
    ],
)
def test_product_type(code, expected):
    assert product_type(code) == expected


def tiny() -> pd.DataFrame:
    t = pd.Timestamp
    return pd.DataFrame(
        {
            "invoice": ["1", "1", "1", "C2", "3"],
            "stock_code": ["A", "A", "POST", "A", "B1"],
            "description": ["MUG", "MUG", "POSTAGE", "MUG", "check"],
            "quantity": [2, 2, 1, -2, -5],
            "invoice_date": [t("2010-01-01 10:00"), t("2010-01-01 10:00"),
                             t("2010-01-01 10:01"), t("2010-01-02"), t("2010-01-03")],
            "unit_price": [1.5, 1.5, 10.0, 1.5, 0.0],
            "customer_id": pd.array([7, 7, 7, 7, None], dtype="Int64"),
            "country": ["UK", "UK", "UK", "UK", "UK"],
            "source_sheet": ["s"] * 5,
            "source_row": [2, 3, 4, 5, 6],
        }
    )


def test_order_lines_amount():
    lines = build_order_lines(tiny())
    assert lines["line_amount"].tolist() == [3.0, 3.0, 10.0, -3.0, 0.0]


def test_exact_duplicates_removed_keeping_the_first():
    df = drop_exact_duplicates(tiny())
    assert len(df) == 4                       # the second identical MUG line is gone
    assert df["source_row"].tolist() == [2, 4, 5, 6]


def test_lines_that_differ_in_one_column_are_not_duplicates():
    df = tiny()
    df.loc[1, "quantity"] = 3                 # same MUG line, different quantity
    assert len(drop_exact_duplicates(df)) == 5


def test_orders_one_row_per_invoice_with_first_timestamp():
    orders = build_orders(tiny()).set_index("invoice")
    assert len(orders) == 3
    assert orders.loc["1", "invoice_date"] == pd.Timestamp("2010-01-01 10:00")
    assert orders.loc["1", "line_count"] == 3
    assert orders.loc["C2", "invoice_type"] == "cancellation"


def test_products_prefer_description_from_priced_lines():
    products = build_products(tiny()).set_index("stock_code")
    assert products.loc["A", "description"] == "MUG"
    assert not products.loc["POST", "is_product"]


def test_customers_skip_missing_ids():
    customers = build_customers(tiny())
    assert customers["customer_id"].tolist() == [7]
