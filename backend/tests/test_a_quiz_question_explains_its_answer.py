"""A question can say why its right answer is right — after the attempt, not before.

A student who got a question wrong was told "wrong" and shown the right
option, and nothing else: not why. The Daily Challenge has carried an
explanation since it began; a course quiz had no field for one.

The explanation gives the answer away, so it travels under the rule the
right answer travels under (``quiz_service.shows_correct_answers``): in
the response to a finished attempt on a quiz, never on an exam, and never
in the quiz a student is about to answer. It is the author's text like
the question is, so it lives in ``content_versions`` and is translated
by the same pipeline — and when it is optional and absent, nothing waits
for a translation of it.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest
from pydantic import SecretStr

from app.models.content_version import ContentVersion
from app.models.course import Chapter, Course, Module
from app.models.enrollment import Enrollment
from app.models.quiz import Quiz, QuizOption, QuizQuestion
from app.models.user import User, UserRole
from app.services.content_versions.write import record_human_version, record_mt_version
from app.services.translation.completeness import course_translation_completeness
from app.services.translation.hash import compute_source_hash
from app.services.translation.registry import entity_field_specs
from app.services.translation.service import reset_translation_provider_cache
from tests.conftest import STUDENT_ID, TEACHER_ID

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session

WHY = "Павел пишет это в Рим 1:7 — послание адресовано римской церкви."


def _active(db: Session, question_id: str, field: str = "explanation") -> list[ContentVersion]:
    return (
        db.query(ContentVersion)
        .filter(
            ContentVersion.entity_type == "quiz_question",
            ContentVersion.entity_id == question_id,
            ContentVersion.field == field,
            ContentVersion.superseded_by.is_(None),
        )
        .all()
    )


# ---------------------------------------------------------------------------
# The teacher writes it
# ---------------------------------------------------------------------------


def _draft_chapter(db: Session) -> str:
    course = Course(id="course-why", title="Римлянам", created_by=TEACHER_ID, status="draft", source_locale="ru")
    module = Module(id="mod-why", course_id=course.id, title="Раздел", order_index=0)
    chapter = Chapter(id="ch-why", module_id=module.id, title="Глава", order_index=0, chapter_type="quiz")
    db.add_all([course, module, chapter])
    db.commit()
    return chapter.id


def _question(explanation: str | None = WHY) -> dict:
    body: dict = {
        "question_text": "Кому адресовано послание к Римлянам?",
        "question_type": "multiple_choice",
        "order_index": 0,
        "points": 1,
        "options": [
            {"option_text": "Церкви в Риме", "is_correct": True, "order_index": 0},
            {"option_text": "Церкви в Коринфе", "is_correct": False, "order_index": 1},
        ],
    }
    if explanation is not None:
        body["explanation"] = explanation
    return body


def _create(client: TestClient, db: Session, *questions: dict) -> dict:
    chapter_id = _draft_chapter(db)
    resp = client.post(
        "/api/v1/quizzes",
        json={"chapter_id": chapter_id, "title": "Тест", "passing_score": 50, "questions": list(questions)},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _save_body(question: dict, **overrides) -> dict:
    body = {
        "question_text": question["question_text"],
        "question_type": question["question_type"],
        "order_index": question["order_index"],
        "points": question["points"],
        "min_words": question["min_words"],
        "options": [
            {
                "id": o["id"],
                "option_text": o["option_text"],
                "is_correct": o["is_correct"],
                "order_index": o["order_index"],
            }
            for o in question["options"]
        ],
    }
    body.update(overrides)
    return body


class TestTheTeacherWritesIt:
    def test_created_with_the_question_and_returned_to_the_teacher(self, client: TestClient, db: Session):
        quiz = _create(client, db, _question())
        question = quiz["questions"][0]
        assert question["explanation"] == WHY
        rows = _active(db, question["id"])
        assert [(r.locale, r.origin, r.text) for r in rows] == [("ru", "human", WHY)]

    def test_a_question_without_one_writes_nothing(self, client: TestClient, db: Session):
        quiz = _create(client, db, _question(explanation=None), _question(explanation="   ") | {"order_index": 1})
        for question in quiz["questions"]:
            assert question["explanation"] is None
            assert _active(db, question["id"]) == []

    def test_the_editor_reads_it_back(self, client: TestClient, db: Session):
        _create(client, db, _question())
        resp = client.get("/api/v1/quizzes/chapter/ch-why", params={"source": True})
        assert resp.status_code == 200, resp.text
        assert resp.json()["questions"][0]["explanation"] == WHY

    def test_too_long_is_refused(self, client: TestClient, db: Session):
        chapter_id = _draft_chapter(db)
        resp = client.post(
            "/api/v1/quizzes",
            json={
                "chapter_id": chapter_id,
                "title": "Тест",
                "questions": [_question(explanation="я" * 4001)],
            },
        )
        assert resp.status_code == 422

    def test_saving_the_question_changes_it(self, client: TestClient, db: Session):
        question = _create(client, db, _question())["questions"][0]
        resp = client.put(
            f"/api/v1/quizzes/questions/{question['id']}",
            json=_save_body(question, explanation="Рим 1:7."),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["questions"][0]["explanation"] == "Рим 1:7."
        assert [r.text for r in _active(db, question["id"])] == ["Рим 1:7."]

    def test_a_save_that_does_not_mention_it_keeps_it(self, client: TestClient, db: Session):
        """An editor from before explanations sends the question without
        the field; the teacher's explanation must survive it."""
        question = _create(client, db, _question())["questions"][0]
        body = _save_body(question, question_text="Кому адресовано это послание?")
        assert "explanation" not in body
        resp = client.put(f"/api/v1/quizzes/questions/{question['id']}", json=body)
        assert resp.status_code == 200, resp.text
        assert resp.json()["questions"][0]["explanation"] == WHY

    @pytest.mark.parametrize("cleared", [None, "", "  "])
    def test_a_save_can_remove_it(self, client: TestClient, db: Session, cleared):
        question = _create(client, db, _question())["questions"][0]
        resp = client.put(
            f"/api/v1/quizzes/questions/{question['id']}",
            json=_save_body(question, explanation=cleared),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["questions"][0]["explanation"] is None
        assert _active(db, question["id"]) == []
        # The question itself is untouched.
        assert len(_active(db, question["id"], "question_text")) == 1

    def test_the_one_field_patch_sets_and_removes_it(self, client: TestClient, db: Session):
        question = _create(client, db, _question(explanation=None))["questions"][0]
        url = f"/api/v1/quizzes/questions/{question['id']}"

        resp = client.patch(url, json={"explanation": WHY})
        assert resp.status_code == 200, resp.text
        assert resp.json()["questions"][0]["explanation"] == WHY

        resp = client.patch(url, json={"points": 2})
        assert resp.json()["questions"][0]["explanation"] == WHY

        resp = client.patch(url, json={"explanation": None})
        assert resp.status_code == 200, resp.text
        assert resp.json()["questions"][0]["explanation"] is None
        assert _active(db, question["id"]) == []


# ---------------------------------------------------------------------------
# The student reads it — after the attempt, on a quiz, in their language
# ---------------------------------------------------------------------------


def _taken_quiz(db: Session, *, quiz_type: str = "quiz", explained: bool = True):
    """A published Russian course with one two-question quiz; the student
    is enrolled. The first question is explained, the second is not."""
    if db.get(User, STUDENT_ID) is None:
        db.add(User(id=STUDENT_ID, email="student@example.com", full_name="S", role=UserRole.STUDENT.value))
    if db.get(User, TEACHER_ID) is None:
        db.add(User(id=TEACHER_ID, email="teacher@example.com", full_name="T", role=UserRole.TEACHER.value))
    db.flush()
    course = Course(id="course-take", title="Римлянам", created_by=TEACHER_ID, status="published", source_locale="ru")
    module = Module(id="mod-take", course_id=course.id, title="Раздел", order_index=0)
    chapter = Chapter(id="ch-take", module_id=module.id, title="Глава", order_index=0, chapter_type="quiz")
    for row in (
        course,
        module,
        chapter,
        Enrollment(id="enr-take", user_id=STUDENT_ID, course_id=course.id, progress=0),
    ):
        db.add(row)
        db.flush()
    quiz = Quiz(id=uuid.uuid4(), chapter_id=chapter.id, quiz_type=quiz_type, max_attempts=5, passing_score=50)
    db.add(quiz)
    db.flush()
    record_human_version(db, entity_type="quiz", entity_id=str(quiz.id), field="title", locale="ru", text="Тест")

    picked: dict[str, uuid.UUID] = {}
    questions = []
    for index, text in enumerate(("Кому адресовано послание?", "Кто автор послания?")):
        question = QuizQuestion(id=uuid.uuid4(), quiz_id=quiz.id, question_type="multiple_choice", order_index=index)
        db.add(question)
        db.flush()
        record_human_version(
            db, entity_type="quiz_question", entity_id=str(question.id), field="question_text", locale="ru", text=text
        )
        for o_index, (o_text, right) in enumerate((("Верный ответ", True), ("Неверный ответ", False))):
            option = QuizOption(id=uuid.uuid4(), question_id=question.id, is_correct=right, order_index=o_index)
            db.add(option)
            db.flush()
            record_human_version(
                db, entity_type="quiz_option", entity_id=str(option.id), field="option_text", locale="ru", text=o_text
            )
            if not right:
                picked[str(question.id)] = option.id
        questions.append(question)
    if explained:
        record_human_version(
            db, entity_type="quiz_question", entity_id=str(questions[0].id), field="explanation", locale="ru", text=WHY
        )
    db.commit()
    answers = [{"question_id": qid, "selected_option_id": str(oid)} for qid, oid in picked.items()]
    return quiz, questions, answers


def _by_question(body: dict) -> dict[str, dict]:
    return {a["question_id"]: a for a in body["answers"]}


class TestTheStudentReadsIt:
    def test_not_in_the_quiz_being_answered(self, student_client: TestClient, db: Session):
        _taken_quiz(db)
        resp = student_client.get("/api/v1/quizzes/chapter/ch-take", headers={"Accept-Language": "ru"})
        assert resp.status_code == 200, resp.text
        assert WHY not in resp.text
        assert all("explanation" not in q for q in resp.json()["questions"])

    def test_with_the_verdict_after_the_attempt(self, student_client: TestClient, db: Session):
        quiz, questions, answers = _taken_quiz(db)
        resp = student_client.post(
            f"/api/v1/quizzes/{quiz.id}/submit", json={"answers": answers}, headers={"Accept-Language": "ru"}
        )
        assert resp.status_code == 200, resp.text
        results = _by_question(resp.json())
        explained, plain = (results[str(q.id)] for q in questions)
        assert explained["correct_option_id"] is not None
        assert explained["explanation"] == WHY
        assert plain["explanation"] is None

    def test_never_on_an_exam(self, student_client: TestClient, db: Session):
        """An exam does not show the right answer, and the explanation
        would show it in words."""
        quiz, _questions, answers = _taken_quiz(db, quiz_type="exam")
        resp = student_client.post(
            f"/api/v1/quizzes/{quiz.id}/submit", json={"answers": answers}, headers={"Accept-Language": "ru"}
        )
        assert resp.status_code == 200, resp.text
        assert WHY not in resp.text
        for answer in resp.json()["answers"]:
            assert answer["correct_option_id"] is None
            assert answer["explanation"] is None

    @pytest.mark.parametrize("question_type", ["essay", "short_answer"])
    def test_never_on_a_written_answer(self, student_client: TestClient, db: Session, question_type: str):
        """On an essay the explanation is the model answer. A blank essay
        on a quiz with attempts left would buy it for the next attempt."""
        quiz, questions, answers = _taken_quiz(db)
        written = questions[0]
        written.question_type = question_type
        db.query(QuizOption).filter(QuizOption.question_id == written.id).delete()
        db.commit()
        answers = [a for a in answers if a["question_id"] != str(written.id)]
        answers.append({"question_id": str(written.id), "text_answer": ""})
        resp = student_client.post(
            f"/api/v1/quizzes/{quiz.id}/submit", json={"answers": answers}, headers={"Accept-Language": "ru"}
        )
        assert resp.status_code == 200, resp.text
        assert WHY not in resp.text
        assert _by_question(resp.json())[str(written.id)]["explanation"] is None

    def test_not_in_the_attempt_history(self, student_client: TestClient, db: Session):
        """The history does not carry the right option either; the
        explanation stays with it."""
        quiz, _questions, answers = _taken_quiz(db)
        student_client.post(f"/api/v1/quizzes/{quiz.id}/submit", json={"answers": answers})
        resp = student_client.get(f"/api/v1/quizzes/{quiz.id}/my-attempts")
        assert resp.status_code == 200
        assert WHY not in resp.text


@pytest.fixture()
def translation_configured(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        "app.services.translation.service.settings.GEMINI_API_KEY",
        SecretStr("fake-test-key"),
        raising=False,
    )
    reset_translation_provider_cache()
    yield
    reset_translation_provider_cache()


def _translate(db: Session, entity_type: str, entity_id: str, field: str, text: str, locale: str) -> None:
    record_mt_version(
        db,
        entity_type=entity_type,
        entity_id=entity_id,
        field=field,
        locale=locale,
        text=f"{text} [{locale}]",
        source_locale="ru",
        source_hash=compute_source_hash(text, locale="ru"),
    )


def _translate_all_but_explanations(db: Session, locales: tuple[str, ...]) -> None:
    rows = (
        db.query(ContentVersion).filter(ContentVersion.origin == "human", ContentVersion.field != "explanation").all()
    )
    for row in rows:
        for locale in locales:
            _translate(db, row.entity_type, row.entity_id, row.field, row.text, locale)
    db.commit()


@pytest.mark.usefixtures("translation_configured")
class TestInTheReadersLanguage:
    def test_translated_explanation_is_served(self, student_client: TestClient, db: Session):
        quiz, questions, answers = _taken_quiz(db)
        _translate_all_but_explanations(db, ("de",))
        _translate(db, "quiz_question", str(questions[0].id), "explanation", WHY, "de")
        db.commit()
        resp = student_client.post(
            f"/api/v1/quizzes/{quiz.id}/submit", json={"answers": answers}, headers={"Accept-Language": "de"}
        )
        assert resp.status_code == 200, resp.text
        assert _by_question(resp.json())[str(questions[0].id)]["explanation"] == f"{WHY} [de]"

    def test_untranslated_is_left_out_not_shown_in_russian(self, student_client: TestClient, db: Session):
        quiz, questions, answers = _taken_quiz(db)
        _translate_all_but_explanations(db, ("de",))
        resp = student_client.post(
            f"/api/v1/quizzes/{quiz.id}/submit", json={"answers": answers}, headers={"Accept-Language": "de"}
        )
        assert resp.status_code == 200, resp.text
        assert _by_question(resp.json())[str(questions[0].id)]["explanation"] is None
        assert WHY not in resp.text


# ---------------------------------------------------------------------------
# The translation pipeline
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("translation_configured")
class TestThePipeline:
    def test_an_explanation_is_planned_as_plain_text(self, db: Session):
        _quiz, questions, _answers = _taken_quiz(db)
        explained, plain = questions
        specs = {s.field: s for s in entity_field_specs(db, "quiz_question", explained, "ru")}
        assert set(specs) == {"question_text", "explanation"}
        assert specs["explanation"].text == WHY
        assert specs["explanation"].content_kind == "plain"
        assert [s.field for s in entity_field_specs(db, "quiz_question", plain, "ru")] == ["question_text"]

    def test_a_question_without_one_is_not_a_gap(self, db: Session):
        _taken_quiz(db, explained=False)
        _translate_all_but_explanations(db, ("en", "de", "uk"))
        course = db.get(Course, "course-take")
        completeness = course_translation_completeness(db, course)
        assert not any(gap.field == "explanation" for gap in completeness.gaps)
        assert not any(gap.entity_type in {"quiz", "quiz_question", "quiz_option"} for gap in completeness.gaps)

    def test_an_untranslated_one_is_a_gap(self, db: Session):
        _quiz, questions, _answers = _taken_quiz(db)
        _translate_all_but_explanations(db, ("en", "de", "uk"))
        course = db.get(Course, "course-take")
        gaps = [
            (gap.entity_id, gap.locale)
            for gap in course_translation_completeness(db, course).gaps
            if gap.field == "explanation"
        ]
        assert sorted(gaps) == sorted((str(questions[0].id), locale) for locale in ("en", "de", "uk"))


def test_a_cloned_course_keeps_its_explanations():
    """The clone copies the text fields it lists, and its comment says the
    list mirrors the registry. Nothing held it to that: a field the
    registry translates and the clone forgets lands empty in every copy."""
    from app.services.course_service._clone import _CLONABLE_TEXT_FIELDS
    from app.services.translation.registry import REGISTRY

    for entity_type, fields in _CLONABLE_TEXT_FIELDS.items():
        assert set(fields) == {spec.name for spec in REGISTRY[entity_type].fields}, entity_type  # type: ignore[index]
