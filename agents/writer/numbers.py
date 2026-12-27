"""How numbers are shown in a report (step 2.7), decided by the value's NAME.

    show("net_revenue", 7590460.61)   '£7,590,460.61'
    show("return_rate_pct", 3.6412)    '3.64%'
    show("order_count", 18223)         '18,223'
    show("customer_id", 18102.0)       '18102'        identifiers are never formatted

One module on purpose: the report's tables and the Writer's number check
(every number in the text must appear in the output, NFR-1) must agree on
what a number looks like.
"""

import math

PERCENT = ("pct", "percent", "share", "rate")
MONEY = ("revenue", "sales", "returns_value", "spend", "spent", "value", "aov",
         "average_order_value", "price")
IDENTIFIER_SUFFIXES = ("_id", "_code", "invoice")


def kind(name: str) -> str:
    """percent | money | identifier | number"""
    n = str(name).lower()
    if n.endswith(IDENTIFIER_SUFFIXES) or n in ("index", "year"):
        return "identifier"
    if any(w in n for w in PERCENT) or "%" in n:
        return "percent"
    if any(w in n for w in MONEY):
        return "money"
    return "number"


def is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and not math.isnan(v)


def show(name: str, v) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "–"
    if not is_number(v):
        return str(v)
    k = kind(name)
    if k == "identifier":
        return str(int(v)) if float(v).is_integer() else str(v)
    if k == "percent":
        return f"{v:,.2f}%"
    if k == "money":
        return f"£{v:,.2f}"
    return f"{int(v):,}" if float(v).is_integer() else f"{v:,.2f}"


def label(name: str) -> str:
    """net_revenue -> 'Net revenue', return_rate_pct -> 'Return rate (%)'."""
    words = str(name).replace("_", " ").strip()
    if words.endswith(" pct"):
        words = words[:-4] + " (%)"
    return words[:1].upper() + words[1:]
