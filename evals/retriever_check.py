"""Measure the Retriever (step 2.4): does it find the tables a question needs?

    uv run python -m evals.retriever_check            # eval questions + tricky phrasings
    uv run python -m evals.retriever_check --verbose  # plus why each table was chosen

No model, so this runs in a second and costs nothing. Scores:
  recall      share of the needed tables found. A MISSING table makes the
              answer wrong (no return_lines = gross, not net revenue), so
              this is the number that matters.
  extra       tables chosen but not needed: only costs prompt tokens
  unsure      the Retriever flagged it (would go to a fallback, if one existed)
  wrong+sure  missed a table AND was confident: the failures a fallback
              could never catch, since nothing asks for help
For questions needing data we don't have (not_in_data), the good outcome is
"unsure" (or an early exit); a confident table list is a miss.
"""

import argparse

import yaml

from agents.retriever import check_retrieval, retrieve
from evals.gold import load_questions
from pathlib import Path

TRICKY = Path(__file__).with_name("retriever_tricky.yaml")


def cases() -> list[dict]:
    evals = [q | {"set": "eval"} for q in load_questions()]
    tricky = [q | {"set": "tricky"} for q in yaml.safe_load(TRICKY.read_text())["questions"]]
    return evals + tricky


def judge(q: dict, r) -> dict:
    """What happened to one question, as numbers that add up."""
    if q.get("kind") == "refusal" or q.get("not_in_data"):
        caught = bool(r.early_exit or r.unsure)
        return {"needed": 0, "found": 0, "extra": len(r.tables), "unsure": bool(r.unsure),
                "ok": caught, "wrong_sure": not caught}
    need = set(q["tables"])
    found = need & set(r.tables)
    missed = bool(need - found)
    return {"needed": len(need), "found": len(found), "extra": len(set(r.tables) - need),
            "unsure": bool(r.unsure), "ok": not missed and not r.early_exit,
            "wrong_sure": (missed or bool(r.early_exit)) and not r.unsure}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    rows = []
    print(f"{'q':4} {'ok':3} {'unsure':22} {'tables':40} expected")
    for q in cases():
        r = retrieve(q["question"])
        failed = [c.name for c in check_retrieval(r) if not c.passed]
        j = judge(q, r)
        rows.append((q, j))
        expected = ("refuse" if q.get("kind") == "refusal" else
                    "not in data" if q.get("not_in_data") else ", ".join(q["tables"]))
        shown = "early exit" if r.early_exit else ", ".join(r.tables) or "-"
        flag = ",".join(r.unsure) + (f" {r.unknown_words}" if r.unknown_words else "")
        print(f"{q['id']:4} {'yes' if j['ok'] else 'NO':3} {flag[:22]:22} {shown[:40]:40} {expected}"
              + (f"  checks failed: {failed}" if failed else ""))
        if args.verbose:
            for t, why in r.evidence.items():
                print(f"       {t}: {'; '.join(why)}")
            print(f"       definitions: {r.definitions}  columns: {r.columns}")

    for name in ("eval", "tricky"):
        part = [j for q, j in rows if q["set"] == name]
        need = sum(j["needed"] for j in part)
        print(f"\n{name}: {sum(j['ok'] for j in part)}/{len(part)} right  |  "
              f"recall {sum(j['found'] for j in part)}/{need} tables  |  "
              f"extra tables {sum(j['extra'] for j in part)}  |  "
              f"unsure {sum(j['unsure'] for j in part)}  |  "
              f"wrong but sure {sum(j['wrong_sure'] for j in part)}")


if __name__ == "__main__":
    main()
