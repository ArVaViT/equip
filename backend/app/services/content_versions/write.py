"""The three (and only three) write helpers for ``content_versions``.

* ``record_human_version`` — a teacher / admin typed new text.
  Supersedes any active row (human or MT) for the same
  (entity, field, locale) and inserts a new active human row.
  No-op when the active row already has identical text and origin
  ``human``.

* ``record_mt_version`` — the MT pipeline produced a translation.
  Same supersession rules but origin is ``mt`` and provenance
  (``source_hash``, ``source_locale``, ``source_version_id``) is
  set. NEVER supersedes a human row — that would be the MT pipeline
  silently overwriting a teacher edit. The caller (the orchestrator)
  is responsible for not requesting MT when a human row exists.

* ``record_mt_failure`` — the MT pipeline tried and failed.
  Bumps ``attempts`` on the existing active MT row (or inserts a
  new ``status='failed'`` row if there was nothing). Promotes to
  ``failed_permanent`` once ``attempts >= CONTENT_VERSION_MAX_ATTEMPTS``.
  Failures don't create version history — they update in place.
  Called with ``transient=True`` when the provider never answered,
  which records the failure without counting it — an outage is not
  evidence about the text.

All three operate inside the caller's transaction. The chicken-and-egg
of "point old row at new row before new row exists" works because
``superseded_by`` is a ``DEFERRABLE INITIALLY DEFERRED`` FK; the
check fires at COMMIT. SQLite tests use ``PRAGMA defer_foreign_keys``
to get the same behaviour.
"""

from __future__ import annotations

import logging
import uuid
from typing import TYPE_CHECKING

from sqlalchemy import text as _text

from app.models.content_version import (
    CONTENT_VERSION_MAX_ATTEMPTS,
    ContentVersion,
    ContentVersionStatus,
)
from app.services.translation.version import TRANSLATOR_VERSION

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.orm import Query, Session

logger = logging.getLogger(__name__)


def _is_sqlite(db: Session) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "sqlite"


def _defer_fk_if_sqlite(db: Session) -> None:
    """SQLite test DB needs an explicit pragma to defer FK checks.

    Postgres already has the FK declared as DEFERRABLE INITIALLY
    DEFERRED at the schema level, so this is a no-op there.
    """
    if _is_sqlite(db):
        db.execute(_text("PRAGMA defer_foreign_keys = ON"))


def _get_active(
    db: Session,
    *,
    entity_type: str,
    entity_id: str,
    field: str,
    locale: str,
) -> ContentVersion | None:
    """Return the single active row for this key, or ``None``."""
    return (
        db.query(ContentVersion)
        .filter(
            ContentVersion.entity_type == entity_type,
            ContentVersion.entity_id == entity_id,
            ContentVersion.field == field,
            ContentVersion.locale == locale,
            ContentVersion.superseded_by.is_(None),
        )
        .one_or_none()
    )


def record_human_version(
    db: Session,
    *,
    entity_type: str,
    entity_id: str,
    field: str,
    locale: str,
    text: str,
    authored_by: uuid.UUID | None = None,
    course_locale: str | None = None,
) -> ContentVersion:
    """Insert (or supersede + insert) a human-authored version.

    Returns the row that's now active for this key.

    ``course_locale`` — the course's declared language — marks this as the
    author's edit of the field rather than a row written for one locale.
    An author edits the field they are shown, and they are shown its
    source text; when they write the new wording in another language
    (the detector files it by what it is in), the edit replaces that
    source. Without this the previous wording stayed active in its own
    locale: the pipeline kept translating outward from it, its readers
    kept reading it, and the editor reopened on it — the edit looked lost
    and the source stayed old without the author knowing. See
    :func:`replaced_source_row`. Hand translations in other locales are
    left alone, as they are when the source is edited in its own
    language.

    Idempotent: when the active row already has identical text +
    origin ``human``, nothing changes and the existing row is
    returned. Idempotency matters because dual-write fires from
    every entity save, including re-saves with no text change.

    If the active row is MT (origin ``mt``), it gets superseded —
    a teacher typing text always wins over machine output.
    """
    if not text:
        raise ValueError("record_human_version called with empty text")
    existing = _get_active(
        db,
        entity_type=entity_type,
        entity_id=entity_id,
        field=field,
        locale=locale,
    )
    if existing is not None and existing.origin == "human" and existing.text == text:
        # Idempotent path — same text from the same authoring origin.
        # Refresh authored_by if it was unknown before.
        if authored_by is not None and existing.authored_by is None:
            existing.authored_by = authored_by
            db.flush()
        return existing

    # Read before anything is written: once the new row is in, the
    # ranking below could name it, or a hand translation, instead.
    replaced = (
        replaced_source_row(
            db,
            entity_type=entity_type,
            entity_id=entity_id,
            field=field,
            edit_locale=locale,
            course_locale=course_locale,
        )
        if course_locale is not None
        else None
    )
    if replaced is not None and replaced.text == text:
        # The source's own words, merely filed under another language (a
        # short heading the detector could not place): nothing was edited.
        return replaced

    new_id = uuid.uuid4()
    if existing is not None or replaced is not None:
        _defer_fk_if_sqlite(db)
    if existing is not None:
        existing.superseded_by = new_id
    if replaced is not None:
        replaced.superseded_by = new_id
    db.flush()
    new_row = ContentVersion(
        id=new_id,
        entity_type=entity_type,
        entity_id=entity_id,
        field=field,
        locale=locale,
        text=text,
        origin="human",
        status=ContentVersionStatus.OK,
        authored_by=authored_by,
    )
    db.add(new_row)
    db.flush()
    return new_row


def field_source_row(
    db: Session,
    *,
    entity_type: str,
    entity_id: str,
    field: str,
    course_locale: str,
) -> ContentVersion | None:
    """The human row the field is translated from.

    The same ranking the pipeline plans by (``registry._authored_texts``):
    a row in the course's declared language first, then the newest
    written — the author's latest words, when an edit in another language
    has replaced the source beside an older hand translation. ``None``
    when no person has written the field.
    """
    rows = (
        db.query(ContentVersion)
        .filter(
            ContentVersion.entity_type == entity_type,
            ContentVersion.entity_id == entity_id,
            ContentVersion.field == field,
            ContentVersion.origin == "human",
            ContentVersion.status == ContentVersionStatus.OK,
            ContentVersion.superseded_by.is_(None),
        )
        .all()
    )
    return pick_field_source(rows, course_locale=course_locale)


def pick_field_source(rows: Sequence[ContentVersion], *, course_locale: str) -> ContentVersion | None:
    """``field_source_row``'s ranking over one field's active human rows,
    for a caller that read many fields at once."""
    live = [r for r in rows if r.text and r.text.strip()]
    if not live:
        return None
    in_course_locale = [r for r in live if r.locale == course_locale]
    if in_course_locale:
        return in_course_locale[0]
    return max(live, key=lambda r: r.created_at)


def replaced_source_row(
    db: Session,
    *,
    entity_type: str,
    entity_id: str,
    field: str,
    edit_locale: str,
    course_locale: str,
) -> ContentVersion | None:
    """The source row an author's edit written in ``edit_locale`` replaces.

    ``None`` when the edit is in the source's own language — then the
    ordinary same-locale supersession is the whole story.
    """
    source = field_source_row(
        db, entity_type=entity_type, entity_id=entity_id, field=field, course_locale=course_locale
    )
    if source is None or source.locale == edit_locale:
        return None
    return source


def record_mt_version(
    db: Session,
    *,
    entity_type: str,
    entity_id: str,
    field: str,
    locale: str,
    text: str,
    source_locale: str,
    source_hash: str,
    source_version_id: uuid.UUID | None = None,
    status: ContentVersionStatus = ContentVersionStatus.OK,
    review_reason: str | None = None,
    translator_version: int | None = None,
) -> ContentVersion:
    """Insert (or supersede + insert) a machine-translated version.

    Never overwrites a human row — if the active row is human, this
    is a no-op (the human translation wins) and the existing human
    row is returned. The orchestrator should be skipping this call
    in that case; the guard here is belt-and-braces.

    Idempotent on ``(text, source_hash, status)`` match — re-running
    MT on unchanged source is free.

    ``source_version_id`` is the FK back to the source human row's
    version id. When set, cascade invalidation can find every MT
    row derived from a now-superseded source.

    ``status`` is ``ok`` for a translation that passed the structural
    check and ``needs_review`` for one that came back and did not (see
    ``services/translation/validation.py``). A ``needs_review`` row
    keeps its text — whoever reviews it has to see what the model
    actually said — but readers filter on ``ok``, so it is not served.
    ``review_reason`` is that check's account of what is wrong.

    ``translator_version`` is which generation of the pipeline made this
    text. It is a parameter rather than a read of the constant because
    the caller that matters — a translation run — decides its generation
    once, at the start, and stamps every row it writes with that one
    number. Reading the constant here would make the stamp a property of
    *when the write happened* rather than of *which pipeline produced
    the words*, and those two stop agreeing the moment a run outlives a
    deploy. ``None`` means "whatever is in force right now", which is
    the right answer for the callers that write one row and return.
    """
    if not text:
        raise ValueError("record_mt_version called with empty text")
    version = TRANSLATOR_VERSION if translator_version is None else translator_version
    existing = _get_active(
        db,
        entity_type=entity_type,
        entity_id=entity_id,
        field=field,
        locale=locale,
    )
    if existing is not None and existing.origin == "human":
        # MT pipeline must not overwrite human translation. Belt-
        # and-braces; orchestrator should already skip in this case.
        logger.debug(
            "record_mt_version: refusing to overwrite human row (entity=%s:%s field=%s locale=%s)",
            entity_type,
            entity_id,
            field,
            locale,
        )
        return existing
    if (
        existing is not None
        and existing.origin == "mt"
        and existing.text == text
        and existing.source_hash == source_hash
        and existing.status == status
    ):
        # Identical MT output on an unchanged source — nothing to do.
        # Status is part of the comparison: the same text arriving
        # after a failed structural check has to be able to move the
        # row from ``ok`` to ``needs_review``.
        #
        # The stamp is still refreshed. A newer pipeline that produces
        # the same words has confirmed them, and leaving the old number
        # in place would make the row look unexamined forever — the
        # sweep would pick it up on every cycle and pay for the same
        # answer again.
        existing.translator_version = version
        # Written now, like every other path here. Left for the commit, a
        # field deleted meanwhile made it an UPDATE of no rows, and the
        # error took the whole run's translations with it.
        db.flush()
        return existing

    # A rejected answer must not take a good translation off the page.
    #
    # ``record_mt_failure`` learned this on 2026-08-20, when a provider
    # outage withheld 98 finished translations. This is the same harm
    # through the other door: the model *did* answer, the answer failed
    # the structural check, and superseding put a row nobody may read in
    # place of one readers were already being served.
    #
    # Production, 2026-08-19: one chapter block of «Glossary in Your
    # Pocket». The English translation from two days earlier was correct
    # and serving. The retry came back with two ``<em>`` the source did
    # not have, was parked as ``markup_mismatch`` — and the good text
    # went with it. English readers of that lesson got nothing at all,
    # and the row that could have replaced it sat one line below in the
    # same table.
    #
    # Only for a re-ask of the *same* source. When the source has moved
    # on, the stored translation is of text the author no longer wrote,
    # and showing it would be answering a new question with an old
    # answer — there the rejected row does take over, and the reader
    # correctly gets nothing until a good translation lands. A cleared
    # ``source_hash`` counts as the same source: clearing it is how a
    # settled row asks to be redone *while it keeps serving*.
    holds_servable_text = (
        existing is not None
        and existing.origin == "mt"
        and existing.status == ContentVersionStatus.OK
        and bool((existing.text or "").strip())
    )
    same_source = existing is not None and existing.source_hash in (source_hash, None)
    if status != ContentVersionStatus.OK and holds_servable_text and same_source:
        assert existing is not None  # narrowed by holds_servable_text
        new_id = uuid.uuid4()
        _defer_fk_if_sqlite(db)
        # The rejected text is kept, superseded on arrival, so what the
        # model said and why it was refused stay readable — but it is
        # never the active row, and never reaches a reader.
        db.add(
            ContentVersion(
                id=new_id,
                entity_type=entity_type,
                entity_id=entity_id,
                field=field,
                locale=locale,
                text=text,
                origin="mt",
                status=status,
                review_reason=review_reason,
                source_locale=source_locale,
                source_hash=source_hash,
                source_version_id=source_version_id,
                translator_version=version,
                superseded_by=existing.id,
            )
        )
        existing.attempts += 1
        # The stamp moves because this generation *has* examined the row.
        # Leaving the old number would send the sweep back to buy the
        # same refusal again on every cycle, at temperature 0, forever.
        existing.translator_version = version
        db.flush()
        return existing

    new_id = uuid.uuid4()
    if existing is not None:
        _defer_fk_if_sqlite(db)
        existing.superseded_by = new_id
        db.flush()
    new_row = ContentVersion(
        id=new_id,
        entity_type=entity_type,
        entity_id=entity_id,
        field=field,
        locale=locale,
        text=text,
        origin="mt",
        status=status,
        review_reason=review_reason,
        source_locale=source_locale,
        source_hash=source_hash,
        source_version_id=source_version_id,
        translator_version=version,
    )
    db.add(new_row)
    db.flush()
    return new_row


def record_mt_failure(
    db: Session,
    *,
    entity_type: str,
    entity_id: str,
    field: str,
    locale: str,
    source_locale: str,
    source_hash: str,
    source_version_id: uuid.UUID | None = None,
    transient: bool = False,
) -> ContentVersion:
    """Record an MT attempt that failed.

    Unlike successful versions, failures DON'T supersede — they
    update the active row in place. A failed translation is not
    version-worthy content; it's just bookkeeping so the retry
    queue can find it.

    If no active row exists: inserts a ``status='failed'`` MT row
    with ``attempts=1``. If an active MT row exists: bumps
    ``attempts``; once ``attempts >= CONTENT_VERSION_MAX_ATTEMPTS``,
    promotes to ``status='failed_permanent'``.

    Refuses to touch a human row — the active human row should not
    have its status flipped because the MT path stumbled.

    ``transient`` — the provider never answered
    -------------------------------------------

    ``attempts`` answers one question: how many times has the model
    been shown *this text* and produced something we could not use?
    Five is where we stop asking, because a text that has defeated the
    translator five times is not going to be translated by a sixth
    identical request, and ``failed_permanent`` is how the pipeline
    stops paying for that.

    A 429, a 503, a read timeout, a prepaid balance that ran out: the
    model was never shown the text at all. Counting those answers a
    question nobody asked. On 2026-08-20 an eight-minute outage
    counted five of them against 174 rows and made every one
    permanent — content declared untranslatable by an accounting
    event, recoverable only by an admin resetting each row.

    So ``transient=True`` records the failure and withholds the
    attempt. Everything else is unchanged and deliberately so: the row
    still exists, still says ``failed``, still carries the source hash,
    and is still picked up by the very next pass and by the sweep. The
    only thing that does not happen is the counting — and therefore
    ``failed_permanent`` can no longer be reached by an outage, however
    long it lasts.

    A brand-new row written under ``transient`` starts at ``attempts=0``
    rather than 1, for the same reason: nothing has been asked yet.
    """
    existing = _get_active(
        db,
        entity_type=entity_type,
        entity_id=entity_id,
        field=field,
        locale=locale,
    )
    if existing is not None and existing.origin == "human":
        logger.debug(
            "record_mt_failure: ignored (active row is human) (entity=%s:%s field=%s locale=%s)",
            entity_type,
            entity_id,
            field,
            locale,
        )
        return existing
    if existing is not None and existing.origin == "mt":
        if not transient:
            existing.attempts += 1
        # A failed attempt is not a reason to take a good translation off
        # the page.
        #
        # This flipped the active row's status in place, and reads serve
        # only ``status='ok'``. So a row that already held a correct
        # translation was withheld from readers the moment one retry
        # failed — and after five, promoted to ``failed_permanent``,
        # which nothing retries. Production, 2026-08-20: the Gemini
        # prepayment ran out mid-rebuild, every call started returning
        # 429, and within eight minutes 98 finished translations
        # disappeared from the site at a rate of about seventy a minute.
        # German readers stopped being shown «Etwa vier Jahrhunderte» —
        # a perfectly good answer option, still sitting in the row that
        # was now marked failed.
        #
        # The bookkeeping is the point of this function and it stays: the
        # attempt is counted, the source hash is refreshed, the retry
        # queue still finds the row. What stops is treating "we could not
        # reach the translator today" as "what we published yesterday is
        # no longer fit to read". A row holding servable text keeps
        # serving it until something better replaces it.
        if existing.status != ContentVersionStatus.OK or not (existing.text or "").strip():
            existing.status = (
                ContentVersionStatus.FAILED_PERMANENT
                if existing.attempts >= CONTENT_VERSION_MAX_ATTEMPTS
                else ContentVersionStatus.FAILED
            )
            # The failure is this pipeline's, whatever generation the row
            # held before. See the note on the new row below.
            existing.translator_version = TRANSLATOR_VERSION
        existing.source_locale = source_locale
        existing.source_hash = source_hash
        if source_version_id is not None:
            existing.source_version_id = source_version_id
        db.flush()
        return existing

    new_row = ContentVersion(
        id=uuid.uuid4(),
        entity_type=entity_type,
        entity_id=entity_id,
        field=field,
        locale=locale,
        # ``failed`` rows need SOMETHING in ``text`` (NOT NULL); use
        # empty string as the sentinel. The resolve helper filters
        # out non-ok rows so this is never read by students.
        text="",
        origin="mt",
        status=ContentVersionStatus.FAILED,
        # Nothing was asked when the provider never answered, so nothing
        # is counted. The row still exists — that is what puts this
        # (entity, field, locale) in front of the next pass instead of
        # leaving a first-ever translation with no trace at all.
        attempts=0 if transient else 1,
        source_locale=source_locale,
        source_hash=source_hash,
        source_version_id=source_version_id,
        # Which pipeline failed. Left at the column's default of 0, every
        # failed row read as one "made by an older pipeline", and
        # completeness reports that as ``stale`` before it looks at the
        # status — so the translation-progress card counted fifty-five
        # failed Acts lesson bodies (2026-12-11) under no reason it
        # showed: "missing 0, failed 0" over empty fields.
        translator_version=TRANSLATOR_VERSION,
    )
    db.add(new_row)
    db.flush()
    return new_row


def _lock_then_delete(rows: Query[ContentVersion]) -> int:
    """Delete ``rows``, and what a translation run was adding to them.

    Locked first, deleted in a second statement. A run that has
    superseded one of these rows and not committed yet makes us wait
    here; a DELETE that waited would not see the rows the run inserted,
    and they would outlive the text (``VersionStore.discard_withdrawn``
    is the other half: a run that commits after us).
    """
    rows.with_entities(ContentVersion.id).with_for_update().all()
    return rows.delete(synchronize_session=False)


def delete_entity_cv_rows(
    db: Session,
    *,
    entity_type: str,
    entity_id: str | uuid.UUID,
) -> int:
    """Delete every ``content_versions`` row (active + superseded) for one
    entity. Returns the row count.

    The cv table has no FK pointing back at the entity tables — the
    ``(entity_type, entity_id)`` pair is polymorphic, so there's nothing
    for Postgres to cascade. Hard-deletes on leaf entities (announcement,
    assignment, quiz, quiz_question, quiz_option, course_event,
    chapter_block) must call this helper explicitly to avoid orphan
    rows.

    Soft-delete entities (Course, Module, Chapter) MUST NOT call this:
    their cv rows need to survive the soft-delete so restore_course can
    bring back the original text. Only ``permanently_delete_course`` —
    which walks the tree explicitly — is allowed to call this for
    courses + modules + chapters.
    """
    eid_str = str(entity_id)
    deleted = _lock_then_delete(
        db.query(ContentVersion).filter(ContentVersion.entity_type == entity_type, ContentVersion.entity_id == eid_str)
    )
    # An unreleased edit to a deleted entity is text nobody can ever
    # see, promote, or find. Cleared here rather than at the five call
    # sites so a sixth one cannot forget: "delete this entity's text"
    # has to mean all of it.
    _delete_staged_rows(db, entity_type=entity_type, entity_ids=[eid_str])
    return deleted


def delete_entity_field_cv_rows(
    db: Session,
    *,
    entity_type: str,
    entity_id: str | uuid.UUID,
    field: str,
) -> int:
    """Remove one optional field of an entity, in every language. Returns
    the number of ``content_versions`` rows deleted.

    ``dual_write_entity_content`` skips a blank text on purpose — a save
    that did not mention a field must not erase it — so it cannot express
    "the author took this text away". This is that, for a field that is
    allowed to be absent (a quiz question's explanation). Every locale
    goes, the machine's translations with the author's source, because a
    translation of a text the author withdrew is not a text anybody wrote;
    an unreleased staged edit of the field goes too, or it would be
    promoted back over the removal.
    """
    from app.services.staged_edits import clear_staged_field

    eid_str = str(entity_id)
    deleted = _lock_then_delete(
        db.query(ContentVersion).filter(
            ContentVersion.entity_type == entity_type,
            ContentVersion.entity_id == eid_str,
            ContentVersion.field == field,
        )
    )
    clear_staged_field(db, entity_type=entity_type, entity_id=eid_str, field=field)
    return deleted


def delete_entities_cv_rows(
    db: Session,
    *,
    entity_type: str,
    entity_ids: Sequence[str | uuid.UUID],
) -> int:
    """Bulk variant of ``delete_entity_cv_rows`` — one ``IN``-list DELETE
    for many entities of the same type (e.g. every question of a quiz
    being hard-deleted). Same caveats apply: leaf entities only, never
    soft-delete entities. Returns the row count.
    """
    if not entity_ids:
        return 0
    id_strs = [str(eid) for eid in entity_ids]
    deleted = _lock_then_delete(
        db.query(ContentVersion).filter(
            ContentVersion.entity_type == entity_type, ContentVersion.entity_id.in_(id_strs)
        )
    )
    _delete_staged_rows(db, entity_type=entity_type, entity_ids=id_strs)
    return deleted


def _delete_staged_rows(db: Session, *, entity_type: str, entity_ids: list[str]) -> int:
    """Drop any in-flight edits for these entities.

    Imported locally: ``staged_edits`` reads from this module's
    ``record_human_version`` when it promotes, and a module-level
    import in both directions is a cycle.
    """
    from app.models.staged_content_version import StagedContentVersion

    return (
        db.query(StagedContentVersion)
        .filter(
            StagedContentVersion.entity_type == entity_type,
            StagedContentVersion.entity_id.in_(entity_ids),
        )
        .delete(synchronize_session=False)
    )
