"""Step 1.7: calculate the correct (gold) answer to every eval question.

Written by hand in pandas, one function per question, following the approved
definitions in data/dictionary.yaml. The eval runner (step 2.10) scores the
agents against evals/gold_answers.json, never against an earlier agent output.

"Revenue" is NET: gross sales (sales_lines) minus returns (return_lines), with
the same filters on both. Revenue answers carry the breakdown in their facts.

Answer shapes:
  number   {"value": float, "unit": str}
  ranking  {"items": [{"key", "label", "value", ...}, ...]}  (in order)
  table    {"columns": [...], "rows": [[...], ...]}
  refusal  {"reason": <key in dictionary.yaml 'unanswerable'>}
Every answer also has "facts": numbers the report should mention.

Run: uv run python -m evals.gold
"""

import json
from functools import cache
from pathlib import Path

import pandas as pd
import yaml

from data.paths import table_path

EVALS_DIR = Path(__file__).resolve().parent
QUESTIONS_PATH = EVALS_DIR / "questions.yaml"
GOLD_PATH = EVALS_DIR / "gold_answers.json"

TEXT_COLUMNS = ["invoice", "stock_code", "description", "country"]


# --- data ----------------------------------------------------------------

def _load(name: str) -> pd.DataFrame:
    df = pd.read_parquet(table_path(name))
    for col in TEXT_COLUMNS:
        df[col] = df[col].astype(str)  # plain strings: no empty category groups
    return df


@cache
def sales() -> pd.DataFrame:
    return _load("sales_lines")


@cache
def returns() -> pd.DataFrame:
    return _load("return_lines")


def year(df: pd.DataFrame, y: int) -> pd.DataFrame:
    return df[df.invoice_date.dt.year == y]


def month_key(df: pd.DataFrame) -> pd.Series:
    return df.invoice_date.dt.strftime("%Y-%m")


def net(sales_df: pd.DataFrame, returns_df: pd.DataFrame, by=None) -> pd.DataFrame:
    """Gross sales, returns and net revenue, in total or per group.

    `by` is a column name or a function df -> Series (applied to both frames,
    so the same filter and grouping is used on sales and returns).
    """
    if by is None:
        gross, ret = sales_df.revenue.sum(), returns_df.returns_value.sum()
        return pd.DataFrame({"gross_sales": [gross], "returns": [ret], "net_revenue": [gross - ret]})
    key = (lambda d: d[by]) if isinstance(by, str) else by
    gross = sales_df.groupby(key(sales_df)).revenue.sum()
    ret = returns_df.groupby(key(returns_df)).returns_value.sum()
    out = pd.DataFrame({"gross_sales": gross, "returns": ret}).fillna(0.0)
    out["net_revenue"] = out.gross_sales - out.returns
    return out


def breakdown(sales_df: pd.DataFrame, returns_df: pd.DataFrame) -> dict:
    row = net(sales_df, returns_df).iloc[0]
    return {"gross_sales": round(float(row.gross_sales), 2),
            "returns_value": round(float(row.returns), 2)}


# --- answer builders -----------------------------------------------------

def number(value, unit: str, **facts) -> dict:
    return {"value": round(float(value), 4), "unit": unit, "facts": facts}


def ranking(series: pd.Series, n: int, labels: dict | None = None,
            extra: pd.DataFrame | None = None, **facts) -> dict:
    """Top n of `series`, descending. `extra` adds columns per item (e.g. gross, returns)."""
    top = series.sort_values(ascending=False).head(n)
    items = []
    for k, v in top.items():
        item = {"key": str(k), "label": (labels or {}).get(k, str(k)), "value": round(float(v), 4)}
        if extra is not None:
            item.update({c: round(float(extra.loc[k, c]), 2) for c in extra.columns})
        items.append(item)
    return {"items": items, "facts": facts}


def net_ranking(table: pd.DataFrame, n: int, labels: dict | None = None, **facts) -> dict:
    return ranking(table.net_revenue, n, labels, extra=table[["gross_sales", "returns"]], **facts)


def table(df: pd.DataFrame, key_name: str, **facts) -> dict:
    rows = [[str(k)] + [round(float(v), 4) for v in vals] for k, vals in zip(df.index, df.values)]
    return {"columns": [key_name, *df.columns], "rows": rows, "facts": facts}


def refusal(reason: str) -> dict:
    return {"reason": reason, "facts": {}}


def product_labels() -> dict:
    return sales().drop_duplicates("stock_code").set_index("stock_code").description.to_dict()


def missing_customer_facts(sales_df: pd.DataFrame, returns_df: pd.DataFrame) -> dict:
    s = sales_df[sales_df.customer_id.isna()]
    r = returns_df[returns_df.customer_id.isna()]
    return {"missing_customer_lines": len(s),
            "missing_customer_net_revenue": round(float(s.revenue.sum() - r.returns_value.sum()), 2)}


DEC_2011_PARTIAL = {"december_2011_partial": "data ends 2011-12-09"}


# --- the 30 questions ------------------------------------------------------

def q01():
    s, r = sales(), returns()
    return number(net(s, r).net_revenue[0], "GBP", **breakdown(s, r))


def q02():
    s, r = year(sales(), 2010), year(returns(), 2010)
    return number(net(s, r).net_revenue[0], "GBP", **breakdown(s, r))


def q03():
    s, r = year(sales(), 2011), year(returns(), 2011)
    s, r = s[s.country == "United Kingdom"], r[r.country == "United Kingdom"]
    return number(net(s, r).net_revenue[0], "GBP", **breakdown(s, r), **DEC_2011_PARTIAL)


def q04():
    return net_ranking(net(sales(), returns(), by=month_key), 1)


def q05():
    s, r = year(sales(), 2011), year(returns(), 2011)
    return table(net(s, r, by=month_key).sort_index(), "month", **DEC_2011_PARTIAL)


def q06():
    s, r = year(sales(), 2011), year(returns(), 2011)
    s, r = s[s.invoice_date.dt.month == 12], r[r.invoice_date.dt.month == 12]
    return number(net(s, r).net_revenue[0], "GBP", **breakdown(s, r), **DEC_2011_PARTIAL)


def q07():
    by_country = net(sales(), returns(), by="country")
    by_country = by_country.drop(["United Kingdom", "Unspecified"], errors="ignore")
    return net_ranking(by_country, 1)


def q08():
    s = sales()
    return number(s.loc[s.country != "Unspecified", "country"].nunique(), "countries")


def q09():
    return net_ranking(net(sales(), returns(), by="stock_code"), 5, product_labels())


def q10():
    sold = sales().groupby("stock_code").quantity.sum()
    returned = returns().groupby("stock_code").returned_quantity.sum()
    net_units = sold.sub(returned, fill_value=0)
    return ranking(net_units, 5, product_labels())


def q11():
    return number(year(sales(), 2011).stock_code.nunique(), "products")


def q12():
    s = sales()
    return number(s.revenue.sum() / s.invoice.nunique(), "GBP",
                  orders=s.invoice.nunique(),
                  definition_average_order_value="gross sales / number of orders")


def q13():
    return number(year(sales(), 2010).invoice.nunique(), "orders")


def q14():
    return net_ranking(net(sales(), returns(), by=lambda d: d.invoice_date.dt.day_name()), 1)


def q15():
    s = sales()
    avg_price = s.groupby("stock_code").revenue.sum() / s.groupby("stock_code").quantity.sum()
    return ranking(avg_price, 5, product_labels(), note="average price = gross sales / units sold")


def q16():
    s, r = sales(), returns()
    by_customer = net(s.dropna(subset=["customer_id"]), r.dropna(subset=["customer_id"]), by="customer_id")
    return net_ranking(by_customer, 1, **missing_customer_facts(s, r))


def q17():
    s, r = sales(), returns()
    by_customer = net(s.dropna(subset=["customer_id"]), r.dropna(subset=["customer_id"]), by="customer_id")
    return net_ranking(by_customer, 10, **missing_customer_facts(s, r))


def q18():
    s = year(sales(), 2011)
    return number(s.customer_id.nunique(), "customers",
                  missing_customer_lines=int(s.customer_id.isna().sum()))


def q19():
    s, r = sales(), returns()
    total = net(s, r).net_revenue[0]
    missing = net(s[s.customer_id.isna()], r[r.customer_id.isna()]).net_revenue[0]
    return number(100 * missing / total, "%", **missing_customer_facts(s, r))


def q20():
    orders_per_customer = sales().groupby("customer_id").invoice.nunique()
    return number((orders_per_customer == 1).sum(), "customers",
                  customers=len(orders_per_customer))


def q21():
    c2010 = set(year(sales(), 2010).customer_id.dropna())
    c2011 = set(year(sales(), 2011).customer_id.dropna())
    return number(100 * len(c2010 & c2011) / len(c2010), "%",
                  customers_2010=len(c2010), returned_2011=len(c2010 & c2011))


def q22():
    s = sales().dropna(subset=["customer_id"])
    first = s.groupby("customer_id").invoice_date.min()
    first = first[first.dt.year == 2011]
    by_month = first.dt.strftime("%Y-%m").value_counts().sort_index().rename("new_customers")
    return table(by_month.to_frame(), "month", **DEC_2011_PARTIAL)


def q23():
    return number(returns().returns_value.sum(), "GBP")


def q24():
    return ranking(returns().groupby("stock_code").returned_quantity.sum(), 1, product_labels())


def q25():
    return number(100 * returns().returns_value.sum() / sales().revenue.sum(), "%",
                  definition_return_rate="returns value / gross sales")


def q26():
    return number(year(sales(), 2011).revenue.sum(), "GBP", **DEC_2011_PARTIAL)


def q27():
    return refusal("profit")


def q28():
    return refusal("marketing")


def q29():
    return refusal("out_of_range")


def q30():
    return refusal("demographics")


# --- run -----------------------------------------------------------------

def load_questions() -> list[dict]:
    return yaml.safe_load(QUESTIONS_PATH.read_text())["questions"]


def compute_all() -> dict:
    answers = {}
    for q in load_questions():
        answer = globals()[q["id"]]()
        answers[q["id"]] = {"question": q["question"], "kind": q["kind"], **answer}
    return answers


def main() -> None:
    answers = compute_all()
    GOLD_PATH.write_text(json.dumps(answers, indent=2, ensure_ascii=False) + "\n")
    print(f"{len(answers)} gold answers -> {GOLD_PATH}")


if __name__ == "__main__":
    main()
