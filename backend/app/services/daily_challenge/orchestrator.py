# ruff: noqa: RUF001, RUF002
"""6-round AI question generation orchestrator for the Daily Challenge.

Vadym's original instruction: "Тут нужен очень большой совет и очень
много работы с агентами параллельно, чтобы было много раз проверок,
была конфронтация и споры по поводу вопросов и ответов." This module
is the implementation.

Pipeline (per Agent C's design)

  Round 1 — Independent generation
    Agent A and Agent B each independently propose N candidate
    questions for the same passage. Different prompt seeds / model
    temperatures so we see variance.

  Round 2 — Cross-critique
    Each agent attacks the other's batch against the failure-mode
    taxonomy. The artifact is two arrays of critiques.

  Round 3 — Synthesis
    A third agent ("moderator") receives both batches + both critique
    arrays and picks the surviving questions, applying revisions
    where both critics agreed.

  Round 4 — Validation (three sub-checks)
    a) Scripture validation: AUTOMATED via app/services/bible/.
       The cited verse must exist in BOTH KJV (1769) and Synodal
       (1876); the answer must be defensible from both. If either
       lookup fails the question is auto-rejected with
       'rejected_scripture'.
    b) Doctrinal review: LLM-driven against the contested-doctrine
       list. Output: pass | needs_framing | reject.
    c) Bilingual review: LLM-driven. Its verdict gates the question;
       the Russian rendering it proposes is read by nobody and stored
       nowhere — see Round 6.

  Round 5 — Pilot review
    Logged with status 'pilot_summary' only: no check happens here.
    People can answer a draft from the editorial UI before promoting
    it; the replenish worker promotes past this stage with nobody
    having answered (see Round 6). The placeholder event keeps the
    audit trail one shape across the AI and editorial phases.

  Round 6 — Publish-ready persistence
    For each surviving question, create a DRAFT row in
    ``daily_challenge_questions`` using the existing
    ``create_question`` service, and stop: this module publishes
    nothing. Who publishes depends on the caller. From the editorial UI
    a person walks the draft through ``promote_status`` and
    ``publish_question``, or rejects it. From the daily replenish
    worker (``replenish.py``) the survivor of the six rounds is
    promoted through every stage — Round 5 included — and published on
    the same tick, with nobody in between. "AI never publishes" is the
    lessons' rule (a teacher sends a course out, and it waits in
    ``publishing`` until its translations are checked); the Daily
    Challenge publishes itself once the six rounds are passed
    (decided 2026-10-23).

Every round writes a row to ``daily_challenge_question_events`` with
the same ``generation_run_id``. Editorial UI can later replay the
entire generation history for one question by joining on that key.

Cost note: at default settings one run = ~6 LLM round-trips
(2× R1 generation + 2× R2 critique + 1× R3 synthesis + 1× doctrinal +
1× bilingual = 7 calls). Scripture validation is local (no LLM cost).
The orchestrator commits the bank in batches of ~5-10 candidates per
run, so 90 questions ≈ 9-18 runs ≈ ~70-130 LLM calls — order of $0.10
on Gemini Flash Lite. Cost is not the bottleneck; quality is.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app.services.bible.books import find_book
from app.services.bible.references import BibleRef, parse_references
from app.services.bible.store import lookup
from app.services.bible.substitution import canonical_for_display, pre_substitute
from app.services.daily_challenge.admin import OptionDraft, _log_event, create_question
from app.services.daily_challenge.llm import GeminiPromptClient, LLMError
from app.services.daily_challenge.prompts import (
    ROUND_1_SYSTEM,
    ROUND_1_USER_TEMPLATE,
    ROUND_2_SYSTEM,
    ROUND_2_USER_TEMPLATE,
    ROUND_3_SYSTEM,
    ROUND_3_USER_TEMPLATE,
    ROUND_4_BILINGUAL_SYSTEM,
    ROUND_4_BILINGUAL_USER_TEMPLATE,
    ROUND_4_DOCTRINAL_SYSTEM,
    ROUND_4_DOCTRINAL_USER_TEMPLATE,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class GenerationRequest:
    """Input to ``run_generation``."""

    book: str  # canonical book name e.g. 'Romans'
    chapter: int
    verse_from: int | None = None
    verse_to: int | None = None
    n_candidates_per_agent: int = 10
    max_survivors: int = 6
    created_by: uuid.UUID | None = None


@dataclass(slots=True)
class GenerationOutcome:
    """Return value from ``run_generation``."""

    generation_run_id: uuid.UUID
    created_question_ids: list[uuid.UUID] = field(default_factory=list)
    rejected_at_scripture: int = 0
    rejected_at_doctrinal: int = 0
    rejected_at_bilingual: int = 0
    rounds_executed: int = 0
    errors: list[str] = field(default_factory=list)


def _fetch_canonical_texts(
    book: str, chapter: int, verse_from: int | None, verse_to: int | None
) -> tuple[str | None, str | None]:
    """Pull the KJV + Synodal text for the cited passage. Both must
    exist — if either misses the orchestrator refuses to generate
    (the validation rule below requires BOTH translations to support
    the answer, so we can't even propose questions against a passage
    where one side is missing).

    Callers pass the canonical-ish book name from the request body;
    we resolve it through ``find_book`` so 'Romans' / 'Rom.' / 'Рим.'
    all hit the same lowercase slug the bundled JSON is keyed on."""
    slug = find_book(book)
    if slug is None:
        return None, None
    v_start = verse_from or 1
    v_end = verse_to or verse_from or v_start
    ref = BibleRef(book=slug, chapter=chapter, verse_start=v_start, verse_end=v_end)

    # The same editions the reader is shown, not the ones that happen to
    # be on disk.
    #
    # This used to read the bundled files, which for English is the King
    # James Version — and a model handed KJV text quotes KJV back. 62 of
    # the questions in production carry `spake`, `saith`, `unto`, `thee`
    # inside otherwise contemporary English prose, and they are not
    # translation defects: the questions were written that way. The
    # translation layer had already moved to a modern edition; the
    # generator had not, so it kept manufacturing the problem.
    #
    # And only those. The King James file stands in for English where
    # ``canonical_for_display`` says it may — a verse the modern edition
    # does not carry, or no key at all — and not because the publisher
    # refused this minute: until 2026-12-11 a 429 here fell through to
    # the file, and a run generated during one quoted KJV while the next
    # quoted the Berean Standard Bible. A refused verse fails the run as
    # "canonical text missing", which is retried, as Russian already was.
    en = canonical_for_display(ref, "en")
    ru = canonical_for_display(ref, "ru")
    return en, ru


def _verses_the_text_cites(candidate: dict[str, Any], book: str, chapter: int) -> dict[str, Any]:
    """``candidate`` with ``verse_start``/``verse_end`` taken from the
    references its own question and explanation cite in this chapter.

    The model fills the two fields separately from the text, and fills
    them wrong: asked about Romans 3 it wrote ``"verse_start": 3,
    "verse_end": 2`` — the chapter number, then a range that runs
    backwards — for a question reading "According to Romans 3:1". The
    scripture check asks only whether verse 3 exists, which it does. On
    2026-09-27 thirty of the 275 questions carried a verse equal to the
    chapter, four of them from September, and the Daily Challenge card
    printed that number to every student: "Luke 23:23" over a question
    about Luke 23:1.

    What the question cites is what the student reads beside the
    number, so it decides; the explanation only when the question cites
    nothing — it may reach further ("According to John 3:14-16" with an
    explanation that goes on to 3:17). With no citation in this chapter
    the model's numbers stand, and a range that runs backwards is left
    for the scripture check to refuse.
    """
    slug = find_book(book)

    def _in_this_chapter(text: str) -> list[BibleRef]:
        return [p.ref for p in parse_references(text, "en") if p.ref.book == slug and p.ref.chapter == chapter]

    cited = _in_this_chapter(str(candidate.get("question_text") or "")) or _in_this_chapter(
        str(candidate.get("explanation") or "")
    )
    if not cited:
        return candidate
    first = min(ref.verse_start for ref in cited)
    last = max(ref.verse_end or ref.verse_start for ref in cited)
    return {**candidate, "verse_start": first, "verse_end": last if last != first else None}


#: Rule 13 of the rubric, checked rather than trusted. An option is read
#: on a phone beside three others; past this it stops being an answer to
#: pick and becomes a paragraph to study (2026-09-30: 10% of options in
#: production ran past 64 characters, the longest 214).
MAX_OPTION_CHARS = 60
MAX_QUESTION_CHARS = 150


def _too_long_to_read(candidate: dict[str, Any]) -> str | None:
    """The reason a draft is too long for the card, or ``None``."""
    question = candidate.get("question_text")
    if isinstance(question, str) and len(question) > MAX_QUESTION_CHARS:
        return f"question is {len(question)} characters (limit {MAX_QUESTION_CHARS})"
    for option in candidate.get("options") or []:
        text = option.get("text") if isinstance(option, dict) else None
        if isinstance(text, str) and len(text) > MAX_OPTION_CHARS:
            return f"an option is {len(text)} characters (limit {MAX_OPTION_CHARS})"
    return None


def _validate_candidate_scripture(candidate: dict[str, Any], book: str, chapter: int) -> tuple[bool, str | None]:
    """Stage 2 — scripture validation. The cited verse must exist in
    English and in the Russian edition the reader is shown. Returns
    ``(passed, reason)``.

    The Russian check used to ask the bundled Synodal file, which is
    misaligned (#990, since rebuilt): ``romans`` held James, and eight books
    were missing altogether. So every question on Romans 6-16 was rejected ("James has
    five chapters"), every question on a missing book was rejected, and a
    shifted book was measured against the wrong one's length. It now asks
    the same edition the passage text in the prompt comes from
    (``canonical_for_display``); a verse that edition numbers differently —
    the Psalms — still fails, which is what the check is for.
    """
    verse_start = candidate.get("verse_start")
    verse_end = candidate.get("verse_end")
    if not isinstance(verse_start, int) or verse_start <= 0:
        return False, "verse_start missing or invalid"
    if verse_end is not None and not isinstance(verse_end, int):
        return False, "verse_end invalid"
    if isinstance(verse_end, int) and verse_end < verse_start:
        return False, f"verse range runs backwards ({verse_start}-{verse_end})"
    slug = find_book(book)
    if slug is None:
        return False, f"unknown book {book!r}"
    v_end = verse_end if isinstance(verse_end, int) else None
    ref = BibleRef(book=slug, chapter=chapter, verse_start=verse_start, verse_end=v_end)
    if lookup(ref, "en") is None:
        return False, f"KJV lookup missed {book} {chapter}:{verse_start}"
    if canonical_for_display(ref, "ru") is None:
        return False, f"Russian edition has no {book} {chapter}:{verse_start}"
    return True, None


#: A quotation as the generator writes one: text between a pair of
#: quotation marks, the opening mark at a word boundary and the closing
#: one followed by punctuation, space or the end. The single-quote arm
#: is lazy and demands a boundary after the closing mark, so the
#: apostrophe in "Pharaoh's" does not end the quotation it sits in.
#:
#: Straight and curly double marks pair with each other in any order.
#: The model writes ``"…land.”`` as often as a matched pair, and the
#: first version of this pattern, which demanded a matched pair, read
#: such a quotation as no quotation at all — a fragment of Numbers 13:20
#: passed the check that exists to stop fragments.
_QUOTATION = re.compile(
    r"(?<![^\s(\[:,—–])"
    r"(?:[\"“](?P<double>[^\"“”]+?)[\"”]|['‘](?P<single>.+?)['’])"
    r"(?![^\s.,;:!?)\]…—–])"
)

#: Fewer words than this is a word being named — 'сотник', 'clear as
#: crystal' — not a verse being quoted.
_QUOTATION_MIN_WORDS = 4


def _quotations_not_recognised(explanation: str) -> list[str]:
    """Every quotation in ``explanation`` that the translation pipeline
    would not recognise as Scripture — empty when there is none.

    The pipeline keeps a quoted verse out of the model's hands only when
    it recognises it: the whole verse, close enough to the edition, next
    to its reference (``pre_substitute``). What it recognises reaches
    every reader in their own edition's words. What it does not is
    translated by the model like any other sentence, which is Scripture
    in the model's words — the one thing Equip does not print.

    Measured 2026-09-25 on the 274 live English explanations: 259 quote
    something, and 71 of those quotations were not recognised — mostly
    part of a verse ('and there was no more sea.'), some from memory of
    another edition. Every one went out in German and Ukrainian as the
    model's own rendering.

    So the generator is held to what the pipeline can carry: quote a
    whole verse word for word, or do not quote. Asking the same question
    of the same function the translator will ask is the point — a
    looser test here would let through exactly the quotations that fall
    through later.
    """
    quoted: list[str] = []
    for match in _QUOTATION.finditer(explanation):
        body = match.group("double") or match.group("single") or ""
        if len(body.split()) >= _QUOTATION_MIN_WORDS:
            quoted.append(body)
    if not quoted:
        return []
    markered, _subs = pre_substitute(explanation, "en")
    # A recognised quotation is replaced by its marker; one still standing
    # in the text is one the translator would have been handed as prose.
    return [body for body in quoted if body in markered]


def _verse_range_clause(verse_from: int | None, verse_to: int | None) -> str:
    if verse_from is None:
        return ""
    if verse_to is None or verse_to == verse_from:
        return f" verses {verse_from}"
    return f" verses {verse_from}-{verse_to}"


def run_generation(
    db: Session,
    *,
    client: GeminiPromptClient,
    request: GenerationRequest,
) -> GenerationOutcome:
    """Execute one full 6-round generation run for a single passage.

    Side effects:
      * Writes one ``daily_challenge_question_events`` row per round
        keyed by the same generation_run_id.
      * For each surviving question, creates a DRAFT
        ``daily_challenge_questions`` row via ``create_question``.
        Translatable text lands in cv at the EN source locale and
        nowhere else; every other language, Russian included, is made
        by the translation pipeline from that row.

    Errors mid-run do NOT roll back already-committed rounds (we want
    the audit trail of WHY a run failed). The outcome carries
    ``errors`` for the caller to surface in the admin UI.
    """
    outcome = GenerationOutcome(generation_run_id=uuid.uuid4())
    run_id = outcome.generation_run_id

    kjv, syn = _fetch_canonical_texts(request.book, request.chapter, request.verse_from, request.verse_to)
    if kjv is None or syn is None:
        outcome.errors.append(
            f"canonical text missing for {request.book} {request.chapter} "
            f"(kjv={'ok' if kjv else 'missing'}, synodal={'ok' if syn else 'missing'})"
        )
        return outcome

    verse_clause = _verse_range_clause(request.verse_from, request.verse_to)

    # ── Round 1 — Independent generation ──────────────────────────────
    user_prompt_r1 = ROUND_1_USER_TEMPLATE.format(
        book=request.book,
        chapter=request.chapter,
        verse_range_clause=verse_clause,
        kjv_text=kjv,
        synodal_text=syn,
        n_candidates=request.n_candidates_per_agent,
    )
    candidates_a = _run_round(
        client,
        system=ROUND_1_SYSTEM,
        user=user_prompt_r1,
        temperature=0.7,
        agent_label="A",
    )
    candidates_b = _run_round(
        client,
        system=ROUND_1_SYSTEM,
        user=user_prompt_r1,
        temperature=0.9,  # different temp so we get genuine variance
        agent_label="B",
    )
    _log_event(
        db,
        question_id=None,
        event_type="ai_generated",
        actor_id=request.created_by,
        generation_run_id=run_id,
        details={
            "agent": "A",
            "candidates": candidates_a.get("candidates", []) if isinstance(candidates_a, dict) else [],
            "temperature": 0.7,
        },
    )
    _log_event(
        db,
        question_id=None,
        event_type="ai_generated",
        actor_id=request.created_by,
        generation_run_id=run_id,
        details={
            "agent": "B",
            "candidates": candidates_b.get("candidates", []) if isinstance(candidates_b, dict) else [],
            "temperature": 0.9,
        },
    )
    outcome.rounds_executed += 1
    db.commit()

    # ── Round 2 — Cross-critique ──────────────────────────────────────
    critiques_on_a = _run_round(
        client,
        system=ROUND_2_SYSTEM,
        user=ROUND_2_USER_TEMPLATE.format(
            kjv_text=kjv,
            synodal_text=syn,
            candidates_json=_serialize_for_prompt(candidates_a),
        ),
        temperature=0.2,
        agent_label="B-critique-of-A",
    )
    critiques_on_b = _run_round(
        client,
        system=ROUND_2_SYSTEM,
        user=ROUND_2_USER_TEMPLATE.format(
            kjv_text=kjv,
            synodal_text=syn,
            candidates_json=_serialize_for_prompt(candidates_b),
        ),
        temperature=0.2,
        agent_label="A-critique-of-B",
    )
    _log_event(
        db,
        question_id=None,
        event_type="ai_critique",
        actor_id=request.created_by,
        generation_run_id=run_id,
        details={"target_agent": "A", "critiques": critiques_on_a},
    )
    _log_event(
        db,
        question_id=None,
        event_type="ai_critique",
        actor_id=request.created_by,
        generation_run_id=run_id,
        details={"target_agent": "B", "critiques": critiques_on_b},
    )
    outcome.rounds_executed += 1
    db.commit()

    # ── Round 3 — Synthesis ───────────────────────────────────────────
    synthesis = _run_round(
        client,
        system=ROUND_3_SYSTEM,
        user=ROUND_3_USER_TEMPLATE.format(
            kjv_text=kjv,
            synodal_text=syn,
            candidates_a_json=_serialize_for_prompt(candidates_a),
            candidates_b_json=_serialize_for_prompt(candidates_b),
            critiques_on_a_json=_serialize_for_prompt(critiques_on_a),
            critiques_on_b_json=_serialize_for_prompt(critiques_on_b),
            max_survivors=request.max_survivors,
        ),
        temperature=0.3,
        agent_label="moderator",
    )
    survivors = synthesis.get("survivors", []) if isinstance(synthesis, dict) else []
    _log_event(
        db,
        question_id=None,
        event_type="ai_synthesis",
        actor_id=request.created_by,
        generation_run_id=run_id,
        details={"survivors": survivors, "n_survivors": len(survivors)},
    )
    outcome.rounds_executed += 1
    db.commit()

    # ── Round 4a — Scripture validation (automated) ───────────────────
    survivors_after_scripture: list[dict[str, Any]] = []
    for s in survivors:
        s = _verses_the_text_cites(s, request.book, request.chapter)
        # The automated stage also holds the length limit (rule 13): it is
        # as mechanical as a verse lookup, and logged the same way.
        too_long = _too_long_to_read(s)
        passed, reason = (
            (False, too_long) if too_long else _validate_candidate_scripture(s, request.book, request.chapter)
        )
        if passed:
            survivors_after_scripture.append(s)
        else:
            outcome.rejected_at_scripture += 1
            _log_event(
                db,
                question_id=None,
                event_type="scripture_validated",
                actor_id=request.created_by,
                generation_run_id=run_id,
                details={"survivor": s, "passed": False, "reason": reason},
            )
    if survivors_after_scripture:
        _log_event(
            db,
            question_id=None,
            event_type="scripture_validated",
            actor_id=request.created_by,
            generation_run_id=run_id,
            details={
                "passed_count": len(survivors_after_scripture),
                "rejected_count": outcome.rejected_at_scripture,
            },
        )
    db.commit()

    if not survivors_after_scripture:
        outcome.errors.append("no survivors after scripture validation")
        return outcome

    # ── Round 4b — Doctrinal review ────────────────────────────────────
    doctrinal = _run_round(
        client,
        system=ROUND_4_DOCTRINAL_SYSTEM,
        user=ROUND_4_DOCTRINAL_USER_TEMPLATE.format(
            kjv_text=kjv,
            synodal_text=syn,
            survivors_json=_serialize_for_prompt({"survivors": survivors_after_scripture}),
        ),
        temperature=0.2,
        agent_label="doctrinal",
    )
    doctrinal_reviews = doctrinal.get("reviews", []) if isinstance(doctrinal, dict) else []
    survivors_after_doctrinal: list[dict[str, Any]] = []
    for idx, s in enumerate(survivors_after_scripture):
        review = _find_review_for_index(doctrinal_reviews, idx)
        verdict = review.get("verdict") if isinstance(review, dict) else "pass"
        if verdict == "reject":
            outcome.rejected_at_doctrinal += 1
            continue
        if verdict == "needs_framing" and isinstance(review.get("proposed_reframe"), dict):
            reframe = review["proposed_reframe"]
            s = {
                **s,
                "question_text": reframe.get("question_text", s["question_text"]),
                "explanation": reframe.get("explanation", s.get("explanation")),
            }
        survivors_after_doctrinal.append(s)
    _log_event(
        db,
        question_id=None,
        event_type="doctrinally_reviewed",
        actor_id=request.created_by,
        generation_run_id=run_id,
        details={"reviews": doctrinal_reviews, "passed_count": len(survivors_after_doctrinal)},
    )
    outcome.rounds_executed += 1
    db.commit()

    if not survivors_after_doctrinal:
        outcome.errors.append("no survivors after doctrinal review")
        return outcome

    # ── Round 4c — Bilingual review ───────────────────────────────────
    bilingual = _run_round(
        client,
        system=ROUND_4_BILINGUAL_SYSTEM,
        user=ROUND_4_BILINGUAL_USER_TEMPLATE.format(
            survivors_json=_serialize_for_prompt({"survivors": survivors_after_doctrinal}),
        ),
        temperature=0.2,
        agent_label="bilingual",
    )
    bilingual_reviews = bilingual.get("reviews", []) if isinstance(bilingual, dict) else []
    survivors_final: list[dict[str, Any]] = []
    for idx, s in enumerate(survivors_after_doctrinal):
        review = _find_review_for_index(bilingual_reviews, idx)
        verdict = review.get("verdict") if isinstance(review, dict) else "pass"
        if verdict == "reject":
            outcome.rejected_at_bilingual += 1
            continue
        survivors_final.append(s)
    _log_event(
        db,
        question_id=None,
        event_type="bilingually_reviewed",
        actor_id=request.created_by,
        generation_run_id=run_id,
        details={"reviews": bilingual_reviews, "passed_count": len(survivors_final)},
    )
    outcome.rounds_executed += 1
    db.commit()

    if not survivors_final:
        outcome.errors.append("no survivors after bilingual review")
        return outcome

    # ── Round 4d — Every quotation is a verse the pipeline can find ───
    # Last of the gates, because the doctrinal reframe above can rewrite
    # the explanation and a quotation it introduces has to be read too.
    quotable: list[dict[str, Any]] = []
    for s in survivors_final:
        unrecognised = _quotations_not_recognised(str(s.get("explanation") or ""))
        if not unrecognised:
            quotable.append(s)
            continue
        outcome.rejected_at_scripture += 1
        _log_event(
            db,
            question_id=None,
            event_type="scripture_validated",
            actor_id=request.created_by,
            generation_run_id=run_id,
            details={
                "survivor": s,
                "passed": False,
                "reason": "quotation is not a whole verse of the reference text",
                "quotations": unrecognised,
            },
        )
    survivors_final = quotable
    db.commit()

    if not survivors_final:
        outcome.errors.append("no survivors after quotation check")
        return outcome

    # ── Round 5 — Pilot placeholder ───────────────────────────────────
    # No check happens here. People can answer a draft from the editorial
    # UI before promoting it; the replenish worker promotes past this stage
    # with nobody having answered (see the module docstring). The event is
    # stamped so the audit trail keeps the same shape either way.
    _log_event(
        db,
        question_id=None,
        event_type="pilot_summary",
        actor_id=request.created_by,
        generation_run_id=run_id,
        details={"status": "awaiting_pilot_reviewers", "candidate_count": len(survivors_final)},
    )
    outcome.rounds_executed += 1
    db.commit()

    # ── Round 6 — Persist as DRAFT rows ───────────────────────────────
    for survivor in survivors_final:
        # Again, because the doctrinal reframe may have rewritten the
        # text the verses are read from.
        survivor = _verses_the_text_cites(survivor, request.book, request.chapter)
        try:
            options = [
                OptionDraft(text=o["text"], is_correct=bool(o.get("is_correct", False)))
                for o in survivor.get("options", [])
            ]
            question = create_question(
                db,
                question_type="multiple_choice",
                bible_book=request.book,
                bible_chapter=request.chapter,
                bible_verse_from=survivor.get("verse_start"),
                bible_verse_to=survivor.get("verse_end"),
                question_text=survivor["question_text"],
                options=options,
                explanation=survivor.get("explanation"),
                category=survivor.get("category"),
                created_by=request.created_by or uuid.uuid4(),
                fallback_locale="en",
            )
            outcome.created_question_ids.append(question.id)
            # Tag this draft to the originating generation_run_id so the
            # editorial UI can replay the entire history.
            _log_event(
                db,
                question_id=question.id,
                event_type="ai_synthesis",
                actor_id=request.created_by,
                generation_run_id=run_id,
                details={"persisted": True},
            )
            # English only. The Russian rendering Round 4c proposes used to
            # be stored here as a second *human* row — and a human row is
            # exactly what the translation pipeline never touches, so the
            # verse inside it never met the layer that puts the canonical
            # text in. It was the model quoting Scripture from memory,
            # served as authored. Measured 2026-09-25: of 274 live Russian
            # explanations, 8 quoted the edition word for word; the rest
            # were the model's own wording, and on Acts 27:1 it named the
            # centurion "Август" — in the explanation of a question whose
            # answer is Julius. Russian now comes from the pipeline, like
            # German and Ukrainian, and the verse in it from the edition.
            db.commit()
        except Exception as exc:
            logger.warning("orchestrator failed to persist survivor: %s", exc, exc_info=True)
            outcome.errors.append(f"persist failed: {exc!s}")
            db.rollback()

    return outcome


def _run_round(
    client: GeminiPromptClient,
    *,
    system: str,
    user: str,
    temperature: float,
    agent_label: str,
) -> Any:
    """Execute one LLM call with JSON-mode response parsing. Failures
    return an empty-shape dict so the orchestrator continues with
    whatever survived earlier rounds. Each round's events are still
    logged so the audit trail surfaces the failure point."""
    try:
        return client.invoke(
            system=system,
            user=user,
            temperature=temperature,
            expect_json=True,
        )
    except LLMError as exc:
        logger.warning("orchestrator round %s failed: %s", agent_label, exc)
        return {"_error": str(exc)}


def _serialize_for_prompt(payload: Any) -> str:
    """Render a dict into a JSON string suitable for embedding in a
    user prompt. Uses ``str()`` rather than ``json.dumps`` to keep
    Unicode (Russian quotes) human-readable in the prompt."""
    import json

    return json.dumps(payload, ensure_ascii=False, indent=2)


def _find_review_for_index(reviews: list, idx: int) -> dict[str, Any]:
    """Pick the review entry whose ``survivor_index`` (or
    ``candidate_index``) matches ``idx``. Falls back to positional
    order when the model didn't include the index field."""
    for r in reviews:
        if not isinstance(r, dict):
            continue
        if r.get("survivor_index") == idx or r.get("candidate_index") == idx:
            return r
    if 0 <= idx < len(reviews) and isinstance(reviews[idx], dict):
        return reviews[idx]
    return {}


__all__ = ["GenerationOutcome", "GenerationRequest", "run_generation"]
