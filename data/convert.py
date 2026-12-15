"""Step 1.2b: convert the Excel file (two sheets) into one raw Parquet file.

The raw file keeps every row and the original columns, with fixed types:
- Invoice and StockCode are TEXT. Excel stored 489434 as a number but C489449
  as text; Parquet needs one type per column (estimates.md, section 1).
- Customer ID is a nullable integer (Excel gives floats because of blanks).
- source_sheet + source_row say where each row came from, so any number
  can be traced back to the spreadsheet.

Run: uv run python -m data.convert   (reading the xlsx takes ~1-2 minutes)
"""

import pandas as pd

from data.paths import OUT_DIR, RAW_PARQUET, XLSX_PATH


def read_excel() -> pd.DataFrame:
    sheets = pd.read_excel(
        XLSX_PATH,
        sheet_name=None,  # all sheets: "Year 2009-2010" and "Year 2010-2011"
        dtype={"Invoice": str, "StockCode": str, "Description": str, "Country": str},
        engine="openpyxl",
    )
    parts = []
    for sheet_name, df in sheets.items():
        df = df.copy()
        df["source_sheet"] = sheet_name
        df["source_row"] = range(2, len(df) + 2)  # Excel row number (row 1 = header)
        parts.append(df)
    return pd.concat(parts, ignore_index=True)


def fix_types(df: pd.DataFrame) -> pd.DataFrame:
    df = df.rename(columns={"Customer ID": "CustomerID"})
    for col in ["Invoice", "StockCode", "Description", "Country", "source_sheet"]:
        df[col] = df[col].astype("string").str.strip()
    df["Quantity"] = df["Quantity"].astype("int64")
    df["Price"] = df["Price"].astype("float64")
    df["InvoiceDate"] = pd.to_datetime(df["InvoiceDate"])
    df["CustomerID"] = df["CustomerID"].astype("Int64")  # nullable
    df["source_row"] = df["source_row"].astype("int64")
    return df


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    df = fix_types(read_excel())
    df.to_parquet(RAW_PARQUET, index=False)
    print(f"{len(df):,} rows -> {RAW_PARQUET} ({RAW_PARQUET.stat().st_size / 1e6:.1f} MB)")
    print(df.dtypes.to_string())


if __name__ == "__main__":
    main()
