"""An assignment's brief is written in the lesson editor and rendered as
lesson HTML; a brief from before the editor is plain text and stays as typed.

The reader decides which a brief is by one rule (``MARKUP`` in
``frontend/src/lib/plainText.ts``); the server cleans exactly the texts that
rule calls HTML. Plain text is not run through bleach, which would store a
Zoom link's ``&`` as ``&amp;``.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from app.core import sanitize as sanitize_mod
from app.core.sanitize import looks_like_markup, rich_or_plain_as_text, sanitize_rich_or_plain
from app.models.assignment import Assignment
from app.services.calendar_ical import render_calendar
from app.services.calendar_service import build_calendar_events
from app.services.content_versions.write import record_human_version
from app.services.translation.registry import REGISTRY, entity_field_specs
from app.services.translation.staged_pipeline import _content_kind_of
from tests.test_progress_and_assignments import _seed_course_graph

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session

    from app.models.user import User

_FRONTEND_PLAIN_TEXT = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "plainText.ts"


def test_rich_or_plain_matches_the_reader() -> None:
    """The server's rule and the reader's are the same list of tags.

    If they drifted, a text the reader renders as HTML could be one the
    server left uncleaned (the frontend sanitizer would still stand, but
    alone), or a plain text could be escaped into ``&amp;``.
    """
    source = _FRONTEND_PLAIN_TEXT.read_text(encoding="utf-8")
    found = re.search(r"export const MARKUP = /(.+)/i\n", source)
    assert found, "MARKUP not found in plainText.ts"
    # A JS literal escapes its ``/``; a Python pattern has no need to.
    assert found.group(1).replace("\\/", "/") == sanitize_mod._MARKUP_RE.pattern
    assert sanitize_mod._MARKUP_RE.flags & re.IGNORECASE


class TestSanitizeRichOrPlain:
    def test_plain_text_is_kept_exactly(self) -> None:
        link = "Zoom: https://zoom.us/j/1?pwd=a&b"
        compare = "Сравните 2 < 3 и <имя>"
        text = f"{link}\n\n{compare}"
        assert not looks_like_markup(text)
        assert sanitize_rich_or_plain(text) == text

    def test_html_is_cleaned_like_a_lesson(self) -> None:
        dirty = (
            '<h2>Задание</h2><ul><li><a href="https://historyglobe.org" onclick="steal()">Глобус</a></li></ul>'
            "<script>alert(1)</script><p>Текст</p>"
        )
        clean = sanitize_rich_or_plain(dirty)
        assert "<script" not in clean
        assert "onclick" not in clean
        assert "<h2>Задание</h2>" in clean
        assert '<a href="https://historyglobe.org">Глобус</a>' in clean
        assert "<p>Текст</p>" in clean

    def test_javascript_link_is_dropped(self) -> None:
        clean = sanitize_rich_or_plain('<p><a href="javascript:alert(1)">x</a></p>')
        assert "javascript" not in clean


class TestBriefThroughTheApi:
    def test_create_cleans_html(self, client: TestClient, db: Session) -> None:
        _course, _mod, chapter = _seed_course_graph(db)
        r = client.post(
            "/api/v1/assignments",
            json={
                "chapter_id": chapter.id,
                "title": "Глобус",
                "description": '<p>Откройте <a href="https://historyglobe.org">глобус</a></p><img src=x onerror="x()">',
                "max_score": 10,
            },
        )
        assert r.status_code == 201, r.text
        assert "onerror" not in r.json()["description"]
        listed = client.get(f"/api/v1/assignments/chapter/{chapter.id}", params={"source": "1"})
        assert listed.status_code == 200, listed.text
        stored = listed.json()[0]["description"]
        assert "onerror" not in stored
        assert '<a href="https://historyglobe.org">глобус</a>' in stored

    def test_create_keeps_plain_text_as_typed(self, client: TestClient, db: Session) -> None:
        _course, _mod, chapter = _seed_course_graph(db)
        link = "https://zoom.us/j/1?pwd=a&b"
        read = "Прочитайте Рим 8."
        text = f"{read}\n{link}"
        r = client.post(
            "/api/v1/assignments",
            json={"chapter_id": chapter.id, "title": "T", "description": text, "max_score": 10},
        )
        assert r.status_code == 201, r.text
        assert r.json()["description"] == text

    def test_update_cleans_html(self, client: TestClient, db: Session) -> None:
        _course, _mod, chapter = _seed_course_graph(db)
        created = client.post(
            "/api/v1/assignments",
            json={"chapter_id": chapter.id, "title": "T", "description": "plain", "max_score": 10},
        )
        assert created.status_code == 201, created.text
        r = client.put(
            f"/api/v1/assignments/{created.json()['id']}",
            json={"description": "<p>ok</p><script>alert(1)</script>"},
        )
        assert r.status_code == 200, r.text
        assert "<script" not in r.json()["description"]
        assert r.json()["description"].startswith("<p>ok</p>")


class TestBriefIsTranslatedByWhatItIs:
    """A rich brief goes to the translator as a lesson block does (``html``:
    the markup hint, and cut into pieces when long); a plain one as before."""

    def _kind_of_brief(self, client: TestClient, db: Session, description: str) -> str:
        course, _mod, chapter = _seed_course_graph(db)
        # A draft: the brief is written straight through, not held for
        # release as an edit to a published course would be.
        course.status = "draft"
        db.commit()
        r = client.post(
            "/api/v1/assignments",
            json={"chapter_id": chapter.id, "title": "Задание", "description": description, "max_score": 10},
        )
        assert r.status_code == 201, r.text
        assignment = db.query(Assignment).filter(Assignment.id == uuid.UUID(r.json()["id"])).one()
        specs = {s.field: s for s in entity_field_specs(db, "assignment", assignment, "ru")}
        assert specs["description"].text == description
        return specs["description"].content_kind

    def test_html_brief_is_translated_as_html(self, client: TestClient, db: Session) -> None:
        brief = "<h2>Задание</h2><ul><li><p>Прочитайте Деяния 2 и ответьте на вопросы</p></li></ul>"
        assert self._kind_of_brief(client, db, brief) == "html"
        assert REGISTRY["chapter_block"].fields[0].content_kind == "html"

    def test_plain_brief_is_translated_as_plain(self, client: TestClient, db: Session) -> None:
        assert self._kind_of_brief(client, db, "Прочитайте Деяния 2 и ответьте на вопросы") == "plain"

    def test_an_edit_held_for_release_is_judged_the_same_way(self) -> None:
        # Edits to a published course are translated from the staging table.
        assert _content_kind_of("assignment", "description", "<p>Прочитайте</p>") == "html"
        assert _content_kind_of("assignment", "description", "Прочитайте") == "plain"
        # Other prose fields are unchanged.
        assert _content_kind_of("course_event", "description", "<p>x</p>") == "plain"


class TestBothSidesCallTheSameTextsHtml:
    """Equal pattern text is not equal meaning: Python's ``\\b`` and
    IGNORECASE are Unicode-aware, JavaScript's are ASCII. These are the
    cases where the two used to part ways."""

    def test_a_tag_name_running_into_a_letter_is_not_a_tag(self) -> None:
        # JS: «я» is not a word character, so ``\b`` after ``p`` holds there.
        # Both must agree it is HTML, so the server cleans what the reader renders.
        sneaky = "<pя><img src=x onerror=alert(1)></pя>"
        assert looks_like_markup(sneaky)
        assert "onerror" not in sanitize_rich_or_plain(sneaky)

    def test_long_s_does_not_fold_to_s(self) -> None:
        # Python IGNORECASE folds the long s (U+017F) to «s»; JS /i without /u does not.
        assert not looks_like_markup("<\u017fpan>")


class TestTheCalendarShowsTheBriefAsText:
    """A calendar card, the .ics download and the iCal feed show text; a
    brief in HTML reached them with its tags (review, 2026-12-11)."""

    def test_html_becomes_lines_with_addresses(self) -> None:
        html = (
            '<h2>Задание</h2><p>Откройте <a href="https://historyglobe.org/map">глобус</a>.</p>'
            "<ul><li><p>Первое</p></li><li><p>Второе &amp; третье</p></li></ul>"
        )
        url = "https://historyglobe.org/map"
        expected = ["Задание", "Откройте глобус (" + url + ").", "• Первое", "• Второе & третье"]
        assert rich_or_plain_as_text(html) == "\n".join(expected)

    def test_plain_text_is_untouched(self) -> None:
        text = "Прочитайте Рим 8.\n\n2 < 3"
        assert rich_or_plain_as_text(text) == text
        assert rich_or_plain_as_text(None) is None

    def test_deadline_and_ical_carry_text_not_tags(self, db: Session, teacher: User, student: User) -> None:
        course, _mod, chapter = _seed_course_graph(db)
        assignment = Assignment(
            id=uuid.uuid4(), chapter_id=chapter.id, max_score=10, due_date=datetime.now(UTC) + timedelta(days=3)
        )
        db.add(assignment)
        db.flush()
        record_human_version(
            db,
            entity_type="assignment",
            entity_id=str(assignment.id),
            field="description",
            locale="ru",
            text='<p>Откройте <a href="https://historyglobe.org">глобус</a></p><ul><li><p>Прочитайте</p></li></ul>',
        )
        db.commit()
        (event,) = [
            e
            for e in build_calendar_events(db, user=student, course_id=course.id, display_locale="ru")
            if e.source == "assignment_deadline"
        ]
        assert event.description == "Откройте глобус (https://historyglobe.org)\n• Прочитайте"
        feed = render_calendar([event], locale="ru")
        assert "<p>" not in feed
        assert "<a " not in feed
