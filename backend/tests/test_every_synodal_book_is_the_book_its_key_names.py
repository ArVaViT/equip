# ruff: noqa: RUF001
# The opening words are Cyrillic because that is what the text is.
"""Every book in the Russian bundle is the book its key says it is.

The bundle shipped with its New Testament keys handed out in the wrong
order (#990): ``romans.1.1`` was James, ``jude.1.1`` Hebrews,
``3john.1.1`` Philemon, ``1kings.1.1`` 2 Kings, and eight books were not
there at all. Comparing structure with the English bundle caught some of
it and missed ``jude``, ``3john`` and ``1kings``, because a wrong book
can have the right length. So this checks the words.

The opening words below were read off a second, independent Synodal
text (thiagobodruk/bible ``ru_synod.json``, scraped from a different
site, with its own punctuation and accents) rather than off the file
under test or the script that builds it. Esther and Daniel are absent
from that text and are the books' well-known openings.

Ran against the file as it shipped, the opening-words test fails on 24
books and the shape test fails too.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

DATA = Path(__file__).resolve().parents[1] / "app" / "services" / "bible" / "data"

OPENING_WORDS: tuple[tuple[str, str], ...] = (
    ("genesis", "В начале сотворил Бог небо и землю"),
    ("exodus", "Вот имена сынов Израилевых, которые вошли в"),
    ("leviticus", "И воззвал Господь к Моисею и сказал"),
    ("numbers", "И сказал Господь Моисею в пустыне Синайской"),
    ("deuteronomy", "Сии суть слова, которые говорил Моисей всем"),
    ("joshua", "По смерти Моисея, раба Господня, Господь сказал"),
    ("judges", "По смерти Иисуса вопрошали сыны Израилевы Господа"),
    ("ruth", "В те дни, когда управляли судьи, случился"),
    ("1samuel", "Был один человек из Рамафаим-Цофима, с горы"),
    ("2samuel", "По смерти Саула, когда Давид возвратился от"),
    ("1kings", "Когда царь Давид состарился"),
    ("2kings", "И отложился Моав от Израиля по смерти"),
    ("1chronicles", "Адам, Сиф, Енос"),
    ("2chronicles", "И утвердился Соломон, сын Давидов, в царстве"),
    ("ezra", "В первый год Кира, царя Персидского, во"),
    ("nehemiah", "Слова Неемии, сына Ахалиина. В месяце Кислеве"),
    ("esther", "И было во дни Артаксеркса"),
    ("job", "Был человек в земле Уц, имя его"),
    ("psalms", "Блажен муж, который не ходит на совет"),
    ("proverbs", "Притчи Соломона, сына Давидова, царя Израильского"),
    ("ecclesiastes", "Слова Екклесиаста, сына Давидова, царя в Иерусалиме"),
    ("songofsolomon", "Да лобзает он меня лобзанием уст своих!"),
    ("isaiah", "Видение Исаии, сына Амосова, которое он видел"),
    ("jeremiah", "Слова Иеремии, сына Хелкиина, из священников в"),
    ("lamentations", "Как одиноко сидит город, некогда многолюдный! он"),
    ("ezekiel", "И было в тридцатый год, в четвертый"),
    ("daniel", "В третий год царствования Иоакима, царя Иудейского"),
    ("hosea", "Слово Господне, которое было к Осии, сыну"),
    ("joel", "Слово Господне, которое было к Иоилю, сыну"),
    ("amos", "Слова Амоса, одного из пастухов Фекойских, которые"),
    ("obadiah", "Видение Авдия. Так говорит Господь Бог об"),
    ("jonah", "И было слово Господне к Ионе, сыну"),
    ("micah", "Слово Господне, которое было к Михею Морасфитину"),
    ("nahum", "Пророчество о Ниневии; книга видений Наума Елкосеянина"),
    ("habakkuk", "Пророческое видение, которое видел пророк Аввакум"),
    ("zephaniah", "Слово Господне, которое было к Софонии, сыну"),
    ("haggai", "Во второй год царя Дария, в шестой"),
    ("zechariah", "В восьмом месяце, во второй год Дария"),
    ("malachi", "Пророческое слово Господа к Израилю через Малахию"),
    ("matthew", "Родословие Иисуса Христа, Сына Давидова, Сына Авраамова"),
    ("mark", "Начало Евангелия Иисуса Христа, Сына Божия"),
    ("luke", "Как уже многие начали составлять повествования о"),
    ("john", "В начале было Слово, и Слово было"),
    ("acts", "Первую книгу написал я к тебе, Феофил"),
    ("romans", "Павел, раб Иисуса Христа, призванный Апостол, избранный"),
    ("1corinthians", "Павел, волею Божиею призванный Апостол Иисуса Христа"),
    ("2corinthians", "Павел, волею Божиею Апостол Иисуса Христа, и"),
    ("galatians", "Павел Апостол, избранный не человеками и не"),
    ("ephesians", "Павел, волею Божиею Апостол Иисуса Христа, находящимся"),
    ("philippians", "Павел и Тимофей, рабы Иисуса Христа, всем"),
    ("colossians", "Павел, волею Божиею Апостол Иисуса Христа, и"),
    ("1thessalonians", "Павел и Силуан и Тимофей — церкви"),
    ("2thessalonians", "Павел и Силуан и Тимофей — Фессалоникской"),
    ("1timothy", "Павел, Апостол Иисуса Христа по повелению Бога"),
    ("2timothy", "Павел, волею Божиею Апостол Иисуса Христа, по"),
    ("titus", "Павел, раб Божий, Апостол же Иисуса Христа"),
    ("philemon", "Павел, узник Иисуса Христа, и Тимофей брат"),
    ("hebrews", "БОГ, многократно и многообразно говоривший издревле отцам"),
    ("james", "Иаков, раб Бога и Господа Иисуса Христа"),
    ("1peter", "Петр, Апостол Иисуса Христа, пришельцам, рассеянным в"),
    ("2peter", "Симон Петр, раб и Апостол Иисуса Христа"),
    ("1john", "О том, что было от начала, что"),
    ("2john", "Старец — избранной госпоже и детям ее"),
    ("3john", "Старец — возлюбленному Гаию, которого я люблю"),
    ("jude", "Иуда, раб Иисуса Христа, брат Иакова, призванным"),
    ("revelation", "Откровение Иисуса Христа, которое дал Ему Бог"),
)

_NOT_A_LETTER = re.compile(r"[^0-9a-zа-я]+")


def _fold(text: str) -> str:
    """Words only, so the two texts' punctuation (``--`` against ``—``),
    square brackets and case do not count as a difference."""
    text = text.lower().replace("ё", "е").replace("́", "")
    return " ".join(_NOT_A_LETTER.sub(" ", text).split())


def _load(name: str) -> dict[str, str]:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def _shape(bundle: dict[str, str]) -> dict[tuple[str, int], int]:
    """Verses per chapter, per book."""
    shape: dict[tuple[str, int], int] = {}
    for key in bundle:
        book, chapter, _verse = key.rsplit(".", 2)
        shape[(book, int(chapter))] = shape.get((book, int(chapter)), 0) + 1
    return shape


def test_the_list_covers_every_book_the_english_bundle_has() -> None:
    english_books = list(dict.fromkeys(key.rsplit(".", 2)[0] for key in _load("kjv-en.json")))
    assert [book for book, _ in OPENING_WORDS] == english_books


@pytest.mark.parametrize(("book", "opening"), OPENING_WORDS, ids=[book for book, _ in OPENING_WORDS])
def test_each_book_opens_with_its_own_first_verse(book: str, opening: str) -> None:
    russian = _load("synodal-ru.json")
    first = russian.get(f"{book}.1.1")
    assert first is not None, f"{book} is missing from the Russian bundle"
    assert _fold(first).startswith(_fold(opening)), f"{book}.1.1 is {first[:60]!r}"


def test_every_book_has_the_english_chapters_and_verses() -> None:
    # The content check proves the first verse; this proves the rest of
    # the book is one book. Two books written under one key — which is
    # what the shipped file did, verse by verse — cannot keep the length
    # of either. The one difference is real: KJV numbers 3 John to
    # fourteen verses and keeps a `[]` placeholder for a fifteenth that the
    # Synodal text carries inside verse 14.
    russian = _shape(_load("synodal-ru.json"))
    english = _shape(_load("kjv-en.json"))
    differing = {key: (russian.get(key), count) for key, count in english.items() if russian.get(key) != count}
    assert differing == {("3john", 1): (14, 15)}
    assert set(russian) <= set(english)
