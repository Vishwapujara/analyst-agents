"""The Retriever (step 2.4): which tables, rules and definitions a question needs.

    r = retrieve("Which customers spent the most in 2011?")
    r.tables        ['sales_lines', 'return_lines']
    r.rules         ['use_sales_lines', 'revenue_is_net', ...]
    r.definitions   ['customer_spend', ...]     candidates for the Planner (2.5)
    r.unsure        []                          empty = the rules are confident
    r.evidence      {'return_lines': ['rule revenue_is_net (keyword spent)']}

No model, 0 tokens (decided in 2.4, see docs/design.md ADR-11). How:
  1. early exit: a clearly unanswerable question gets no tables at all
  2. TABLES from the data rules whose keywords are in the question: each rule
     lists the tables it needs in data/dictionary.yaml ("revenue" ->
     revenue_is_net -> sales_lines + return_lines)
  3. DEFINITIONS from catalog search (BM25), plus the definitions they are
     built from (return_rate -> returns_value, gross_sales); their tables are
     added too (a formula names its tables: "sum(sales_lines.revenue)")
  4. COLUMNS: the best-matching columns in the chosen tables, as hints
  5. UNSURE: reasons the rules may be wrong, so the caller can ask for help
     (a model fallback, if measurements ever justify one; or the Planner):
       no_rule_matched       no data rule keyword in the question
       no_tables             no rule or definition points to a table; the
                             best catalog-search table is used as a guess
     Two signals were tried and dropped as warnings (measured in 2.4): they
     only go in the trace (evidence, unknown_words):
       - the best catalog-search match is in a table the rules did not
         choose: fired on 11 of 26 correct eval answers, right 2 times in 20
         ("invoices cancelled" -> orders.invoice_type was one of the 2)
       - words the catalog never mentions: "weather" and "total" look the
         same to plain code
  6. AFTER-CHECK: every table, column, rule and definition returned exists in
     the dictionary (agents/retriever/checks.py). With rules this always holds; it is
     the guard for any model-chosen selection.

Rules off (RULES=off): every table, rule and definition, no selection.
"""

import os
import re
from dataclasses import dataclass, field

from data import dictionary
from mcp_servers.catalog import search as catalog
from rules import prompts, switch
from rules.classifier import EarlyExit, classify, keyword_pattern

DEFINITION_HITS = 3        # definitions passed on: the best few, the Planner picks
DEFINITION_RATIO = 0.6     # ...and only those scoring at least 60% of the best
COLUMN_HITS = 6            # column hints passed on
TABLE_KINDS = ("table", "column")
WORD = re.compile(r"[a-z]+")


@dataclass
class Retrieval:
    question: str
    tables: list[str] = field(default_factory=list)
    rules: list[str] = field(default_factory=list)
    definitions: list[str] = field(default_factory=list)
    columns: dict[str, list[str]] = field(default_factory=dict)   # table -> hint columns
    unsure: list[str] = field(default_factory=list)
    unknown_words: list[str] = field(default_factory=list)
    early_exit: EarlyExit | None = None
    evidence: dict[str, list[str]] = field(default_factory=dict)  # table -> why it was chosen

    def _add_table(self, table: str, why: str) -> None:
        if table not in self.tables:
            self.tables.append(table)
        self.evidence.setdefault(table, []).append(why)


def _matched_rules(question: str) -> list[tuple[str, str]]:
    """(rule, first keyword found) for every data rule the question matches."""
    out = []
    for name, rule in dictionary.load()["rules"].items():
        for kw in rule.get("keywords", []):
            if keyword_pattern(str(kw)).search(question):
                out.append((name, str(kw)))
                break
    return out


def definition_parts(name: str) -> list[str]:
    """A definition and the definitions its formula is built from, e.g.
    return_rate -> [return_rate, returns_value, gross_sales]."""
    defs = dictionary.definitions()
    out, todo = [], [name]
    while todo:
        n = todo.pop(0)
        if n in out:
            continue
        out.append(n)
        # drop table.column references first: in "sum(sales_lines.revenue)" the
        # word 'revenue' is a column, not the (net) revenue definition
        formula = re.sub(r"\w+\.\w+", " ", defs[n]["formula"])
        words = set(re.findall(r"\w+", formula))
        todo += [d for d in defs if d in words and d not in out]
    return out


def definition_tables(name: str) -> list[str]:
    """Tables a definition's formula (or the formulas it is built from) names
    as a table: 'sales_lines.revenue' or 'in sales_lines'. Plain words don't
    count: "a customer with 2 or more orders" is not about the orders table
    (that mistake put `orders` on q16 in the first measurement)."""
    defs, tables = dictionary.definitions(), dictionary.tables()
    found = []
    for part in definition_parts(name):
        formula = defs[part]["formula"]
        found += [t for t in tables if t not in found
                  and re.search(rf"\b{t}\.\w|\bin {t}\b", formula)]
    return found


def search(query: str, kinds: tuple[str, ...] | None = None, limit: int = 5) -> list:
    """Search the catalog: in this process, or through the catalog MCP server in
    the cloud when CATALOG_URL is set (Phase 5, step 5.3). Same results either way."""
    url = os.environ.get("CATALOG_URL")
    if not url:
        return catalog.search(query, kinds=kinds, limit=limit)
    from mcp_servers.remote import call_tool
    out = call_tool(url, "search_catalog", {"query": query, "kinds": list(kinds) if kinds else None,
                                            "limit": limit})
    return [catalog.Hit(**h) for h in out["hits"]]


def unknown_words(question: str) -> list[str]:
    """Content words of the question that the catalog never mentions."""
    vocab = catalog.vocabulary()
    return [w for w in WORD.findall(question.lower())
            if w not in catalog.STOPWORDS and len(w) > 2 and catalog.tokenize(w)
            and catalog.tokenize(w)[0] not in vocab]


def retrieve(question: str, *, rules_on: bool | None = None) -> Retrieval:
    rules_on = switch.enabled() if rules_on is None else rules_on
    r = Retrieval(question)
    if not rules_on:
        r.tables = list(dictionary.tables())
        r.rules = prompts.all_rules()
        r.definitions = list(dictionary.definitions())
        r.evidence = {t: ["rules off: every table"] for t in r.tables}
        return r

    c = classify(question)
    if c.early_exit:
        r.early_exit = c.early_exit
        return r
    r.rules = prompts.modules_for_tags(c.tags)

    matched = _matched_rules(question)
    rules = dictionary.load()["rules"]
    for name, kw in matched:
        for table in rules[name].get("tables", []):
            r._add_table(table, f"rule {name} (keyword {kw!r})")

    best = search(question, kinds=("definition",), limit=DEFINITION_HITS)
    for hit in best:
        if hit.score < DEFINITION_RATIO * best[0].score:
            break
        for part in definition_parts(hit.name):
            if part not in r.definitions:
                r.definitions.append(part)
            for table in definition_tables(part):
                r._add_table(table, f"definition {part}")

    top = search(question, kinds=TABLE_KINDS, limit=1)
    if not matched:
        r.unsure.append("no_rule_matched")
    if not r.tables:
        r.unsure.append("no_tables")
        if top:
            r._add_table(top[0].table, f"best search match {top[0].name} (a guess)")
    elif top and top[0].table not in r.tables:
        r.evidence.setdefault("search", []).append(   # trace only, see above
            f"best match {top[0].name} is not in the chosen tables")

    for hit in search(question, kinds=("column",), limit=COLUMN_HITS):
        if hit.table in r.tables:
            r.columns.setdefault(hit.table, []).append(hit.name.split(".", 1)[1])
    r.unknown_words = unknown_words(question)
    return r
