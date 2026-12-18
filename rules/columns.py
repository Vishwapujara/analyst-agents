"""Which columns does analysis code read, and do they exist? (step 2.3)

Reads the code WITHOUT running it (Python's `ast` module turns code into a
tree we can walk). A column name is fine if it is:
  - a column of a table the code loads (from the data dictionary), or
  - created by the code itself: df['month'] = ..., .agg(total=...),
    .rename(columns={...}), .reset_index(name=...), pd.DataFrame({...}),
    any dict key in the code, merge suffixes like revenue_x, ...
  - or not a column at all: strings also pick rows (totals['EIRE'],
    .loc['2011-11']), so only snake_case names or names close to a real
    column are checked

Code makes columns all the time (month, net_revenue, ...): they exist only
in its own copy of the data, for this one answer. Only names that are
neither in the data nor created by the code are reported.

When the check can't be sure (a table name in a variable), it says nothing:
a false alarm costs a fix attempt, a missed one only costs a sandbox run.
"""

import ast
import difflib
import re
from dataclasses import dataclass, field

from data import dictionary

SNAKE = re.compile(r"^[a-z_][a-z0-9_]*$")

# Methods whose string arguments name existing columns.
READS_COLUMNS = {"groupby", "sort_values", "drop_duplicates", "dropna", "set_index",
                 "pivot_table", "nlargest", "nsmallest", "value_counts", "merge", "join"}
READ_KEYWORDS = {"by", "subset", "on", "left_on", "right_on", "columns", "index", "values", "keys"}


@dataclass
class ColumnUse:
    tables: set[str] = field(default_factory=set)       # tables loaded with a literal name
    dynamic_tables: bool = False                         # load_table(some_variable)
    read: dict[str, int] = field(default_factory=dict)   # column -> first line it is read
    created: set[str] = field(default_factory=set)


def _strings(node: ast.AST) -> list[str]:
    """'a' -> ['a'];  ['a', 'b'] -> ['a', 'b'];  anything else -> []."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [s for e in node.elts for s in _strings(e)]
    return []


class _Visitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.use = ColumnUse()

    def _read(self, names: list[str], line: int) -> None:
        for n in names:
            self.use.read.setdefault(n, line)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        names = _strings(node.slice)
        if isinstance(node.value, ast.Attribute) and node.value.attr in {"loc", "at"}:
            # .loc[rows, cols]: only the part after the comma names columns
            sl = node.slice
            names = _strings(sl.elts[1]) if isinstance(sl, ast.Tuple) and len(sl.elts) > 1 else []
        elif isinstance(node.value, ast.Attribute) and node.value.attr in {"iloc", "iat", "str", "dt"}:
            names = []
        if isinstance(node.ctx, ast.Store):
            self.use.created.update(names)        # df['month'] = ...
        elif isinstance(node.ctx, ast.Load):
            self._read(names, node.lineno)
        self.generic_visit(node)

    def visit_Dict(self, node: ast.Dict) -> None:
        for k in node.keys:                       # {'gross_sales': ...} makes names
            if k is not None:
                self.use.created.update(_strings(k))
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")

        if name == "load_table":
            literal = _strings(node.args[0]) if node.args else []
            if literal:
                self.use.tables.update(literal)
            else:
                self.use.dynamic_tables = True

        # Names a call creates.
        if name in {"agg", "aggregate", "assign"}:
            self.use.created.update(k.arg for k in node.keywords if k.arg)
        if name in {"reset_index", "to_frame", "rename", "Series", "value_counts", "size"}:
            for k in node.keywords:
                if k.arg == "name":
                    self.use.created.update(_strings(k.value))
            if name in {"to_frame", "rename"} and node.args:
                self.use.created.update(_strings(node.args[0]))   # s.rename('total')
        if name == "merge":
            self.use.created.add("_merge")
            for k in node.keywords:
                if k.arg == "suffixes":
                    self.use.created.update(f"*{s}" for s in _strings(k.value))
            if not any(k.arg == "suffixes" for k in node.keywords):
                self.use.created.update({"*_x", "*_y"})
        if name == "DataFrame":
            for k in node.keywords:
                if k.arg == "columns":
                    self.use.created.update(_strings(k.value))
        for k in node.keywords:                   # rename(columns={'old': 'new'})
            if name == "rename" and k.arg == "columns" and isinstance(k.value, ast.Dict):
                for v in k.value.values:
                    self.use.created.update(_strings(v))

        # Names a call reads.
        if name in READS_COLUMNS:
            for a in node.args[:1]:
                self._read(_strings(a), node.lineno)
            for k in node.keywords:
                if k.arg in READ_KEYWORDS and not (name == "rename"):
                    self._read(_strings(k.value), node.lineno)
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        for t in node.targets:                    # df.columns = ['a', 'b'];  s.name = 'x'
            if isinstance(t, ast.Attribute) and t.attr in {"columns", "name", "names"}:
                self.use.created.update(_strings(node.value))
        self.generic_visit(node)


def column_use(code: str) -> ColumnUse | None:
    """None if the code doesn't parse (the sandbox will report the SyntaxError)."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None
    v = _Visitor()
    v.visit(tree)
    return v.use


def _looks_like_column(name: str, known: set[str]) -> bool:
    """Strings also pick ROWS: totals['EIRE'], by_month['2011-11']. Only names
    shaped like our columns (lowercase snake_case) or close to a real one
    ('Revenue', 'Price') are treated as columns."""
    return bool(SNAKE.match(name)) or closest(name, known) is not None


def closest(name: str, known) -> str | None:
    """The real column most like `name`, case ignored ('Price' -> 'unit_price')."""
    lower = {k.lower(): k for k in known}
    match = difflib.get_close_matches(name.lower().replace(" ", "_"), list(lower), n=1)
    return lower[match[0]] if match else None


def _created(name: str, created: set[str]) -> bool:
    if name in created:
        return True
    return any(c.startswith("*") and name.endswith(c[1:]) for c in created)   # merge suffixes


def unknown_columns(code: str) -> dict[str, int] | None:
    """Columns read but neither in the loaded tables nor created: {name: line}.
    None when the check can't tell (no parse, a table name in a variable, unknown table)."""
    use = column_use(code)
    tables = dictionary.tables()
    if use is None or use.dynamic_tables or not use.tables or not use.tables <= set(tables):
        return None
    known = {c for t in use.tables for c in tables[t]["columns"]}
    return {n: line for n, line in use.read.items()
            if n not in known and not _created(n, use.created) and _looks_like_column(n, known)}


def explain(unknown: dict[str, int], code: str) -> str:
    """The message for the Analyst: what's wrong, and which columns exist."""
    use = column_use(code)
    tables = dictionary.tables()
    known = sorted({c for t in use.tables for c in tables[t]["columns"]})
    parts = []
    for name, line in unknown.items():
        close = closest(name, known)
        hint = f" (did you mean '{close}'?)" if close else ""
        parts.append(f"'{name}' at line {line}{hint}")
    listing = "; ".join(f"{t}: {', '.join(tables[t]['columns'])}" for t in sorted(use.tables))
    return (f"unknown column {', '.join(parts)}: not in the tables loaded and not created "
            f"by the code. Columns that exist: {listing}")
