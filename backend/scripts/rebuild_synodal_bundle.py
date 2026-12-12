# ruff: noqa: RUF001
# The first verses below are Cyrillic because that is what the text is.
"""Rebuild ``data/synodal-ru.json`` from the raw Synodal file, by content.

Why this exists (#990)
----------------------
The bundle was made by ``normalize_bible_data.py`` from
``bibleapi/bibleapi-bibles-json/rst.json``, keyed by each row's
``book_id``. That label is wrong in the source for 22 books. The file
holds the New Testament in the Slavic order — Acts, the seven general
epistles, then Paul, then Hebrews — and the labels were handed out in
the Protestant order over it, so James carries ``Rom``, 1 Peter ``1Cor``
… Colossians ``Heb``, Hebrews ``Jude``. After Hebrews the labels run out
and start again: 1 Thessalonians is labelled ``Jas`` too, 2 Timothy
``1John``, Philemon ``3John``. Two books under one label meant the
second overwrote the first verse by verse, so ``james.1.1`` became
1 Thessalonians 1:1 while ``james.1.11`` stayed Romans 1:11. Second
Kings is labelled ``1Kgs`` and overwrote First Kings the same way, and
Jonah is labelled ``Jona``, which the mapping did not know and dropped.

Nothing was missing from the source. All 31 102 rows are there, in
order, one book after another; only the labels lie. So this script
ignores ``book_id`` and ``book_name`` altogether and reads the books
the way a person would: a book starts where chapter 1 verse 1 starts.
That gives 66 runs of rows, and each run is identified by what it
*says* — its first verse has to contain the opening words listed in
``FIRST_WORDS`` — and by its shape: its chapter count has to equal the
English bundle's. A run that fails either check stops the build; the
order below is an expectation that the content confirms, never a
substitute for it.

The text itself is copied untouched, inline ``(21-2)`` and ``^^…^^``
markers included: ``derive_psalm_numbering`` and
``derive_psalm_superscription_verses`` read them.

Use
---
  curl -sSfL -o /some/empty/dir/rst.json \\
    https://raw.githubusercontent.com/bibleapi/bibleapi-bibles-json/1ff940136a1959079214c4104d6fd5b9ce1307dd/rst.json
  python -m scripts.rebuild_synodal_bundle --source /some/empty/dir/rst.json          # rewrite
  python -m scripts.rebuild_synodal_bundle --source /some/empty/dir/rst.json --check  # fail on drift
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "app" / "services" / "bible" / "data"
TARGET = DATA / "synodal-ru.json"
ENGLISH = DATA / "kjv-en.json"

#: The upstream file this was verified against. Pinned by hash because the
#: whole point is that the file's labels cannot be trusted — a different
#: file deserves a fresh look, not a silent rebuild.
SOURCE_SHA256 = "b15d81c4d01e36da6dfe716c5aaafd6e127d634b9063720f1422f1d5f846d7b2"

#: The order the books stand in inside ``rst.json``: Protestant Old
#: Testament, then the New Testament in the Slavic order.
SOURCE_ORDER: tuple[str, ...] = (
    "genesis",
    "exodus",
    "leviticus",
    "numbers",
    "deuteronomy",
    "joshua",
    "judges",
    "ruth",
    "1samuel",
    "2samuel",
    "1kings",
    "2kings",
    "1chronicles",
    "2chronicles",
    "ezra",
    "nehemiah",
    "esther",
    "job",
    "psalms",
    "proverbs",
    "ecclesiastes",
    "songofsolomon",
    "isaiah",
    "jeremiah",
    "lamentations",
    "ezekiel",
    "daniel",
    "hosea",
    "joel",
    "amos",
    "obadiah",
    "jonah",
    "micah",
    "nahum",
    "habakkuk",
    "zephaniah",
    "haggai",
    "zechariah",
    "malachi",
    "matthew",
    "mark",
    "luke",
    "john",
    "acts",
    "james",
    "1peter",
    "2peter",
    "1john",
    "2john",
    "3john",
    "jude",
    "romans",
    "1corinthians",
    "2corinthians",
    "galatians",
    "ephesians",
    "philippians",
    "colossians",
    "1thessalonians",
    "2thessalonians",
    "1timothy",
    "2timothy",
    "titus",
    "philemon",
    "hebrews",
    "revelation",
)

#: Opening words of chapter 1 verse 1 of each book in the Synodal text.
#: Compared after ``_fold`` (case, ё, punctuation and brackets dropped).
#: Several epistles open almost alike ("Павел, волею Божиею Апостол
#: Иисуса Христа, и Тимофей брат" is both 2 Corinthians and Colossians),
#: so where the opening is shared the words run on to where they part.
FIRST_WORDS: dict[str, str] = {
    "genesis": "В начале сотворил Бог небо и землю",
    "exodus": "Вот имена сынов Израилевых, которые вошли в Египет",
    "leviticus": "И воззвал Господь к Моисею и сказал ему из скинии собрания",
    "numbers": "И сказал Господь Моисею в пустыне Синайской",
    "deuteronomy": "Сии суть слова, которые говорил Моисей всем Израильтянам",
    "joshua": "По смерти Моисея, раба Господня",
    "judges": "По смерти Иисуса вопрошали сыны Израилевы Господа",
    "ruth": "В те дни, когда управляли судьи, случился голод",
    "1samuel": "Был один человек из Рамафаим-Цофима",
    "2samuel": "По смерти Саула, когда Давид возвратился",
    "1kings": "Когда царь Давид состарился",
    "2kings": "И отложился Моав от Израиля по смерти Ахава",
    "1chronicles": "Адам, Сиф, Енос",
    "2chronicles": "И утвердился Соломон, сын Давидов, в царстве своем",
    "ezra": "В первый год Кира, царя Персидского",
    "nehemiah": "Слова Неемии, сына Ахалиина",
    "esther": "И было во дни Артаксеркса",
    "job": "Был человек в земле Уц, имя его Иов",
    "psalms": "Блажен муж, который не ходит на совет нечестивых",
    "proverbs": "Притчи Соломона, сына Давидова, царя Израильского",
    "ecclesiastes": "Слова Екклесиаста, сына Давидова, царя в Иерусалиме",
    "songofsolomon": "Да лобзает он меня лобзанием уст своих",
    "isaiah": "Видение Исаии, сына Амосова",
    "jeremiah": "Слова Иеремии, сына Хелкиина",
    "lamentations": "Как одиноко сидит город, некогда многолюдный",
    "ezekiel": "И было в тридцатый год, в четвертый месяц",
    "daniel": "В третий год царствования Иоакима, царя Иудейского",
    "hosea": "Слово Господне, которое было к Осии",
    "joel": "Слово Господне, которое было к Иоилю",
    "amos": "Слова Амоса, одного из пастухов Фекойских",
    "obadiah": "Видение Авдия",
    "jonah": "И было слово Господне к Ионе, сыну Амафиину",
    "micah": "Слово Господне, которое было к Михею Морасфитину",
    "nahum": "Пророчество о Ниневии",
    "habakkuk": "Пророческое видение, которое видел пророк Аввакум",
    "zephaniah": "Слово Господне, которое было к Софонии",
    "haggai": "Во второй год царя Дария, в шестой месяц",
    "zechariah": "В восьмом месяце, во второй год Дария",
    "malachi": "Пророческое слово Господа к Израилю через Малахию",
    "matthew": "Родословие Иисуса Христа, Сына Давидова",
    "mark": "Начало Евангелия Иисуса Христа, Сына Божия",
    "luke": "Как уже многие начали составлять повествования",
    "john": "В начале было Слово, и Слово было у Бога",
    "acts": "Первую книгу написал я к тебе, Феофил",
    "romans": "Павел, раб Иисуса Христа, призванный Апостол",
    "1corinthians": "Павел, волею Божиею призванный Апостол Иисуса Христа, и Сосфен",
    "2corinthians": "Павел, волею Божиею Апостол Иисуса Христа, и Тимофей брат, церкви Божией",
    "galatians": "Павел Апостол, избранный не человеками",
    "ephesians": "Павел, волею Божиею Апостол Иисуса Христа, находящимся в Ефесе",
    "philippians": "Павел и Тимофей, рабы Иисуса Христа, всем святым во Христе Иисусе, находящимся в Филиппах",
    "colossians": "Павел, волею Божиею Апостол Иисуса Христа, и Тимофей брат",
    "1thessalonians": "Павел и Силуан и Тимофей церкви Фессалоникской в Боге Отце и Господе",
    "2thessalonians": "Павел и Силуан и Тимофей Фессалоникской церкви в Боге Отце нашем",
    "1timothy": "Павел, Апостол Иисуса Христа по повелению Бога, Спасителя нашего",
    "2timothy": "Павел, волею Божиею Апостол Иисуса Христа, по обетованию жизни",
    "titus": "Павел, раб Божий, Апостол же Иисуса Христа, по вере избранных Божиих",
    "philemon": "Павел, узник Иисуса Христа, и Тимофей брат, Филимону",
    "hebrews": "Бог, многократно и многообразно говоривший издревле отцам в пророках",
    "james": "Иаков, раб Бога и Господа Иисуса Христа, двенадцати коленам",
    "1peter": "Петр, Апостол Иисуса Христа, пришельцам",
    "2peter": "Симон Петр, раб и Апостол Иисуса Христа",
    "1john": "О том, что было от начала, что мы слышали",
    "2john": "Старец избранной госпоже и детям ее",
    "3john": "Старец возлюбленному Гаию",
    "jude": "Иуда, раб Иисуса Христа, брат Иакова",
    "revelation": "Откровение Иисуса Христа, которое дал Ему Бог",
}

_NOT_A_LETTER = re.compile(r"[^0-9a-zа-я]+")
_MARKER = re.compile(r"\(\d+-\d+\)|\^\^")


def _fold(text: str) -> str:
    """Words only: case, ё, accents, punctuation, brackets and markers dropped."""
    text = _MARKER.sub(" ", text).lower().replace("ё", "е").replace("́", "")
    return " ".join(_NOT_A_LETTER.sub(" ", text).split())


def _opens_with(text: str, words: str) -> bool:
    return _fold(text).startswith(_fold(words))


def _english_chapter_counts() -> dict[str, int]:
    counts: dict[str, int] = {}
    for key in json.loads(ENGLISH.read_text(encoding="utf-8")):
        slug, chapter, _verse = key.rsplit(".", 2)
        counts[slug] = max(counts.get(slug, 0), int(chapter))
    return counts


def read_rows(source: Path) -> list[dict[str, object]]:
    """The upstream NDJSON, parsed and nothing else. Untrusted data: no
    field is evaluated, and ``book_id``/``book_name`` are never read."""
    rows: list[dict[str, object]] = []
    with source.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def split_into_books(rows: list[dict[str, object]]) -> list[list[tuple[int, int, str]]]:
    """Runs of rows, a new run at every chapter 1 verse 1.

    Inside a run the (chapter, verse) pairs must strictly increase — a
    step backwards that is not a new book means the file is not what
    this script was written for, and guessing would be worse than
    stopping.
    """
    books: list[list[tuple[int, int, str]]] = []
    for row in rows:
        chapter, verse, text = int(str(row["chapter"])), int(str(row["verse"])), str(row["text"])
        if chapter == 1 and verse == 1:
            books.append([])
        elif not books or (chapter, verse) <= books[-1][-1][:2]:
            raise SystemExit(f"row out of order at {chapter}:{verse} — not the file this script expects")
        books[-1].append((chapter, verse, text))
    return books


def build(source: Path) -> dict[str, str]:
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if digest != SOURCE_SHA256:
        raise SystemExit(f"{source} is not the verified upstream file (sha256 {digest})")
    books = split_into_books(read_rows(source))
    if len(books) != len(SOURCE_ORDER):
        raise SystemExit(f"found {len(books)} books, expected {len(SOURCE_ORDER)}")

    english_chapters = _english_chapter_counts()
    by_slug: dict[str, list[tuple[int, int, str]]] = {}
    for slug, verses in zip(SOURCE_ORDER, books, strict=True):
        first = verses[0][2]
        if not _opens_with(first, FIRST_WORDS[slug]):
            raise SystemExit(f"book {len(by_slug) + 1} should be {slug} and opens with {first[:60]!r}")
        chapters = verses[-1][0]
        if chapters != english_chapters[slug]:
            raise SystemExit(f"{slug}: {chapters} chapters, the English bundle has {english_chapters[slug]}")
        by_slug[slug] = verses

    # Written in the English bundle's book order, so the two files read alike.
    out: dict[str, str] = {}
    for slug in english_chapters:
        for chapter, verse, text in by_slug[slug]:
            out[f"{slug}.{chapter}.{verse}"] = text
    return out


def render(bundle: dict[str, str]) -> str:
    return json.dumps(bundle, ensure_ascii=False, separators=(",", ":"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", type=Path, required=True, help="the downloaded upstream rst.json")
    parser.add_argument("--check", action="store_true", help="fail if the checked-in bundle has drifted")
    args = parser.parse_args()

    rendered = render(build(args.source))
    if args.check:
        if TARGET.read_text(encoding="utf-8") != rendered:
            print(f"{TARGET.name} has drifted from the rebuild", file=sys.stderr)
            return 1
        print(f"{TARGET.name} is current")
        return 0
    TARGET.write_text(rendered, encoding="utf-8")
    print(f"wrote {TARGET.name}: {len(json.loads(rendered))} verses")
    return 0


if __name__ == "__main__":
    sys.exit(main())
