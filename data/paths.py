"""Where the data files live. One place, so scripts and tests agree."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"            # downloaded files (not in git)
OUT_DIR = ROOT / "data" / "parquet"        # built Parquet files (not in git)

ZIP_PATH = RAW_DIR / "online_retail_ii.zip"
XLSX_PATH = RAW_DIR / "online_retail_II.xlsx"
RAW_PARQUET = OUT_DIR / "online_retail_raw.parquet"

TABLES = ["orders", "order_lines", "products", "customers", "sales_lines", "return_lines"]


def table_path(name: str) -> Path:
    return OUT_DIR / f"{name}.parquet"
