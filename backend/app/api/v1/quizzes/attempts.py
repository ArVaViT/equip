"""Quiz attempts: student submit + teacher/student attempt listing."""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import Depends, Header, Query, status
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies import (
    get_current_user,
    refuse_if_chapter_locked,
    require_teacher,
    resolve_chapter_course_id,
    verify_chapter_access,
)
from app.core.database import get_db
from app.core.errors import ErrorCode, equip_error
from app.core.metrics import increment
from app.models.enrollment import Enrollment
from app.models.quiz import Quiz, QuizAttempt, QuizQuestion
from app.models.user import User
from app.schemas.locale import normalize_locale
from app.schemas.quiz import QuizAttemptResponse, QuizSubmitRequest
from app.services import quiz_service
from app.services.course_service import sync_enrollment_progress
from app.services.late_work import is_late, module_due_date_for_chapter
from app.services.translation.resolve_for_display import fetch_quiz_explanations

from ._deps import course_source_locale_for_chapter, get_quiz_or_404, verify_quiz_owner
from ._router import router


def _attempt_response(attempt: QuizAttempt, module_due: datetime | None) -> QuizAttemptResponse:
    """The attempt plus whether it came in after its module's due date.

    The deadline lives two tables away (chapter → module), so the row cannot
    say it by itself; every route that hands an attempt out passes through
    here (2026-10-03).
    """
    response = QuizAttemptResponse.model_validate(attempt)
    response.is_late = is_late(attempt.completed_at, module_due)
    return response


@router.post(
    "/{quiz_id}/submit",
    response_model=QuizAttemptResponse,
    summary="Submit a quiz attempt (student)",
    responses={
        200: {"description": "Attempt persisted with per-answer feedback"},
        403: {
            "description": "Student is not enrolled, or has used all allowed attempts "
            "(``max_attempts`` + any ``quiz_extra_attempts`` grant)."
        },
        404: {"description": "Quiz not found"},
    },
)
def submit_quiz(
    quiz_id: UUID,
    data: QuizSubmitRequest,
    accept_language: str | None = Header(default=None, alias="Accept-Language"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Submit one quiz attempt and persist the per-answer feedback.

    Concurrency: the ``Quiz`` row is locked ``FOR UPDATE`` so two
    parallel submits from the same student serialize on the lock —
    ``ensure_attempts_available`` re-counts inside the lock and the
    second request gets 403 if the first one consumed the last
    attempt.

    Scoring: auto-gradable question types (``multiple_choice``,
    ``true_false``) score immediately; manual types
    (``short_answer``, ``essay``) persist with ``points_earned = 0``
    and need a teacher to grade them later via
    ``PATCH /quizzes/answers/{answer_id}``. The returned ``passed``
    flag therefore stays ``False`` for any quiz with at least one
    manual question until the teacher grades enough of them to clear
    ``passing_score``. Exam attempts deliberately don't leak the
    ``correct_option_id`` back to the student — nor the teacher's
    explanation of it, which travels under the same rule.
    """
    # Cheap pre-check WITHOUT FOR UPDATE first — if the user isn't
    # enrolled, we can 403 without serializing other students on the
    # row lock. Holding the Quiz lock during the enrollment SELECT +
    # 403-raise was making non-enrolled attempts contend with
    # legitimate submitters under load.
    pre_quiz = db.query(Quiz.chapter_id).filter(Quiz.id == quiz_id).first()
    if not pre_quiz:
        raise equip_error(
            ErrorCode.RESOURCE_NOT_FOUND,
            status_code=status.HTTP_404_NOT_FOUND,
            message="Quiz not found",
            context={"resource_type": "quiz", "resource_id": str(quiz_id)},
        )
    course_id = resolve_chapter_course_id(db, pre_quiz.chapter_id)
    enrolled = (
        db.query(Enrollment)
        .filter(
            Enrollment.user_id == current_user.id,
            Enrollment.course_id == course_id,
        )
        .first()
    )
    if not enrolled:
        raise equip_error(
            ErrorCode.AUTH_FORBIDDEN,
            status_code=status.HTTP_403_FORBIDDEN,
            message="You must be enrolled in this course to submit quizzes",
            context={"resource_type": "quiz", "quiz_id": str(quiz_id), "course_id": course_id},
        )
    # What the student may read they may answer, and no more: a course taken
    # back to draft (or a binned lesson) is a 404 to read, and was still
    # taking attempts that counted (2026-10-03).
    verify_chapter_access(db, pre_quiz.chapter_id, current_user)
    refuse_if_chapter_locked(db, pre_quiz.chapter_id, current_user)

    # Lost-race fallback inside the helper: someone deleting the quiz
    # between the pre-check and the lock gets the same 404 the original
    # flow returned.
    quiz = get_quiz_or_404(db, quiz_id, load_questions=True, for_update=True)

    quiz_service.ensure_attempts_available(db, quiz, current_user.id)

    attempt = QuizAttempt(quiz_id=quiz_id, user_id=current_user.id)
    db.add(attempt)
    db.flush()

    questions_map: dict[UUID, QuizQuestion] = {q.id: q for q in quiz.questions}
    options_by_id, correct_option_map = quiz_service.index_quiz_options(quiz)
    # ``max_score`` is the full potential score including open-ended
    # questions so that students can't be auto-passed on half-graded
    # work (e.g. auto 4/4 on MCQ + pending 20-point essay would
    # otherwise report 100%). When the teacher later grades the essay
    # the ``passed`` flag is recomputed in ``grade_answer``.
    max_score = sum(q.points for q in quiz.questions)

    total_score, answer_results = quiz_service.persist_answers(
        db, attempt, quiz, data.answers, questions_map, options_by_id, correct_option_map
    )

    attempt.score = total_score
    attempt.max_score = max_score
    percentage = (total_score / max_score * 100) if max_score > 0 else 0
    # A quiz with only manual questions will have ``percentage == 0``
    # on submit and therefore will not auto-pass; ``passed`` stays
    # ``False`` until the teacher grades at least enough manual
    # answers to clear ``passing_score``.
    attempt.passed = max_score > 0 and percentage >= quiz.passing_score
    attempt.completed_at = datetime.now(UTC)

    # Why each right answer is right — on exactly the answers whose right
    # answer was just revealed. ``correct_option_id`` is the one decision
    # (``persist_answers``: not on an exam); an explanation shown where the
    # right option is hidden would give it away in words.
    #
    # Only on auto-marked questions. On an essay or a short answer the
    # explanation is, in effect, the model answer: on a quiz with attempts
    # to spare a student could hand in a blank essay, read it, and write
    # it out on the next attempt. Those questions have no right option to
    # reveal either, so they get nothing.
    if quiz_service.shows_correct_answers(quiz):
        explained = [q for q in quiz.questions if q.question_type in quiz_service.AUTO_GRADED_QUESTION_TYPES]
        explanations = fetch_quiz_explanations(
            db,
            [str(q.id) for q in explained],
            display_locale=normalize_locale(accept_language),
            source_locale=normalize_locale(course_source_locale_for_chapter(db, quiz.chapter_id)),
        )
        for result in answer_results:
            result.explanation = explanations.get(str(result.question_id))

    newly_completed_chapter = False
    if attempt.passed:
        newly_completed_chapter = quiz_service.upsert_passed_chapter_progress(db, current_user.id, str(quiz.chapter_id))
        sync_enrollment_progress(db, current_user.id, course_id)

    db.commit()
    db.refresh(attempt)
    assert attempt.started_at is not None

    # Emit the completion metric only AFTER the commit succeeds (and only when
    # this submit actually flipped the chapter) — emitting pre-commit
    # double-counts if the transaction rolls back.
    if newly_completed_chapter:
        increment(
            "equip.engagement.chapter_completed_total",
            chapter_id=str(quiz.chapter_id),
            course_id=course_id,
            completion_type="quiz",
        )

    return QuizAttemptResponse(
        id=attempt.id,
        quiz_id=attempt.quiz_id,
        user_id=attempt.user_id,
        score=attempt.score,
        max_score=attempt.max_score,
        passed=attempt.passed,
        started_at=attempt.started_at,
        completed_at=attempt.completed_at,
        answers=answer_results,
        is_late=is_late(attempt.completed_at, module_due_date_for_chapter(db, quiz.chapter_id)),
    )


@router.get("/{quiz_id}/attempts", response_model=list[QuizAttemptResponse])
def get_quiz_attempts(
    quiz_id: UUID,
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    teacher: User = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    quiz = get_quiz_or_404(db, quiz_id)
    verify_quiz_owner(db, quiz, teacher.id)
    rows = (
        db.query(QuizAttempt)
        .options(selectinload(QuizAttempt.answers))
        .filter(QuizAttempt.quiz_id == quiz_id)
        .order_by(QuizAttempt.started_at.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )
    module_due = module_due_date_for_chapter(db, quiz.chapter_id)
    return [_attempt_response(row, module_due) for row in rows]


@router.get("/{quiz_id}/my-attempts", response_model=list[QuizAttemptResponse])
def get_my_quiz_attempts(
    quiz_id: UUID,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    quiz = get_quiz_or_404(db, quiz_id)
    verify_chapter_access(db, quiz.chapter_id, current_user)

    rows = (
        db.query(QuizAttempt)
        .options(selectinload(QuizAttempt.answers))
        .filter(
            QuizAttempt.quiz_id == quiz_id,
            QuizAttempt.user_id == current_user.id,
        )
        .order_by(QuizAttempt.started_at.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )
    module_due = module_due_date_for_chapter(db, quiz.chapter_id)
    return [_attempt_response(row, module_due) for row in rows]
