# ruff: noqa: RUF001
"""A teacher who empties a description takes it away — in every language.

``dual_write_entity_content`` skips a blank text, on purpose: a save that
does not mention a field must not erase it. Every update route handed it
the cleared description anyway and stopped there, so the teacher's empty
field saved "successfully" and the old text — the Russian source and its
English, German and Ukrainian translations — stayed in front of students.
On a published course the unreleased edit of the description waiting for
its translations survived too, and would have been promoted back.

Each optional text field (``OPTIONAL_TEXT_FIELDS``) is covered through its
own update route: a ``null`` or blank removes every row of it, staged
edit included; a save that leaves it out keeps it; the required title
next to it is untouched.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from app.models.assignment import Assignment
from app.models.content_version import ContentVersion
from app.models.course import Chapter, Course, CourseStatus, Module
from app.models.course_event import CourseEvent
from app.models.quiz import Quiz
from app.models.staged_content_version import StagedContentVersion
from app.services.content_versions.dual_write import OPTIONAL_TEXT_FIELDS
from app.services.content_versions.write import record_human_version, record_mt_version
from app.services.staged_edits import stage_human_edit
from app.services.translation.hash import compute_source_hash
from app.services.translation.registry import REGISTRY
from tests.conftest import TEACHER_ID

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session

ABOUT = "Послание к Римлянам, главы с первой по восьмую, читаем медленно."
EDITED = "Послание к Римлянам, главы с девятой по шестнадцатую, читаем медленно."


@dataclass
class _Live:
    course_id: str
    ids: dict[str, str]


def _seed_texts(db: Session, entity_type: str, entity_id: str, course_id: str) -> None:
    """A title, and a description read in four languages with an edit of
    it waiting for its translations."""
    record_human_version(db, entity_type=entity_type, entity_id=entity_id, field="title", locale="ru", text="Римлянам")
    record_human_version(db, entity_type=entity_type, entity_id=entity_id, field="description", locale="ru", text=ABOUT)
    for locale in ("en", "de", "uk"):
        record_mt_version(
            db,
            entity_type=entity_type,
            entity_id=entity_id,
            field="description",
            locale=locale,
            text=f"{ABOUT} [{locale}]",
            source_locale="ru",
            source_hash=compute_source_hash(ABOUT, locale="ru"),
        )
    staged = stage_human_edit(
        db,
        entity_type=entity_type,
        entity_id=entity_id,
        course_id=course_id,
        field="description",
        locale="ru",
        text=EDITED,
    )
    assert staged is not None


@pytest.fixture()
def live(db: Session) -> _Live:
    course = Course(
        id=f"course-{uuid.uuid4().hex[:8]}",
        status=CourseStatus.PUBLISHED,
        source_locale="ru",
        created_by=TEACHER_ID,
    )
    module = Module(id=f"mod-{uuid.uuid4().hex[:8]}", course_id=course.id, order_index=0)
    chapter = Chapter(
        id=f"ch-{uuid.uuid4().hex[:8]}",
        course_id=course.id,
        module_id=module.id,
        title="Глава",
        order_index=0,
        chapter_type="quiz",
    )
    db.add_all([course, module, chapter])
    db.flush()
    quiz = Quiz(chapter_id=chapter.id)
    assignment = Assignment(chapter_id=chapter.id)
    event = CourseEvent(
        course_id=course.id,
        event_type="lecture",
        event_date=datetime.now(UTC) + timedelta(days=7),
        created_by=TEACHER_ID,
    )
    db.add_all([quiz, assignment, event])
    db.commit()
    ids = {
        "course": str(course.id),
        "module": str(module.id),
        "quiz": str(quiz.id),
        "assignment": str(assignment.id),
        "course_event": str(event.id),
    }
    for entity_type, entity_id in ids.items():
        _seed_texts(db, entity_type, entity_id, course.id)
    db.commit()
    return _Live(course_id=course.id, ids=ids)


def _url(live: _Live, entity_type: str) -> str:
    eid = live.ids[entity_type]
    return {
        "course": f"/api/v1/courses/{live.course_id}",
        "module": f"/api/v1/courses/{live.course_id}/modules/{eid}",
        "quiz": f"/api/v1/quizzes/{eid}",
        "assignment": f"/api/v1/assignments/{eid}",
        "course_event": f"/api/v1/courses/{live.course_id}/events/{eid}",
    }[entity_type]


def _rows(db: Session, entity_type: str, entity_id: str, field: str) -> list[ContentVersion]:
    db.expire_all()
    return (
        db.query(ContentVersion)
        .filter(
            ContentVersion.entity_type == entity_type,
            ContentVersion.entity_id == entity_id,
            ContentVersion.field == field,
        )
        .all()
    )


def _staged(db: Session, entity_type: str, entity_id: str, field: str) -> list[StagedContentVersion]:
    return (
        db.query(StagedContentVersion)
        .filter(
            StagedContentVersion.entity_type == entity_type,
            StagedContentVersion.entity_id == entity_id,
            StagedContentVersion.field == field,
        )
        .all()
    )


ENTITIES = sorted(OPTIONAL_TEXT_FIELDS)


def test_every_entity_with_an_optional_field_is_covered_here():
    assert set(ENTITIES) == {"course", "module", "quiz", "assignment", "course_event"}


def test_every_optional_field_is_a_translatable_one():
    """A name in the map that the registry does not know would remove
    nothing and be believed to."""
    for entity_type, fields in OPTIONAL_TEXT_FIELDS.items():
        registered = {spec.name for spec in REGISTRY[entity_type].fields}  # type: ignore[index]
        assert fields <= registered, entity_type
        assert "title" not in fields


@pytest.mark.parametrize("entity_type", ENTITIES)
@pytest.mark.parametrize("cleared", [None, "", "   "])
def test_clearing_removes_it_in_every_language(
    client: TestClient, db: Session, live: _Live, entity_type: str, cleared: str | None
):
    eid = live.ids[entity_type]
    assert len(_rows(db, entity_type, eid, "description")) == 4
    assert len(_staged(db, entity_type, eid, "description")) == 1

    resp = client.put(_url(live, entity_type), json={"description": cleared})

    assert resp.status_code == 200, resp.text
    assert not resp.json().get("description")
    assert _rows(db, entity_type, eid, "description") == []
    assert _staged(db, entity_type, eid, "description") == []
    # The title beside it is not touched.
    assert [r.text for r in _rows(db, entity_type, eid, "title")] == ["Римлянам"]


@pytest.mark.parametrize("entity_type", ENTITIES)
def test_a_save_that_leaves_it_out_keeps_it(client: TestClient, db: Session, live: _Live, entity_type: str):
    eid = live.ids[entity_type]

    resp = client.put(_url(live, entity_type), json={"title": "Послание к Римлянам"})

    assert resp.status_code == 200, resp.text
    assert len(_rows(db, entity_type, eid, "description")) == 4
    assert len(_staged(db, entity_type, eid, "description")) == 1


@pytest.mark.parametrize("entity_type", ENTITIES)
def test_an_empty_title_is_still_refused(client: TestClient, db: Session, live: _Live, entity_type: str):
    eid = live.ids[entity_type]

    resp = client.put(_url(live, entity_type), json={"title": ""})

    assert resp.status_code == 422, resp.text
    assert [r.text for r in _rows(db, entity_type, eid, "title")] == ["Римлянам"]


@pytest.fixture()
def series(db: Session, live: _Live) -> list[str]:
    """Three Saturdays of one series, each described in four languages."""
    series_id = uuid.uuid4()
    start = datetime.now(UTC) + timedelta(days=7)
    events = [
        CourseEvent(
            course_id=live.course_id,
            event_type="lecture",
            event_date=start + timedelta(weeks=week),
            series_id=series_id,
            created_by=TEACHER_ID,
        )
        for week in range(3)
    ]
    db.add_all(events)
    db.commit()
    ids = [str(e.id) for e in events]
    for eid in ids:
        _seed_texts(db, "course_event", eid, live.course_id)
    db.commit()
    return ids


@pytest.mark.parametrize(("scope", "reached"), [("all", {0, 1, 2}), ("following", {1, 2}), ("this", {1})])
def test_clearing_reaches_the_classes_the_scope_reaches(
    client: TestClient, db: Session, live: _Live, series: list[str], scope: str, reached: set[int]
):
    """The description goes from every class the edit applies to, and only
    from those: "this class" leaves its neighbours' descriptions alone."""
    resp = client.put(
        f"/api/v1/courses/{live.course_id}/events/{series[1]}",
        params={"scope": scope},
        json={"description": None},
    )

    assert resp.status_code == 200, resp.text
    for index, eid in enumerate(series):
        expected = 0 if index in reached else 4
        assert len(_rows(db, "course_event", eid, "description")) == expected, (scope, index)
        assert len(_staged(db, "course_event", eid, "description")) == (0 if index in reached else 1)
