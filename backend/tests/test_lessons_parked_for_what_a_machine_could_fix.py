# ruff: noqa: RUF001, RUF002
# Cyrillic and Latin side by side is the subject matter here, not a typo.
"""Eleven lessons of the Acts course that would not publish, 2026-12-28.

The course sat in ``publishing`` with eleven lesson bodies parked for
review, and "Translate now" did nothing thirteen times over: a parked
row is not asked again, and at temperature 0 asking again writes the
same text. Read against their Russian source, the eleven came apart
into four kinds, and each kind is here with the sentence it happened on.

* A marker of the prompt's own fence left standing after the answer.
* A Cyrillic word spelled with a Latin look-alike letter.
* Two correct translations refused: a citation read across two table
  cells, and a general whose three-letter Russian name was invisible.
* Names the table already knew and the model was never shown.

Every string is quoted from the lessons as they stood in production.
"""

from __future__ import annotations

from app.services.translation.gemini import GeminiTranslationProvider
from app.services.translation.prompt import build_user_prompt
from app.services.translation.proper_names import names_to_teach, substituted_names
from app.services.translation.typography import fold_lookalike_letters
from app.services.translation.validation import validate_translation


def _blocking(source: str, translated: str, target: str) -> set[str]:
    return {
        issue.code
        for issue in validate_translation(
            source=source,
            translated=translated,
            source_locale="ru",
            target_locale=target,  # type: ignore[arg-type]
            content_kind="html",
        )
        if issue.blocking
    }


# ---------------------------------------------------------------------
# The fence marker after the answer
# ---------------------------------------------------------------------


def test_a_closing_marker_repeated_after_the_answer_is_taken_off() -> None:
    reply = "<p>Paulus wohnt getrennt, unter der Bewachung eines Soldaten.</p>\n</details>\n===END_7484c62d73f6d926==="
    assert GeminiTranslationProvider._unwrap_echoed_fence(reply) == (
        "<p>Paulus wohnt getrennt, unter der Bewachung eines Soldaten.</p>\n</details>"
    )


def test_a_fence_the_author_wrote_is_not_ours_to_remove() -> None:
    """What the author wrote was defanged before it was sent, and it is
    not sixteen hex digits long."""
    reply = "<p>Die Datei endet mit ===_END und nicht mit ===END_DATEI===.</p>"
    assert GeminiTranslationProvider._unwrap_echoed_fence(reply) == reply


# ---------------------------------------------------------------------
# One word, one alphabet
# ---------------------------------------------------------------------

_STEPHEN_RU = "<p>Стефан начинает как сын своего народа: «мужи братия и отцы! послушайте» (7:2).</p>"
_STEPHEN_UK = "<p>Стефан починає як син свого народу: «мужi браття та отцi! послухайте» (7:2).</p>"


def test_a_latin_i_inside_a_ukrainian_word_is_written_in_cyrillic() -> None:
    assert "mixed_script" in _blocking(_STEPHEN_RU, _STEPHEN_UK, "uk")
    folded = fold_lookalike_letters(_STEPHEN_UK, "uk", _STEPHEN_RU)
    assert "мужі браття та отці" in folded
    assert len(folded) == len(_STEPHEN_UK)
    assert "mixed_script" not in _blocking(_STEPHEN_RU, folded, "uk")


def test_a_word_abandoned_halfway_is_left_for_the_validator() -> None:
    """«Demтріус» is not a look-alike; it is half a word in each alphabet."""
    text = "<p>Срібляр Demтріус збурив місто.</p>"
    assert fold_lookalike_letters(text, "uk", "<p>Серебряник Димитрий возмутил город.</p>") == text


def test_a_spelling_the_author_chose_and_an_address_are_not_touched() -> None:
    source = '<p>Откройте <a href="https://example.org/Дiї">ссылку</a> на iPad-е или в приложении Sсhool.</p>'
    translated = '<p>Відкрийте <a href="https://example.org/Дiї">посилання</a> на iPad-і або в застосунку Sсhool.</p>'
    assert fold_lookalike_letters(translated, "uk", source) == translated


def test_russian_has_no_letter_for_the_dotted_i_to_become() -> None:
    assert fold_lookalike_letters("<p>мужi братия</p>", "ru", "") == "<p>мужi братия</p>"
    assert fold_lookalike_letters("<p>Мужi</p>", "de", "") == "<p>Мужi</p>"


# ---------------------------------------------------------------------
# Two correct translations that were refused
# ---------------------------------------------------------------------


def test_a_citation_is_not_read_across_two_cells_of_a_table() -> None:
    """«…auch in Rom» ends one row and «26:16» begins the next. Nobody
    cited Romans 26."""
    source = (
        "<table><tbody>\n<tr><td>23:11</td><td>Свидетельствовать и в Риме</td></tr>\n"
        "<tr><td>26:16</td><td>Служитель и свидетель</td></tr>\n</tbody></table>"
    )
    translated = (
        "<table><tbody>\n<tr><td>23:11</td><td>Zeugnis ablegen auch in Rom</td></tr>\n"
        "<tr><td>26:16</td><td>Diener und Zeuge</td></tr>\n</tbody></table>"
    )
    assert "reference_to_a_chapter_that_does_not_exist" not in _blocking(source, translated, "de")


def test_a_citation_to_a_chapter_that_does_not_exist_is_still_refused() -> None:
    source = "<p>Павел пишет об этом (Втор. 34:1).</p>"
    translated = "<p>Paulus schreibt darüber (3. Mose 34,1).</p>"
    assert "reference_to_a_chapter_that_does_not_exist" in _blocking(source, translated, "de")


def test_a_three_letter_name_in_the_source_is_a_name_the_source_used() -> None:
    """«Тит» is too short for a skeleton, so the Russian general was
    invisible and the German *Titus* arrived from nowhere — next to a
    province the edition's verse spelled its own way."""
    assert (
        substituted_names(
            "Спорят «некоторые из Киликии и Асии» (6:9). По Иосифу Флавию, римский полководец Тит "
            "напоминал иудеям, что Рим позволил им убивать чужих.",
            "Es streiten einige aus jener Provinz und aus Asien (6,9). Laut Flavius Josephus erinnerte der "
            "römische Befehlshaber Titus die Juden daran, dass Rom ihnen erlaubt habe, Fremde zu töten.",
            source_locale="ru",
            target_locale="de",
        )
        == []
    )


def test_the_province_is_kept_under_any_of_the_names_german_prints() -> None:
    for printed in ("Zilizien", "Kilikien", "Cilicien"):
        assert substituted_names(
            "Спорят некоторые из Киликии, а с ними Савл.",
            f"Es streiten einige aus {printed}, und mit ihnen Petrus.",
            source_locale="ru",
            target_locale="de",
        ) == [("Савл", "Petrus")]


def test_a_three_letter_name_kept_is_not_a_name_gone_missing() -> None:
    """Ukrainian «Юду» is Judas kept. Unread, it made «Иуды» a name gone
    missing — and half of an accusation against whatever name the
    translation happened to add."""
    assert (
        substituted_names(
            "Гамалиил ставит Февду раньше Иуды Галилеянина, и так же пишет историк.",
            "Гамаліїл ставить Февду раніше за Юду Галілеянина, і так само пише Фест.",
            source_locale="ru",
            target_locale="uk",
        )
        == []
    )


def test_the_island_called_by_its_name_in_acts_is_the_island_kept() -> None:
    """Ukrainian «Меліт» is Malta. Read as the island gone missing, it
    used to be the name the reviewer was pointed at instead of Matthias."""
    assert substituted_names(
        "Жребий пал на Матфия. В главе 28 — Мелит: ехидна и отец Публия.",
        "Жереб випав на Матвія. У розділі 28 — Меліт: гадюка та батько Публія.",
        source_locale="ru",
        target_locale="uk",
    ) == [("Матфия", "Матвія")]


# ---------------------------------------------------------------------
# Names answered with other names
# ---------------------------------------------------------------------


def test_the_procurator_of_the_forties_answered_with_the_governor_of_acts_25() -> None:
    assert substituted_names(
        "Гамалиил ставит Февду раньше Иуды Галилеянина, а Февда у Иосифа Флавия действовал при Фаде.",
        "Гамаліїл ставить Февду раніше за Юду Галілеянина, а Февда у Йосифа Флавія діяв за Феста.",
        source_locale="ru",
        target_locale="uk",
    ) == [("Фаде", "Феста")]


def test_the_dalmatian_island_answered_with_a_city_in_asia() -> None:
    assert substituted_names(
        "Меньшинство предлагало другие острова, прежде всего Млет у берегов Далмации.",
        "Меншість пропонувала інші острови, насамперед Мілет біля берегів Далмації.",
        source_locale="ru",
        target_locale="uk",
    ) == [("Млет", "Мілет")]


_OVERVIEW = (
    "<tr><td>1</td><td>Молитва в горнице, Матфий вместо Иуды</td></tr>"
    "<tr><td>9</td><td>Пётр в Лидде (Эней) и Иоппии (Тавифа)</td></tr>"
    "<p>Павел там работал «ночью и днем», и из Филипп ему успели прислать помощь. "
    "Невиновным его признают Лисий, Фест и Агриппа.</p>"
)


def test_the_model_is_shown_the_names_before_it_answers() -> None:
    taught = dict(names_to_teach(_OVERVIEW, source_locale="ru", target_locale="uk"))
    assert taught["Матфий"] == "Матій"
    assert taught["Тавифа"] == "Тавіта"
    assert taught["Филиппы"] == "Филипи"
    assert taught["Лисий"] == "Лісій"
    assert dict(names_to_teach(_OVERVIEW, source_locale="ru", target_locale="en"))["Тавифа"] == "Tabitha"


def test_a_word_that_is_two_people_is_not_decided_for_the_model() -> None:
    """«Иаков» is James and Jacob. A hint that picked one would be the
    substitution this table exists to catch."""
    taught = dict(
        names_to_teach("Иаков убит мечом, а Бог Иакова хранит Петра.", source_locale="ru", target_locale="en")
    )
    assert "Иаков" not in taught
    assert taught["Пётр"] == "Peter"


def test_the_prompt_carries_the_names_and_not_a_neighbour_who_got_one_wrong() -> None:
    prompt = build_user_prompt(
        text=_OVERVIEW,
        content_kind="html",
        context=None,
        source_locale="ru",
        target_locale="uk",
        term_memory=(("Матфий", "Матвій"), ("Аппиева площадь", "Аппієва площа")),
    )
    assert "Матфий → Матій" in prompt
    assert "Матфий → Матвій" not in prompt
    assert "Аппиева площадь → Аппієва площа" in prompt


def test_a_text_that_names_nobody_gets_no_block() -> None:
    prompt = build_user_prompt(
        text="Откройте урок и ответьте на вопросы.",
        content_kind="plain",
        context=None,
        source_locale="ru",
        target_locale="uk",
    )
    assert "People and places of the Bible" not in prompt
