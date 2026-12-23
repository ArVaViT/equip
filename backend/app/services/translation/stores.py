"""Where a translation pass reads and writes — live, or held back.

The pipeline does the same work in two situations that differ only in
who is allowed to see the result:

* **Live.** A draft course, a first publication, a platform-wide Daily
  Challenge. Nobody is reading the old text and waiting, so a
  translation is servable the moment it passes its check. Rows go
  straight into ``content_versions``.
* **Staged.** An edit to a course students are reading right now. The
  new text and its translations wait together in
  ``staged_content_versions`` until the field is whole, then land in
  ``content_versions`` in one step — so no reader ever sees a sentence
  whose other languages still describe the sentence it replaced.

Everything else about the pass is identical: the same short-circuits,
the same validation, the same budget, the same prompt. Rather than
fork the orchestrator — two copies of the rules is two sets of rules
within a month — the destination is a parameter. This module is that
parameter: a tiny protocol with one implementation each.

The read side matters as much as the write side. ``active_row`` is
what the orchestrator consults to decide "is this already done?", and
its answer differs by store:

* Live asks ``content_versions`` alone.
* Staged asks ``staged_content_versions`` first, and falls back to
  the live row when it is human-authored — a translation somebody
  typed by hand is not something the machine may overwrite, staged or
  otherwise. That single fallback is why a hand-translated field does
  not deadlock the edit that follows it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from sqlalchemy import tuple_

from app.models.content_version import ContentVersion, ContentVersionStatus
from app.models.staged_content_version import StagedContentVersion
from app.services.content_versions import record_mt_failure, record_mt_version
from app.services.translation.version import TRANSLATOR_VERSION

if TYPE_CHECKING:
    import uuid
    from collections.abc import Iterable
    from datetime import datetime

    from sqlalchemy import ColumnElement
    from sqlalchemy.orm import Session

    from app.services.translation.executor import TranslationTask

#: ``(entity_type, entity_id, field)``.
FieldKey = tuple[str, str, str]

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ActiveRow:
    """What the orchestrator needs to know about what is already there.

    Deliberately not the ORM object: the two stores hold different
    types, and the decisions being made — human or machine, up to date
    or not, terminally failed or retryable — need exactly these four
    facts.
    """

    origin: str
    status: str
    source_hash: str | None
    #: Which pipeline generation produced it. A row below the current
    #: version is not an answer, however unchanged its source is.
    translator_version: int = 0
    #: What it says. No decision in ``_decide`` reads this — it is here
    #: for ``term_memory``, which learns what this course has already
    #: called things by lining a translation up against the source that
    #: produced it. Carried on a query that had to run anyway, which is
    #: the entire reason the memory costs no statements: see
    #: ``executor._seed_memory``.
    text: str | None = None


class VersionStore(Protocol):
    """Read/write surface the orchestrator uses. Two implementations.

    ``record_success`` takes the generation of the pipeline that made
    the text instead of reading the constant at write time. A run
    decides its generation once and stamps everything it writes with
    that number, so a run and a deploy that overlap cannot leave half a
    question's options at one generation and half at another — see
    ``executor.execute_plan``.
    """

    name: str

    def active_row(
        self,
        db: Session,
        *,
        entity_type: str,
        entity_id: str,
        field: str,
        locale: str,
    ) -> ActiveRow | None: ...

    def active_rows(
        self,
        db: Session,
        keys: list[tuple[str, str, str, str]],
    ) -> dict[tuple[str, str, str, str], ActiveRow]: ...

    def record_success(
        self,
        db: Session,
        *,
        entity_type: str,
        entity_id: str,
        field: str,
        locale: str,
        text: str,
        source_locale: str,
        source_hash: str,
        status: ContentVersionStatus,
        review_reason: str | None,
        translator_version: int | None = None,
    ) -> None: ...

    def record_failure(
        self,
        db: Session,
        *,
        entity_type: str,
        entity_id: str,
        field: str,
        locale: str,
        source_locale: str,
        source_hash: str,
        transient: bool = False,
    ) -> None:
        """Record an attempt that produced no text.

        ``transient`` says the provider never answered — a 429, a 5xx, a
        timeout, a balance that ran out. The row is written either way,
        because it is what the retry queue reads; what ``transient``
        withholds is the attempt. See ``record_mt_failure``.
        """
        ...

    def authored(self, db: Session, tasks: Iterable[TranslationTask]) -> set[FieldKey]:
        """Which of these tasks' fields hold a text written by a person."""
        ...

    def discard_withdrawn(self, db: Session, tasks: list[TranslationTask], *, authored_before: set[FieldKey]) -> None:
        """Drop the machine's rows of every field whose author's text was
        there when the run began and is gone now.

        Called right before the run's commit. The run read those texts
        minutes ago; one the author has deleted since would otherwise come
        back in every other language, with no source beside it and so
        nothing that would ever remove it.
        """
        ...


def _authored(
    db: Session,
    model: type[ContentVersion] | type[StagedContentVersion],
    tasks: Iterable[TranslationTask],
    *active: ColumnElement[bool],
) -> set[FieldKey]:
    wanted = list(dict.fromkeys((t.entity_type, t.entity_id, t.field) for t in tasks))
    found: set[FieldKey] = set()
    chunk = 500
    for start in range(0, len(wanted), chunk):
        rows = db.query(model.entity_type, model.entity_id, model.field).filter(
            tuple_(model.entity_type, model.entity_id, model.field).in_(wanted[start : start + chunk]),
            model.origin == "human",
            *active,
        )
        found.update((entity_type, entity_id, field) for entity_type, entity_id, field in rows)
    return found


def _discard_mt(
    db: Session, model: type[ContentVersion] | type[StagedContentVersion], withdrawn: set[FieldKey]
) -> None:
    for entity_type, entity_id, field in withdrawn:
        db.query(model).filter(
            model.entity_type == entity_type,
            model.entity_id == entity_id,
            model.field == field,
            model.origin == "mt",
        ).delete(synchronize_session=False)
        logger.info("translation run: %s:%s field=%s was deleted meanwhile", entity_type, entity_id, field)


def _live_active(
    db: Session,
    *,
    entity_type: str,
    entity_id: str,
    field: str,
    locale: str,
) -> ContentVersion | None:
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


def _find_active_source_version_id(
    db: Session,
    *,
    entity_type: str,
    entity_id: str,
    field: str,
    source_locale: str,
) -> uuid.UUID | None:
    """The id of the human row this translation derives from, when it
    exists — the provenance link that makes cascade invalidation exact."""
    return (
        db.query(ContentVersion.id)
        .filter(
            ContentVersion.entity_type == entity_type,
            ContentVersion.entity_id == entity_id,
            ContentVersion.field == field,
            ContentVersion.locale == source_locale,
            ContentVersion.superseded_by.is_(None),
        )
        .scalar()
    )


class LiveStore:
    """Writes straight into ``content_versions`` — servable at once.

    This is what the pipeline has always done; the class only gives it
    a name so the staged path can be its peer rather than its fork.
    """

    name = "live"

    def active_row(
        self,
        db: Session,
        *,
        entity_type: str,
        entity_id: str,
        field: str,
        locale: str,
    ) -> ActiveRow | None:
        row = _live_active(db, entity_type=entity_type, entity_id=entity_id, field=field, locale=locale)
        if row is None:
            return None
        return ActiveRow(
            origin=row.origin,
            status=row.status,
            source_hash=row.source_hash,
            translator_version=row.translator_version,
            text=row.text,
        )

    def active_rows(
        self,
        db: Session,
        keys: list[tuple[str, str, str, str]],
    ) -> dict[tuple[str, str, str, str], ActiveRow]:
        """Every one of these rows in as few queries as the driver allows.

        The per-row version of this asked the database once per task,
        which reads fine for a course of thirty fields and stops being
        a detail at three thousand: at a round trip apiece it spent the
        worker's entire budget deciding what to do and never got as far
        as doing it. A whole catalogue re-translation exposed that in
        the first minute.

        Chunked because a query is not a place to put ten thousand
        parameters — bind-parameter limits are real and the planner
        stops helping long before them.
        """
        if not keys:
            return {}
        found: dict[tuple[str, str, str, str], ActiveRow] = {}
        chunk = 500
        for start in range(0, len(keys), chunk):
            window = keys[start : start + chunk]
            rows = (
                db.query(
                    ContentVersion.entity_type,
                    ContentVersion.entity_id,
                    ContentVersion.field,
                    ContentVersion.locale,
                    ContentVersion.origin,
                    ContentVersion.status,
                    ContentVersion.source_hash,
                    ContentVersion.translator_version,
                    ContentVersion.text,
                )
                .filter(
                    tuple_(
                        ContentVersion.entity_type,
                        ContentVersion.entity_id,
                        ContentVersion.field,
                        ContentVersion.locale,
                    ).in_(window),
                    ContentVersion.superseded_by.is_(None),
                )
                .all()
            )
            for entity_type, entity_id, field, locale, origin, status, source_hash, version, text in rows:
                found[(entity_type, entity_id, field, locale)] = ActiveRow(
                    origin=origin,
                    status=status,
                    source_hash=source_hash,
                    translator_version=version,
                    text=text,
                )
        return found

    def record_success(
        self,
        db: Session,
        *,
        entity_type: str,
        entity_id: str,
        field: str,
        locale: str,
        text: str,
        source_locale: str,
        source_hash: str,
        status: ContentVersionStatus = ContentVersionStatus.OK,
        review_reason: str | None = None,
        translator_version: int | None = None,
    ) -> None:
        if not text:
            return
        record_mt_version(
            db,
            entity_type=entity_type,
            entity_id=entity_id,
            field=field,
            locale=locale,
            text=text,
            source_locale=source_locale,
            source_hash=source_hash,
            source_version_id=_find_active_source_version_id(
                db,
                entity_type=entity_type,
                entity_id=entity_id,
                field=field,
                source_locale=source_locale,
            ),
            status=status,
            review_reason=review_reason,
            translator_version=translator_version,
        )

    def record_failure(
        self,
        db: Session,
        *,
        entity_type: str,
        entity_id: str,
        field: str,
        locale: str,
        source_locale: str,
        source_hash: str,
        transient: bool = False,
    ) -> None:
        record_mt_failure(
            db,
            entity_type=entity_type,
            entity_id=entity_id,
            field=field,
            locale=locale,
            source_locale=source_locale,
            source_hash=source_hash,
            transient=transient,
            source_version_id=_find_active_source_version_id(
                db,
                entity_type=entity_type,
                entity_id=entity_id,
                field=field,
                source_locale=source_locale,
            ),
        )

    def authored(self, db: Session, tasks: Iterable[TranslationTask]) -> set[FieldKey]:
        return _authored(db, ContentVersion, tasks, ContentVersion.superseded_by.is_(None))

    def discard_withdrawn(self, db: Session, tasks: list[TranslationTask], *, authored_before: set[FieldKey]) -> None:
        _discard_mt(db, ContentVersion, authored_before - self.authored(db, tasks))


class StagedStore:
    """Writes into ``staged_content_versions`` — held until the field is
    whole in every language.

    No supersession and no history: an edit nobody has seen yet has no
    reader whose view must stay stable, so a re-translation overwrites.

    Constructed per course rather than shared, because every staged row
    records which course it belongs to and the orchestrator — which
    works one entity at a time — has no reason to know.
    """

    name = "staged"

    def __init__(self, course_id: str) -> None:
        self.course_id = course_id
        self._course_locale: str | None = None

    def _replaced_source_locale(self, db: Session, *, entity_type: str, entity_id: str, field: str) -> str | None:
        """The locale whose person-written text this field's held edit
        replaces on release, if the edit is in another language.

        That row does not bind the machine the way a hand translation
        does: it is the old source, it goes when the edit goes out
        (``record_human_version`` with ``course_locale``), and its locale
        needs a translation of the new words like every other.
        """
        key = (entity_type, entity_id, field)
        return self._replaced_source_locales(db, [key]).get(key)

    def _replaced_source_locales(
        self, db: Session, fields: Iterable[tuple[str, str, str]]
    ) -> dict[tuple[str, str, str], str]:
        """``_replaced_source_locale`` for many fields in two reads.

        ``active_rows`` used to ask field by field: two or three round
        trips for every field with a live human row, which is every
        field (its source is one). Fields whose edit replaces nothing
        are absent from the answer.
        """
        from app.models.course import Course
        from app.services.content_versions.write import pick_field_source

        wanted = list(dict.fromkeys(fields))
        if not wanted:
            return {}
        chunk = 500
        # The newest person-written held edit of each field: its locale.
        edit_locale: dict[tuple[str, str, str], str] = {}
        newest: dict[tuple[str, str, str], datetime] = {}
        for start in range(0, len(wanted), chunk):
            window = wanted[start : start + chunk]
            rows = (
                db.query(
                    StagedContentVersion.entity_type,
                    StagedContentVersion.entity_id,
                    StagedContentVersion.field,
                    StagedContentVersion.locale,
                    StagedContentVersion.created_at,
                )
                .filter(
                    tuple_(
                        StagedContentVersion.entity_type,
                        StagedContentVersion.entity_id,
                        StagedContentVersion.field,
                    ).in_(window),
                    StagedContentVersion.origin == "human",
                )
                .all()
            )
            for entity_type, entity_id, field, locale, created_at in rows:
                key = (entity_type, entity_id, field)
                if key not in newest or created_at > newest[key]:
                    newest[key] = created_at
                    edit_locale[key] = locale
        if not edit_locale:
            return {}
        if self._course_locale is None:
            self._course_locale = db.query(Course.source_locale).filter(Course.id == self.course_id).scalar() or "en"

        # The source each of those fields is translated from now.
        edited = list(edit_locale)
        live_by_field: dict[tuple[str, str, str], list[ContentVersion]] = {}
        for start in range(0, len(edited), chunk):
            window = edited[start : start + chunk]
            for row in (
                db.query(ContentVersion)
                .filter(
                    tuple_(ContentVersion.entity_type, ContentVersion.entity_id, ContentVersion.field).in_(window),
                    ContentVersion.origin == "human",
                    ContentVersion.status == ContentVersionStatus.OK,
                    ContentVersion.superseded_by.is_(None),
                )
                .all()
            ):
                live_by_field.setdefault((row.entity_type, row.entity_id, row.field), []).append(row)

        replaced: dict[tuple[str, str, str], str] = {}
        for key, locale in edit_locale.items():
            source = pick_field_source(live_by_field.get(key, []), course_locale=self._course_locale)
            if source is not None and source.locale != locale:
                replaced[key] = source.locale
        return replaced

    def active_row(
        self,
        db: Session,
        *,
        entity_type: str,
        entity_id: str,
        field: str,
        locale: str,
    ) -> ActiveRow | None:
        staged = _staged_row(db, entity_type=entity_type, entity_id=entity_id, field=field, locale=locale)
        if staged is not None:
            return ActiveRow(
                origin=staged.origin,
                status=staged.status,
                source_hash=staged.source_hash,
                translator_version=staged.translator_version,
                text=staged.text,
            )

        # Nothing staged for this locale yet. One live row still binds
        # us: a translation a person typed. The machine never overwrites
        # those, and staging is not a loophole in that rule — so report
        # it and let the orchestrator skip, exactly as it would live.
        # (A live *machine* row says nothing: it translates the text
        # this edit replaces, which is precisely what we are redoing.)
        live = _live_active(db, entity_type=entity_type, entity_id=entity_id, field=field, locale=locale)
        if (
            live is not None
            and live.origin == "human"
            and self._replaced_source_locale(db, entity_type=entity_type, entity_id=entity_id, field=field) != locale
        ):
            # A human translation is authoritative regardless of which
            # pipeline generation is current — it was never made by one.
            return ActiveRow(
                origin="human",
                status=live.status,
                source_hash=live.source_hash,
                translator_version=TRANSLATOR_VERSION,
                text=live.text,
            )
        return None

    def active_rows(
        self,
        db: Session,
        keys: list[tuple[str, str, str, str]],
    ) -> dict[tuple[str, str, str, str], ActiveRow]:
        """Staged rows first, then the live human rows that still bind us.

        A staged edit is a course at a time, so the volume here is
        smaller than the live path's — but the same round-trip
        arithmetic applies, and one shape for both stores is one shape
        to reason about.
        """
        if not keys:
            return {}
        found: dict[tuple[str, str, str, str], ActiveRow] = {}
        chunk = 500
        for start in range(0, len(keys), chunk):
            window = keys[start : start + chunk]
            staged_rows = (
                db.query(
                    StagedContentVersion.entity_type,
                    StagedContentVersion.entity_id,
                    StagedContentVersion.field,
                    StagedContentVersion.locale,
                    StagedContentVersion.origin,
                    StagedContentVersion.status,
                    StagedContentVersion.source_hash,
                    StagedContentVersion.translator_version,
                    StagedContentVersion.text,
                )
                .filter(
                    tuple_(
                        StagedContentVersion.entity_type,
                        StagedContentVersion.entity_id,
                        StagedContentVersion.field,
                        StagedContentVersion.locale,
                    ).in_(window),
                    StagedContentVersion.course_id == self.course_id,
                )
                .all()
            )
            for entity_type, entity_id, field, locale, origin, status, source_hash, version, text in staged_rows:
                found[(entity_type, entity_id, field, locale)] = ActiveRow(
                    origin=origin,
                    status=status,
                    source_hash=source_hash,
                    translator_version=version,
                    text=text,
                )

        # Only for keys nothing was staged against: a live *machine* row
        # says nothing here, because it translates the text this edit
        # replaces. A live human row does — it is never overwritten.
        remaining = [key for key in keys if key not in found]
        replaced = self._replaced_source_locales(db, (key[:3] for key in remaining))
        for start in range(0, len(remaining), chunk):
            window = remaining[start : start + chunk]
            live_rows = (
                db.query(
                    ContentVersion.entity_type,
                    ContentVersion.entity_id,
                    ContentVersion.field,
                    ContentVersion.locale,
                    ContentVersion.status,
                    ContentVersion.source_hash,
                    ContentVersion.text,
                )
                .filter(
                    tuple_(
                        ContentVersion.entity_type,
                        ContentVersion.entity_id,
                        ContentVersion.field,
                        ContentVersion.locale,
                    ).in_(window),
                    ContentVersion.superseded_by.is_(None),
                    ContentVersion.origin == "human",
                )
                .all()
            )
            for entity_type, entity_id, field, locale, status, source_hash, text in live_rows:
                if replaced.get((entity_type, entity_id, field)) == locale:
                    continue
                found[(entity_type, entity_id, field, locale)] = ActiveRow(
                    origin="human",
                    status=status,
                    source_hash=source_hash,
                    translator_version=TRANSLATOR_VERSION,
                    text=text,
                )
        return found

    def record_success(
        self,
        db: Session,
        *,
        entity_type: str,
        entity_id: str,
        field: str,
        locale: str,
        text: str,
        source_locale: str,
        source_hash: str,
        status: ContentVersionStatus = ContentVersionStatus.OK,
        review_reason: str | None = None,
        translator_version: int | None = None,
    ) -> None:
        if not text:
            return
        _upsert_staged(
            db,
            entity_type=entity_type,
            entity_id=entity_id,
            course_id=self.course_id,
            field=field,
            locale=locale,
            text=text,
            origin="mt",
            status=str(status),
            review_reason=review_reason,
            source_locale=source_locale,
            source_hash=source_hash,
            attempts=0,
            translator_version=translator_version,
        )

    def record_failure(
        self,
        db: Session,
        *,
        entity_type: str,
        entity_id: str,
        field: str,
        locale: str,
        source_locale: str,
        source_hash: str,
        transient: bool = False,
    ) -> None:
        from app.models.content_version import CONTENT_VERSION_MAX_ATTEMPTS

        existing = _staged_row(db, entity_type=entity_type, entity_id=entity_id, field=field, locale=locale)
        previous = existing.attempts if existing is not None else 0
        # The staged table counts attempts for the same reason the live
        # one does, and it must stop counting them for the same reason
        # too: an edit held for release is not defective because the
        # translator was unreachable while it waited. A held edit whose
        # locales all reached ``failed_permanent`` never releases at all,
        # and nothing outside the admin reset surface moves it.
        attempts = previous if transient else previous + 1
        status = (
            ContentVersionStatus.FAILED_PERMANENT
            if attempts >= CONTENT_VERSION_MAX_ATTEMPTS and not transient
            else ContentVersionStatus.FAILED
        )
        _upsert_staged(
            db,
            entity_type=entity_type,
            entity_id=entity_id,
            course_id=self.course_id,
            field=field,
            locale=locale,
            # A failure has no text. Empty string is the sentinel, same
            # as the live table uses; promotion only ever reads ``ok``
            # rows, so it is never mistaken for content.
            text=existing.text if existing is not None else "",
            origin="mt",
            status=str(status),
            review_reason=None,
            source_locale=source_locale,
            source_hash=source_hash,
            attempts=attempts,
        )

    def authored(self, db: Session, tasks: Iterable[TranslationTask]) -> set[FieldKey]:
        return _authored(db, StagedContentVersion, tasks)

    def discard_withdrawn(self, db: Session, tasks: list[TranslationTask], *, authored_before: set[FieldKey]) -> None:
        _discard_mt(db, StagedContentVersion, authored_before - self.authored(db, tasks))


def _staged_row(
    db: Session,
    *,
    entity_type: str,
    entity_id: str,
    field: str,
    locale: str,
) -> StagedContentVersion | None:
    return (
        db.query(StagedContentVersion)
        .filter(
            StagedContentVersion.entity_type == entity_type,
            StagedContentVersion.entity_id == entity_id,
            StagedContentVersion.field == field,
            StagedContentVersion.locale == locale,
        )
        .one_or_none()
    )


def _upsert_staged(
    db: Session,
    *,
    entity_type: str,
    entity_id: str,
    course_id: str,
    field: str,
    locale: str,
    text: str,
    origin: str,
    status: str,
    review_reason: str | None,
    source_locale: str | None,
    source_hash: str | None,
    attempts: int,
    authored_by: uuid.UUID | None = None,
    translator_version: int | None = None,
) -> StagedContentVersion:
    """Insert or overwrite the one row for this key.

    ``translator_version`` is the generation of the pipeline that made
    the text, handed down from the run rather than read here — see
    ``content_versions/write.record_mt_version``. ``None`` means the
    generation in force at this instant, which is what a hand-authored
    staged row wants.
    """
    version = TRANSLATOR_VERSION if translator_version is None else translator_version
    row = _staged_row(db, entity_type=entity_type, entity_id=entity_id, field=field, locale=locale)
    if row is None:
        row = StagedContentVersion(
            entity_type=entity_type,
            entity_id=entity_id,
            course_id=course_id,
            field=field,
            locale=locale,
            text=text,
            origin=origin,
            status=status,
            review_reason=review_reason,
            source_locale=source_locale,
            source_hash=source_hash,
            attempts=attempts,
            authored_by=authored_by,
            # A staged machine row carries its generation for the same
            # reason a live one does: an edit sitting in review must not
            # be promoted carrying the quality of an older pipeline.
            # Human rows are stamped too and simply never re-translated.
            translator_version=version,
        )
        db.add(row)
    else:
        row.text = text
        row.origin = origin
        row.status = status
        row.review_reason = review_reason
        row.source_locale = source_locale
        row.source_hash = source_hash
        row.attempts = attempts
        row.translator_version = version
        if authored_by is not None:
            row.authored_by = authored_by
    db.flush()
    return row


LIVE_STORE = LiveStore()


__all__ = [
    "LIVE_STORE",
    "ActiveRow",
    "LiveStore",
    "StagedStore",
    "VersionStore",
    "_upsert_staged",
]
