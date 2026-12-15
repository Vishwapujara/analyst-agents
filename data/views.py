"""Steps 1.4 + revenue decision: create the views and save them as Parquet.

    sales_lines   real sales of real products        (sales_lines.sql)
    return_lines  real products returned by customers (return_lines.sql)

Each definition lives in its .sql file (one place). DuckDB runs it over the
base tables; the result is saved as Parquet so the sandbox can load it with
pandas, without DuckDB.

Run: uv run python -m data.views
"""

from pathlib import Path

import duckdb

from data.build_tables import to_category
from data.paths import table_path

SQL_DIR = Path(__file__).parent
BASE_TABLES = ["orders", "order_lines", "products"]
VIEWS = ["sales_lines", "return_lines"]


def connect() -> duckdb.DuckDBPyConnection:
    """A DuckDB connection with the base tables and both views."""
    con = duckdb.connect()
    for name in BASE_TABLES:
        con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{table_path(name)}')")
    for name in VIEWS:
        con.execute((SQL_DIR / f"{name}.sql").read_text())
    return con


def main() -> None:
    con = connect()
    for name in VIEWS:
        df = con.sql(f"SELECT * FROM {name} ORDER BY line_id").df()
        path = table_path(name)
        to_category(df).to_parquet(path, index=False)
        print(f"{name:12} {len(df):>9,} rows  {path.stat().st_size / 1e6:5.1f} MB")


if __name__ == "__main__":
    main()
