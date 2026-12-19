"""Catalog search (step 2.4): BM25 keyword search over the data dictionary.

    search("customer spend")
      -> [Hit(kind='definition', name='customer_spend', score=6.1, ...),
          Hit(kind='column', name='sales_lines.customer_id', ...), ...]

What is searched: one DOCUMENT per table, per column, per data rule and per
definition in data/dictionary.yaml (77 today), so a search can land on the
exact column or definition, not just "some table".

How it ranks (BM25, the classic search-engine formula), for each query word:
  - a word found in FEW documents counts more than a common one
    ("retention" is in 1 document, "customer" in 15): that is the IDF part
  - more occurrences in a document count more, but with diminishing returns
    (k1), so repeating a word doesn't win by itself
  - a long document is penalised a little (b), so it doesn't win just by
    containing more words
A document's score is the sum over the query's words. 0 = no word in common.

Why BM25 and not embeddings: the catalog is small and full of exact names
(invoice_date, return_lines); keyword search is exact, needs no model or
index service and runs in memory in microseconds. Its weakness: it only
matches words that are actually written ("sent back" does not find
"returns"). That is measured in evals/retriever_check.py.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import cache

from data import dictionary

K1 = 1.2    # how fast extra occurrences of a word stop adding score
B = 0.75    # how much a long document is penalised (0 = not at all)

TOKEN = re.compile(r"[a-z0-9]+")    # "net_revenue" -> net, revenue
STOPWORDS = frozenset("""
a an the and or of in on at to for by from with without per as is are was were be been
what which who whom how many much did do does we our us you your it its this that these
those there their them they me my i show give tell all each any every than then when
""".split())

KINDS = ("table", "column", "rule", "definition")


def _stem(word: str) -> str:
    """Plurals only: 'customers' -> 'customer', 'categories' -> 'category'."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def tokenize(text: str) -> list[str]:
    return [_stem(w) for w in TOKEN.findall(text.lower()) if w not in STOPWORDS]


@dataclass(frozen=True)
class Document:
    kind: str           # table | column | rule | definition
    name: str           # sales_lines | sales_lines.revenue | revenue_is_net | customer_spend
    table: str | None   # the table it belongs to (tables and columns only)
    text: str           # what is searched (and shown to whoever searches)


@dataclass(frozen=True)
class Hit:
    kind: str
    name: str
    table: str | None
    score: float
    text: str


def _flat(text) -> str:
    return " ".join(str(text).split())


def build_documents(d: dict) -> list[Document]:
    """One document per table, column, rule and definition. The name goes in
    the text too, so 'customer_spend' is found by 'customer spend'."""
    docs = []
    for table, info in d["tables"].items():
        cols = " ".join(info["columns"])
        docs.append(Document("table", table, table, _flat(
            f"{table}: {info['grain']}. Use for: {info.get('use_for', '')}. "
            f"{info.get('description', '')} Columns: {cols}")))
        for col, c in info["columns"].items():
            values = f" Values: {', '.join(c['values'])}." if "values" in c else ""
            docs.append(Document("column", f"{table}.{col}", table, _flat(
                f"{table}.{col} ({c['type']}): {c['description']}.{values}")))
    for name, r in d["rules"].items():
        docs.append(Document("rule", name, None, _flat(
            f"{name}: {r['text']} Keywords: {', '.join(map(str, r.get('keywords', [])))}")))
    for name, df in d["definitions"].items():
        docs.append(Document("definition", name, None, _flat(
            f"{name}: {df['formula']}. {df.get('note', '')}")))
    return docs


class BM25:
    """The index: word counts per document, and in how many documents each word is."""

    def __init__(self, texts: list[list[str]], k1: float = K1, b: float = B):
        self.k1, self.b = k1, b
        self.counts = [Counter(t) for t in texts]
        self.lengths = [len(t) for t in texts]
        self.avg_length = sum(self.lengths) / len(texts)
        in_docs = Counter(w for c in self.counts for w in c)
        n = len(texts)
        # rare word -> high idf; a word in every document -> close to 0 (never negative)
        self.idf = {w: math.log((n - k + 0.5) / (k + 0.5) + 1) for w, k in in_docs.items()}

    def scores(self, query: list[str]) -> list[float]:
        out = []
        for counts, length in zip(self.counts, self.lengths):
            s = 0.0
            for word in set(query):
                tf = counts.get(word, 0)
                if tf:
                    norm = self.k1 * (1 - self.b + self.b * length / self.avg_length)
                    s += self.idf[word] * tf * (self.k1 + 1) / (tf + norm)
            out.append(s)
        return out


@cache
def _index() -> tuple[tuple[Document, ...], BM25]:
    docs = tuple(build_documents(dictionary.load()))
    return docs, BM25([tokenize(d.text) for d in docs])


def documents() -> tuple[Document, ...]:
    return _index()[0]


def vocabulary() -> frozenset[str]:
    """Every word the catalog contains (after tokenizing)."""
    return frozenset(_index()[1].idf)


def search(query: str, *, kinds: tuple[str, ...] | None = None, limit: int = 5) -> list[Hit]:
    """The best-matching documents, best first. Documents sharing no word
    with the query are never returned."""
    unknown = set(kinds or ()) - set(KINDS)
    if unknown:
        raise ValueError(f"unknown kinds {sorted(unknown)}; use {KINDS}")
    docs, index = _index()
    scored = [(s, d) for s, d in zip(index.scores(tokenize(query)), docs)
              if s > 0 and (not kinds or d.kind in kinds)]
    scored.sort(key=lambda x: -x[0])
    return [Hit(d.kind, d.name, d.table, round(s, 3), d.text) for s, d in scored[:limit]]
