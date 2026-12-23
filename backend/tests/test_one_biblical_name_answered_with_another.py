# ruff: noqa: RUF001
# Cyrillic and Latin side by side is the subject matter here, not a typo.
"""The nine failures three native editors found, and the prose around them.

Every source string below is quoted from the live catalogue, and every
translation is either what production actually served or — where the
defect sits in a chapter nobody has published since — the wording the
editors reported. The point of writing them out is that a later edit to
the table cannot quietly stop catching one of them.

The negative half matters at least as much. A check that flags correct
prose gets switched off by a person and is worth less than nothing, so
the rows that must stay quiet are here too: a name transliterated three
ways, a German Bible citing *1. Mose* where the Russian cites «Бытие»,
the same lesson's city called by its own name, and the four rows the
first measurements got wrong.
"""

from __future__ import annotations

import pytest

from app.services.translation.proper_names import named_in, substituted_names
from app.services.translation.validation import validate_translation

# ---------------------------------------------------------------------
# The five the check is built to see
# ---------------------------------------------------------------------


def test_a_synagogue_ruler_answered_with_the_other_one_from_the_same_chapter() -> None:
    """Acts 18:8. Crispus believes; Sosthenes is beaten in verse 17."""
    assert substituted_names(
        "Сам начальник синагоги Крисп уверовывает.",
        "Der Synagogenvorsteher Sosthenes selbst kommt zum Glauben.",
        source_locale="ru",
        target_locale="de",
    ) == [("Крисп", "Sosthenes")]


def test_the_apostle_chosen_to_replace_judas_answered_with_the_evangelist() -> None:
    """Matthias is elected in Acts 1. Matthew wrote a Gospel."""
    assert substituted_names(
        "Избрание Матфия восстанавливает символическое число «нового Израиля».",
        "Die Wahl des Matthäus stellt die symbolische Zahl des „neuen Israel“ wieder her.",
        source_locale="ru",
        target_locale="de",
    ) == [("Матфия", "Matthäus")]


def test_the_same_apostle_is_answered_with_the_evangelist_in_ukrainian_too() -> None:
    """«Матвій» is Matthew; Matthias is «Матій». Live, and unreported."""
    assert substituted_names(
        "Избрание Матфия восстанавливает символическое число «нового Израиля».",
        "Обрання Матвія відновлює символічне число «нового Ізраїлю».",
        source_locale="ru",
        target_locale="uk",
    ) == [("Матфия", "Матвія")]


def test_a_lesson_about_the_evangelist_titled_with_the_name_of_a_city() -> None:
    """Philip preaches in Acts 8. Philippi is Acts 16, eight lessons later."""
    assert substituted_names(
        "Урок 5. Филипп: Евангелие пересекает границы (Деяния 8)",
        "Lektion 5. Philippi: Das Evangelium überschreitet Grenzen (Apostelgeschichte 8)",
        source_locale="ru",
        target_locale="de",
    ) == [("Филипп", "Philippi")]


def test_a_sentence_that_contradicts_itself_about_which_name_is_the_greek_one() -> None:
    """Dorcas *is* the Greek name, so «Дорка (грецькою Серна)» is nonsense."""
    assert substituted_names(
        "Воскрешением Тавифы (арамейское имя; по-гречески Серна) в Иоппии.",
        "Воскресінням Дорки (арамейське ім’я; грецькою Серна) в Йопії.",
        source_locale="ru",
        target_locale="uk",
    ) == [("Тавифы", "Дорки")]


# ---------------------------------------------------------------------
# What it found that nobody had reported
# ---------------------------------------------------------------------


def test_a_wrong_answer_rewritten_into_the_subject_of_the_right_one() -> None:
    """The question is which passage the eunuch was reading; the correct
    answer is Isaiah 53. The distractor «Книгу Иова» came back as *the
    book of Isaiah*, so the English quiz offers Isaiah twice."""
    assert substituted_names(
        "Книгу Иова",
        "The book of Isaiah",
        source_locale="ru",
        target_locale="en",
    ) == [("Иова", "Isaiah")]


def test_a_wrong_answer_rewritten_into_the_place_the_question_names() -> None:
    """ "To whom is Paul's farewell speech in Miletus addressed?" — and one
    of the options is now *To the inhabitants of Miletus*."""
    assert substituted_names(
        "К жителям Троады",
        "To the inhabitants of Miletus",
        source_locale="ru",
        target_locale="en",
    ) == [("Троады", "Miletus")]


# ---------------------------------------------------------------------
# The four this check is silent about, and each is silent on purpose
# ---------------------------------------------------------------------


def test_a_name_mangled_into_three_spellings_is_not_a_substitution() -> None:
    """«Лій», «Лісій» and «Лисий» are three attempts at Lysias, one of
    which reads as the adjective *bald*. None of them is another person,
    so nothing here can name what went wrong; that wants a check about
    spelling, which this deliberately is not."""
    for mangled in ("Клавдій Лій", "Клавдій Лісій", "Клавдій Лисий"):
        assert substituted_names("Клавдий Лисий", mangled, source_locale="ru", target_locale="uk") == [], mangled


def test_a_mountain_shortened_into_a_divine_title_is_not_a_substitution() -> None:
    """«Син» is the Ukrainian for "the Son" — not a person or a place, and
    putting titles in the table takes the live catalogue from nine flags
    to twenty-eight. See the module docstring for the measurement."""
    assert (
        substituted_names(
            "Моисей поднимается на гору Синай.",
            "Мойсей піднімається на гору Син.",
            source_locale="ru",
            target_locale="uk",
        )
        == []
    )


def test_a_gate_named_for_its_beauty_translated_as_a_colour_is_not_a_substitution() -> None:
    """Ὡραία is *Beautiful*; «Красные» is the archaic Russian for it and
    the modern word for red. What came back is an adjective, and no
    different name appeared."""
    assert (
        substituted_names(
            "Исцеление у Красных ворот (3:1–10).",
            "Зцілення біля Червоних воріт (3:1–10).",
            source_locale="ru",
            target_locale="uk",
        )
        == []
    )


def test_one_russian_word_for_two_cities_cannot_say_which_one_was_meant() -> None:
    """Russian spells Babel and Babylon «Вавилон». The source names both
    rows at once, so the English naming one of them introduces nothing —
    and telling Genesis 11 from Revelation 17 needs the chapter, not the
    word."""
    assert (
        substituted_names(
            "Смешение языков в Вавилоне.",
            "The confusion of tongues at Babylon.",
            source_locale="ru",
            target_locale="en",
        )
        == []
    )


def test_the_german_name_for_the_tower_is_not_a_substitution_for_the_city() -> None:
    """German writes «der Turm zu Babel» where English writes the tower of
    Babylon. Both German forms sit on both rows for the same reason the
    single Russian word does: the source names both, so the translation
    naming one introduces nothing. Before this, a German author writing
    about Genesis 11 had every correct English translation parked."""
    assert (
        substituted_names(
            "Der Turm zu Babel.",
            "The tower of Babylon.",
            source_locale="de",
            target_locale="en",
        )
        == []
    )


def test_a_divine_title_answered_with_a_common_noun_is_not_a_substitution() -> None:
    """«Господь» → *the Gospel* is wrong and this check will not say so.
    Neither word is the name of a person or a place, and the table that
    would hold them is the one measured above at nineteen extra flags."""
    assert (
        substituted_names(
            "Господь отверз сердце её внимать тому, что говорил Павел.",
            "The Gospel opened her heart to pay attention to what Paul was saying.",
            source_locale="ru",
            target_locale="en",
        )
        == []
    )


# ---------------------------------------------------------------------
# Correct prose, which must stay quiet
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "translation", "target"),
    [
        # The same lesson's city, called by its own name. One letter and
        # one grammatical number away from the row above that flags.
        (
            "Урок 9. Евангелие в Европе: Филиппы, Афины, Коринф (Деяния 16–18)",
            "Lektion 9. Das Evangelium in Europa: Philippi, Athen, Korinth (Apostelgeschichte 16–18)",
            "de",
        ),
        (
            "Урок 9. Евангелие в Европе: Филиппы, Афины, Коринф (Деяния 16–18)",
            "Урок 9. Євангеліє в Європі: Филипи, Афіни, Коринф (Дії 16–18)",
            "uk",
        ),
        # The evangelist, correctly, in both other languages.
        (
            "Урок 5. Филипп: Евангелие пересекает границы (Деяния 8)",
            "Lesson 5. Philip: The Gospel Crosses Borders (Acts 8)",
            "en",
        ),
        (
            "Урок 5. Филипп: Евангелие пересекает границы (Деяния 8)",
            "Урок 5. Филип: Євангеліє перетинає кордони (Дії 8)",
            "uk",
        ),
        # Three spellings of one man is what transliteration is for.
        ("Пётр и Иоанн идут в Храм на час молитвы.", "Petrus und Johannes gehen zur Gebetsstunde in den Tempel.", "de"),
        ("Пётр и Иоанн идут в Храм на час молитвы.", "Петро та Іван ідуть до Храму на годину молитви.", "uk"),
        # Luther addresses the apostle as *Saul* and names him *Saulus*.
        # Both are him, and the king of the same English name is not.
        ("«Савл, Савл! что ты гонишь Меня?»", "„Saul, Saul, warum verfolgst du mich?“", "de"),
        # Genesis is «Бытие» in Russian and *1. Mose* in German. A book
        # cited by number is a citation, not Moses being named.
        (
            "Прямое противопоставление вавилонскому смешению языков (Бытие 11).",
            "Ein direkter Gegensatz zur babylonischen Sprachverwirrung (1. Mose 11).",
            "de",
        ),
        (
            "Чтение Писания: Деяния 10–12; Левит 11 (кратко); Исаия 49:6.",
            "Schriftlesung: Apostelgeschichte 10–12; 3. Mose 11 (kurz); Jes. 49,6.",
            "de",
        ),
        # «Иудеи» is "Jews" here and not a case of Judea, and the English
        # quotation of Acts 21:28 carries more of the verse than the
        # Russian one does.
        (
            "Иудеи из Асии, узнав Павла в Храме, поднимают мятеж: «Этот человек всех повсюду учит против народа».",
            'Jews from Asia, recognizing Paul in the Temple, stir up a riot: "Men of Israel, help! '
            'This is the man who is teaching everywhere against our people."',
            "en",
        ),
        # Both names kept, which is what the Russian says.
        (
            "Воскрешением Тавифы (арамейское имя; по-гречески Серна) в Иоппии.",
            "The raising of Tabitha (an Aramaic name; in Greek, Dorcas) in Joppa.",
            "en",
        ),
        # Rome is three letters in German and has no row at all; a
        # translation that renders it perfectly must not be accused of
        # losing it.
        (
            "Кораблекрушение, прибытие в Рим, открытый финал книги Деяний.",
            "Schiffbruch, Ankunft in Rom, das offene Ende der Apostelgeschichte.",
            "de",
        ),
    ],
)
def test_correct_prose_is_never_called_a_substitution(source: str, translation: str, target: str) -> None:
    assert substituted_names(source, translation, source_locale="ru", target_locale=target) == []


# ---------------------------------------------------------------------
# One word, two names: what the grammar around it settles
# ---------------------------------------------------------------------
#
# The Acts course, translated on 2026-12-11, parked seven correct rows
# here. Six were «из Филипп» / «до Филипп» — the genitive plural of the
# city, letter for letter the man's nominative — rendered *Philippi*;
# one was Acts 8:10, «Сила Божия», rendered "the Power of God". Sources
# are quoted from that course. The translations are what a correct
# translation says, not production's wording, which was not kept.


@pytest.mark.parametrize(
    ("source", "translation", "source_locale", "target_locale"),
    [
        # Lesson 13.
        (
            "Он работал «ночью и днем» (1 Фес. 2:9), и из Филипп ему успели «и раз и два» прислать помощь.",
            "He worked “night and day” (1 Thess. 2:9), and from Philippi they managed to send him help "
            "“once and again”.",
            "ru",
            "en",
        ),
        # Lesson 12, in German.
        (
            "От Неаполя до Филипп около 19 км; Лука не называет дорогу.",
            "Von Neapolis bis Philippi sind es etwa 19 km; Lukas nennt die Straße nicht.",
            "ru",
            "de",
        ),
        # Lesson 12, a sentence that opens with the preposition.
        (
            "Из Филипп Павел идёт по римской дороге в Фессалонику.",
            "From Philippi Paul travels along the Roman road to Thessalonica.",
            "ru",
            "en",
        ),
        # The same city's genitive in Ukrainian, which is «Филип».
        ("Від Неаполя до Филип близько 19 км.", "From Neapolis to Philippi is about 19 km.", "uk", "en"),
        # And into Russian: the genitive in the translation is the city
        # the English source named, not the man.
        ("From Philippi Paul goes on to Thessalonica.", "Из Филипп Павел идёт в Фессалонику.", "en", "ru"),
        # Lesson 6, Acts 8:10. «Сила» is a divine title here, not Silas.
        # The Pharaoh is the kind of gloss the reported flag paired it
        # with («Сила → Pharaoh»); the lesson itself never names him.
        (
            "В лучших греческих рукописях самаряне говорят о Симоне чуть иначе: «это Сила Божия, "
            "называемая Великой». «Кандакия» — не имя, а титул цариц.",
            "In the best Greek manuscripts the Samaritans say it slightly differently about Simon: “this is "
            "the Power of God called Great.” “Candace” is not a name but a title of queens, like Pharaoh.",
            "ru",
            "en",
        ),
        # Lesson 12. Silas into a pronoun is ordinary translation, and the
        # Jerusalem the English names is the Russian's lower-case
        # «иерусалимского» — the new name in the «Филипп → Jerusalem» flag.
        (
            "Павел берёт Силу, иерусалимского пророка (15:22, 32).",
            "Paul takes him, a Jerusalem prophet (15:22, 32).",
            "ru",
            "en",
        ),
        # The same in the other direction: the place goes into lower case.
        (
            "Paul takes him, a prophet from Jerusalem.",
            "Павел берёт Силу, иерусалимского пророка.",
            "en",
            "ru",
        ),
    ],
)
def test_a_word_that_is_two_names_is_read_by_the_words_around_it(
    source: str, translation: str, source_locale: str, target_locale: str
) -> None:
    assert (
        substituted_names(
            source,
            translation,
            source_locale=source_locale,  # type: ignore[arg-type]
            target_locale=target_locale,  # type: ignore[arg-type]
        )
        == []
    )


def test_the_man_is_still_the_man_where_no_preposition_says_otherwise() -> None:
    """The grammar is only consulted where it decides. A nominative after
    a verb is Philip, and answering it with the city is still the defect."""
    assert substituted_names(
        "В Самарии проповедует Филипп, один из семи.",
        "In Samaria, Philippi, one of the seven, preaches.",
        source_locale="ru",
        target_locale="en",
    ) == [("Филипп", "Philippi")]


def test_the_city_answered_with_the_man_is_still_caught() -> None:
    """«в Филиппах» came back "in Philip" once; nothing here excuses it."""
    assert substituted_names(
        "Павел и Сила в темнице в Филиппах.",
        "Paul and Silas in prison in Philip.",
        source_locale="ru",
        target_locale="en",
    ) == [("Филиппах", "Philip")]


def test_silas_answered_with_another_man_is_still_caught() -> None:
    """Mid-sentence and capitalised, «Силу» is Silas — and the lower-case
    Jerusalem beside it excuses only the Jerusalem, not the Barnabas."""
    assert substituted_names(
        "Павел берёт Силу, иерусалимского пророка (15:22, 32).",
        "Paul takes Barnabas, a Jerusalem prophet (15:22, 32).",
        source_locale="ru",
        target_locale="en",
    ) == [("Силу", "Barnabas")]


@pytest.mark.parametrize(
    ("source", "translation", "source_locale"),
    [
        ("Павла и Силу Дух не пустил в Асию.", "The Spirit did not let Paul and Barnabas into Asia.", "ru"),
        ("Павла и Силу Дух Святой не пустил.", "The Holy Spirit did not let Paul and Barnabas.", "ru"),
        ("Павла и Силу Святой Дух не пустил.", "The Holy Spirit did not let Paul and Barnabas.", "ru"),
        ("Из темницы Павла и Силу Бог вывел.", "God led Paul and Barnabas out of prison.", "ru"),
        ("Из темницы Павла и Силу Господь вывел.", "The Lord led Paul and Barnabas out of prison.", "ru"),
        ("Пришёл раб Божий Сила.", "Barnabas, a servant of God, came.", "ru"),
        ("Павла і Силу Дух не пустив до Азії.", "The Spirit did not let Paul and Barnabas into Asia.", "uk"),
        ("Павла і Силу Святий Дух не пустив.", "The Holy Spirit did not let Paul and Barnabas.", "uk"),
    ],
)
def test_silas_beside_the_spirit_is_not_the_power_of_the_spirit(
    source: str, translation: str, source_locale: str
) -> None:
    """The title is a genitive, «Сила Духа». «Дух» after «Силу» is the
    next word of the sentence, and the man before it was read as *power*
    and never missed."""
    found = substituted_names(source, translation, source_locale=source_locale, target_locale="en")  # type: ignore[arg-type]
    assert [gained for _lost, gained in found] == ["Barnabas"]
    assert found[0][0] in {"Силу", "Сила"}


@pytest.mark.parametrize(
    ("source", "translation", "source_locale"),
    [
        ("Он сказал: Дал нам Силу Бог.", "Peter said: God gave us power.", "ru"),
        # «духу» is a Ukrainian genitive too, «силі» a case of *power*.
        ("Він прийняв Силу Духу.", "Paul received the power of the Spirit.", "uk"),
        ("Він служив у Силі Духа.", "Peter served in the power of the Spirit.", "uk"),
    ],
)
def test_power_beside_the_spirit_is_not_silas(source: str, translation: str, source_locale: str) -> None:
    """With no one joined to him, «Силу Бог» is *power* and its giver, and
    the name the translation writes for a pronoun did not replace anybody."""
    assert substituted_names(source, translation, source_locale=source_locale, target_locale="en") == []  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("text", "locale"),
    [
        ("В нём Сила Божья и Сила Божьего слова", "ru"),
        ("действует Сила Господня, Сила Христова, Сила Христа", "ru"),
        ("действует Сила Святой Троицы, Сила Святого Духа", "ru"),
        ("приняли Силу Всевышнего и Силу Духа", "ru"),
        ("діє Сила Господня, Сила Святого Духа, Сила Всевишнього", "uk"),
    ],
)
def test_the_divine_titles_still_name_nobody(text: str, locale: str) -> None:
    assert named_in(text, locale) == frozenset()


@pytest.mark.parametrize(
    ("text", "locale", "names"),
    [
        ("Павел берёт Силу и уходит.", "ru", {"paul", "silas"}),
        ("«это Сила Божия, называемая Великой»", "ru", set()),
        ("Сила Духа — не награда за зрелость.", "ru", set()),
        ("Силы у них не было.", "ru", set()),
        # A heading is its own sentence: ``strip_tags`` leaves a run of
        # spaces where one block ended, and that is read as a stop.
        ("<p>Павел уходит</p><h2>Силы и слабости</h2>", "ru", {"paul"}),
        # The nominative opening a sentence is Silas: «Сила же и Тимофей».
        ("Сила остался в Берии.", "ru", {"silas"}),
        # Acts 8:10 is quoted in both word orders.
        ("Божия Сила, называемая Великой", "ru", set()),
        ("<h2>Сила Святого Духа</h2><p>Павел берёт Силу.</p>", "ru", {"paul", "silas"}),
        ("Павло бере Силу й вирушає.", "uk", {"paul", "silas"}),
        ("«це Сила Божа, що зветься Великою»", "uk", set()),
        ("Из Филипп Павел идёт в Фессалонику.", "ru", {"philippi", "paul"}),
        ("Филипп идёт в Самарию.", "ru", {"philip", "samaria"}),
    ],
)
def test_what_a_capitalised_ordinary_word_names(text: str, locale: str, names: set[str]) -> None:
    assert named_in(text, locale) == frozenset(names)


@pytest.mark.parametrize(
    ("source", "translation", "source_locale", "target_locale", "expected"),
    [
        # The word *power* beside a real swap excuses nothing.
        (
            "Павел берёт Силу и уходит в Сирию, проповедуя с силой.",
            "Павло бере Варнаву і йде до Сирії, проповідуючи з силою.",
            "ru",
            "uk",
            [("Силу", "Варнаву")],
        ),
        (
            "Павел берёт Варнаву и с силой проповедует.",
            "Павло бере Силу і з силою проповідує.",
            "ru",
            "uk",
            [("Варнаву", "Силу")],
        ),
        # Nor does a word that merely begins with a name.
        ("Марк уходит из Памфилии.", "Luke leaves Pamphylia, marking a break.", "ru", "en", [("Марк", "Luke")]),
        # Silas opening a sentence as its subject, Acts 17:14 and 18:5.
        (
            "Сила и Тимофей остались в Верии.",
            "Barnabas and Timothy stayed in Berea.",
            "ru",
            "en",
            [("Сила", "Barnabas")],
        ),
        (
            "Сила и Тимофей остались в Верии.",
            "Варнава і Тимофій залишилися у Верії.",
            "ru",
            "uk",
            [("Сила", "Варнава")],
        ),
        # «после» here is an adverb, and «Филипп» the man.
        (
            "Сначала говорил Пётр, а после Филипп рассказал о евнухе.",
            "First Peter spoke, and afterwards Philippi told of the eunuch.",
            "ru",
            "en",
            [("Филипп", "Philippi")],
        ),
        # The city the grammar settled, answered with the man.
        (
            "Из Филипп Павел идёт в Фессалонику.",
            "From Philip Paul goes to Thessalonica.",
            "ru",
            "en",
            [("Филипп", "Philip")],
        ),
        ("Из Филипп Павел идёт в Фессалонику.", "Від Филипа Павло йде до Солуні.", "ru", "uk", [("Филипп", "Филипа")]),
    ],
)
def test_what_the_context_rules_must_not_excuse(
    source: str, translation: str, source_locale: str, target_locale: str, expected: list[tuple[str, str]]
) -> None:
    assert (
        substituted_names(
            source,
            translation,
            source_locale=source_locale,  # type: ignore[arg-type]
            target_locale=target_locale,  # type: ignore[arg-type]
        )
        == expected
    )


@pytest.mark.parametrize(
    ("source", "translation"),
    [
        ("Река близ Филипп, где молилась Лидия.", "The river near Philippi where Lydia prayed."),
        ("Письмо из «Филипп» пришло.", "A letter from Philippi came."),
    ],
)
def test_the_city_after_a_preposition_in_more_shapes(source: str, translation: str) -> None:
    assert substituted_names(source, translation, source_locale="ru", target_locale="en") == []


@pytest.mark.parametrize(
    ("text", "locale", "keys", "said"),
    [
        ("Павел берёт иерусалимского пророка.", "ru", {"jerusalem"}, {"jerusalem"}),
        ("Він бере єрусалимського пророка.", "uk", {"jerusalem"}, {"jerusalem"}),
        ("галилейские рыбаки", "ru", {"galilee"}, {"galilee"}),
        (
            "They went to the market and married there; it petered out at the festival, a simple mark.",
            "en",
            {"mark", "mary", "peter", "festus"},
            set(),
        ),
        (
            "Сила Духа, маркировка, лука, фестиваль, иудеи, павлины, петрушка, тиран.",
            "ru",
            {"silas", "mark", "luke", "festus", "judas", "paul", "peter", "tyrannus"},
            set(),
        ),
        ("силою, марка, фестиваль, юдеї, тиран, хоми.", "uk", {"silas", "mark", "festus", "tyrannus", "thomas"}, set()),
        # «Тиран» is also *tyrant*, so its adjective is *tyrannical*.
        ("тиранська влада, тиранский режим", "uk", {"tyrannus"}, set()),
        ("тиранский режим", "ru", {"tyrannus"}, set()),
    ],
)
def test_only_the_adjective_of_a_place_says_a_name_in_lower_case(
    text: str, locale: str, keys: set[str], said: set[str]
) -> None:
    from app.services.translation.proper_names import _said_in_lower_case

    assert _said_in_lower_case(text, locale, frozenset(keys)) == frozenset(said)


def test_matthias_answered_with_matthew_in_a_quiz_option_is_still_caught() -> None:
    """The Ukrainian half of the Matthias defect came back again on the
    Acts course, in three quiz options — and must keep being refused."""
    assert substituted_names(
        "Матфий",
        "Матвій",
        source_locale="ru",
        target_locale="uk",
    ) == [("Матфий", "Матвій")]


def test_a_translation_into_the_language_it_was_written_in_is_not_compared() -> None:
    assert substituted_names("Крисп", "Крисп", source_locale="ru", target_locale="ru") == []


# ---------------------------------------------------------------------
# How the pipeline sees it
# ---------------------------------------------------------------------


def test_a_swapped_name_withholds_the_row() -> None:
    """Blocking, and the same reasoning as a lost number: a reader is
    being told something false, and a gap teaches less badly than that."""
    issues = validate_translation(
        source="Сам начальник синагоги Крисп уверовывает, и весь дом его вместе с ним.",
        translated="Der Synagogenvorsteher Sosthenes selbst kommt zum Glauben, samt seinem ganzen Haus.",
        source_locale="ru",
        target_locale="de",
    )
    swapped = [issue for issue in issues if issue.code == "proper_name_substituted"]
    assert len(swapped) == 1
    assert swapped[0].blocking is True
    assert swapped[0].advisory is False
    assert "Крисп" in swapped[0].detail
    assert "Sosthenes" in swapped[0].detail


def test_a_correct_translation_carries_no_name_issue() -> None:
    issues = validate_translation(
        source="Пётр и Иоанн идут в Храм на час молитвы.",
        translated="Petrus und Johannes gehen zur Gebetsstunde in den Tempel.",
        source_locale="ru",
        target_locale="de",
    )
    assert [issue.code for issue in issues if issue.code == "proper_name_substituted"] == []


def test_a_language_the_table_does_not_carry_is_refused_not_ignored() -> None:
    """The cells are positional, so a table one column short does not
    check that language badly — it stops having an opinion about it, and
    silence reads exactly like a pass. Same guard, same reasoning, as
    ``glossary._verify_every_term_is_written_in_every_language``."""
    from app.schemas.locale import LanguageNotInTable
    from app.services.translation.proper_names import _verify_every_name_is_written_in_every_language

    with pytest.raises(LanguageNotInTable, match="proper-name table"):
        _verify_every_name_is_written_in_every_language(("ru", "en", "de", "uk", "pl"))
