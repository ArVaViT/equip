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


#: Lesson 08's shape: the passage named once in a heading, every
#: quotation after it cited by bare numbers, and the remark about 10:48
#: in a toggle below — whose first sentence names the verse and whose
#: later sentences carry the text-critical words.
_HEADING = "<h2>Дух сходит на язычников (Деяния 10:44–48)</h2>"
_PARAGRAPH_ABOUT_10_48 = (
    "<details><summary>О тексте: 10:48</summary>"
    "<p>В 10:48 Синодальный читает «во имя Иисуса Христа». Так читают и критическое греческое "
    "издание, и славянский текст. Византийский текст и Textus Receptus читают «во имя Господа».</p>"
    "</details>"
)
_QUOTING_10_48_BARE = (
    "<p>«И велел им креститься во имя Иисуса Христа. Потом они просили его пробыть у них несколько дней» (10:48).</p>"
)
_QUOTING_10_47_BARE = (
    "<p>«Кто может запретить креститься водою тем, которые, как и мы, получили Святого Духа?» (10:47).</p>"
)
_QUOTING_10_48 = (
    "<p>«И велел им креститься во имя Иисуса Христа. Потом они просили его пробыть у них "
    "несколько дней» (Деян. 10:48).</p>"
)


class TestAVerseWhoseReadingTheLessonDiscusses:
    def test_is_substituted_where_nobody_discusses_it(self) -> None:
        assert _refs(_HEADING + _QUOTING_10_48_BARE) == [BibleRef("acts", 10, 48)]

    def test_is_left_in_the_authors_words_where_the_lesson_does(self) -> None:
        assert _refs(_HEADING + _QUOTING_10_48_BARE + _PARAGRAPH_ABOUT_10_48) == []

    def test_a_remark_naming_the_book_reaches_a_quotation_naming_it(self) -> None:
        remark = "<p>В Деян. 10:48 византийские рукописи читают «во имя Господа».</p>"
        assert _refs(_QUOTING_10_48 + remark) == []

    def test_only_that_verse(self) -> None:
        html = _HEADING + _QUOTING_10_48_BARE + _QUOTING_10_47_BARE + _PARAGRAPH_ABOUT_10_48
        assert _refs(html) == [BibleRef("acts", 10, 47)]


class TestWhatIsNotARemarkAboutAReading:
    """The first cut declined 23 whole verses in the course, ten of them
    for no reason a reader would recognise."""

    def test_the_translators_wording_is_not_a_reading(self) -> None:
        # «Синодальный», «курсив»: a translator's choice, not a manuscript's.
        remark = "<p>В 10:47 Синодальный набрал «как и мы» курсивом.</p>"
        assert _refs(_HEADING + _QUOTING_10_47_BARE + remark) == [BibleRef("acts", 10, 47)]

    def test_a_verse_mentioned_beside_a_remark_is_not_its_subject(self) -> None:
        # Lesson 08: the remark is about 10:30; 10:47 is named in the
        # sentence before, which carries no text-critical word.
        remark = (
            "<p>Те же слова стоят в пересказе Петра (10:47), так что смысл не теряется. "
            "Слова «я постился» в 10:30 есть в византийском тексте, но их нет в древнейших рукописях.</p>"
        )
        assert _refs(_HEADING + _QUOTING_10_47_BARE + remark) == [BibleRef("acts", 10, 47)]

    def test_a_bare_number_is_not_every_book_with_that_verse(self) -> None:
        # Lesson 01: a remark on Acts 1:3 by bare number declined Luke 1:3,
        # quoted with its book a few paragraphs away.
        luke = (
            "<p>«то рассудилось и мне, по тщательном исследовании всего сначала, по порядку описать тебе, "
            "достопочтенный Феофил» (Лк. 1:3).</p>"
        )
        remark = "<p>В 1:3 древнейшие рукописи читают иначе.</p>"
        assert _refs(_HEADING + luke + remark) == [BibleRef("luke", 1, 3)]

    def test_a_span_of_chapters_and_a_percentage_are_not_verses(self) -> None:
        remark = "<p>Рукописи делят книгу на части 10:1–10:47; разночтений здесь 10,47%.</p>"
        assert _refs(_HEADING + _QUOTING_10_47_BARE + remark) == [BibleRef("acts", 10, 47)]


#: Lesson 16 of the Acts course (the farewell at Miletus), verbatim.
_LESSON_16_EPIGRAPH = (
    "<blockquote>«Но я ни на что не взираю и не дорожу своею жизнью, только бы с радостью совершить "
    "поприще мое и служение, которое я принял от Господа Иисуса, проповедать Евангелие благодати "
    "Божией» (Деян. 20:24).</blockquote>"
)
_LESSON_16_PRAYER = "<p>«Сказав это, он преклонил колени свои и со всеми ими помолился» (20:36).</p>"
_LESSON_16_MINOR_PLACES = (
    '<details class="callout callout-toggle" data-callout="toggle"><summary>О тексте: мелкие места в '
    "главах 20–21</summary>\n<p>✅ <strong>Факт.</strong> В нескольких местах этих глав Синодальный "
    "идёт за поздним византийским текстом. «Побывав в Трогиллии» (20:15) и «с радостью» (20:24) есть "
    "в византийском тексте, но нет в критическом греческом тексте; нет их и в переводе под ред. еп. "
    "Кассиана: «только бы совершить поприще мое».</p>\n</details>"
)
_LESSON_16_SHEPHERDS = (
    "<p>О пастырях: «Итак внимайте себе и всему стаду, в котором Дух Святый поставил вас "
    "блюстителями, пасти Церковь Господа и Бога, которую Он приобрел Себе Кровию Своею» (20:28).</p>"
)
_LESSON_16_THREE_READINGS = (
    '<details class="callout callout-toggle" data-callout="toggle"><summary>О тексте: «Церковь Господа '
    "и Бога» (20:28) — три чтения</summary>\n<p>✅ <strong>Факт.</strong> В этом стихе рукописи "
    "расходятся. Синайский и Ватиканский кодексы читают «Церковь Божию». Ряд других древних "
    "рукописей, в том числе папирус P74 и Кодекс Безы, — «Церковь Господню». Поздние византийские "
    "рукописи и славянская Библия — «Церковь Господа и Бога». Синодальный взял третье чтение.</p>\n"
    "</details>"
)


class TestLesson16:
    """Two places the review of the narrowed gate found it missing."""

    def test_a_bare_remark_reaches_a_quotation_of_the_lessons_book(self) -> None:
        # «с радостью» (20:24): the remark cites bare, the epigraph names Acts.
        html = _LESSON_16_EPIGRAPH + _LESSON_16_PRAYER + _LESSON_16_MINOR_PLACES
        assert _refs(html) == [BibleRef("acts", 20, 36)]

    def test_without_the_remark_the_epigraph_is_substituted(self) -> None:
        assert _refs(_LESSON_16_EPIGRAPH + _LESSON_16_PRAYER) == [BibleRef("acts", 20, 24), BibleRef("acts", 20, 36)]

    def test_a_toggle_discusses_the_verse_its_summary_names(self) -> None:
        # The lesson's main text-critical question: 20:28 is named only in
        # the toggle's summary, the paragraph under it names no verse.
        html = _LESSON_16_EPIGRAPH + _LESSON_16_SHEPHERDS + _LESSON_16_THREE_READINGS
        assert BibleRef("acts", 20, 28) not in _refs(html)
        assert BibleRef("acts", 20, 28) in _refs(_LESSON_16_EPIGRAPH + _LESSON_16_SHEPHERDS)

    def test_an_abbreviation_does_not_end_the_remark(self) -> None:
        # «…под ред. еп. Кассиана: «только бы…» (20:24)»: cut at «еп.», the
        # sentence with the verse loses the words that make it a remark.
        from app.services.bible.substitution import _sentences

        assert len(_sentences("Нет их и в переводе под ред. еп. Кассиана. Б. Мецгер считал иначе (ср. 20:24).")) == 2


class TestLesson01:
    def test_luke_quoted_in_a_lesson_on_acts_is_still_luke(self) -> None:
        html = (
            "<p>«то рассудилось и мне, по тщательном исследовании всего сначала, по порядку описать тебе, "
            "достопочтенный Феофил» (Лк. 1:3).</p>"
            + _LESSON_16_PRAYER.replace("(20:36)", "(Деян. 20:36)")
            + "<p>«Кто может запретить креститься водою тем, которые, как и мы, получили Святого Духа?» (10:47).</p>"
            + "<p>В 1:3 древнейшие рукописи Деяний читают иначе.</p>"
        )
        assert BibleRef("luke", 1, 3) in _refs(html)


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


class TestTheDailyChallengeQuotesOneEdition:
    """The generator is handed the edition the reader is shown, by the same rule."""

    def test_a_refused_verse_is_not_fetched_from_the_file(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from app.services.daily_challenge import orchestrator

        monkeypatch.setenv("YOUVERSION_API_KEY", "test-key")
        monkeypatch.setattr(sub, "fetch_verse", lambda ref, locale: None)  # 429
        en, _ru = orchestrator._fetch_canonical_texts("Acts", 10, 48, 48)
        assert en is None

    def test_without_a_key_the_file_still_answers(self) -> None:
        from app.services.daily_challenge import orchestrator

        en, _ru = orchestrator._fetch_canonical_texts("Acts", 10, 48, 48)
        assert en is not None
        assert "baptized" in en


class TestLesson18:
    def test_a_remark_naming_no_verse_is_about_the_lessons_verse_not_the_epistle(self) -> None:
        # «…поправку греческого текста, которой нет в рукописях» follows a
        # sentence citing Acts 26:20 bare and Galatians 1:22 by name; the
        # emendation is to Acts 26:20.
        html = (
            "<p>⚖️ <strong>Спорно.</strong> Павел говорит, что проповедовал «всей земле Иудейской» (26:20), "
            "а в послании пишет: «Церквам Христовым в Иудее лично я не был известен» (Гал. 1:22). "
            "Даже Рамзи, защитник точности Луки, признавал здесь трудность и принимал поправку греческого "
            "текста, которой нет в рукописях.</p><p>(Деян. 26:1)</p>"
        )
        from app.services.bible.substitution import _readings_under_discussion

        assert BibleRef("galatians", 1, 22) in _refs(html)
        assert (26, 20) in _readings_under_discussion(html, "ru").bare


class TestAQuotationThatRunsPastItsVerse:
    """The mirror of a part: the author quoted on into the next verse, and
    the shorter verse substituted for it dropped the rest."""

    def test_lesson_13_a_range_resolved_to_its_first_verse(self) -> None:
        html = (
            "<p>Весть та же, а начинает Павел совсем с другого, он три субботы говорил «из Писаний» (Деян. 17:2).</p>"
            "<p>«Павел, по своему обыкновению, вошел к ним и три субботы говорил с ними из Писаний, открывая и "
            "доказывая им, что Христу надлежало пострадать и воскреснуть из мертвых» (17:2–3).</p>"
        )
        assert BibleRef("acts", 17, 2) not in _refs(html)

    def test_lesson_07_the_second_half_is_the_next_verse(self) -> None:
        html = (
            "<p>«В Дамаске областной правитель царя Ареты стерег город Дамаск, чтобы схватить меня; и я в "
            "корзине был спущен из окна по стене» (2 Кор. 11:32).</p>"
        )
        assert _refs(html) == []

    def test_lesson_10_one_word_of_the_next_verse(self) -> None:
        html = (
            "<p>«Но Савл, он же и Павел, исполнившись Духа Святого и устремив на него взор, сказал…» (Деян. 13:9).</p>"
        )
        assert _refs(html) == []

    def test_lesson_04_more_in_front_is_where_editions_cut_the_verse(self) -> None:
        html = (
            "<blockquote>«И нет ни в ком ином спасения, ибо нет другого имени под небом, данного человекам, "
            "которым надлежало бы нам спастись» (Деян. 4:12).</blockquote>"
        )
        assert _refs(html) == [BibleRef("acts", 4, 12)]

    def test_a_last_word_spelled_another_way_is_not_more(self) -> None:
        html = "<p>«А ученики исполнялись радости и Духа Святого» (Деян. 13:52).</p>"
        assert _refs(html) == [BibleRef("acts", 13, 52)]

    def test_a_spelling_variant_does_not_also_excuse_a_word_past_the_verse(self) -> None:
        html = "<p>«А ученики исполнялись радости и Духа Святого и сказал» (Деян. 13:52).</p>"
        assert _refs(html) == []
