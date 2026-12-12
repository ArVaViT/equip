"""The Daily Challenge is platform content, and platform content is not
exempt from speaking every language.

Course content translates itself: an edit calls ``reconcile_entity``,
which finds the entity's course, reads its declared language, and fans
out to the rest. A Daily Challenge question has no course — it is a
platform-wide rotation — so ``reconcile_entity`` returns an empty report
for it, by design, and until now nothing else picked the slack up.

What kept it working was an accident of how the questions are made: the
generator's fourth round produces a Russian rendering alongside the
English one and writes both into ``content_versions``. Two languages
arrived because two languages were generated, not because anything
translated anything. When German and Ukrainian shipped, no round
produced them and no pipeline asked for them. On 2026-08-15 that was 490
questions in production with 980 English rows, 988 Russian ones, and
zero in either new language — which a German reader saw as a challenge
card with an empty question and four blank buttons, every day.

This module is the fan-out that was missing. It reads each question's
source text out of ``content_versions`` (the columns were dropped when
the content moved there) and hands the question and its options to the
same orchestrator every other entity goes through — same validation,
same ``needs_review`` gate, same idempotence by ``source_hash``.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import and_
from sqlalchemy import text as sql_text
from sqlalchemy.orm import selectinload

from app.schemas.locale import LOCALE_CODES, LocaleCode, normalize_locale
from app.services.translation.completeness import TranslationCompleteness, completeness_of
from app.services.translation.orchestrator import (
    OrchestratorReport,
    TranslationFieldSpec,
    translate_entity_fields,
)
from app.services.translation.protocol import EntityType
from app.services.translation.registry import entity_field_specs
from app.services.translation.service import is_translation_enabled

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.models.daily_challenge import DailyChallengeQuestion
    from app.services.translation.budget import TranslationBudget
    from app.services.translation.protocol import TranslationProvider

logger = logging.getLogger(__name__)

# One orchestrator call's worth of work: what to translate, which rows
# it lands in, and the sentence the model is given for context.
QuestionPart = tuple[EntityType, str, list[TranslationFieldSpec], str]

_QUESTION_CONTEXT = "Bible question for the Equip Daily Challenge."
_OPTION_CONTEXT = "Answer option for an Equip Daily Challenge question."


def _question_parts(
    db: Session,
    question: DailyChallengeQuestion,
) -> list[QuestionPart]:
    """The question and each of its options, with their translatable
    fields resolved: ``(entity_type, entity_id, field_specs, context)``.

    Options are separate rows in ``content_versions`` and therefore
    separate orchestrator calls; keeping them in one list means the
    caller never translates a question without its answers, which would
    leave a reader a legible question and four blanks — worse than
    nothing, because it looks answerable.
    """
    source: LocaleCode = normalize_locale(question.source_locale)
    parts: list[QuestionPart] = []

    question_fields = entity_field_specs(db, "daily_challenge_question", question, source)
    if question_fields:
        parts.append(("daily_challenge_question", str(question.id), question_fields, _QUESTION_CONTEXT))

    for option in sorted(question.options, key=lambda o: o.order_index):
        option_fields = entity_field_specs(db, "daily_challenge_option", option, source)
        if option_fields:
            parts.append(("daily_challenge_option", str(option.id), option_fields, _OPTION_CONTEXT))

    return parts


def translate_question(
    db: Session,
    question: DailyChallengeQuestion,
    *,
    provider: TranslationProvider | None = None,
) -> OrchestratorReport:
    """Translate one question and its options into every served locale.

    Idempotent: ``translate_entity_fields`` short-circuits on an
    unchanged ``source_hash``, so calling this on an already-translated
    question costs no provider calls. Safe to run on every question in
    the pool, and cheap enough to run after every edit.
    """
    if not is_translation_enabled():
        return OrchestratorReport()

    source: LocaleCode = normalize_locale(question.source_locale)
    total = OrchestratorReport()
    for entity_type, entity_id, fields, context in _question_parts(db, question):
        report = translate_entity_fields(
            db,
            entity_type=entity_type,
            entity_id=entity_id,
            source_locale=source,
            fields=fields,
            context=context,
            provider=provider,
        )
        total = OrchestratorReport(
            translated=total.translated + report.translated,
            skipped=total.skipped + report.skipped,
            failed=total.failed + report.failed,
            needs_review=total.needs_review + report.needs_review,
        )

    logger.info(
        "daily challenge question %s translated=%d skipped=%d failed=%d needs_review=%d",
        question.id,
        total.translated,
        total.skipped,
        total.failed,
        total.needs_review,
    )
    return total


def question_translation_completeness(
    db: Session,
    question: DailyChallengeQuestion,
) -> TranslationCompleteness:
    """Is this question servable in every language the platform serves?

    The same question the publication gate asks of a course, asked of a
    single question — and answered by the same code, so the two cannot
    drift into disagreeing about what "translated" means.
    """
    if not is_translation_enabled():
        return TranslationCompleteness(required=0, present=0, gaps=())

    wanted: dict[tuple[str, str, str], set[str]] = {}
    for entity_type, entity_id, fields, _context in _question_parts(db, question):
        for spec in fields:
            targets: set[str] = {code for code in LOCALE_CODES if code != spec.source_locale}
            if targets:
                wanted[(entity_type, entity_id, spec.field)] = targets
    return completeness_of(db, wanted)


def questions_missing_a_language(db: Session, *, limit: int) -> list[DailyChallengeQuestion]:
    """Questions with work outstanding in some locale.

    What counts as outstanding, per (entity, field):

    * a locale with no servable row at all, and nothing standing in for
      it that the pipeline could not move anyway — nothing exists, and
      nothing will unless the sweep asks;
    * a machine translation whose ``source_hash`` has been cleared, which
      is how a settled row is asked for again while its old text keeps
      serving in the meantime;
    * a machine translation made by an older generation of the pipeline.
      The courses re-translate themselves through the reconciler sweep
      when ``TRANSLATOR_VERSION`` rises; the question pool has no
      reconciler, so without this line it would keep the quality of the
      day it was written while every course moved on. Three thousand
      rows sat exactly there.

    A locale sitting at ``needs_review`` is NOT outstanding. The model
    runs at temperature 0, so asking again returns the same text and the
    same verdict; counting those would put the sweep in a loop, spending
    every night's budget on the two questions a person has to look at
    anyway. Those move through ``POST /admin/translations/accept-reviewed``
    or ``/retry-reviewed``, and the second parks them at ``failed``,
    which has no servable row — so they come straight back here.

    Neither is a locale sitting at ``failed_permanent``, for the same
    reason arrived at from the other end: the row spent its five
    attempts and the executor refuses to spend more. Counting it was
    worse here than in the course sweep, because this list is ordered
    oldest-first and cut to ``limit``: five dead questions at the head of
    the pool filled every sweep, and the one genuinely fixable question
    behind them was never reached. Ordinary ``failed`` must stay
    outstanding — that one IS retried, and clearing ``attempts`` from the
    admin surface is how a re-opened row finds its way back into this
    list.

    Why this reads every field of every option
    ------------------------------------------

    Because the previous version did not, twice, and each time the part
    it did not read was invisible for as long as it was wrong.

    First it counted only ``question_text``: on 2026-08-16, 57
    explanations carrying an English KJV quotation inside German and
    Ukrainian prose sat unfixed while the sweep reported nothing to do,
    because every one of those questions had its four question_text rows.

    Then it counted ``failed`` on any field, including options — which
    is a different thing from "the row is missing". Production today has
    five answer options with no German or Ukrainian row at all, on two
    *published* questions. Nothing failed; nothing was ever attempted.
    The sweep considered those questions settled, so a German opening
    the card on those days gets a legible question and blank buttons —
    the exact failure this module was written to end.

    The rule that survives both: a question is settled when every field
    of the question AND of every one of its options has a servable row in
    every language. Nothing narrower is safe, because this is the only
    thing that selects work — there is no later pass to correct it.
    """
    from sqlalchemy import case

    from app.models.content_version import ContentVersion, ContentVersionStatus
    from app.models.daily_challenge import DailyChallengeOption, DailyChallengeQuestion
    from app.services.translation.hash import compute_source_hash
    from app.services.translation.version import TRANSLATOR_VERSION

    wanted_locales = set(LOCALE_CODES)

    # One read of every Daily Challenge row, grouped per (entity, field).
    # Cheaper than it looks — the table is indexed on entity_type — and
    # far cheaper than resolving field specs per question, which runs the
    # language detector over every field of all five hundred.
    rows = (
        db.query(
            ContentVersion.entity_type,
            ContentVersion.entity_id,
            ContentVersion.field,
            ContentVersion.locale,
            ContentVersion.status,
            ContentVersion.origin,
            ContentVersion.source_hash,
            ContentVersion.translator_version,
            # Only the author's text is ever read below — to hash it. The
            # machine rows' text came along too: three quarters of the rows
            # and 516kB of the 632kB this query moved, every minute, for the
            # most expensive statement in the database (560s of 2216s over
            # eleven days, measured 2026-09-28 in pg_stat_statements).
            case((ContentVersion.origin == "human", ContentVersion.text), else_=None),
        )
        .filter(
            ContentVersion.entity_type.in_(("daily_challenge_question", "daily_challenge_option")),
            ContentVersion.superseded_by.is_(None),
        )
        .all()
    )

    # What each field's human text hashes to right now. A machine row
    # whose ``source_hash`` disagrees is a translation of a sentence that
    # has since been edited — servable, and no longer true. The course
    # path learned to check this; the pool did not, so an edited question
    # kept serving its old translation in three languages until somebody
    # noticed. Thirty-eight of them did exactly that after the bilingual
    # English sources were cleaned up on 2026-08-19.
    # Every hash the author's text could have, not one of them.
    #
    # A field may carry more than one human row — the Daily Challenge is
    # written in English and in Russian, and production has both for the
    # same question. The translation was made from one of them, and which
    # one is not recorded anywhere except in the hash it kept.
    #
    # This used to keep a single hash per field and let the last row of
    # an unordered result set win. When that was the row the translation
    # was NOT made from, the machine rows disagreed with it forever: the
    # question was reopened on every sweep, translated nothing because
    # every field was already current, and was reopened again on the next
    # one. Measured on 2026-08-20: the pool sweep spent every idle tick
    # on the same five questions — 24 rows each, all four locales, all
    # `ok`, all at the current generation — while 2,983 rows genuinely
    # behind were never reached. Five ticks a minute, none of them work.
    #
    # A machine row is a translation of something the author wrote if it
    # matches ANY of the author's rows for that field. Only when it
    # matches none of them is it a translation of a sentence that has
    # since been edited — which is the thing this check was added to
    # catch, and it still catches it.
    current_hashes: dict[tuple[str, str], set[str]] = {}
    for _entity_type, entity_id, field, locale, status, origin, _hash, _version, text in rows:
        if origin == "human" and status == ContentVersionStatus.OK and text:
            current_hashes.setdefault((entity_id, field), set()).add(compute_source_hash(text, locale=locale))

    servable: dict[tuple[str, str], set[str]] = {}
    # Locales the sweep cannot move: parked for a person to read, or out
    # of attempts. Held together because the question they answer is the
    # same one — "is there anything here a worker tick would change?" —
    # and separating them would invite the next reader to handle one and
    # forget the other, which is how ``failed_permanent`` got missed.
    settled_without_us: dict[tuple[str, str], set[str]] = {}
    reopened: set[str] = set()
    for _entity_type, entity_id, field, locale, status, origin, source_hash, translator_version, _text in rows:
        if status == ContentVersionStatus.OK:
            servable.setdefault((entity_id, field), set()).add(locale)
            if origin == "mt" and source_hash is None:
                reopened.add(entity_id)
            expected = current_hashes.get((entity_id, field))
            if origin == "mt" and expected and source_hash not in expected:
                reopened.add(entity_id)
            if origin == "mt" and translator_version < TRANSLATOR_VERSION:
                # Serving fine, made by rules we have since improved on.
                # It keeps serving until the new answer arrives — this
                # only puts it back in the queue.
                reopened.add(entity_id)
        elif status in (ContentVersionStatus.NEEDS_REVIEW, ContentVersionStatus.FAILED_PERMANENT):
            settled_without_us.setdefault((entity_id, field), set()).add(locale)

    # Each entity's fields, gathered once. ``_entity_has_work`` used to find
    # them by scanning every key of both maps for every entity — about 1,400
    # entities by 1,700 keys, two to three million comparisons a minute on
    # an idle worker tick.
    fields_of: dict[str, set[str]] = {}
    for eid, field in (*servable, *settled_without_us):
        fields_of.setdefault(eid, set()).add(field)

    def _entity_has_work(entity_id: str) -> bool:
        if entity_id in reopened:
            return True
        for field in fields_of.get(entity_id, ()):
            have = servable.get((entity_id, field), set())
            not_ours = settled_without_us.get((entity_id, field), set())
            if wanted_locales - have - not_ours:
                return True
        return False

    # ``content_versions.entity_id`` is text while an option's id is a
    # uuid, and the dialects disagree about that comparison: Postgres
    # refuses it, SQLite accepts it and matches nothing — the worse
    # failure, because the sweep would silently stop finding option work
    # and look like it was fine. Bridged in Python, deliberately.
    question_of_option: dict[str, str] = {
        str(option_id): str(question_id)
        for option_id, question_id in db.query(DailyChallengeOption.id, DailyChallengeOption.question_id).all()
    }

    entity_ids = set(fields_of)
    unsettled: set[str] = set()
    for entity_id in entity_ids:
        if not _entity_has_work(entity_id):
            continue
        unsettled.add(question_of_option.get(entity_id, entity_id))

    # A question whose options exist but have no rows at all would be
    # invisible above — nothing to group. Catch it from the other side:
    # any option with no content rows whatsoever belongs to a question
    # that is certainly not settled.
    known_entities = entity_ids
    for option_id, question_id in question_of_option.items():
        if option_id not in known_entities:
            unsettled.add(question_id)

    if not unsettled:
        return []

    # Oldest first: the questions already in the schedule are the ones a
    # reader hits first, and they were created first.
    pending = [
        row[0]
        for row in db.query(DailyChallengeQuestion.id)
        .filter(DailyChallengeQuestion.rejected.is_(False))
        .order_by(DailyChallengeQuestion.created_at)
        .all()
        if str(row[0]) in unsettled
    ][:limit]
    if not pending:
        return []

    by_id = {
        question.id: question
        for question in db.query(DailyChallengeQuestion)
        .options(selectinload(DailyChallengeQuestion.options))
        .filter(DailyChallengeQuestion.id.in_(pending))
        .all()
    }
    return [by_id[qid] for qid in pending if qid in by_id]


#: The lease (``services/worker_lease.py``) every writer of pool translations
#: holds: the idle translation tick's sweep, and the nightly tick, which
#: translates the question it just generated and then sweeps. Both pick the
#: oldest questions missing a language, so two of them running at once
#: translate the same question and the second write meets
#: ``uniq_content_versions_active``. One name, so they exclude each other.
POOL_SWEEP_LEASE = "daily_challenge_pool_sweep"


#: The mark an idle tick leaves when it found the whole pool settled: a row
#: in ``worker_leases`` whose ``holder`` is the pool's fingerprint (below)
#: and whose ``expires_at`` is when the full check must run again anyway.
#:
#: Why this exists. ``questions_missing_a_language`` reads every live Daily
#: Challenge row — about seven thousand — and the idle translation tick asks
#: it once a minute. On 2026-12-11 it was 70% of all the time the database
#: spent (pg_stat_statements: 23,043 calls since 2026-11-25, 68.6 ms mean),
#: and a settled pool gives the same "nothing to do" every minute. The cut of
#: 2026-09-28 (#1343) made each call lighter; this makes the idle ones not
#: happen. The question "did anything that answer depends on change?" is one
#: aggregate row, and only a "yes" pays for the full read.
#:
#: Why a lease row and not a table of its own: the store needed is exactly
#: one keyed row with a uuid and an expiry, which is what ``worker_leases``
#: is, and reusing it needs no migration and no deploy order. Its name is
#: distinct from every real lease, so nothing contends for it.
POOL_SETTLED_MARK = "daily_challenge_pool_settled"

#: The longest a "settled" answer is trusted without the full check. The
#: fingerprint catches every change made through the app (each write bumps
#: ``updated_at`` or a count); this bounds the ones it cannot see — a row
#: written by a transaction that started before the fingerprint was read and
#: committed after it (its ``updated_at`` is the transaction's start, so it
#: may not raise the max), or a change made by hand with triggers off. Such a
#: change waits at most this long; everything else is seen on the next tick.
POOL_SETTLED_RECHECK = timedelta(minutes=15)


def _pool_fingerprint(db: Session) -> uuid.UUID:
    """Everything ``questions_missing_a_language`` reads, folded into one uuid.

    Not the rows — their counts and newest timestamps, one aggregate row per
    table. Each input the full check reads moves at least one of these when
    it changes: a new or superseded row moves the counts, a status change or
    a cleared ``source_hash`` moves ``updated_at`` (the trigger on
    ``content_versions``, the ORM's ``onupdate`` elsewhere), a new option moves
    the option count. The status and staleness counts are redundant with
    ``updated_at`` on Postgres; they are there for a clock that cannot tell
    two writes in the same second apart (SQLite's), and they cost nothing.
    ``TRANSLATOR_VERSION`` and the served locales are in it too: raising
    either reopens rows without touching one.
    """
    from sqlalchemy import ColumnElement, case, func

    from app.models.content_version import ContentVersion, ContentVersionStatus
    from app.models.daily_challenge import DailyChallengeOption, DailyChallengeQuestion
    from app.services.translation.version import TRANSLATOR_VERSION

    active = ContentVersion.superseded_by.is_(None)

    def _count_where(*conditions: ColumnElement[bool]) -> ColumnElement[int]:
        return func.sum(case((and_(*conditions), 1), else_=0))

    versions = (
        db.query(
            func.count(),
            _count_where(active),
            *(_count_where(active, ContentVersion.status == status) for status in ContentVersionStatus),
            _count_where(active, ContentVersion.origin == "mt", ContentVersion.source_hash.is_(None)),
            _count_where(active, ContentVersion.origin == "mt", ContentVersion.translator_version < TRANSLATOR_VERSION),
            func.max(ContentVersion.updated_at),
            func.max(ContentVersion.created_at),
        )
        .filter(ContentVersion.entity_type.in_(("daily_challenge_question", "daily_challenge_option")))
        .one()
    )
    questions = db.query(
        func.count(),
        _count_where(DailyChallengeQuestion.rejected.is_(True)),
        func.max(DailyChallengeQuestion.updated_at),
        func.max(DailyChallengeQuestion.created_at),
    ).one()
    options = db.query(func.count(), func.max(DailyChallengeOption.created_at)).one()

    material = repr((TRANSLATOR_VERSION, tuple(LOCALE_CODES), tuple(versions), tuple(questions), tuple(options)))
    return uuid.UUID(hashlib.md5(material.encode(), usedforsecurity=False).hexdigest())


_MARK_SETTLED = sql_text(
    "INSERT INTO worker_leases (name, holder, expires_at) VALUES (:name, :holder, :expires_at) "
    "ON CONFLICT (name) DO UPDATE SET holder = excluded.holder, expires_at = excluded.expires_at"
)
_IS_SETTLED = sql_text("SELECT 1 FROM worker_leases WHERE name = :name AND holder = :holder AND expires_at > :now")


def _pool_known_settled(db: Session, fingerprint: uuid.UUID, now: datetime) -> bool:
    # Strings for the uuid and the times, as ``worker_lease`` binds them: one
    # format on both dialects, so SQLite compares the times as Postgres does.
    found = db.execute(
        _IS_SETTLED, {"name": POOL_SETTLED_MARK, "holder": str(fingerprint), "now": now.isoformat()}
    ).first()
    return found is not None


def _mark_pool_settled(db: Session, fingerprint: uuid.UUID, now: datetime) -> None:
    db.execute(
        _MARK_SETTLED,
        {
            "name": POOL_SETTLED_MARK,
            "holder": str(fingerprint),
            "expires_at": (now + POOL_SETTLED_RECHECK).isoformat(),
        },
    )
    db.commit()


@dataclass(frozen=True, slots=True)
class SweepReport:
    """What one sweep repaired. ``questions`` is what was actually
    touched, not the limit that was offered — a caller logging the limit
    would report steady progress on an empty backlog."""

    questions: int
    rows: OrchestratorReport


def translate_pending_questions(
    db: Session,
    *,
    limit: int = 2,
    provider: TranslationProvider | None = None,
    budget: TranslationBudget | None = None,
) -> SweepReport:
    """Translate up to ``limit`` questions that are missing a language.

    The sweep that makes the rest of this module self-healing. New
    questions are translated when they are generated; this catches the
    ones that were written before a language existed, the ones whose
    source text was edited afterwards, and the ones whose provider call
    failed on the day. Called once per worker tick with a small limit so
    a day's translation work stays inside the same modest Gemini budget
    the generator lives on.
    """
    if not is_translation_enabled():
        return SweepReport(questions=0, rows=OrchestratorReport())

    total = OrchestratorReport()

    # Read before the full check, never after: a change that lands between
    # the two is then outside the fingerprint we keep, and the next tick sees
    # a different one and checks again. Read after, it could be folded into a
    # "settled" mark it was never checked against.
    now = datetime.now(UTC)
    fingerprint = _pool_fingerprint(db)
    if _pool_known_settled(db, fingerprint, now):
        return SweepReport(questions=0, rows=total)

    pending = questions_missing_a_language(db, limit=limit)
    if not pending:
        # Only "nothing to do" is remembered. A pool with work in it is
        # changed by the work, so its mark would be stale by the next tick.
        _mark_pool_settled(db, fingerprint, now)
        return SweepReport(questions=0, rows=total)
    done = 0
    for question in pending:
        # A caller that runs inside a request (the idle worker tick)
        # passes a clock as well as a count: whichever runs out first
        # ends the sweep, and everything already written stays written.
        if budget is not None and not budget.can_afford_one_call():
            break
        done += 1
        report = translate_question(db, question, provider=provider)
        total = OrchestratorReport(
            translated=total.translated + report.translated,
            skipped=total.skipped + report.skipped,
            failed=total.failed + report.failed,
            needs_review=total.needs_review + report.needs_review,
        )
    return SweepReport(questions=done, rows=total)


__all__ = [
    "POOL_SETTLED_MARK",
    "POOL_SETTLED_RECHECK",
    "POOL_SWEEP_LEASE",
    "SweepReport",
    "question_translation_completeness",
    "questions_missing_a_language",
    "translate_pending_questions",
    "translate_question",
]
