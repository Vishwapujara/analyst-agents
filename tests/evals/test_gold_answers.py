"""Gold answers: saved file is up to date, and key numbers agree with a second,
independent calculation in SQL straight from the base tables (not the views).

In SQL below, `s` = sales lines and `r` = return lines, both re-derived by hand.
r keeps the raw NEGATIVE amounts, so net revenue = sum(s) + sum(r).
"""

import json

import duckdb
import pytest

from data.paths import TABLES, table_path
from evals import gold

pytestmark = pytest.mark.skipif(
    not all(table_path(t).exists() for t in TABLES),
    reason="data not built: run `uv run python -m data.build`",
)

SAVED = json.loads(gold.GOLD_PATH.read_text())


def test_saved_gold_answers_are_up_to_date():
    """If this fails, the data or gold.py changed: rerun `uv run python -m evals.gold`
    and review the diff before committing."""
    assert gold.compute_all() == SAVED


def test_every_question_has_an_answer():
    assert {q["id"] for q in gold.load_questions()} == set(SAVED)


@pytest.fixture(scope="module")
def con():
    c = duckdb.connect()
    for name in ["orders", "order_lines", "products"]:
        c.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{table_path(name)}')")
    # The sales and returns rules written out again, by hand, in SQL.
    c.execute("""
        CREATE VIEW s AS
        SELECT l.*, o.invoice_date, o.customer_id, o.country FROM order_lines l
        JOIN orders o USING (invoice) JOIN products p USING (stock_code)
        WHERE o.invoice_type = 'sale' AND p.is_product AND l.quantity > 0 AND l.unit_price > 0
    """)
    c.execute("""
        CREATE VIEW r AS
        SELECT l.*, o.invoice_date, o.customer_id, o.country FROM order_lines l
        JOIN orders o USING (invoice) JOIN products p USING (stock_code)
        WHERE o.invoice_type = 'cancellation' AND p.is_product
    """)
    return c


def one(con, sql):
    return con.sql(sql).fetchall()[0][0]


def net_sql(where: str = "TRUE") -> str:
    return f"""SELECT (SELECT sum(line_amount) FROM s WHERE {where})
                    + (SELECT coalesce(sum(line_amount), 0) FROM r WHERE {where})"""


CROSS_CHECKS = {
    "q01": net_sql(),
    "q02": net_sql("year(invoice_date) = 2010"),
    "q03": net_sql("year(invoice_date) = 2011 AND country = 'United Kingdom'"),
    "q06": net_sql("year(invoice_date) = 2011 AND month(invoice_date) = 12"),
    "q08": "SELECT count(DISTINCT country) FROM s WHERE country <> 'Unspecified'",
    "q11": "SELECT count(DISTINCT stock_code) FROM s WHERE year(invoice_date) = 2011",
    "q12": "SELECT sum(line_amount) / count(DISTINCT invoice) FROM s",
    "q13": "SELECT count(DISTINCT invoice) FROM s WHERE year(invoice_date) = 2010",
    "q18": "SELECT count(DISTINCT customer_id) FROM s WHERE year(invoice_date) = 2011",
    "q20": """SELECT count(*) FROM (SELECT customer_id FROM s WHERE customer_id IS NOT NULL
              GROUP BY customer_id HAVING count(DISTINCT invoice) = 1)""",
    "q23": "SELECT -sum(line_amount) FROM r",
    "q26": "SELECT sum(line_amount) FROM s WHERE year(invoice_date) = 2011",
}


@pytest.mark.parametrize("qid", list(CROSS_CHECKS))
def test_number_matches_sql(con, qid):
    assert SAVED[qid]["value"] == pytest.approx(one(con, CROSS_CHECKS[qid]), rel=1e-9, abs=1e-3)


def net_top(con, key: str, n: int) -> list[str]:
    sql = f"""SELECT {key} FROM (
                SELECT {key}, line_amount FROM s UNION ALL SELECT {key}, line_amount FROM r)
              WHERE {key} IS NOT NULL
              GROUP BY {key} ORDER BY sum(line_amount) DESC LIMIT {n}"""
    return [str(row[0]) for row in con.sql(sql).fetchall()]


def test_top_customers_match_sql(con):
    assert [i["key"] for i in SAVED["q17"]["items"]] == net_top(con, "customer_id", 10)


def test_top_products_match_sql(con):
    assert [i["key"] for i in SAVED["q09"]["items"]] == net_top(con, "stock_code", 5)


def test_net_units_match_sql(con):
    sql = """SELECT stock_code FROM (
               SELECT stock_code, quantity FROM s UNION ALL SELECT stock_code, quantity FROM r)
             GROUP BY stock_code ORDER BY sum(quantity) DESC LIMIT 5"""
    assert [i["key"] for i in SAVED["q10"]["items"]] == [str(r[0]) for r in con.sql(sql).fetchall()]


def test_monthly_2011_matches_sql(con):
    sql = """SELECT strftime(invoice_date, '%Y-%m'), sum(line_amount) FROM (
               SELECT invoice_date, line_amount FROM s UNION ALL SELECT invoice_date, line_amount FROM r)
             WHERE year(invoice_date) = 2011 GROUP BY 1 ORDER BY 1"""
    got = {row[0]: row[3] for row in SAVED["q05"]["rows"]}  # [month, gross, returns, net]
    for month, value in con.sql(sql).fetchall():
        assert got[month] == pytest.approx(value, abs=1e-3)


def test_retention_matches_sql(con):
    sql = """WITH a AS (SELECT DISTINCT customer_id FROM s WHERE year(invoice_date) = 2010 AND customer_id IS NOT NULL),
                  b AS (SELECT DISTINCT customer_id FROM s WHERE year(invoice_date) = 2011)
             SELECT 100.0 * count(b.customer_id) / count(*) FROM a LEFT JOIN b USING (customer_id)"""
    assert SAVED["q21"]["value"] == pytest.approx(one(con, sql), rel=1e-6)
