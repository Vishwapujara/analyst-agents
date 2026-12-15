"""Load the data dictionary (dictionary.yaml).

The rules layer (Phase 2) uses these helpers, e.g. the column-existence check
calls column_exists("sales_lines", "revenue").
"""

from functools import cache
from pathlib import Path

import yaml

DICTIONARY_PATH = Path(__file__).with_name("dictionary.yaml")


@cache
def load() -> dict:
    return yaml.safe_load(DICTIONARY_PATH.read_text())


def tables() -> dict:
    return load()["tables"]


def column_exists(table: str, column: str) -> bool:
    return column in tables().get(table, {}).get("columns", {})


def definitions() -> dict:
    return load()["definitions"]
