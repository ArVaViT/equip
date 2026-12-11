"""Recognising the author's quotation must not spend the key the translation needs.

2026-12-11, the Acts course: every lesson body in Ukrainian and German
stayed untranslated, night after night. To decide whether a Russian
author quoted a verse, the substitution layer asked YouVersion for the
*Russian* text of every cited verse before looking at the bundled
Synodal file — which is the edition the authors quote and the one that
actually decides the match. A lesson cites 60 to 90 verses; the publisher
answered 429; a 429 holds every lookup in the process; and the
Ukrainian and German verses were never asked for. Each pass ended at
``scripture_withheld`` and the next pass did the same.

A quotation the bundle already recognises is settled without the
network.
"""

from __future__ import annotations

import httpx
import pytest

from app.services.bible import api_source
from app.services.bible.substitution import post_substitute, pre_substitute
from app.services.translation.gemini import _verses_not_yet_had

SOURCE = "<p>«Между тем рассеявшиеся ходили и благовествовали слово» (Деян. 8:4).</p>"
ACTS_8_4_UK = "Тим часом розпорошені ходили й звіщали слово."


class _Response:
    def __init__(self, status_code: int, content: str = "") -> None:
        self.status_code = status_code
        self._content = content
        self.headers = {"retry-after": "300"} if status_code == 429 else {}

    def json(self) -> dict[str, str]:
        return {"content": self._content}


@pytest.fixture
def publisher(monkeypatch):
    """YouVersion as it was that night: every Russian request refused,
    the Ukrainian edition ready to answer. Returns the bible ids asked."""
    api_source._cache.clear()
    monkeypatch.setenv("YOUVERSION_API_KEY", "test-key")
    asked: list[int] = []
    ru, uk = api_source.API_BIBLE_IDS["ru"], api_source.API_BIBLE_IDS["uk"]

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def get(self, url: str, **_kwargs):
            bible_id = int(url.split("/bibles/")[1].split("/")[0])
            asked.append(bible_id)
            if bible_id == ru:
                return _Response(429)
            if bible_id == uk:
                return _Response(200, ACTS_8_4_UK)
            return _Response(404)

    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: _Client())
    yield asked
    api_source._cache.clear()


def test_a_quotation_the_bundle_recognises_costs_no_request(publisher) -> None:
    _, subs = pre_substitute(SOURCE, "ru")

    assert [sub.ref.book for sub in subs] == ["acts"], "the Synodal quotation is still recognised"
    assert api_source.API_BIBLE_IDS["ru"] not in publisher, "the bundle settled it; Russian was asked anyway"


def test_the_target_verse_is_still_asked_for_and_served(publisher) -> None:
    markered, subs = pre_substitute(SOURCE, "ru")

    assert _verses_not_yet_had(subs, "uk") == [], "the Ukrainian verse was withheld behind a Russian 429"
    assert ACTS_8_4_UK in post_substitute(markered, subs, "uk")
    assert not api_source.publisher_is_refusing()


def test_a_quotation_the_bundle_does_not_recognise_still_asks_the_publisher(publisher, monkeypatch) -> None:
    # The bundle is not the last word: an author quoting another edition
    # is still compared against the API's, as before.
    from app.services.bible import substitution

    monkeypatch.setattr(substitution, "lookup", lambda ref, locale: None)
    pre_substitute(SOURCE, "ru")

    assert api_source.API_BIBLE_IDS["ru"] in publisher
