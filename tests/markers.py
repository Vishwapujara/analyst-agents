"""Shared pytest markers, so every test file skips for the same reasons.

    from tests.markers import needs_data

    @needs_data
    def test_something_that_reads_the_parquet_files(): ...

Data files are never committed, so on CI (GitHub Actions) these are skipped
and only run on a machine where `uv run python -m data.build` has been run.
"""

import pytest

from data.paths import TABLES, table_path

DATA_BUILT = all(table_path(t).exists() for t in TABLES)

needs_data = pytest.mark.skipif(not DATA_BUILT,
                                reason="data not built: run `uv run python -m data.build`")
