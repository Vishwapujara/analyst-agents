"""Where the data files live. One place, so scripts and tests agree."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"            # downloaded files (not in git)
# Built Parquet files (not in git). In AWS Lambda the code folder is read-only and
# the tables are downloaded from S3 to /tmp, so the location can be set (Phase 4).
OUT_DIR = Path(os.environ.get("ANALYST_DATA_DIR") or ROOT / "data" / "parquet")

ZIP_PATH = RAW_DIR / "online_retail_ii.zip"
XLSX_PATH = RAW_DIR / "online_retail_II.xlsx"
RAW_PARQUET = OUT_DIR / "online_retail_raw.parquet"

TABLES = ["orders", "order_lines", "products", "customers", "sales_lines", "return_lines"]


def table_path(name: str) -> Path:
    return OUT_DIR / f"{name}.parquet"
