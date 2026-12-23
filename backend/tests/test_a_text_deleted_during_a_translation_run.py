# ruff: noqa: RUF001
"""A teacher empties a description while it is being translated.

A run reads the source, spends up to three minutes on the provider, then
writes what came back. ``remove_cleared_optional_fields`` removes the
field in every language — but the run already holds the text, so it wrote
translations of it back, with no source beside them. No later pass
touches such a row (a field nobody wrote is not planned), so readers in
the other languages kept seeing the text the teacher had deleted.
"""

from __future__ import annotations

import threading
import uuid
from typing import TYPE_CHECKING, Any

import pytest
from pydantic import SecretStr
from sqlalchemy.orm import Query

from app.models.content_version import ContentVersion
from app.models.course import Course, CourseStatus
from app.models.staged_content_version import StagedContentVersion
from app.models.user import User
from app.services.content_versions.dual_write import remove_cleared_optional_fields
from app.services.content_versions.write import (
    delete_entities_cv_rows,
    delete_entity_cv_rows,
    delete_entity_field_cv_rows,
    record_human_version,
)
from app.services.course_service._courses import permanently_delete_course
from app.services.staged_edits import stage_human_edit
from app.services.translation import course_pipeline
from app.services.translation.course_pipeline import translate_course_content
from app.services.translation.protocol import TranslationError, TranslationResult
from app.services.translation.service import reset_translation_provider_cache
from app.services.translation.staged_pipeline import translate_staged_edits
from tests.conftest import TEACHER_ID

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session

TITLE = "Послание к Римлянам"
ABOUT = "Читаем послание медленно, главу за главой, с первой по восьмую."
EDITED = "Читаем послание медленно, главу за главой, с девятой по шестнадцатую."

_ANSWERS = {
    "en": "We read the letter slowly, one chapter after another.",
    "de": "Wir lesen den Brief langsam, ein Kapitel nach dem anderen.",
    "uk": "Читаємо послання повільно, розділ за розділом, від першого.",
}
_TITLES = {"en": "The Letter to the Romans", "de": "Der Brief an die Römer", "uk": "Послання до римлян"}


@pytest.fixture(autouse=True)
def _enable_translation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.services.translation.service.settings.GEMINI_API_KEY",
        SecretStr("fake-test-key"),
        raising=False,
    )
    reset_translation_provider_cache()


class _Provider:
    """Answers every request; ``meanwhile`` happens once, during a call
    for the description — the teacher's save landing mid-run."""

    name = "scripted"

    def __init__(self, meanwhile: Callable[[], None], *, fails: bool = False) -> None:
        self._meanwhile: Callable[[], None] | None = meanwhile
        self._fails = fails
        # Requests arrive on several threads and the test has one session.
        self._lock = threading.Lock()

    def translate(self, request):
        if request.text != TITLE:
            with self._lock:
                happen, self._meanwhile = self._meanwhile, None
                if happen is not None:
                    happen()
            if self._fails:
                raise TranslationError("no answer")
            return TranslationResult(text=_ANSWERS[request.target_locale], model="fake")
        return TranslationResult(text=_TITLES[request.target_locale], model="fake")


@pytest.fixture()
def course(db: Session) -> Course:
    db.add(User(id=TEACHER_ID, email="teacher@example.com", full_name="T", role="teacher"))
    db.flush()
    row = Course(
        id=f"course-{uuid.uuid4().hex[:8]}",
        status=CourseStatus.PUBLISHED,
        source_locale="ru",
        created_by=TEACHER_ID,
    )
    db.add(row)
    db.flush()
    for field, text in (("title", TITLE), ("description", ABOUT)):
        record_human_version(db, entity_type="course", entity_id=row.id, field=field, locale="ru", text=text)
    db.commit()
    return row


def _clear(db: Session, course: Course) -> None:
    remove_cleared_optional_fields(db, entity_type="course", entity_id=course.id, texts={"description": None})


def _locales(db: Session, model: type, course: Course, field: str) -> set[str]:
    db.expire_all()
    return {r.locale for r in db.query(model).filter(model.entity_id == course.id, model.field == field).all()}


def test_a_deleted_description_does_not_come_back_translated(db: Session, course: Course):
    translate_course_content(db, course, provider=_Provider(lambda: _clear(db, course)))

    assert _locales(db, ContentVersion, course, "description") == set()
    # The title beside it is translated as usual.
    assert _locales(db, ContentVersion, course, "title") == {"ru", "en", "de", "uk"}


def test_nor_as_a_failed_translation_waiting_to_be_retried(db: Session, course: Course):
    translate_course_content(db, course, provider=_Provider(lambda: _clear(db, course), fails=True))

    assert _locales(db, ContentVersion, course, "description") == set()


def test_nor_as_a_held_edit(db: Session, course: Course):
    stage_human_edit(
        db,
        entity_type="course",
        entity_id=course.id,
        course_id=course.id,
        field="description",
        locale="ru",
        text=EDITED,
    )
    db.commit()

    translate_staged_edits(db, course, provider=_Provider(lambda: _clear(db, course)))

    assert _locales(db, StagedContentVersion, course, "description") == set()
    assert _locales(db, ContentVersion, course, "description") == set()


def test_a_description_rewritten_during_the_run_is_kept(db: Session, course: Course):
    """Only a field with no author's text left loses its translations."""

    def rewrite() -> None:
        _clear(db, course)
        record_human_version(
            db, entity_type="course", entity_id=course.id, field="description", locale="ru", text=EDITED
        )

    translate_course_content(db, course, provider=_Provider(rewrite))

    assert _locales(db, ContentVersion, course, "description") == {"ru", "en", "de", "uk"}


def test_nor_when_it_was_deleted_as_the_run_was_planned(db: Session, course: Course, monkeypatch: pytest.MonkeyPatch):
    plan = course_pipeline.plan_course_tasks

    def plan_then_clear(db: Session, course: Course):
        tasks = plan(db, course)
        _clear(db, course)
        return tasks

    monkeypatch.setattr(course_pipeline, "plan_course_tasks", plan_then_clear)
    translate_course_content(db, course, provider=_Provider(lambda: None))

    assert _locales(db, ContentVersion, course, "description") == set()


def test_nor_as_a_held_edit_deleted_while_another_was_translated(db: Session, course: Course):
    """Held edits are read together and translated one after another."""
    for field, text in (("description", ABOUT + " Новое."), ("title", "Послание к Римлянам, заново")):
        stage_human_edit(
            db,
            entity_type="course",
            entity_id=course.id,
            course_id=course.id,
            field=field,
            locale="ru",
            text=text,
        )
    db.commit()

    def clear_title() -> None:
        delete_entity_field_cv_rows(db, entity_type="course", entity_id=course.id, field="title")

    translate_staged_edits(db, course, provider=_Provider(clear_title))

    assert _locales(db, StagedContentVersion, course, "description") == {"ru", "en", "de", "uk"}
    assert _locales(db, StagedContentVersion, course, "title") == set()


def test_a_run_that_repeats_the_old_words_survives_the_deletion(
    db: Session, course: Course, monkeypatch: pytest.MonkeyPatch
):
    """The same answer only refreshes the row's stamp. Left unwritten until
    the commit, that was an UPDATE of a row already deleted, and the error
    lost every translation of the run."""
    translate_course_content(db, course, provider=_Provider(lambda: None))
    db.query(ContentVersion).filter(ContentVersion.origin == "mt").update({ContentVersion.translator_version: 0})
    db.commit()

    run = course_pipeline.execute_plan

    def run_then_clear(*args, **kwargs):
        result = run(*args, **kwargs)
        _clear(db, course)
        return result

    monkeypatch.setattr(course_pipeline, "execute_plan", run_then_clear)
    translate_course_content(db, course, provider=_Provider(lambda: None))

    assert _locales(db, ContentVersion, course, "description") == set()
    assert _locales(db, ContentVersion, course, "title") == {"ru", "en", "de", "uk"}


@pytest.mark.parametrize("path", ["field", "entity", "entities", "course"])
def test_every_deletion_waits_for_a_run_before_it_deletes(
    db: Session, course: Course, monkeypatch: pytest.MonkeyPatch, path: str
):
    """A DELETE that waited for a run does not see the rows the run added.
    SQLite has no row locks, so what is checked is that they are asked for
    (on Postgres the race itself was run by hand, 2026-12-22)."""
    steps: list[str] = []
    lock, delete = Query.with_for_update, Query.delete

    def spy(step: str, real: Callable[..., Any]) -> Callable[..., Any]:
        def call(self: Query, *args: Any, **kwargs: Any) -> Any:
            if self.column_descriptions[0]["entity"] is ContentVersion:
                steps.append(step)
            return real(self, *args, **kwargs)

        return call

    monkeypatch.setattr(Query, "with_for_update", spy("lock", lock))
    monkeypatch.setattr(Query, "delete", spy("delete", delete))

    if path == "field":
        delete_entity_field_cv_rows(db, entity_type="course", entity_id=course.id, field="description")
    elif path == "entity":
        delete_entity_cv_rows(db, entity_type="course", entity_id=course.id)
    elif path == "entities":
        delete_entities_cv_rows(db, entity_type="course", entity_ids=[course.id])
    else:
        permanently_delete_course(db, course)

    assert steps == ["lock", "delete"]
