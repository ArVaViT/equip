# ruff: noqa: RUF001
# Russian test content on purpose: the course being prepared is written in
# one language and served in four, which is the situation these endpoints
# exist for. A Latin stand-in would not exercise the same path.
"""Getting a course translated before it goes out, and knowing where it is.

A draft is not translated by the pipeline: nobody is reading it, and
paying to translate wording that is still being rewritten is money spent
on sentences that will not survive the week. The consequence is that all
of the work lands at the moment of publication, and a large course sits
in ``publishing`` — invisible to everyone — for as long as that takes.

So the teacher gets to say when. "Prepare for publication" runs the
pipeline ahead of time; by the time they press publish there is nothing
left to do and the course goes out at once.

The second half is being able to see it happen. A progress call that
disagreed with the publication gate would be worse than none — the
button would say ready and the gate would refuse — so both read the same
completeness.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

import pytest
from pydantic import SecretStr

from app.models.course import Course
from app.models.staged_content_version import StagedContentVersion
from app.models.translation_job import TranslationJob, TranslationJobStatus
from app.models.user import User
from app.services.content_versions.write import record_human_version, record_mt_version
from app.services.translation.hash import compute_source_hash
from app.services.translation.service import reset_translation_provider_cache
from tests.conftest import TEACHER_ID

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session

_PREFIX = "/api/v1/courses"


@pytest.fixture(autouse=True)
def _enable_translation(monkeypatch):
    monkeypatch.setattr(
        "app.services.translation.service.settings.GEMINI_API_KEY",
        SecretStr("fake-test-key"),
        raising=False,
    )
    reset_translation_provider_cache()


def _course(db: Session, **overrides: Any) -> Course:
    if db.get(User, TEACHER_ID) is None:
        db.add(User(id=TEACHER_ID, email="teacher@example.com", full_name="T", role="teacher"))
        db.commit()
    course = Course(
        id=f"prep-{uuid.uuid4().hex[:8]}",
        status=overrides.pop("status", "draft"),
        source_locale="ru",
        created_by=TEACHER_ID,
    )
    db.add(course)
    db.commit()
    record_human_version(
        db,
        entity_type="course",
        entity_id=str(course.id),
        field="title",
        locale="ru",
        text="Курс о Деяниях",
    )
    db.commit()
    return course


def test_preparing_a_draft_hands_the_work_to_the_worker(client: TestClient, db: Session, monkeypatch):
    """Not done inside the request. A course is hundreds of provider round
    trips, and a request that waits for them ends in 504 with the work
    half finished and no way for the caller to know."""
    monkeypatch.setattr("app.core.config.settings.TRANSLATION_QUEUE_ENABLED", True)
    course = _course(db)

    resp = client.post(f"{_PREFIX}/{course.id}/translate")

    assert resp.status_code == 200
    body = resp.json()
    assert body["queued"] is True
    assert body["enabled"] is True

    jobs = db.query(TranslationJob).filter(TranslationJob.course_id == course.id).all()
    assert [j.status for j in jobs] == [TranslationJobStatus.QUEUED]


def test_a_second_press_does_not_queue_the_work_twice(client: TestClient, db: Session, monkeypatch):
    """A teacher who presses twice should not pay Gemini twice."""
    monkeypatch.setattr("app.core.config.settings.TRANSLATION_QUEUE_ENABLED", True)
    course = _course(db)

    client.post(f"{_PREFIX}/{course.id}/translate")
    client.post(f"{_PREFIX}/{course.id}/translate")

    assert db.query(TranslationJob).filter(TranslationJob.course_id == course.id).count() == 1


def test_progress_reports_what_is_still_missing_and_in_which_language(client: TestClient, db: Session):
    """One number would hide the thing that matters: which audience is
    waiting. A course that is complete in three languages and empty in
    the fourth is not 75% ready — it is not ready for Germans."""
    course = _course(db)
    # Title exists in ru (the source) and en only.
    record_mt_version(
        db,
        entity_type="course",
        entity_id=str(course.id),
        field="title",
        locale="en",
        text="A course on Acts",
        source_locale="ru",
        source_hash=compute_source_hash("Курс о Деяниях", locale="ru"),
    )
    db.commit()

    resp = client.get(f"{_PREFIX}/{course.id}/translation-progress")

    assert resp.status_code == 200
    body = resp.json()
    assert body["is_complete"] is False
    assert body["present"] == 1
    assert body["required"] == 3  # en, de, uk
    assert body["by_locale"] == {"de": 1, "uk": 1}
    assert body["gaps"]["missing"] == 2


def test_progress_agrees_with_the_publication_gate(client: TestClient, db: Session):
    """The button and the gate read the same completeness. If they could
    disagree, the button would say ready and publishing would refuse."""
    course = _course(db)
    source_hash = compute_source_hash("Курс о Деяниях", locale="ru")
    for locale in ("en", "de", "uk"):
        record_mt_version(
            db,
            entity_type="course",
            entity_id=str(course.id),
            field="title",
            locale=locale,
            text=f"[{locale}] Acts",
            source_locale="ru",
            source_hash=source_hash,
        )
    db.commit()

    progress = client.get(f"{_PREFIX}/{course.id}/translation-progress").json()
    assert progress["is_complete"] is True

    published = client.put(f"{_PREFIX}/{course.id}", json={"status": "published"})
    assert published.status_code == 200
    # Complete, so it goes straight out rather than waiting in ``publishing``.
    assert published.json()["status"] == "published"


def test_progress_surfaces_edits_that_are_stuck(client: TestClient, db: Session):
    """A held edit whose translation failed its check does not resolve on
    its own. Reporting it is the difference between "my change is on its
    way" and "my change did nothing", which is what the teacher would
    otherwise conclude."""
    course = _course(db, status="published")
    db.add(
        StagedContentVersion(
            entity_type="course",
            entity_id=str(course.id),
            course_id=str(course.id),
            field="title",
            locale="ru",
            text="Исправленное название",
            origin="human",
            status="ok",
        )
    )
    db.add(
        StagedContentVersion(
            entity_type="course",
            entity_id=str(course.id),
            course_id=str(course.id),
            field="title",
            locale="de",
            text="Etwas, das die Prüfung nicht bestand",
            origin="mt",
            status="needs_review",
            review_reason="[markup_mismatch]",
            source_locale="ru",
            source_hash=compute_source_hash("Исправленное название", locale="ru"),
        )
    )
    db.commit()

    body = client.get(f"{_PREFIX}/{course.id}/translation-progress").json()

    assert body["held_edits"] == 1
    assert body["blocked_edits"] == 1


def test_progress_is_owner_only(student_client: TestClient, db: Session):
    """Same rule as the rest of the course-edit surface: a stranger does
    not get to see which parts of an unpublished course exist."""
    course = _course(db)

    resp = student_client.get(f"{_PREFIX}/{course.id}/translation-progress")

    assert resp.status_code in (403, 404)


# ---------------------------------------------------------------------------
# What the card can say beyond a number
# ---------------------------------------------------------------------------
#
# The counts by reason were always in the response. What was not was an
# answer to the teacher's actual question — "is anything going to
# happen, and if not, who has to act?" — so a course held in
# ``publishing`` by one parked row looked, on the card, exactly like a
# course the pipeline was still working on: "1 remaining", for days.


def _parked_title(db: Session, course: Course, locale: str) -> None:
    record_mt_version(
        db,
        entity_type="course",
        entity_id=str(course.id),
        field="title",
        locale=locale,
        text="Something the check refused",
        source_locale="ru",
        source_hash=compute_source_hash("Курс о Деяниях", locale="ru"),
        status="needs_review",
        review_reason="[markup_mismatch] lost 2x<p>",
    )


def test_progress_says_a_person_has_to_act_and_on_how_many_rows(client: TestClient, db: Session):
    """One parked row, two missing. The parked one is the answer,
    because it is the one the teacher can do nothing about: the missing
    ones the pipeline will get to, the parked one waits for a reader."""
    course = _course(db, status="publishing")
    _parked_title(db, course, "de")
    db.commit()

    body = client.get(f"{_PREFIX}/{course.id}/translation-progress").json()

    assert body["stuck_reason"] == "needs_review"
    assert body["stuck_count"] == 1
    assert body["job_pending"] is False, "nothing is queued for this course; nothing will change on its own"


def test_progress_says_the_pipeline_is_still_working_when_it_is(client: TestClient, db: Session, monkeypatch):
    monkeypatch.setattr("app.core.config.settings.TRANSLATION_QUEUE_ENABLED", True)
    course = _course(db)
    client.post(f"{_PREFIX}/{course.id}/translate")

    body = client.get(f"{_PREFIX}/{course.id}/translation-progress").json()

    assert body["stuck_reason"] == "translating"
    assert body["stuck_count"] == 3  # en, de, uk — nothing translated yet
    assert body["job_pending"] is True


def test_progress_has_no_reason_when_the_course_is_whole(client: TestClient, db: Session):
    course = _course(db)
    for locale in ("en", "de", "uk"):
        record_mt_version(
            db,
            entity_type="course",
            entity_id=str(course.id),
            field="title",
            locale=locale,
            text=f"[{locale}] Acts",
            source_locale="ru",
            source_hash=compute_source_hash("Курс о Деяниях", locale="ru"),
        )
    db.commit()

    body = client.get(f"{_PREFIX}/{course.id}/translation-progress").json()

    assert body["stuck_reason"] is None
    assert body["stuck_count"] == 0


def test_every_gap_is_counted_under_some_reason(client: TestClient, db: Session):
    """The reasons add up to what is left. 2026-12-11, the Acts draft:
    ``present 2219 / required 2280`` over ``missing 0, needs_review 13,
    failed 0`` — forty-eight empty lesson bodies in Ukrainian and German
    counted under no reason at all, because a failed row was written
    with no pipeline generation and so read as ``stale``, and ``stale``
    was not in the summary. The teacher saw "nearly done"."""
    from app.services.content_versions.write import record_mt_failure

    course = _course(db)
    source_hash = compute_source_hash("Курс о Деяниях", locale="ru")
    # en: translated from wording the author has since changed.
    record_mt_version(
        db,
        entity_type="course",
        entity_id=str(course.id),
        field="title",
        locale="en",
        text="A course about something else",
        source_locale="ru",
        source_hash=compute_source_hash("Старое название", locale="ru"),
    )
    # de: the pipeline tried and got nothing (a withheld verse, an outage).
    record_mt_failure(
        db,
        entity_type="course",
        entity_id=str(course.id),
        field="title",
        locale="de",
        source_locale="ru",
        source_hash=source_hash,
        transient=True,
    )
    # uk: nothing yet.
    db.commit()

    body = client.get(f"{_PREFIX}/{course.id}/translation-progress").json()

    assert body["required"] - body["present"] == 3
    assert body["gaps"] == {"missing": 1, "needs_review": 0, "failed": 1, "stale": 1}


def test_progress_says_a_draft_waits_to_be_asked_not_that_it_is_translating(client: TestClient, db: Session):
    """A draft with gaps and no job is not being translated: the pipeline
    leaves drafts alone until the teacher presses "Translate now" or
    publishes. It used to answer ``translating`` with ``job_pending`` false
    — a wait the teacher could sit through forever (seen on a 456-gap
    draft, 2026-12-10)."""
    course = _course(db)  # a draft

    body = client.get(f"{_PREFIX}/{course.id}/translation-progress").json()

    assert body["stuck_reason"] == "draft"
    assert body["stuck_count"] == 3  # en, de, uk — the gaps are still counted
    assert body["job_pending"] is False


def test_a_course_sent_out_with_nothing_queued_is_still_translating(client: TestClient, db: Session):
    """Only a draft is waiting on the teacher. A course in ``publishing``
    is picked up by the reconciler on its own, so ``translating`` stays the
    honest word even with no job queued at this moment."""
    course = _course(db, status="publishing")

    body = client.get(f"{_PREFIX}/{course.id}/translation-progress").json()

    assert body["stuck_reason"] == "translating"
    assert body["job_pending"] is False
