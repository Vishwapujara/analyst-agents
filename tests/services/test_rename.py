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


def test_expand_works_with_the_version_before_it_both_ways():
    written = common.answer_fields("It was 1.")                       # R1 writes both
    assert OLD_READER(written) == "It was 1."                          # rollback to before R1
    assert common.read_answer(OLD_WRITER("It was 2.")) == "It was 2."  # canary: old writer, R1 reader
    assert common.read_answer(written) == "It was 1."


def test_nothing_is_written_for_a_run_without_an_answer():
    assert common.answer_fields(None) == {}
