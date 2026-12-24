# ruff: noqa: RUF002
"""A Synodal psalm numbers its heading, and no English verse answers to it.

«Пс. 50:1» is «Начальнику хора. Псалом Давида» — the heading of Hebrew
Psalm 51. The inverse table has no entry for such a verse, and the
absence was read as "both systems agree": the number was taken for a
Hebrew one, remapped again, and the Russian reader's card opened a verse
of Psalm 49 under the label 50:1. Found in the review of 2026-12-22;
sixty-six verses in sixty-two psalms, every one of them a heading.
"""

import pytest

from app.api.v1 import scripture
from app.services.bible.psalm_numbering import (
    _inverse_table,
    as_reference_numbering,
    renumber_between,
    superscription_verses,
)
from app.services.bible.references import BibleRef


@pytest.mark.parametrize(("chapter", "verse"), [(50, 1), (50, 2), (11, 1), (17, 1), (41, 1), (3, 1)])
def test_a_heading_names_no_reference_verse(chapter: int, verse: int) -> None:
    assert as_reference_numbering(BibleRef("psalms", chapter, verse), "ru") == ()
    assert renumber_between(BibleRef("psalms", chapter, verse), source_locale="ru", target_locale="en") == ()


def test_the_card_asks_the_edition_for_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[BibleRef] = []
    monkeypatch.setattr(scripture, "fetch_verse", lambda ref, _locale: asked.append(ref) or "другой псалом")
    assert scripture._verse(BibleRef("psalms", 50, 1), "ru") == (None, "")
    assert scripture._verse(BibleRef("psalms", 50, 1, 2), "ru") == (None, "")
    assert asked == []


@pytest.mark.parametrize(
    ("written", "locale", "reference"),
    [
        ((3, 1, 9), "ru", (3, 1, 8)),
        ((50, 1, 21), "ru", (51, 1, 19)),
        ((50, 1, 3), "ru", (51, 1)),
        ((51, 1, 21), "de", (51, 1, 19)),
        ((3, 1, 9), "de", (3, 1, 8)),
    ],
)
def test_a_range_that_starts_on_the_heading_is_the_psalm(
    written: tuple[int, ...], locale: str, reference: tuple[int, ...]
) -> None:
    """«Пс. 3:1-9» is the whole psalm: only the heading has no counterpart."""
    assert as_reference_numbering(BibleRef("psalms", *written), locale) == (BibleRef("psalms", *reference),)


@pytest.mark.parametrize(
    ("ru", "de"),
    [
        ((50, 1), (51, 1)),
        ((50, 1, 2), (51, 1, 2)),
        ((50, 1, 21), (51, 1, 21)),
        ((50, 1, 3), (51, 1, 3)),
        ((3, 1), (3, 1)),
    ],
)
def test_two_editions_that_number_the_heading_agree_on_it(ru: tuple[int, ...], de: tuple[int, ...]) -> None:
    russian, german = BibleRef("psalms", *ru), BibleRef("psalms", *de)
    assert renumber_between(russian, source_locale="ru", target_locale="de") == (german,)
    assert renumber_between(german, source_locale="de", target_locale="ru") == (russian,)


@pytest.mark.parametrize(
    ("written", "reference"),
    [
        ((50, 3), (51, 1)),
        ((22, 1), (23, 1)),
        ((15, 10), (16, 10)),
        ((109, 1), (110, 1)),
        ((1, 1), (1, 1)),
        ((150, 6), (150, 6)),
    ],
)
def test_the_psalms_own_verses_still_open(written: tuple[int, int], reference: tuple[int, int]) -> None:
    assert as_reference_numbering(BibleRef("psalms", *written), "ru") == (BibleRef("psalms", *reference),)


def test_every_verse_without_an_answer_is_a_heading() -> None:
    """The table's holes are the headings, all of them and nothing else —
    counted against the German table, which was derived on its own."""
    numbered: dict[int, set[int]] = {}
    hebrew_of: dict[int, int] = {}
    for key, answers in _inverse_table().items():
        chapter, verse = map(int, key.split("."))
        numbered.setdefault(chapter, set()).add(verse)
        hebrew_of.setdefault(chapter, answers[0][0])
    holes = {c: sorted(set(range(1, max(v) + 1)) - v) for c, v in numbered.items()}
    for chapter, missing in holes.items():
        assert missing == list(range(1, len(missing) + 1)), chapter
        if missing:
            assert len(missing) == superscription_verses(hebrew_of[chapter]), chapter
    assert sum(map(len, holes.values())) == 66
