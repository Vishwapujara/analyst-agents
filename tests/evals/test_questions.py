"""The eval set itself: well-formed, covers every tag, and agrees with the dictionary."""

from collections import Counter

from data import dictionary
from evals.gold import load_questions

QUESTIONS = load_questions()
TAGS = {"sales", "customers", "returns", "dates", "unanswerable"}
KINDS = {"number", "ranking", "table", "refusal"}


def test_thirty_questions_with_unique_ids():
    ids = [q["id"] for q in QUESTIONS]
    assert len(ids) == 30
    assert len(set(ids)) == 30


def test_fields_are_valid():
    for q in QUESTIONS:
        assert q["question"].strip()
        assert set(q["tags"]) <= TAGS, q["id"]
        assert q["kind"] in KINDS, q["id"]
        if q["kind"] == "ranking":
            assert q["top_n"] >= 1, q["id"]


def test_every_tag_is_covered():
    counts = Counter(tag for q in QUESTIONS for tag in q["tags"])
    for tag in TAGS:
        assert counts[tag] >= 4, f"only {counts[tag]} '{tag}' questions"


def test_some_questions_combine_tags():
    assert sum(len(q["tags"]) > 1 for q in QUESTIONS) >= 10


def test_refusals_match_the_dictionary():
    reasons = dictionary.load()["unanswerable"]
    for q in QUESTIONS:
        assert (q["kind"] == "refusal") == ("unanswerable" in q["tags"]), q["id"]
        if q["kind"] == "refusal":
            assert q["reason"] in reasons, q["id"]


def test_definitions_exist_in_the_dictionary():
    approved = dictionary.definitions()
    for q in QUESTIONS:
        for d in q.get("definition", []):
            assert d in approved, f"{q['id']}: '{d}' is not an approved definition"
