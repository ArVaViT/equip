"""Improving the rules has to reach the translations already stored.

A machine row is skipped whenever its source hash still matches: same
source, same translation, nothing to do. That answers "has the author
changed this?" correctly and quietly answers "is this still the best we
know how to make?" wrongly.

Every quality change made — a glossary that settles a term, rules naming
each language's calques, a correcting pass, Scripture that resolves to
canon — improved only what came next. Several thousand stored rows kept
the quality of the day they were made, and the remedy was a person with
a list.

So a row carries the generation of the pipeline that produced it, and a
row from an older generation counts as a gap. The sweep finds it, the
queue takes it, and the catalogue re-translates itself. Raising the
number is the whole of the work.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest
from pydantic import SecretStr

from app.models.content_version import ContentVersion
from app.models.course import Course, CourseStatus
from app.models.user import User
from app.services.content_versions.write import record_human_version, record_mt_version
from app.services.translation.completeness import course_translation_completeness
from app.services.translation.hash import compute_source_hash
from app.services.translation.service import reset_translation_provider_cache
from app.services.translation.version import TRANSLATOR_VERSION

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

TEACHER_ID = uuid.UUID("00000000-0000-0000-0000-0000000000a1")


@pytest.fixture(autouse=True)
def _enable_translation(monkeypatch):
    # Completeness is a no-op without a provider — nothing would ever be
    # required, and every assertion below would pass vacuously.
    monkeypatch.setattr(
        "app.services.translation.service.settings.GEMINI_API_KEY",
        SecretStr("fake-test-key"),
        raising=False,
    )
    reset_translation_provider_cache()


@pytest.fixture
def course_with_one_translated_title(db: Session) -> Course:
    if db.get(User, TEACHER_ID) is None:
        db.add(User(id=TEACHER_ID, email="teacher@example.com", full_name="T", role="teacher"))
        db.commit()
    course = Course(
        id=f"course-{uuid.uuid4().hex[:8]}",
        status=CourseStatus.PUBLISHED,
        source_locale="ru",
        created_by=TEACHER_ID,
    )
    db.add(course)
    db.commit()
    text = "Первое послание к Коринфянам"
    record_human_version(
        db,
        entity_type="course",
        entity_id=str(course.id),
        field="title",
        locale="ru",
        text=text,
    )
    source_hash = compute_source_hash(text, locale="ru")
    for locale in ("en", "de", "uk"):
        record_mt_version(
            db,
            entity_type="course",
            entity_id=str(course.id),
            field="title",
            locale=locale,
            text=f"First Corinthians ({locale})",
            source_locale="ru",
            source_hash=source_hash,
        )
    db.commit()
    return course


def _mt_rows(db: Session, course: Course) -> list[ContentVersion]:
    return (
        db.query(ContentVersion)
        .filter(
            ContentVersion.entity_id == str(course.id),
            ContentVersion.origin == "mt",
            ContentVersion.superseded_by.is_(None),
        )
        .all()
    )


def _daily_challenge_question(db: Session):
    """A question complete in every language, made by the current pipeline."""
    from app.models.content_version import ContentVersion
    from app.models.daily_challenge import DailyChallengeOption, DailyChallengeQuestion
    from app.services.content_versions.write import record_human_version, record_mt_version
    from app.services.translation.hash import compute_source_hash

    if db.get(User, TEACHER_ID) is None:
        db.add(User(id=TEACHER_ID, email="teacher@example.com", full_name="T", role="teacher"))
        db.commit()
    question = DailyChallengeQuestion(
        id=uuid.uuid4(),
        question_type="multiple_choice",
        status="published",
        bible_book="Acts",
        bible_chapter=2,
        category="passage_exegesis",
        source_locale="ru",
        created_by=TEACHER_ID,
    )
    db.add(question)
    db.flush()
    option = DailyChallengeOption(id=uuid.uuid4(), question_id=question.id, order_index=0, is_correct=True)
    db.add(option)
    db.commit()

    for entity_type, entity_id, field, text in (
        ("daily_challenge_question", str(question.id), "question_text", "Что произошло в день Пятидесятницы?"),
        ("daily_challenge_option", str(option.id), "option_text", "Сошёл Святой Дух"),
    ):
        record_human_version(db, entity_type=entity_type, entity_id=entity_id, field=field, locale="ru", text=text)
        source_hash = compute_source_hash(text, locale="ru")
        for locale in ("en", "de", "uk"):
            record_mt_version(
                db,
                entity_type=entity_type,
                entity_id=entity_id,
                field=field,
                locale=locale,
                text=f"{text} [{locale}]",
                source_locale="ru",
                source_hash=source_hash,
            )
    db.commit()
    assert db.query(ContentVersion).filter(ContentVersion.entity_id == str(question.id)).count()
    return question


class TestARowRemembersWhoMadeIt:
    def test_a_fresh_translation_carries_the_current_generation(
        self, db: Session, course_with_one_translated_title: Course
    ) -> None:
        rows = _mt_rows(db, course_with_one_translated_title)
        assert rows
        assert all(row.translator_version == TRANSLATOR_VERSION for row in rows)

    def test_a_human_row_is_left_at_zero(self, db: Session, course_with_one_translated_title: Course) -> None:
        # Human translations are never re-translated, so the number has
        # nothing to say about them.
        human = (
            db.query(ContentVersion)
            .filter(
                ContentVersion.entity_id == str(course_with_one_translated_title.id),
                ContentVersion.origin == "human",
                ContentVersion.superseded_by.is_(None),
            )
            .one()
        )
        assert human.translator_version == 0


class TestAnOlderGenerationCountsAsAGap:
    def test_a_complete_course_stops_being_complete(
        self, db: Session, course_with_one_translated_title: Course
    ) -> None:
        before = course_translation_completeness(db, course_with_one_translated_title)
        assert before.is_complete, "the fixture should start whole"

        for row in _mt_rows(db, course_with_one_translated_title):
            row.translator_version = TRANSLATOR_VERSION - 1
        db.commit()

        after = course_translation_completeness(db, course_with_one_translated_title)
        assert not after.is_complete
        assert {gap.reason for gap in after.gaps} == {"stale"}

    def test_the_gap_names_every_language_it_affects(
        self, db: Session, course_with_one_translated_title: Course
    ) -> None:
        for row in _mt_rows(db, course_with_one_translated_title):
            row.translator_version = TRANSLATOR_VERSION - 1
        db.commit()
        gaps = course_translation_completeness(db, course_with_one_translated_title)
        assert {gap.locale for gap in gaps.gaps} == {"en", "de", "uk"}

    def test_re_recording_the_same_words_settles_the_row(
        self, db: Session, course_with_one_translated_title: Course
    ) -> None:
        # A newer pipeline that arrives at the same wording has confirmed
        # it. Leaving the old number would make the sweep pay for the
        # same answer on every cycle, forever.
        rows = _mt_rows(db, course_with_one_translated_title)
        for row in rows:
            row.translator_version = TRANSLATOR_VERSION - 1
        db.commit()
        sample = rows[0]
        record_mt_version(
            db,
            entity_type=sample.entity_type,
            entity_id=sample.entity_id,
            field=sample.field,
            locale=sample.locale,
            text=sample.text,
            source_locale=sample.source_locale or "ru",
            source_hash=sample.source_hash or "",
        )
        db.commit()
        assert course_translation_completeness(db, course_with_one_translated_title).by_locale() != {}
        refreshed = (
            db.query(ContentVersion)
            .filter(
                ContentVersion.entity_id == sample.entity_id,
                ContentVersion.locale == sample.locale,
                ContentVersion.superseded_by.is_(None),
            )
            .one()
        )
        assert refreshed.translator_version == TRANSLATOR_VERSION


class TestTheQuestionPoolIsSweptToo:
    """Courses re-translate themselves; the Daily Challenge has to as well.

    The reconciler walks courses, and the question pool is not a course.
    Without a rule of its own, three thousand question and option rows
    would keep the quality of the day they were written while every
    course in the catalogue moved on — and nobody would see it, because
    those rows serve perfectly well. They are just older than the rules.
    """

    def test_a_question_translated_by_an_older_pipeline_is_picked_up(self, db: Session, monkeypatch) -> None:
        from app.models.content_version import ContentVersion
        from app.services.daily_challenge.translate import questions_missing_a_language

        question = _daily_challenge_question(db)

        # Complete in every language, by the current pipeline: settled.
        assert questions_missing_a_language(db, limit=10) == []

        db.query(ContentVersion).filter(
            ContentVersion.entity_id == str(question.id),
            ContentVersion.origin == "mt",
        ).update({"translator_version": TRANSLATOR_VERSION - 1})
        db.commit()

        picked = questions_missing_a_language(db, limit=10)
        assert [q.id for q in picked] == [question.id]

    def test_a_human_translation_is_not_dragged_back_in(self, db: Session) -> None:
        from app.models.content_version import ContentVersion
        from app.services.daily_challenge.translate import questions_missing_a_language

        question = _daily_challenge_question(db)
        db.query(ContentVersion).filter(
            ContentVersion.entity_id == str(question.id),
        ).update({"origin": "human", "translator_version": 0})
        db.commit()
        assert questions_missing_a_language(db, limit=10) == []


class TestAFailureIsNotAnOlderGeneration:
    """A failed row says *this* pipeline could not produce text. Written at
    generation 0, it read as "made by an older pipeline", and completeness
    reports that as ``stale`` before it looks at the status: a failure
    the teacher's card never counted as one."""

    def test_a_first_failure_carries_the_current_generation(
        self, db: Session, course_with_one_translated_title: Course
    ) -> None:
        from app.services.content_versions.write import record_mt_failure

        row = record_mt_failure(
            db,
            entity_type="course",
            entity_id=str(course_with_one_translated_title.id),
            field="description",
            locale="de",
            source_locale="ru",
            source_hash="h",
        )
        assert row.translator_version == TRANSLATOR_VERSION

    def test_a_failed_row_is_reported_as_failed(self, db: Session, course_with_one_translated_title: Course) -> None:
        from app.services.content_versions.write import record_mt_failure

        course = course_with_one_translated_title
        [de] = [row for row in _mt_rows(db, course) if row.locale == "de"]
        de.status = "failed"
        de.text = ""
        de.translator_version = 0
        db.commit()
        record_mt_failure(
            db,
            entity_type="course",
            entity_id=str(course.id),
            field="title",
            locale="de",
            source_locale="ru",
            source_hash=de.source_hash,
            transient=True,
        )
        db.commit()

        gaps = course_translation_completeness(db, course).gaps
        assert [(gap.locale, gap.reason) for gap in gaps] == [("de", "failed")]

    def test_a_failure_does_not_relabel_a_translation_it_left_in_place(
        self, db: Session, course_with_one_translated_title: Course
    ) -> None:
        # A servable translation survives a failed retry (see
        # ``record_mt_failure``). Its words are still the older
        # pipeline's, so it must keep saying so.
        from app.services.content_versions.write import record_mt_failure

        course = course_with_one_translated_title
        [de] = [row for row in _mt_rows(db, course) if row.locale == "de"]
        de.translator_version = TRANSLATOR_VERSION - 1
        db.commit()
        record_mt_failure(
            db,
            entity_type="course",
            entity_id=str(course.id),
            field="title",
            locale="de",
            source_locale="ru",
            source_hash=de.source_hash,
        )
        db.commit()

        assert de.status == "ok"
        assert de.translator_version == TRANSLATOR_VERSION - 1
