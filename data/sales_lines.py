"""Step 1.4: create the sales_lines view and save it as Parquet.

The definition lives in sales_lines.sql (one place). DuckDB runs it over the
base tables; the result is saved as sales_lines.parquet so the sandbox can
load it with pandas, without DuckDB.

Run: uv run python -m data.sales_lines
"""

from pathlib import Path

import duckdb

from data.build_tables import to_category
from data.paths import table_path

SQL_PATH = Path(__file__).with_name("sales_lines.sql")
BASE_TABLES = ["orders", "order_lines", "products"]


def connect() -> duckdb.DuckDBPyConnection:
    """A DuckDB connection with the base tables and the sales_lines view."""
    con = duckdb.connect()
    for name in BASE_TABLES:
        con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{table_path(name)}')")
    con.execute(SQL_PATH.read_text())
    return con


def main() -> None:
    con = connect()
    df = con.sql("SELECT * FROM sales_lines ORDER BY line_id").df()
    path = table_path("sales_lines")
    to_category(df).to_parquet(path, index=False)
    print(f"sales_lines  {len(df):>9,} rows  {path.stat().st_size / 1e6:5.1f} MB")


if __name__ == "__main__":
    main()
