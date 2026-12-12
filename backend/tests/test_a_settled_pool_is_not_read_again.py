"""A settled question pool is not read again until something in it changes.

``questions_missing_a_language`` reads every live Daily Challenge row, and
the idle translation tick asked it once a minute. On 2026-12-11 that one
statement was 70% of the database's time (23,043 calls since 2026-11-25,
68.6 ms mean), almost all of them answering "nothing to do".

The sweep now keeps a fingerprint of what that answer depends on and skips
the full read while the fingerprint holds and the pool was last found
settled. These tests hold the two halves of that: the idle tick stops
paying, and no change the app can make is hidden by it — each one is seen
on the very next tick, inside the same second, without waiting for the
mark to expire. The one kind of change the fingerprint cannot see (a row
rewritten with its ``updated_at`` held still) waits for the expiry, and the
last test pins that bound.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from pydantic import SecretStr
from sqlalchemy import text

from app.models.content_version import ContentVersion, ContentVersionStatus
from app.models.daily_challenge import DailyChallengeOption
from app.models.user import User, UserRole
from app.services.content_versions.write import record_human_version
from app.services.daily_challenge import translate as pool
from app.services.daily_challenge.translate import translate_pending_questions, translate_question
from app.services.translation.service import reset_translation_provider_cache

from .test_the_dead_questions_do_not_hold_the_queue import _Provider, _seed_question

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session

    from app.models.daily_challenge import DailyChallengeQuestion


#: The full check itself, kept before any test swaps in its counting twin,
#: so the tests can ask it directly without that read being counted.
_REAL_CHECK = pool.questions_missing_a_language


@pytest.fixture(autouse=True)
def _enable_translation(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        "app.services.translation.service.settings.GEMINI_API_KEY",
        SecretStr("fake-test-key"),
        raising=False,
    )
    reset_translation_provider_cache()
    yield
    reset_translation_provider_cache()


@pytest.fixture
def author(db: Session) -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"settled-{uuid.uuid4().hex[:8]}@example.com",
        full_name="Question Author",
        role=UserRole.TEACHER.value,
    )
    db.add(user)
    db.commit()
    return user


@pytest.fixture
def full_reads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """How many times the sweep paid for the full read."""
    calls: list[int] = []

    def counting(db: Session, *, limit: int) -> list[DailyChallengeQuestion]:
        calls.append(limit)
        return _REAL_CHECK(db, limit=limit)

    monkeypatch.setattr(pool, "questions_missing_a_language", counting)
    return calls


def _settled_pool(db: Session, author: User) -> DailyChallengeQuestion:
    question = _seed_question(db, author_id=author.id, created_at=datetime.now(UTC) - timedelta(days=3))
    translate_question(db, question, provider=_Provider())
    assert _REAL_CHECK(db, limit=10) == []
    return question


def _machine_row(db: Session, question: DailyChallengeQuestion, locale: str = "de") -> ContentVersion:
    return (
        db.query(ContentVersion)
        .filter(
            ContentVersion.entity_type == "daily_challenge_question",
            ContentVersion.entity_id == str(question.id),
            ContentVersion.field == "question_text",
            ContentVersion.locale == locale,
            ContentVersion.superseded_by.is_(None),
        )
        .one()
    )


class TestAnIdlePool:
    def test_is_read_once_not_every_tick(self, db: Session, author: User, full_reads: list[int]) -> None:
        _settled_pool(db, author)

        first = translate_pending_questions(db, limit=5, provider=_Provider())
        second = translate_pending_questions(db, limit=5, provider=_Provider())
        third = translate_pending_questions(db, limit=5, provider=_Provider())

        assert (first.questions, second.questions, third.questions) == (0, 0, 0)
        assert len(full_reads) == 1, "a pool found settled was read again with nothing changed"

    def test_a_pool_with_work_is_not_marked(self, db: Session, author: User, full_reads: list[int]) -> None:
        # Work in the pool changes the pool; there is nothing to remember.
        _seed_question(db, author_id=author.id, created_at=datetime.now(UTC))

        report = translate_pending_questions(db, limit=5, provider=_Provider())

        assert report.questions == 1
        mark = db.execute(text("SELECT 1 FROM worker_leases WHERE name = :n"), {"n": pool.POOL_SETTLED_MARK}).first()
        assert mark is None


def _reopen_by_clearing_the_hash(db: Session, question: DailyChallengeQuestion, _author: User) -> None:
    _machine_row(db, question).source_hash = None
    db.commit()


def _fail_a_row(db: Session, question: DailyChallengeQuestion, _author: User) -> None:
    row = _machine_row(db, question, "uk")
    row.status = ContentVersionStatus.FAILED
    row.attempts = 0
    db.commit()


def _edit_the_source(db: Session, question: DailyChallengeQuestion, author: User) -> None:
    record_human_version(
        db,
        entity_type="daily_challenge_question",
        entity_id=str(question.id),
        field="question_text",
        locale="en",
        text="Who wrote the letter to the church in Rome?",
        authored_by=author.id,
    )
    db.commit()


def _add_a_question(db: Session, _question: DailyChallengeQuestion, author: User) -> None:
    _seed_question(db, author_id=author.id, created_at=datetime.now(UTC))


def _add_a_bare_option(db: Session, question: DailyChallengeQuestion, _author: User) -> None:
    # No content rows at all: the full check catches it from the option
    # side, so the fingerprint must notice the option itself.
    db.add(DailyChallengeOption(question_id=question.id, is_correct=False, order_index=1))
    db.commit()


def _demote_a_translation(db: Session, question: DailyChallengeQuestion, _author: User) -> None:
    from app.services.translation.version import TRANSLATOR_VERSION

    _machine_row(db, question, "ru").translator_version = TRANSLATOR_VERSION - 1
    db.commit()


class TestEveryChangeIsSeenOnTheNextTick:
    @pytest.mark.parametrize(
        "change",
        [
            _reopen_by_clearing_the_hash,
            _fail_a_row,
            _edit_the_source,
            _add_a_question,
            _add_a_bare_option,
            _demote_a_translation,
        ],
    )
    def test_without_waiting_for_the_mark_to_expire(
        self,
        db: Session,
        author: User,
        full_reads: list[int],
        change: Callable[[Session, DailyChallengeQuestion, User], None],
    ) -> None:
        question = _settled_pool(db, author)
        assert translate_pending_questions(db, limit=5, provider=_Provider()).questions == 0

        change(db, question, author)

        assert _REAL_CHECK(db, limit=10) != [], "the change itself should open work"
        assert translate_pending_questions(db, limit=5, provider=_Provider()).questions >= 1
        assert len(full_reads) == 2

    def test_a_new_pipeline_generation_reopens_the_pool(
        self, db: Session, author: User, full_reads: list[int], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Raising TRANSLATOR_VERSION touches no row, so only the code's own
        # constant in the fingerprint can tell the tick something changed.
        from app.services.translation import version

        _settled_pool(db, author)
        assert translate_pending_questions(db, limit=5, provider=_Provider()).questions == 0

        monkeypatch.setattr(version, "TRANSLATOR_VERSION", version.TRANSLATOR_VERSION + 1)

        assert translate_pending_questions(db, limit=5, provider=_Provider()).questions >= 1
        assert len(full_reads) == 2


class TestWhatTheFingerprintCannotSee:
    def test_waits_no_longer_than_the_recheck(self, db: Session, author: User, full_reads: list[int]) -> None:
        question = _settled_pool(db, author)
        assert translate_pending_questions(db, limit=5, provider=_Provider()).questions == 0

        # A translation of a sentence nobody wrote, written in place with
        # its timestamp held still — what a hand edit with the triggers off,
        # or a transaction that straddled the fingerprint, can leave.
        row = _machine_row(db, question)
        held_still = row.updated_at
        changed = db.execute(
            text(
                "UPDATE content_versions SET source_hash = :h, updated_at = :t "
                "WHERE entity_id = :e AND field = 'question_text' AND locale = 'de' AND superseded_by IS NULL"
            ),
            {"h": "0" * 64, "t": held_still, "e": str(question.id)},
        )
        db.commit()
        assert changed.rowcount == 1
        assert _REAL_CHECK(db, limit=10) != []

        assert translate_pending_questions(db, limit=5, provider=_Provider()).questions == 0
        assert len(full_reads) == 1

        # The mark runs out — POOL_SETTLED_RECHECK after it was written.
        expires_at = db.execute(
            text("SELECT expires_at FROM worker_leases WHERE name = :n"), {"n": pool.POOL_SETTLED_MARK}
        ).scalar_one()
        written = datetime.fromisoformat(str(expires_at)) - pool.POOL_SETTLED_RECHECK
        assert abs(written.replace(tzinfo=UTC) - datetime.now(UTC)) < timedelta(minutes=1)
        db.execute(
            text("UPDATE worker_leases SET expires_at = :t WHERE name = :n"),
            {"t": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(), "n": pool.POOL_SETTLED_MARK},
        )
        db.commit()

        assert translate_pending_questions(db, limit=5, provider=_Provider()).questions >= 1
        assert len(full_reads) == 2
