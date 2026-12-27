"""The report (step 2.7): a fixed template, filled in by code.

    r = build_report(ReportInput(question, plan, code, result, notes=[...]), sentence)
    r.markdown        the report: answer, result table, chart, method,
                      definitions, assumptions and limitations, code, run details
    r.files           {"report.md": ..., "chart.png": ...}  for the Storage server

Only the 1-2 sentence answer is written by a model (or by a template, see
sentence.py); everything else comes from the plan, the result and the
dictionary, so every report has the same verifiable parts (design 0.3, FR-3).

Charts are drawn by our code from the result table, chosen by rules, never by
the Analyst: a line for months, bars for a ranking of 2+ rows, nothing for a
single number.

The Reviewer's notes are noisy (ADR-13: many restate the result), so only
notes about exclusions, partial periods and limitations are kept.
"""

import io
import re
from datetime import date
from dataclasses import dataclass, field

from agents.planner import Plan
from agents.writer.numbers import is_number, kind, label, show
from data import dictionary

MAX_ROWS = 50                     # rows shown in the result table
LABEL_COLUMNS = ("description", "country", "customer_id", "stock_code", "day_of_week")
# A note is kept only if it is about one of these (ADR-13: the rest restate the result).
USEFUL_NOTE = re.compile(r"exclud|missing|dropped|partial|only up to|ends on|not linked|"
                         r"limitation|unspecified|guest|approximat|caution", re.IGNORECASE)
RETURNS_DATED = ("Returns are counted in the period they happened, not the period of the "
                 "original sale (the data doesn't link them).")


@dataclass
class ReportInput:
    question: str
    plan: Plan
    code: str
    result: dict | None
    notes: list[str] = field(default_factory=list)      # the approving Reviewer's
    run: dict = field(default_factory=dict)             # run details for the footer


@dataclass
class Report:
    markdown: str
    sentence: str
    chart: bytes | None = None

    @property
    def files(self) -> dict[str, str | bytes]:
        files: dict[str, str | bytes] = {"report.md": self.markdown}
        if self.chart:
            files["chart.png"] = self.chart
        return files


# --- reading the result ------------------------------------------------------------

def rows_of(result: dict | None) -> tuple[list[str], list[list]]:
    """(columns, rows) for any result; a dict is one row per key (Measure, Value)."""
    if result is None:
        return [], []
    kind_ = result.get("type")
    if kind_ == "dataframe":
        cols = [str(c) for c in result["columns"]]
        keep = [i for i, c in enumerate(cols) if c != "index"]     # reset_index() leftovers
        return [cols[i] for i in keep], [[r[i] for i in keep] for r in result["rows"]]
    if kind_ == "json" and isinstance(result["value"], dict):
        return ["Measure", "Value"], [[k, v] for k, v in result["value"].items()]
    if kind_ == "scalar":
        return ["Measure", "Value"], [["result", result["value"]]]
    return [], []


def _cell(col: str, row: list, i: int) -> str:
    """A cell, formatted by its column's name (or, for Measure/Value, by the measure's)."""
    v = row[i]
    if col == "Value":
        return show(row[0], v)
    if col == "Measure":
        return label(v)
    return show(col, v)


def result_table(result: dict | None) -> str:
    cols, rows = rows_of(result)
    if not cols:
        return "_No result._"
    head = "| " + " | ".join(label(c) if c not in ("Measure", "Value") else c for c in cols) + " |"
    sep = "|" + "|".join("---:" if _numeric_column(c, rows, i) else "---" for i, c in enumerate(cols)) + "|"
    body = ["| " + " | ".join(_cell(c, r, i).replace("|", "\\|") for i, c in enumerate(cols)) + " |"
            for r in rows[:MAX_ROWS]]
    more = [f"\n_{len(rows) - MAX_ROWS} more rows not shown._"] if len(rows) > MAX_ROWS else []
    if result and result.get("truncated"):
        more.append("\n_The result was cut to its first rows by the sandbox._")
    return "\n".join([head, sep, *body, *more])


def _numeric_column(col: str, rows: list[list], i: int) -> bool:
    return col == "Value" or (kind(col) != "identifier" and any(is_number(r[i]) for r in rows))


# --- the chart (rules, not a model) --------------------------------------------------

def chart_spec(plan: Plan, result: dict | None) -> tuple[str, str, str] | None:
    """(kind, label column, value column) or None. Rules:
    months -> line; a ranking or breakdown of 2+ rows -> horizontal bars; else none."""
    if result is None or result.get("type") != "dataframe":
        return None
    cols, rows = rows_of(result)
    if len(rows) < 2:
        return None
    value = plan.answer if plan.answer in cols else next(
        (c for c in cols if kind(c) in ("money", "number", "percent")
         and all(is_number(r[cols.index(c)]) for r in rows)), None)
    if value is None:
        return None
    if "month" in cols:
        return "line", "month", value
    name = next((c for c in LABEL_COLUMNS if c in cols), None)
    return ("bar", name, value) if name else None


# Colours and marks from the dataviz guidance: one series, one hue; text in
# text inks, never the series colour; hairline solid grid; thin bars, 2px line.
SERIES = "#257de0"
TEXT, TEXT_2, GRID = "#191919", "#666666", "#e6e6e6"


def partial_month() -> str | None:
    """The data's last month if it is cut short (Dec 2011 ends on the 9th)."""
    from calendar import monthrange
    end = date.fromisoformat(dictionary.load()["dataset"]["coverage"]["end"])
    return None if end.day == monthrange(end.year, end.month)[1] else f"{end:%Y-%m}"


def compact(name: str, v: float) -> str:
    """Axis ticks: £0, £500K, £1.2M; 0, 20K; 5%."""
    k = kind(name)
    if k == "percent":
        return f"{v:g}%"
    sign, a = ("-" if v < 0 else ""), abs(v)
    text = (f"{a / 1e6:.1f}M" if a >= 1e6 else f"{a / 1e3:.0f}K" if a >= 1e4 else f"{a:,.0f}")
    return f"{sign}{'£' if k == 'money' else ''}{text}"


def draw_chart(plan: Plan, result: dict | None) -> bytes | None:
    spec = chart_spec(plan, result)
    if spec is None:
        return None
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter

    shape, name, value = spec
    cols, rows = rows_of(result)
    labels = [str(r[cols.index(name)])[:40] for r in rows[:MAX_ROWS]]
    values = [float(r[cols.index(value)]) for r in rows[:MAX_ROWS]]
    plt.rcParams.update({"font.size": 10, "text.color": TEXT, "axes.labelcolor": TEXT_2,
                         "xtick.color": TEXT_2, "ytick.color": TEXT_2})
    fig, ax = plt.subplots(figsize=(8, 4.5 if shape == "line" else 0.42 * len(labels) + 1.4), dpi=120)
    ticks = FuncFormatter(lambda v, _: compact(value, v))
    if shape == "line":
        partial = partial_month()
        full = [i for i, m in enumerate(labels) if m != partial]
        ax.plot([labels[i] for i in full], [values[i] for i in full], color=SERIES, linewidth=2,
                marker="o", markersize=5, solid_capstyle="round")
        if partial in labels:            # the cut-short month: hollow, dashed, and said in words
            i = labels.index(partial)
            if i > 0:
                ax.plot(labels[i - 1:i + 1], values[i - 1:i + 1], color=SERIES, linewidth=1.5, linestyle=(0, (4, 3)))
            ax.plot([labels[i]], [values[i]], marker="o", markersize=7, markerfacecolor="white",
                    markeredgecolor=SERIES, markeredgewidth=1.5, linestyle="none")
            ends = date.fromisoformat(dictionary.load()["dataset"]["coverage"]["end"])
            ax.annotate(f"partial month\n(data ends {ends.day} {ends:%b})", (i, values[i]), textcoords="offset points",
                        xytext=(-8, 12), ha="right", color=TEXT_2, fontsize=9)
        ax.set_ylim(bottom=min(0, min(values)))
        ax.yaxis.set_major_formatter(ticks)
        ax.tick_params(axis="x", rotation=60)
        ax.grid(axis="y", color=GRID, linewidth=1)
    else:
        ys = list(range(len(labels)))[::-1]                  # biggest on top
        ax.barh(ys, values, height=0.55, color=SERIES)
        ax.set_yticks(ys, labels)
        ax.xaxis.set_major_formatter(ticks)
        ax.grid(axis="x", color=GRID, linewidth=1)
        span = max(values) - min(0, min(values))
        for y, v in zip(ys, values):                         # the value at each bar's tip
            ax.text(v + span * 0.01, y, show(value, v), va="center", color=TEXT, fontsize=9)
        ax.set_xlim(right=max(values) + span * 0.25)
    ax.set_axisbelow(True)
    ax.set_title(label(value), loc="left", color=TEXT, fontsize=11)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(length=0)
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


# --- the other sections ----------------------------------------------------------------

def definitions(plan: Plan) -> list[str]:
    known = dictionary.definitions()
    return [f"**{label(n)}:** {' '.join(known[n]['formula'].split())}" for n in plan.definitions if n in known]


def limitations(inp: ReportInput) -> list[str]:
    p = inp.plan
    out = [a[:1].upper() + a[1:] for a in p.assumptions]
    if p.metric in ("revenue", "returns_value", "returned_units", "units_sold", "return_rate") and (
            "period" in (p.filters or {}) or p.group == "month"):
        out.append(RETURNS_DATED)
    _, rows = rows_of(inp.result)
    if inp.result and inp.result.get("type") == "json":
        out += [f"{label(k)}: {show(k, v)}." for k, v in rows if str(k).startswith("excluded")]
    have_partial = any("partial" in x.lower() or "only" in x.lower() for x in out)
    for n in inp.notes:
        if not USEFUL_NOTE.search(n):
            continue
        if have_partial and re.search(r"partial|only up to|ends on", n, re.IGNORECASE):
            continue                                           # already said by an assumption
        out.append(n.strip().rstrip(".") + ".")
    return list(dict.fromkeys(out))


def run_details(inp: ReportInput) -> str:
    r = inp.run
    parts = [f"Plan: {'rule-based' if inp.plan.source == 'rules' else 'model Planner'}"]
    for key, name in [("model_calls", "model calls"), ("input_tokens", "tokens in"),
                      ("send_backs", "send-backs"), ("run_id", "run")]:
        if key in r:
            parts.append(f"{name}: {r[key]:,}" if isinstance(r[key], int) else f"{name}: {r[key]}")
    return " · ".join(parts)


# --- the template ------------------------------------------------------------------------

def build_report(inp: ReportInput, sentence: str) -> Report:
    chart = draw_chart(inp.plan, inp.result)
    lines = [f"# {inp.question}", "", f"**Answer:** {sentence}", "", "## Result", "",
             result_table(inp.result), ""]
    if chart:
        lines += ["![Chart of the result](chart.png)", ""]
    if inp.plan.steps:
        lines += ["## How it was calculated", ""] + [f"{i}. {s}" for i, s in enumerate(inp.plan.steps, 1)] + [""]
    defs = definitions(inp.plan)
    if defs:
        lines += ["## Definitions", ""] + [f"- {d}" for d in defs] + [""]
    lims = limitations(inp)
    if lims:
        lines += ["## Assumptions and limitations", ""] + [f"- {x}" for x in lims] + [""]
    lines += ["## Code", "", "```python", inp.code.strip(), "```", "",
              "---", f"_{run_details(inp)}_", ""]
    return Report("\n".join(lines), sentence, chart)
