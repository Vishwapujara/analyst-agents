"""Step 1.3: build the 4 tables from the raw Parquet file.

    orders       one row per invoice (sale, cancellation or adjustment)
    order_lines  one row per invoice line
    products     one row per stock code, with an is_product flag
    customers    one row per customer ID

Cleaning decisions (each one is a data rule; see the notes in each function):
1. The two Excel sheets overlap on 1-9 Dec 2010: the same 22,523 rows appear
   in both. We keep the copy in the first sheet and drop the second.
2. Invoice type comes from the prefix: "C" = cancellation, "A" = adjustment
   (bad debt), no prefix = sale.
3. Some stock codes are not products (postage, fees, vouchers, manual
   adjustments, tests). They are listed in NON_PRODUCT_CODES.
4. Exact duplicate lines (every column the same as an earlier line: same
   invoice, product, quantity, price, customer and minute) are removed:
   11,812 lines, 0.29% of revenue. Most likely the same entry recorded twice;
   counting them would inflate revenue. The originals stay in the raw file.

Run: uv run python -m data.build_tables
"""

import re

import pandas as pd

from data.paths import OUT_DIR, RAW_PARQUET, table_path

SHEET_1 = "Year 2009-2010"
SHEET_2 = "Year 2010-2011"
SHEET_2_REAL_START = pd.Timestamp("2010-12-10")  # sheet 2 repeats 1-9 Dec 2010

# Stock codes that are not things a customer buys. Value = what they are.
NON_PRODUCT_CODES: dict[str, str] = {
    "POST": "postage",
    "DOT": "postage",          # DOTCOM POSTAGE
    "C2": "postage",           # CARRIAGE
    "BANK CHARGES": "fee",
    "AMAZONFEE": "fee",
    "CRUK": "fee",             # CRUK Commission
    "M": "manual",             # manual price entry, unknown item
    "m": "manual",
    "D": "discount",
    "S": "samples",
    "ADJUST": "adjustment",
    "ADJUST2": "adjustment",
    "B": "adjustment",         # Adjust bad debt
    "TEST001": "test",
    "TEST002": "test",
    "C3": "unknown",           # one row, no description, price 0
    "GIFT": "unknown",         # one row, no description, price 0
}
VOUCHER_PATTERN = re.compile(r"^gift_\d+_\d+$")  # gift_0001_20 = £20 voucher

# Text columns with few distinct values: stored as category (dictionary) in
# Parquet, ~5x less memory in the sandbox (estimates.md, section 1).
CATEGORY_COLUMNS = ["invoice", "stock_code", "description", "country"]


def product_type(stock_code: str) -> str:
    if stock_code in NON_PRODUCT_CODES:
        return NON_PRODUCT_CODES[stock_code]
    if VOUCHER_PATTERN.match(stock_code):
        return "voucher"
    return "product"


def invoice_type(invoice: str) -> str:
    if invoice.startswith("C"):
        return "cancellation"
    if invoice.startswith("A"):
        return "adjustment"
    return "sale"


CONTENT_COLUMNS = ["invoice", "stock_code", "description", "quantity",
                   "invoice_date", "unit_price", "customer_id", "country"]


def drop_exact_duplicates(df: pd.DataFrame) -> pd.DataFrame:
    """Keep the first of any lines that are identical in every column."""
    return df.drop_duplicates(CONTENT_COLUMNS, keep="first").reset_index(drop=True)


def load_raw() -> pd.DataFrame:
    """Raw rows with the sheet overlap and exact duplicates removed, snake_case names."""
    raw = pd.read_parquet(RAW_PARQUET)
    overlap = (raw["source_sheet"] == SHEET_2) & (raw["InvoiceDate"] < SHEET_2_REAL_START)
    df = raw.loc[~overlap].reset_index(drop=True)
    df = df.rename(
        columns={
            "Invoice": "invoice",
            "StockCode": "stock_code",
            "Description": "description",
            "Quantity": "quantity",
            "InvoiceDate": "invoice_date",
            "Price": "unit_price",
            "CustomerID": "customer_id",
            "Country": "country",
        }
    )
    return drop_exact_duplicates(df)


def build_order_lines(df: pd.DataFrame) -> pd.DataFrame:
    lines = df.copy()
    lines.insert(0, "line_id", range(1, len(lines) + 1))
    lines["line_amount"] = lines["quantity"] * lines["unit_price"]
    return lines[[
        "line_id", "invoice", "stock_code", "description", "quantity",
        "unit_price", "line_amount",
        "source_sheet", "source_row",
    ]]


def build_orders(df: pd.DataFrame) -> pd.DataFrame:
    """One row per invoice.

    An invoice can span a few minutes (83 do, at most 9 minutes apart), so
    invoice_date is the first timestamp. Customer and country never vary
    within an invoice (checked in tests).
    """
    orders = (
        df.groupby("invoice", observed=True)
        .agg(
            invoice_date=("invoice_date", "min"),
            customer_id=("customer_id", "first"),
            country=("country", "first"),
            line_count=("invoice", "size"),
        )
        .reset_index()
    )
    orders.insert(1, "invoice_type", orders["invoice"].map(invoice_type))
    return orders.sort_values(["invoice_date", "invoice"]).reset_index(drop=True)


def build_products(df: pd.DataFrame) -> pd.DataFrame:
    """One row per stock code.

    1,214 codes have more than one description (typos, notes like "check" or
    "found" on stock write-offs). We pick the most common description on real
    sale lines (price > 0), falling back to the most common one overall.
    """
    def most_common(s: pd.Series):
        s = s.dropna()
        return s.mode().iloc[0] if len(s) else pd.NA

    priced = df[df["unit_price"] > 0]
    desc_priced = priced.groupby("stock_code").description.agg(most_common)
    desc_any = df.groupby("stock_code").description.agg(most_common)
    products = (
        df.groupby("stock_code")
        .agg(description_count=("description", "nunique"))
        .reset_index()
    )
    products["description"] = (
        products["stock_code"].map(desc_priced).fillna(products["stock_code"].map(desc_any))
    )
    products["product_type"] = products["stock_code"].map(product_type)
    products["is_product"] = products["product_type"] == "product"
    return products[["stock_code", "description", "product_type", "is_product", "description_count"]]


def build_customers(df: pd.DataFrame) -> pd.DataFrame:
    """One row per customer ID (rows with no ID are not a customer).

    13 customers appear with more than one country; country is the one on most
    of their invoices, and country_count shows how many they had.
    """
    known = df[df["customer_id"].notna()]
    invoices = known.drop_duplicates("invoice")
    main_country = (
        invoices.groupby(["customer_id", "country"], observed=True).size()
        .reset_index(name="n")
        .sort_values(["customer_id", "n", "country"], ascending=[True, False, True])
        .drop_duplicates("customer_id")
        .set_index("customer_id")["country"]
    )
    customers = (
        invoices.groupby("customer_id")
        .agg(
            country_count=("country", "nunique"),
            first_invoice_date=("invoice_date", "min"),
            last_invoice_date=("invoice_date", "max"),
        )
        .reset_index()
    )
    customers.insert(1, "country", customers["customer_id"].map(main_country))
    return customers


def to_category(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for col in CATEGORY_COLUMNS:
        if col in df.columns:
            df[col] = df[col].astype("category")
    return df


def build_all() -> dict[str, pd.DataFrame]:
    df = load_raw()
    return {
        "orders": build_orders(df),
        "order_lines": build_order_lines(df),
        "products": build_products(df),
        "customers": build_customers(df),
    }


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, table in build_all().items():
        path = table_path(name)
        to_category(table).to_parquet(path, index=False)
        print(f"{name:12} {len(table):>9,} rows  {path.stat().st_size / 1e6:5.1f} MB")


if __name__ == "__main__":
    main()
