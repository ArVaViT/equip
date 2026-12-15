# ruff: noqa: RUF001
"""A reference in a lesson opens its verse, in the reader's Bible.

The page sends a block's text; the server finds the references with the
pipeline's own parser and answers the ones it can show. These pin who may
ask, what comes back, and that nothing is linked that cannot be opened.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.api.v1 import scripture

if TYPE_CHECKING:
    import pytest
    from fastapi.testclient import TestClient

    from app.services.bible.references import BibleRef

LESSON = "Иисус обещает силу (Деян. 1:8), и в Пятидесятницу (Деян 2:1\u20134) она приходит. Ещё раз: Деян. 1:8. Встреча в 10:30."


def _from_api(texts: dict[str, str]):
    def fetch(ref: BibleRef, locale: str) -> str | None:
        return texts.get(f"{locale} {ref}")

    return fetch


def test_the_reader_gets_each_reference_once_in_their_language(
    student_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        scripture,
        "fetch_verse",
        _from_api({"ru acts 1:8": "но вы примете силу…", "ru acts 2:1-4": "При наступлении дня Пятидесятницы…"}),
    )
    r = student_client.post("/api/v1/scripture/passages", json={"texts": [LESSON]}, headers={"Accept-Language": "ru"})
    assert r.status_code == 200, r.text
    assert r.json() == [
        [
            {"written": "Деян. 1:8", "ref": "acts 1:8", "text": "но вы примете силу…", "edition": "nrt"},
            {
                "written": "Деян 2:1\u20134",
                "ref": "acts 2:1-4",
                "text": "При наступлении дня Пятидесятницы…",
                "edition": "nrt",
            },
        ]
    ]


def test_what_cannot_be_shown_is_not_linked(student_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    # No key (local, preview): the API answers nothing, and Russian has no
    # bundle it may show — the Synodal file (misaligned until #990 was
    # rebuilt) is not the edition Russian readers are shown.
    monkeypatch.setattr(scripture, "fetch_verse", _from_api({}))
    r = student_client.post("/api/v1/scripture/passages", json={"texts": [LESSON]}, headers={"Accept-Language": "ru"})
    assert r.status_code == 200
    assert r.json() == [[]]


def test_english_falls_back_to_the_king_james_file_and_says_so(
    student_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scripture, "fetch_verse", _from_api({}))
    r = student_client.post(
        "/api/v1/scripture/passages", json={"texts": ["As John 3:16 says."]}, headers={"Accept-Language": "en"}
    )
    assert r.status_code == 200
    [[passage]] = r.json()
    assert passage["edition"] == "kjv"
    assert passage["text"].startswith("For God so loved the world")


def test_a_stranger_cannot_use_it(anon_client: TestClient) -> None:
    r = anon_client.post("/api/v1/scripture/passages", json={"texts": ["John 3:16"]})
    assert r.status_code == 401


def test_a_long_reference_list_is_cut_off(student_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fetch(ref: BibleRef, locale: str) -> str:
        calls.append(str(ref))
        return "text"

    monkeypatch.setattr(scripture, "fetch_verse", fetch)
    text = " ".join(f"Ps 119:{n}" for n in range(1, 101))
    r = student_client.post("/api/v1/scripture/passages", json={"texts": [text]}, headers={"Accept-Language": "ru"})
    assert r.status_code == 200
    assert len(r.json()[0]) == scripture.MAX_REFERENCES
    assert len(calls) == scripture.MAX_REFERENCES


def test_a_lesson_is_one_request_and_each_block_gets_its_own(
    student_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The blocks of a lesson go together; a reference split by a block edge
    does not run into the next one (Romans 8:28 then 1 Corinthians 13:4 is
    not Romans 8:281)."""
    monkeypatch.setattr(scripture, "fetch_verse", lambda ref, locale: f"text of {ref}")
    r = student_client.post(
        "/api/v1/scripture/passages",
        json={"texts": ["Рим 8:28\n1 \u041a\u043e\u0440. 13:4", "Нет ссылок.", "Снова Рим 8:28"]},
        headers={"Accept-Language": "ru"},
    )
    assert r.status_code == 200, r.text
    assert [[p["ref"] for p in block] for block in r.json()] == [
        ["romans 8:28", "1corinthians 13:4"],
        [],
        ["romans 8:28"],
    ]


def test_too_much_text_is_refused(student_client: TestClient) -> None:
    r = student_client.post("/api/v1/scripture/passages", json={"texts": ["x" * (scripture.MAX_TEXT + 1)]})
    assert r.status_code == 422


def test_a_reference_no_bible_has_costs_nothing_upstream(
    student_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def fetch(ref: BibleRef, locale: str) -> str:
        calls.append(str(ref))
        return "text"

    monkeypatch.setattr(scripture, "fetch_verse", fetch)
    r = student_client.post(
        "/api/v1/scripture/passages",
        json={"texts": ["Acts 100:1, Acts 1:999 and Acts 1:8"]},
        headers={"Accept-Language": "ru"},
    )
    assert r.status_code == 200
    assert calls == ["acts 1:8"]


def test_whole_chapters_and_another_edition_s_numbering_are_still_looked_up(
    student_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A whole chapter is an ordinary reading, and German Joel has a fourth chapter."""
    calls: list[str] = []

    def fetch(ref: BibleRef, locale: str) -> str:
        calls.append(str(ref))
        return "text"

    monkeypatch.setattr(scripture, "fetch_verse", fetch)
    r = student_client.post(
        "/api/v1/scripture/passages",
        json={"texts": ["Apg 2,1-47 und Joel 4,1 und Ps 119,1-176"]},
        headers={"Accept-Language": "de"},
    )
    assert r.status_code == 200
    assert sorted(calls) == ["acts 2:1-47", "joel 4:1", "psalms 119:1-176"]


def test_the_verse_cache_stays_within_its_text_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """Long passages are kept, but never past a cap on the text held."""
    from app.services.bible import api_source

    monkeypatch.setattr(api_source, "_cache", {})
    monkeypatch.setattr(api_source, "_cache_chars", 0)
    monkeypatch.setattr(api_source, "_CACHE_MAX_CHARS", 30)
    for i in range(5):
        api_source._remember(("en", f"PSA.{i}"), "x" * 10)
    assert list(api_source._cache) == [("en", "PSA.2"), ("en", "PSA.3"), ("en", "PSA.4")]
    assert api_source._cache_chars == 30
    # A 404 remembered as absent costs nothing against the budget.
    api_source._remember(("en", "JUD.2.1"), None)
    assert api_source._cache[("en", "JUD.2.1")] is None


# What each edition prints at its own numbers. The neighbours are here on
# purpose: a lookup that lands one psalm or one verse off answers with them
# rather than with nothing, which is exactly how the edition itself misleads.
_EDITIONS = {
    ("ru", "PSA.21.2"): "Боже мой! Боже мой! для чего Ты оставил меня?",
    ("ru", "PSA.22.1"): "Господь — Пастырь мой; я ни в чем не буду нуждаться.",
    ("ru", "PSA.20.3"): "Ты дал ему, чего желало сердце его.",
    ("ru", "PSA.15.10"): "ибо Ты не оставишь души моей во аде",
    ("uk", "PSA.22.1"): "Боже мій, Боже мій, чом Ти мене опустив?",
    ("uk", "PSA.23.1"): "Господь мій пастирь; не буду терпіти нужди.",
    ("en", "PSA.22.1"): "My God, my God, why have you forsaken me?",
    ("en", "PSA.23.1"): "The LORD is my shepherd; I shall not want.",
    ("de", "PSA.22.1"): "Dem Vorsänger, nach: Hindin der Morgenröte. Ein Psalm von David.",
    ("de", "PSA.22.2"): "Mein Gott, mein Gott, warum hast du mich verlassen?",
    ("de", "PSA.22.3"): "Mein Gott! ich rufe des Tages, und du antwortest nicht.",
}


def _cards(client: TestClient, monkeypatch: pytest.MonkeyPatch, text: str, locale: str) -> dict[str, str]:
    """Written reference to the text its card shows, through the real lookup
    and its renumbering — only the publisher's answers are stood in for."""
    from app.services.bible import api_source

    monkeypatch.setattr(api_source, "_cache", dict(_EDITIONS))
    r = client.post("/api/v1/scripture/passages", json={"texts": [text]}, headers={"Accept-Language": locale})
    assert r.status_code == 200, r.text
    return {p["written"]: p["text"] for p in r.json()[0]}


def test_a_russian_psalm_opens_the_psalm_its_author_was_reading(
    student_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Russian lesson numbers the Psalms as the Synodal Bible prints them.
    Read as the platform's numbers and renumbered again, «Пс. 22:1» opened
    the psalm before it."""
    assert _cards(student_client, monkeypatch, "Пс. 22:1, Пс. 21:2 и Пс. 15:10.", "ru") == {
        "Пс. 22:1": "Господь — Пастырь мой; я ни в чем не буду нуждаться.",
        "Пс. 21:2": "Боже мой! Боже мой! для чего Ты оставил меня?",
        "Пс. 15:10": "ибо Ты не оставишь души моей во аде",
    }


def test_a_german_psalm_opens_at_the_verse_its_author_counted(
    student_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Elberfelder numbers the heading; its 22,2 is the cry itself. The
    heading has no verse in the platform's numbering and is not linked."""
    assert _cards(student_client, monkeypatch, "Ps 22,2 und Ps 22,1.", "de") == {
        "Ps 22,2": "Mein Gott, mein Gott, warum hast du mich verlassen?",
    }


def test_english_and_ukrainian_psalms_open_as_written(
    student_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both number the Psalms as the platform does, so nothing moves."""
    assert _cards(student_client, monkeypatch, "Psalm 23:1 and Psalm 22:1.", "en") == {
        "Psalm 23:1": "The LORD is my shepherd; I shall not want.",
        "Psalm 22:1": "My God, my God, why have you forsaken me?",
    }
    assert _cards(student_client, monkeypatch, "Пс. 23:1 і Пс. 22:1.", "uk") == {
        "Пс. 23:1": "Господь мій пастирь; не буду терпіти нужди.",
        "Пс. 22:1": "Боже мій, Боже мій, чом Ти мене опустив?",
    }


def test_a_refused_english_verse_still_opens_in_the_named_king_james(
    student_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The publisher is refusing this minute (a 429, not a 404). Translation
    waits for the edition rather than store a lesson in two; the card stores
    nothing and names its edition, so it shows the King James text, marked."""
    import time

    from app.services.bible import api_source

    monkeypatch.setenv("YOUVERSION_API_KEY", "test-key")
    monkeypatch.setattr(api_source, "_cache", {})
    monkeypatch.setattr(api_source, "_refusing_until", time.monotonic() + 600)
    r = student_client.post(
        "/api/v1/scripture/passages", json={"texts": ["As John 3:16 says."]}, headers={"Accept-Language": "en"}
    )
    assert r.status_code == 200, r.text
    [[passage]] = r.json()
    assert passage["edition"] == "kjv"
    assert passage["text"].startswith("For God so loved the world")
