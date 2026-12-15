"""Quiz business logic.

Extracted from ``app/api/v1/quizzes.py`` so the router modules stay
thin. Anything that isn't strictly "parse HTTP, call a service,
serialize the response" lives here.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from fastapi import status
from sqlalchemy.exc import IntegrityError

from app.core.errors import ErrorCode, equip_error
from app.models.chapter_progress import ChapterProgress
from app.models.quiz import (
    Quiz,
    QuizAnswer,
    QuizAttempt,
    QuizExtraAttempt,
    QuizOption,
    QuizQuestion,
)
from app.schemas.quiz import QuizAnswerResult
from app.services.course_service import sync_enrollment_progress
from app.services.domain_access import resolve_chapter_course_id

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.orm import Session

AUTO_GRADED_QUESTION_TYPES = ("multiple_choice", "true_false")
MANUAL_GRADED_QUESTION_TYPES = ("short_answer", "essay")


def ensure_attempts_available(db: Session, quiz: Quiz, user_id: UUID) -> None:
    """Raise 403 if the student has used every allowed attempt on ``quiz``."""
    if quiz.max_attempts is None:
        return
    used_attempts = (
        db.query(QuizAttempt)
        .filter(
            QuizAttempt.quiz_id == quiz.id,
            QuizAttempt.user_id == user_id,
            QuizAttempt.completed_at.isnot(None),
        )
        .count()
    )
    extra = (
        db.query(QuizExtraAttempt)
        .filter(
            QuizExtraAttempt.quiz_id == quiz.id,
            QuizExtraAttempt.user_id == user_id,
        )
        .first()
    )
    total_allowed = quiz.max_attempts + (extra.extra_attempts if extra else 0)
    if used_attempts >= total_allowed:
        detail = "Exam attempts limit reached" if quiz.quiz_type == "exam" else "Maximum attempts reached"
        raise equip_error(
            ErrorCode.QUIZ_ATTEMPTS_EXHAUSTED,
            status_code=status.HTTP_403_FORBIDDEN,
            message=detail,
            context={"resource_type": "quiz", "quiz_id": str(quiz.id), "max_attempts": total_allowed},
        )


def index_quiz_options(
    quiz: Quiz,
) -> tuple[dict[str, QuizOption], dict[str, UUID]]:
    """Build ``{option_id: option}`` + ``{question_id: correct_option_id}`` maps.

    Options were already eager-loaded on ``quiz``, so this is just a
    fan-out over already-in-memory rows.
    """
    options_by_id: dict[str, QuizOption] = {}
    correct_option_map: dict[str, UUID] = {}
    for q in quiz.questions:
        for o in q.options:
            options_by_id[str(o.id)] = o
            if o.is_correct:
                correct_option_map[str(o.question_id)] = o.id
    return options_by_id, correct_option_map


def grade_auto_answer(
    question: QuizQuestion,
    selected_option_id: UUID | None,
    options_by_id: dict[str, QuizOption],
) -> tuple[bool, int]:
    """Return ``(is_correct, points_earned)`` for an auto-gradable answer."""
    if question.question_type not in AUTO_GRADED_QUESTION_TYPES or not selected_option_id:
        return False, 0
    option = options_by_id.get(str(selected_option_id))
    if option and option.question_id == question.id and option.is_correct:
        return True, int(question.points)
    return False, 0


def _add_answer_row(
    db: Session,
    *,
    attempt_id: UUID,
    question_id: UUID,
    selected_option_id: UUID | None,
    text_answer: str | None,
    is_correct: bool,
    points_earned: int,
    graded_at: datetime | None,
    correct_option_id: UUID | None,
) -> QuizAnswerResult:
    """Insert one ``QuizAnswer`` and return its matching ``QuizAnswerResult``.

    Both the "student submitted this" and "student skipped this"
    branches need to write a row with identical column shape and emit a
    response payload with identical column shape. This collapses the
    duplicate ORM/Pydantic construction down to one place so a future
    column addition only has to be made twice (model + schema) instead
    of four times (model + schema, x submitted, x skipped).
    """
    # Pre-generate the PK so we can build the result row without
    # round-tripping a flush per answer. ``submit_quiz`` commits once
    # at the end, which flushes everything.
    answer_id = uuid.uuid4()
    db.add(
        QuizAnswer(
            id=answer_id,
            attempt_id=attempt_id,
            question_id=question_id,
            selected_option_id=selected_option_id,
            text_answer=text_answer,
            is_correct=is_correct,
            points_earned=points_earned,
            graded_at=graded_at,
        )
    )
    return QuizAnswerResult(
        id=answer_id,
        question_id=question_id,
        selected_option_id=selected_option_id,
        text_answer=text_answer,
        is_correct=is_correct,
        points_earned=points_earned,
        correct_option_id=correct_option_id,
    )


def shows_correct_answers(quiz: Quiz) -> bool:
    """Whether a finished attempt is told the right answers.

    Not on an exam. The one rule for everything that gives an answer away:
    ``correct_option_id`` and the teacher's explanation of it — the latter
    on auto-marked questions only (``submit_quiz``).
    """
    return quiz.quiz_type != "exam"


def persist_answers(
    db: Session,
    attempt: QuizAttempt,
    quiz: Quiz,
    submitted: list,
    questions_map: dict[UUID, QuizQuestion],
    options_by_id: dict[str, QuizOption],
    correct_option_map: dict[str, UUID],
) -> tuple[int, list[QuizAnswerResult]]:
    """Write ``QuizAnswer`` rows for submitted AND unanswered questions.

    Returns ``(total_score, answer_results)``. Exam attempts do not leak
    the correct option back to the student.
    """
    show_correct = shows_correct_answers(quiz)
    total_score = 0
    answer_results: list[QuizAnswerResult] = []
    answered: set[Any] = set()
    now = datetime.now(UTC)

    def correct_for(question_id: Any) -> UUID | None:
        return correct_option_map.get(str(question_id)) if show_correct else None

    for ans in submitted:
        question = questions_map.get(ans.question_id)
        if not question:
            raise equip_error(
                ErrorCode.VALIDATION_FAILED,
                status_code=status.HTTP_400_BAD_REQUEST,
                message=f"Unknown question_id: {ans.question_id}",
                context={"resource_type": "quiz_question", "question_id": str(ans.question_id)},
            )
        if question.id in answered:
            # The schema refuses this; a caller that skips it must not be
            # able to score one question twice.
            raise equip_error(
                ErrorCode.VALIDATION_FAILED,
                status_code=status.HTTP_400_BAD_REQUEST,
                message=f"Question answered more than once: {ans.question_id}",
                context={"resource_type": "quiz_question", "question_id": str(ans.question_id)},
            )
        answered.add(question.id)
        if ans.selected_option_id is not None:
            # An option of this question or none. Anything else was a 409
            # from the foreign key, or — an option of another question —
            # stored as this student's choice and shown to the teacher.
            option = options_by_id.get(str(ans.selected_option_id))
            if option is None or option.question_id != question.id:
                raise equip_error(
                    ErrorCode.VALIDATION_FAILED,
                    status_code=status.HTTP_400_BAD_REQUEST,
                    message=f"Option {ans.selected_option_id} is not an option of question {ans.question_id}",
                    context={"resource_type": "quiz_option", "question_id": str(ans.question_id)},
                )
        is_correct, points_earned = grade_auto_answer(question, ans.selected_option_id, options_by_id)
        total_score += points_earned
        # Auto-gradable answers are scored deterministically right now,
        # so they get ``graded_at`` stamped at submit. Open-ended
        # answers (essay / short_answer) keep ``graded_at = NULL`` until
        # a teacher hits PATCH /quizzes/answers/{id} — the pending
        # queue uses that NULL as its single source of truth for "this
        # answer still needs a human".
        auto_graded_at = now if question.question_type in AUTO_GRADED_QUESTION_TYPES else None
        # An open answer with nothing in it is a skipped question, and is
        # recorded like one (below). Kept as pending, it read «waiting for
        # review» to the student forever while no teacher queue showed it —
        # both queues need text — and an exam's one attempt was spent on it
        # (2026-10-03).
        text_answer = ans.text_answer if (ans.text_answer or "").strip() else None
        if question.question_type not in AUTO_GRADED_QUESTION_TYPES and text_answer is None:
            auto_graded_at = now
        answer_results.append(
            _add_answer_row(
                db,
                attempt_id=attempt.id,
                question_id=ans.question_id,
                selected_option_id=ans.selected_option_id,
                text_answer=text_answer,
                is_correct=is_correct,
                points_earned=points_earned,
                graded_at=auto_graded_at,
                correct_option_id=correct_for(ans.question_id),
            )
        )

    # Record a zeroed answer for every question the student skipped. This
    # keeps ``max_score`` honest and makes the results screen render
    # every row, not just the ones the student touched.
    #
    # Auto-gradable skips are final at 0. Open-ended skips have no
    # ``text_answer`` so they never enter the pending queue (the query
    # requires ``text_answer IS NOT NULL``), but stamping ``graded_at``
    # for them too keeps ``graded_at IS NULL`` strictly equivalent to
    # "an essay/short_answer with text awaiting review".
    for q in quiz.questions:
        if q.id in answered:
            continue
        answer_results.append(
            _add_answer_row(
                db,
                attempt_id=attempt.id,
                question_id=q.id,
                selected_option_id=None,
                text_answer=None,
                is_correct=False,
                points_earned=0,
                graded_at=now,
                correct_option_id=correct_for(q.id),
            )
        )
    return total_score, answer_results


def upsert_passed_chapter_progress(db: Session, user_id: UUID, chapter_id: str) -> bool:
    """Mark the chapter as ``quiz``-completed for the student (idempotent).

    Returns ``True`` iff THIS call flipped the chapter to completed, so the
    caller can emit ``equip.engagement.chapter_completed_total`` AFTER its
    own ``db.commit()``. Emitting in here (pre-commit) double-counted: on
    the concurrent-completion rollback path the counter fired even though
    the row write was rolled back.

    Race-safe: a concurrent teacher-mark-complete or assignment-submit
    for the same ``(user, chapter)`` may also be inserting a progress
    row. We wrap the INSERT in a SAVEPOINT so the unique-constraint
    collision aborts only the savepoint — not the caller's transaction
    — and re-fetch the winner row to apply the "completed = true"
    update on top of it.
    """
    cp = (
        db.query(ChapterProgress)
        .filter(
            ChapterProgress.user_id == user_id,
            ChapterProgress.chapter_id == chapter_id,
        )
        .first()
    )
    if not cp:
        try:
            with db.begin_nested():
                cp = ChapterProgress(user_id=user_id, chapter_id=chapter_id)
                db.add(cp)
                db.flush()
        except IntegrityError:
            cp = (
                db.query(ChapterProgress)
                .filter(
                    ChapterProgress.user_id == user_id,
                    ChapterProgress.chapter_id == chapter_id,
                )
                .first()
            )
            if cp is None:
                raise
    if not cp.completed:
        cp.completed = True
        cp.completed_at = datetime.now(UTC)
        cp.completion_type = "quiz"
        return True
    if cp.completion_type == "excused":
        # Excused, then well enough to sit the quiz anyway — and they passed it.
        # A real pass supersedes the waiver: the row has to say the student did
        # this, or lifting the exemption later reopens a chapter they earned.
        cp.completion_type = "quiz"
        cp.completed_by = None
    return False


def recompute_attempt_grade(db: Session, attempt: QuizAttempt, quiz: Quiz) -> str | None:
    """Re-aggregate ``score`` / ``passed`` from the persisted answer rows.

    Called after every manual grade update so the attempt stays in sync
    without the teacher having to touch a "recompute" button. If
    ``passed`` flipped ``False`` → ``True`` the chapter is marked done
    and the enrollment progress is re-synced.

    Returns the ``course_id`` iff this re-grade newly completed the chapter
    (so the caller emits ``chapter_completed_total`` AFTER commit), else
    ``None``.
    """
    rows = db.query(QuizAnswer).filter(QuizAnswer.attempt_id == attempt.id).all()
    # ``max_score`` stays what it was at submission: a finished attempt keeps
    # its own scale, and an edit to a question re-scores nothing already
    # graded (see ``quizzes/questions.py``). But a manual grade is capped by
    # the question's *current* points, so a question re-weighted upwards
    # after submission could push the score past the attempt's own maximum
    # — an essay re-weighted 10 → 50 and marked 50 read 51/11, 463% in the
    # course grade (2026-10-03). The score never exceeds what the attempt
    # was out of.
    attempt.score = min(
        sum(int(r.points_earned or 0) for r in rows),
        int(attempt.max_score or 0) or sum(int(r.points_earned or 0) for r in rows),
    )
    was_passed = bool(attempt.passed)
    max_score = int(attempt.max_score or 0)
    percentage = (attempt.score / max_score * 100) if max_score > 0 else 0
    attempt.passed = max_score > 0 and percentage >= quiz.passing_score

    if attempt.passed == was_passed:
        return None

    course_id = resolve_chapter_course_id(db, quiz.chapter_id)
    if attempt.passed:
        # fail → pass: mark the chapter done and sync progress up.
        newly_completed = upsert_passed_chapter_progress(db, attempt.user_id, str(quiz.chapter_id))
        sync_enrollment_progress(db, attempt.user_id, course_id)
        return course_id if newly_completed else None
    else:
        # pass → fail (teacher lowered a manual grade below passing). The
        # inverse used to be missing: the chapter stayed quiz-completed and
        # enrollment.progress stayed inflated, so certificate eligibility
        # was based on a grade the student no longer holds. Un-complete the
        # chapter ONLY when (a) it was completed via the quiz path (don't
        # clobber a teacher-mark / assignment completion) and (b) no OTHER
        # passing attempt for this chapter survives, then re-sync down.
        _undo_quiz_chapter_completion(db, attempt.user_id, quiz.chapter_id, exclude_attempt_id=attempt.id)
        sync_enrollment_progress(db, attempt.user_id, course_id)
    # pass→fail un-completes; nothing newly completed, so no metric to emit.
    return None


def _undo_quiz_chapter_completion(db: Session, user_id: UUID, chapter_id: str, *, exclude_attempt_id: UUID) -> None:
    """Clear a quiz-sourced chapter completion when the student no longer
    has any passing attempt for that chapter. No-op if the chapter was
    completed by a different path or another passing attempt remains."""
    other_pass = (
        db.query(QuizAttempt.id)
        .join(Quiz, QuizAttempt.quiz_id == Quiz.id)
        .filter(
            Quiz.chapter_id == chapter_id,
            QuizAttempt.user_id == user_id,
            QuizAttempt.passed.is_(True),
            QuizAttempt.id != exclude_attempt_id,
        )
        .first()
    )
    if other_pass is not None:
        return

    cp = (
        db.query(ChapterProgress)
        .filter(
            ChapterProgress.user_id == user_id,
            ChapterProgress.chapter_id == str(chapter_id),
        )
        .first()
    )
    if cp is not None and cp.completed and cp.completion_type == "quiz":
        cp.completed = False
        cp.completed_at = None
