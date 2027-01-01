"""Renaming the run record's `sentence` to `answer` (7.7): what mixed versions see.

During a canary, old and new orchestrators write runs side by side and the API
(updated at once) reads them all; a rollback puts the old code back on records
the new code wrote. Each test is one pair of (writer, reader) versions.
"""

from services import common

OLD_WRITER = lambda text: {"sentence": text}            # noqa: E731  before the rename
OLD_READER = lambda item: item.get("sentence")          # noqa: E731


def test_the_wrong_way_renaming_in_one_release_loses_answers_both_ways():
    one_release_writer = lambda text: {"answer": text}  # noqa: E731  write only the new name...
    one_release_reader = lambda item: item.get("answer")  # noqa: E731  ...and read only it
    # canary: 90% of runs still done by the old version, read by the new API
    assert one_release_reader(OLD_WRITER("It was 1.")) is None
    # rollback: the old API reads runs the new version wrote
    assert OLD_READER(one_release_writer("It was 1.")) is None


R1_READER = lambda item: item.get("answer") or item.get("sentence")   # noqa: E731


R2_WRITER = lambda text: {"answer": text, "sentence": text}   # noqa: E731  R1 and R2 wrote both


def test_migrate_reads_only_answer_and_works_with_r1_both_ways():
    written = R2_WRITER("It was 1.")
    assert R1_READER(written) == "It was 1."                           # rollback to R1
    assert OLD_READER(written) == "It was 1."                          # even to before R1
    assert common.read_answer({"answer": "It was 2.", "sentence": "It was 2."}) == "It was 2."  # R1 wrote it
    assert common.read_answer(OLD_WRITER("x")) is None    # why R2 needs the backfill: a record from before R1


def test_nothing_is_written_for_a_run_without_an_answer():
    assert common.answer_fields(None) == {}


R2_READER = lambda item: item.get("answer")       # noqa: E731


def test_contract_writes_only_answer_and_a_rollback_to_r2_or_r1_still_reads_it():
    written = common.answer_fields("It was 1.")
    assert written == {"answer": "It was 1."}
    assert R2_READER(written) == R1_READER(written) == "It was 1."
    assert OLD_READER(written) is None     # the only version it can't go back to: before R1, as planned
