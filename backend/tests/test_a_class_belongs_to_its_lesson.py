"""A class on the calendar can name the lesson it is about.

Courses taught as "one module = one Zoom lecture" have a lesson per
lecture. The lesson page shows its class — the time, the Join button, then
the recording — from the event's ``chapter_id``, instead of the teacher
retyping it into the lesson's text. The link is checked to be one of the
course's own lessons, travels with no series edit, and is read through the
same course events endpoint with the same enrolment rule.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from app.api.dependencies import get_current_user
from app.main import app
from app.models.course import Chapter
from app.models.course_event import CourseEvent
from app.models.notification import Notification

from ._cv_helpers import make_course_with_text
from .conftest import TEACHER_ID
from .test_a_meeting_link_is_a_web_address import COURSES, _create_event, _published_course_with_student

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session

    from app.models.user import User


def _lesson(db: Session, course_id: str, title: str = "Лекция 1") -> str:
    chapter = Chapter(id=str(uuid.uuid4()), course_id=course_id, module_id=None, title=title, order_index=0)
    db.add(chapter)
    db.commit()
    return chapter.id


def _another_course(db: Session) -> str:
    return make_course_with_text(
        db,
        course_id=f"other-{uuid.uuid4().hex[:6]}",
        title="Другой курс",
        status="published",
        source_locale="ru",
        created_by=TEACHER_ID,
    ).id


def _as(user: User) -> None:
    app.dependency_overrides[get_current_user] = lambda: user


def test_the_lesson_is_saved_and_comes_back_everywhere_the_event_is_read(
    client: TestClient, db: Session, student: User
) -> None:
    course_id = _published_course_with_student(db, student)
    lesson = _lesson(db, course_id)

    created = _create_event(client, course_id, chapter_id=lesson)
    assert created.status_code == 201, created.text
    assert created.json()["chapter_id"] == lesson
    assert [e["chapter_id"] for e in client.get(f"{COURSES}/{course_id}/events").json()] == [lesson]
    assert [e["chapter_id"] for e in client.get(f"{COURSES}/{course_id}/events", params={"source": 1}).json()] == [
        lesson
    ]


def test_an_event_names_no_lesson_unless_told(client: TestClient, db: Session, student: User) -> None:
    course_id = _published_course_with_student(db, student)
    assert _create_event(client, course_id).json()["chapter_id"] is None


def test_a_lesson_of_another_course_is_refused(client: TestClient, db: Session, student: User) -> None:
    course_id = _published_course_with_student(db, student)
    foreign = _lesson(db, _another_course(db))

    r = _create_event(client, course_id, chapter_id=foreign)
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["context"]["reason"] == "chapter_not_in_course"
    assert db.query(CourseEvent).filter(CourseEvent.course_id == course_id).count() == 0

    event = _create_event(client, course_id).json()
    r = client.put(f"{COURSES}/{course_id}/events/{event['id']}", json={"chapter_id": foreign})
    assert r.status_code == 422, r.text
    db.expire_all()
    assert db.get(CourseEvent, uuid.UUID(event["id"])).chapter_id is None


def test_a_lesson_that_does_not_exist_or_is_in_the_bin_is_refused(
    client: TestClient, db: Session, student: User
) -> None:
    from datetime import UTC, datetime

    course_id = _published_course_with_student(db, student)
    assert _create_event(client, course_id, chapter_id="no-such-lesson").status_code == 422

    binned = _lesson(db, course_id)
    db.get(Chapter, binned).deleted_at = datetime.now(UTC)
    db.commit()
    assert _create_event(client, course_id, chapter_id=binned).status_code == 422


def test_an_unrelated_edit_keeps_a_link_to_a_lesson_since_binned(
    client: TestClient, db: Session, student: User
) -> None:
    """The form sends the link back with every edit. A lesson binned after
    the link was made must not make a retitle fail — and the link survives,
    so restoring the lesson restores its class."""
    from datetime import UTC, datetime

    course_id = _published_course_with_student(db, student)
    lesson = _lesson(db, course_id)
    event = _create_event(client, course_id, chapter_id=lesson).json()
    db.get(Chapter, lesson).deleted_at = datetime.now(UTC)
    db.commit()

    r = client.put(f"{COURSES}/{course_id}/events/{event['id']}", json={"title": "Новое имя", "chapter_id": lesson})
    assert r.status_code == 200, r.text
    assert r.json()["chapter_id"] == lesson


def test_the_link_is_changed_and_taken_off(client: TestClient, db: Session, student: User) -> None:
    course_id = _published_course_with_student(db, student)
    first, second = _lesson(db, course_id, "Лекция 1"), _lesson(db, course_id, "Лекция 2")
    event = _create_event(client, course_id, chapter_id=first).json()

    moved = client.put(f"{COURSES}/{course_id}/events/{event['id']}", json={"chapter_id": second})
    assert moved.status_code == 200, moved.text
    assert moved.json()["chapter_id"] == second

    # A patch that does not mention it leaves it alone.
    kept = client.put(f"{COURSES}/{course_id}/events/{event['id']}", json={"title": "Лекция"})
    assert kept.json()["chapter_id"] == second

    cleared = client.put(f"{COURSES}/{course_id}/events/{event['id']}", json={"chapter_id": None})
    assert cleared.json()["chapter_id"] is None


def test_a_new_series_links_only_its_first_class(client: TestClient, db: Session, student: User) -> None:
    course_id = _published_course_with_student(db, student)
    lesson = _lesson(db, course_id)
    r = _create_event(
        client,
        course_id,
        chapter_id=lesson,
        repeat={"every_weeks": 1, "until": "2099-10-24", "time_zone": "Europe/Kyiv"},
    )
    assert r.status_code == 201, r.text
    rows = client.get(f"{COURSES}/{course_id}/events").json()
    assert len(rows) == 4
    assert [e["chapter_id"] for e in rows] == [lesson, None, None, None]


def test_a_series_edit_does_not_carry_the_lesson_to_the_other_classes(
    client: TestClient, db: Session, student: User
) -> None:
    course_id = _published_course_with_student(db, student)
    lesson = _lesson(db, course_id)
    _create_event(client, course_id, repeat={"every_weeks": 1, "until": "2099-10-24", "time_zone": "Europe/Kyiv"})
    first = client.get(f"{COURSES}/{course_id}/events").json()[0]

    r = client.put(
        f"{COURSES}/{course_id}/events/{first['id']}",
        params={"scope": "all"},
        json={"duration_minutes": 45, "chapter_id": lesson},
    )
    assert r.status_code == 200, r.text
    rows = client.get(f"{COURSES}/{course_id}/events").json()
    assert [e["chapter_id"] for e in rows] == [lesson, None, None, None]
    # The rest of the edit still travels.
    assert {e["duration_minutes"] for e in rows} == {45}


def test_the_lesson_page_asks_for_its_own_classes(client: TestClient, db: Session, student: User) -> None:
    course_id = _published_course_with_student(db, student)
    lesson, other = _lesson(db, course_id, "Лекция 1"), _lesson(db, course_id, "Лекция 2")
    mine = _create_event(client, course_id, chapter_id=lesson).json()
    _create_event(client, course_id, chapter_id=other)
    _create_event(client, course_id)

    _as(student)
    r = client.get(f"{COURSES}/{course_id}/events", params={"chapter_id": lesson})
    assert r.status_code == 200, r.text
    assert [e["id"] for e in r.json()] == [mine["id"]]
    # Without the filter, the course's whole calendar, as before.
    assert len(client.get(f"{COURSES}/{course_id}/events").json()) == 3


def test_a_reader_outside_the_course_is_not_shown_a_lesson_s_classes(
    client: TestClient, db: Session, student: User
) -> None:
    course_id = _another_course(db)  # published, the student is not enrolled
    lesson = _lesson(db, course_id)
    _create_event(client, course_id, chapter_id=lesson)

    _as(student)
    r = client.get(f"{COURSES}/{course_id}/events", params={"chapter_id": lesson})
    assert r.status_code == 403


def test_a_hard_deleted_lesson_leaves_its_class_on_the_calendar(client: TestClient, db: Session, student: User) -> None:
    course_id = _published_course_with_student(db, student)
    lesson = _lesson(db, course_id)
    event = _create_event(client, course_id, chapter_id=lesson).json()

    db.delete(db.get(Chapter, lesson))
    db.commit()
    db.expire_all()
    row = db.get(CourseEvent, uuid.UUID(event["id"]))
    assert row is not None
    assert row.chapter_id is None


def test_linking_a_lesson_is_not_news_for_the_class(client: TestClient, db: Session, student: User) -> None:
    """The notices are about times and recordings; naming the lesson changes
    neither, so it sends nothing — and the recording notice still goes."""
    course_id = _published_course_with_student(db, student)
    lesson = _lesson(db, course_id)
    event = _create_event(client, course_id).json()
    before = db.query(Notification).count()

    client.put(f"{COURSES}/{course_id}/events/{event['id']}", json={"chapter_id": lesson})
    assert db.query(Notification).count() == before

    client.put(
        f"{COURSES}/{course_id}/events/{event['id']}",
        json={"chapter_id": lesson, "recording_url": "https://youtu.be/abc"},
    )
    assert db.query(Notification).filter(Notification.type == "recording_ready").count() == 1


def test_a_blank_lesson_is_no_lesson_on_create_and_on_update(client: TestClient, db: Session, student: User) -> None:
    course_id = _published_course_with_student(db, student)
    lesson = _lesson(db, course_id)

    created = _create_event(client, course_id, chapter_id="")
    assert created.status_code == 201, created.text
    assert created.json()["chapter_id"] is None

    event = _create_event(client, course_id, chapter_id=lesson).json()
    cleared = client.put(f"{COURSES}/{course_id}/events/{event['id']}", json={"chapter_id": ""})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["chapter_id"] is None
