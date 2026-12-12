# ruff: noqa: RUF001, RUF003
"""What the English Acts course showed a reviewer on 2026-12-11.

Four defects of the verse substitution, each reproduced here on the
Russian source it came from (lessons 03, 08 and 17 of the Acts course):

* A **part of a verse** quoted inside the author's sentence was replaced
  by the whole verse, and the sentence broke: «Голос говорит: "встань,
  Петр, заколи и ешь"» came back with the narrator's "And there came a
  voice to him" inside the quotation marks.
* **Two English editions in one lesson.** Verses asked while YouVersion
  was refusing fell through to the King James file, the rest came from
  the Berean Standard Bible — "Holy Ghost" and "unto" in one quotation
  in ten.
* **A verse whose reading the lesson discusses** was replaced by an
  edition that reads it the other way: Acts 10:48 in KJV ("in the name of
  the Lord") a few lines from a paragraph explaining that the lesson's
  text says Jesus Christ.
* **Psalms cited in the Synodal numbering** were looked up as Hebrew
  numbers and never recognised; «Пс. 15:10» is Psalm 16:10 to an English
  reader.
"""

from __future__ import annotations

import pytest

import app.services.bible.api_source as api_source
import app.services.bible.substitution as sub
from app.services.bible.references import BibleRef
from app.services.bible.substitution import canonical_for_display, post_substitute, pre_substitute


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    # The bundles answer; the network is never asked.
    monkeypatch.delenv("YOUVERSION_API_KEY", raising=False)


def _refs(html: str) -> list[BibleRef]:
    _markered, subs = pre_substitute(html, "ru")
    return [s.ref for s in subs]


class TestAPartOfAVerseIsLeftToTheTranslator:
    """Lesson 08 and 17, word for word."""

    def test_a_clause_from_the_middle_of_a_verse(self) -> None:
        html = "<p>Голос говорит: «встань, Петр, заколи и ешь» (10:13).</p><p>(Деян. 10:1)</p>"
        assert _refs(html) == []

    def test_the_words_quoted_without_the_verb_that_introduces_them(self) -> None:
        # Acts 11:3 opens «говоря:» — the edition's "and said," would land
        # inside the author's own «его встретили упрёком: «…»».
        html = "<p>Его встретили упрёком: «ты ходил к людям необрезанным и ел с ними» (Деян. 11:3).</p>"
        assert _refs(html) == []

    def test_the_opening_of_a_verse_inside_a_sentence(self) -> None:
        html = "<p>После Пятидесятницы верующие «каждый день единодушно пребывали в храме» (Деян. 2:46).</p>"
        assert _refs(html) == []

    def test_a_quotation_marked_as_cut(self) -> None:
        html = "<p>«…ибо слышали их говорящих языками и величающих Бога» (Деян. 10:46).</p>"
        assert _refs(html) == []

    def test_the_whole_verse_is_still_the_verse(self) -> None:
        # Lesson 08's list item, Synodal word for word.
        html = (
            "<li><strong>Вывод Петра.</strong> «Кто может запретить креститься водою тем, которые, "
            "как и мы, получили Святого Духа?» (Деян. 10:47).</li>"
        )
        assert _refs(html) == [BibleRef("acts", 10, 47)]

    def test_a_dropped_conjunction_does_not_make_it_a_part(self) -> None:
        # «И» and «Между тем» open verses and fall away when a verse is
        # quoted on its own; the verse is still whole.
        assert _refs("<p>«Рассеявшиеся ходили и благовествовали слово» (Деян. 8:4).</p>") == [BibleRef("acts", 8, 4)]
        assert _refs("<p>«Был глас к нему: встань, Петр, заколи и ешь» (Деян. 10:13).</p>") == [
            BibleRef("acts", 10, 13)
        ]


_PARAGRAPH_ABOUT_10_48 = (
    "<details><summary>О тексте: 10:48</summary>"
    "<p>В 10:48 Синодальный читает «во имя Иисуса Христа». Так читают и критическое греческое "
    "издание, и славянский текст. Византийский текст и Textus Receptus читают «во имя Господа».</p>"
    "</details>"
)
_QUOTING_10_48 = (
    "<p>«И велел им креститься во имя Иисуса Христа. Потом они просили его пробыть у них "
    "несколько дней» (Деян. 10:48).</p>"
)


class TestAVerseWhoseReadingTheLessonDiscusses:
    def test_is_substituted_where_nobody_discusses_it(self) -> None:
        assert _refs(_QUOTING_10_48) == [BibleRef("acts", 10, 48)]

    def test_is_left_in_the_authors_words_where_the_lesson_does(self) -> None:
        # The remark sits in a toggle below the quotation, as in lesson 08.
        assert _refs(_QUOTING_10_48 + _PARAGRAPH_ABOUT_10_48) == []

    def test_only_that_verse(self) -> None:
        html = (
            _QUOTING_10_48 + "<p>«Кто может запретить креститься водою тем, которые, как и мы, получили Святого Духа?» "
            "(Деян. 10:47).</p>" + _PARAGRAPH_ABOUT_10_48
        )
        assert _refs(html) == [BibleRef("acts", 10, 47)]


class TestOneEnglishEdition:
    """A refusal is not a reason to finish the lesson in another edition."""

    _REF = BibleRef("acts", 10, 48)

    def test_a_verse_refused_this_minute_is_waited_for(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("YOUVERSION_API_KEY", "test-key")
        monkeypatch.setattr(sub, "fetch_verse", lambda ref, locale: None)  # 429: nothing remembered
        assert canonical_for_display(self._REF, "en") is None

    def test_the_withheld_verse_holds_the_row_back(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("YOUVERSION_API_KEY", "test-key")
        monkeypatch.setattr(sub, "fetch_verse", lambda ref, locale: None)
        markered, subs = pre_substitute(_QUOTING_10_48, "ru")
        withheld: list[BibleRef] = []
        english = post_substitute(markered, subs, "en", withheld=withheld)
        assert withheld == [self._REF]
        assert "name of the Lord" not in english

    def test_a_verse_the_edition_does_not_carry_still_comes_from_the_file(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("YOUVERSION_API_KEY", "test-key")
        monkeypatch.setattr(sub, "fetch_verse", lambda ref, locale: None)
        monkeypatch.setitem(api_source._cache, ("en", "ACT.10.48"), None)  # a remembered 404
        assert "baptized" in (canonical_for_display(self._REF, "en") or "")

    def test_without_a_key_every_verse_comes_from_the_file(self) -> None:
        assert "baptized" in (canonical_for_display(self._REF, "en") or "")


class TestAPsalmCitedInTheSynodalNumbering:
    _HTML = "<p>«ибо Ты не оставишь души моей в аде и не дашь святому Твоему увидеть тление» (Пс. 15:10).</p>"

    def test_is_recognised_as_the_psalm_it_is(self) -> None:
        assert _refs(self._HTML) == [BibleRef("psalms", 16, 10)]

    def test_reaches_an_english_reader_as_psalm_16(self) -> None:
        markered, subs = pre_substitute(self._HTML, "ru")
        english = post_substitute(markered, subs, "en")
        assert "leave my soul in hell" in english
        assert "16:10" in english
        assert "15:10" not in english
