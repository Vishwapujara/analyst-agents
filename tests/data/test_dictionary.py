"""The dictionary must describe the real files exactly, or the checks built on it lie."""

import pandas as pd
import pytest

from data import dictionary
from data.paths import table_path

D = dictionary.load()

# dictionary type -> test on the pandas dtype
TYPE_CHECKS = {
    "int": pd.api.types.is_integer_dtype,
    "float": pd.api.types.is_float_dtype,
    "datetime": pd.api.types.is_datetime64_any_dtype,
    "bool": pd.api.types.is_bool_dtype,
    "text": lambda dt: isinstance(dt, pd.CategoricalDtype) or pd.api.types.is_string_dtype(dt),
}


def test_required_sections():
    assert {"dataset", "tables", "rules", "unanswerable", "definitions"} <= D.keys()


def test_every_rule_has_tag_keywords_and_text():
    for name, rule in D["rules"].items():
        assert rule["tag"] in {"sales", "customers", "returns", "dates"}, name
        assert isinstance(rule["keywords"], list), name
        assert rule["text"].strip(), name


def test_every_unanswerable_topic_has_a_reason():
    for name, topic in D["unanswerable"].items():
        assert topic["reason"].strip(), name


def test_column_exists_helper():
    assert dictionary.column_exists("sales_lines", "revenue")
    assert not dictionary.column_exists("sales_lines", "total_spend")
    assert not dictionary.column_exists("no_such_table", "revenue")


@pytest.mark.parametrize("table", list(D["tables"]))
def test_columns_match_parquet(table):
    path = table_path(table)
    if not path.exists():
        pytest.skip("data not built")
    df = pd.read_parquet(path)
    described = D["tables"][table]["columns"]
    assert list(described) == list(df.columns), "columns differ (or are in a different order)"
    for col, spec in described.items():
        assert TYPE_CHECKS[spec["type"]](df[col].dtype), f"{col}: {df[col].dtype} is not {spec['type']}"
        if not spec.get("nullable", False):
            assert df[col].notna().all(), f"{col} has missing values but is not nullable"
        if spec.get("unique"):
            assert df[col].is_unique, f"{col} is not unique"
        if "values" in spec:
            assert set(df[col].astype(str).unique()) <= set(spec["values"]), col
