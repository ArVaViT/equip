"""Calendar event aggregation.

Pure domain logic extracted from the ``GET /calendar/events`` route so
the iCal feed (``app.api.v1.calendar_ical``) can reuse it without
fabricating a ``Response`` to satisfy a route signature. Takes domain
arguments only — no FastAPI ``Request``/``Response``/``Depends``
objects; header parsing and cache/Vary headers stay in the routes.
"""

import uuid

from sqlalchemy.orm import Session

from app.core.i18n import t
from app.core.sanitize import rich_or_plain_as_text
from app.models.assignment import Assignment
from app.models.course import Chapter, Course, Module
from app.models.course_event import CourseEvent
from app.models.enrollment import Enrollment
from app.models.user import User, UserRole
from app.schemas.calendar import CalendarEvent
from app.schemas.locale import LocaleCode, normalize_locale
from app.services.chapter_gate import chapters_closed_to
from app.services.event_series import series_positions
from app.services.staged_edits.visibility import chapter_awaits_first_release
from app.services.translation.resolve_for_display import (
    fetch_course_titles_by_id,
    populate_module_texts,
)


def _chapters_closed_to(db: Session, user: User, course_ids: list[str], owned: set[str]) -> set[str]:
    """The locked chapters of these courses that ``user`` may not open yet.

    The same rule ``GET /blocks/chapter/{id}`` applies (``chapter_gate``):
    the course's owner and platform staff are not gated.
    """
    if user.role == UserRole.ADMIN.value:
        return set()
    gated = [cid for cid in course_ids if cid not in owned]
    if not gated:
        return set()
    locked = (
        db.query(Chapter)
        .filter(Chapter.course_id.in_(gated), Chapter.is_locked.is_(True), Chapter.deleted_at.is_(None))
        .all()
    )
    return chapters_closed_to(db, locked, user.id)


#: Event kinds with a label of their own (``event_type.*`` in ``app.core.i18n``).
_EVENT_TYPE_LABELS = frozenset({"deadline", "live_session", "exam", "other"})


def _cohort_days(
    db: Session,
    *,
    user: User,
    course_ids: list[str],
    display_locale: LocaleCode,
    titles: dict[str, str],
) -> list[CalendarEvent]:
    """The first and last day of each group the reader studies in.

    A student placed in a group ("UCOAT, autumn 2026") had its dates on the
    director's screen and nowhere on their own calendar. One pair per group,
    not per course: a group can take three courses together. Named by the
    group when it has a name in any language, by "your group" when not.
    """
    from app.models.cohort import Cohort
    from app.models.content_version import ContentVersion, ContentVersionStatus
    from app.services.school_clock import SchoolClocks

    rows = (
        db.query(Enrollment.cohort_id, Enrollment.course_id)
        .filter(
            Enrollment.user_id == user.id,
            Enrollment.cohort_id.isnot(None),
            Enrollment.course_id.in_(course_ids),
        )
        # The same course on the card every time, not whichever row came first.
        .order_by(Enrollment.course_id)
        .all()
    )
    course_of: dict[str, str] = {}
    for cohort_id, crs_id in rows:
        course_of.setdefault(str(cohort_id), crs_id)
    if not course_of:
        return []
    cohorts = db.query(Cohort).filter(Cohort.id.in_([uuid.UUID(cid) for cid in course_of])).all()
    # The day is the school's (``org_settings.time_zone``, else Indianapolis),
    # the same one the ведомость and the cohort API print — the dates are
    # stored as instants (09:00 of the director's day by default). Read in
    # each reader's own zone, Kyiv's 5th was LA's 4th; read in the director's
    # zone, as it was until 2026-10-23, a director whose account is gone or
    # who never set a zone left every reader on UTC.
    clocks = SchoolClocks(db)
    names: dict[tuple[str, str], str] = {}
    for eid, loc, text in (
        db.query(ContentVersion.entity_id, ContentVersion.locale, ContentVersion.text)
        .filter(
            ContentVersion.entity_type == "cohort",
            ContentVersion.entity_id.in_(list(course_of)),
            ContentVersion.field == "title",
            ContentVersion.superseded_by.is_(None),
            ContentVersion.status == ContentVersionStatus.OK,
        )
        .all()
    ):
        names.setdefault((eid, loc), text)
        names.setdefault((eid, "*"), text)
    out: list[CalendarEvent] = []
    for cohort in cohorts:
        cid = str(cohort.id)
        name = names.get((cid, display_locale)) or names.get((cid, "*")) or t(display_locale, "calendar.cohort.unnamed")
        crs_id = course_of[cid]
        for source, key, when in (
            ("cohort_start", "calendar.cohort.start", cohort.start_date),
            ("cohort_end", "calendar.cohort.end", cohort.end_date),
        ):
            out.append(
                CalendarEvent(
                    id=f"{source}-{cid}",
                    title=t(display_locale, key, name=name),
                    event_type="other",
                    event_date=when,
                    course_id=crs_id,
                    course_title=titles.get(crs_id),
                    source=source,  # type: ignore[arg-type]
                    all_day=True,
                    day=clocks.day(cohort.organization_id, when),
                )
            )
    return out


def build_calendar_events(
    db: Session,
    *,
    user: User,
    course_id: str | None = None,
    limit: int = 1000,
    display_locale: LocaleCode,
) -> list[CalendarEvent]:
    """Aggregate the user's module deadlines + assignment deadlines +
    course events, cv-localized to ``display_locale`` with per-course
    source-locale fallback, sorted by date and capped to ``limit``
    (soonest events kept).
    """
    enrolled_q = db.query(Enrollment.course_id).filter(Enrollment.user_id == user.id)
    # The courses this person teaches count too. A teacher is not
    # enrolled in their own course, so the events they had just put on
    # it were on every student's calendar and missing from their own —
    # the one calendar that has to show them.
    owned_q = db.query(Course.id).filter(Course.created_by == user.id, Course.deleted_at.is_(None))
    if course_id:
        enrolled_q = enrolled_q.filter(Enrollment.course_id == course_id)
        owned_q = owned_q.filter(Course.id == course_id)
    owned_course_ids = {row[0] for row in owned_q.all()}
    enrolled_course_ids = list(dict.fromkeys([row[0] for row in enrolled_q.all()] + list(owned_course_ids)))

    if not enrolled_course_ids:
        return []

    # Drop trashed courses — users may still have enrollments pointing to
    # deleted courses, but their calendar should not advertise deadlines
    # from content that has been removed from the catalog. Live courses are
    # title-resolved against cv (display→source→any) for the labels below;
    # source_locale is also captured for per-course event-title fallback.
    course_source_locales: dict[str, LocaleCode] = {
        cid: normalize_locale(src)
        for cid, src in db.query(Course.id, Course.source_locale)
        .filter(Course.id.in_(enrolled_course_ids), Course.deleted_at.is_(None))
        .all()
    }
    enrolled_course_ids = list(course_source_locales)
    if not enrolled_course_ids:
        return []
    course_titles = fetch_course_titles_by_id(db, enrolled_course_ids, display_locale=display_locale)
    # A deadline stays on the calendar while its lesson is locked — the date
    # is real — but it links only to a lesson this reader can open. On
    # 2026-10-25 a student pressed «Open the assignment» and got the lesson's
    # 403 twice: the calendar knew which lessons were released, not which
    # were open to them.
    closed = _chapters_closed_to(db, user, enrolled_course_ids, owned_course_ids)

    events: list[CalendarEvent] = []

    modules = (
        db.query(Module)
        .filter(
            Module.course_id.in_(enrolled_course_ids),
            Module.due_date.isnot(None),
            Module.deleted_at.is_(None),
        )
        .all()
    )
    # Modules straddle multiple courses with potentially different
    # source_locales; group + bulk-hydrate so each module's title /
    # description land via cv.
    # ``populate_module_texts`` hydrates at the locale it is given, so
    # passing each course's source locale filled every calendar entry
    # with the author's language: a German student's calendar read
    # «Модуль 3. Толкование Писания — Due» for every module deadline.
    # The reader's locale is what a calendar entry is for.
    populate_module_texts(db, modules, source_locale=display_locale)
    # A module's deadline opens its first lesson the reader may see — the
    # card's «open the work» link. First by order, skipping what is deleted
    # or still waiting for its first release.
    first_chapter_of_module: dict[str, str] = {}
    if modules:
        for ch_id, mod_id in (
            db.query(Chapter.id, Chapter.module_id)
            .filter(
                Chapter.module_id.in_([m.id for m in modules]),
                Chapter.deleted_at.is_(None),
                ~chapter_awaits_first_release(),
            )
            .order_by(Chapter.module_id, Chapter.order_index, Chapter.id)
            .all()
        ):
            if str(ch_id) not in closed:
                first_chapter_of_module.setdefault(str(mod_id), str(ch_id))
    for m in modules:
        assert m.due_date is not None
        events.append(
            CalendarEvent(
                id=f"module-{m.id}",
                # The title is the module's own; "this is a deadline" is
                # already carried by ``event_type`` and rendered by the
                # client in its own language. Welding " — Due" on here
                # put an English word in every locale's calendar.
                title=m.title,
                description=m.description,
                event_type="deadline",
                event_date=m.due_date,
                chapter_id=first_chapter_of_module.get(str(m.id)),
                course_id=m.course_id,
                course_title=course_titles.get(m.course_id),
                source="module_deadline",
            )
        )

    chapter_ids_by_course: dict[str, list[str]] = {}
    chapters = (
        db.query(Chapter.id, Chapter.course_id)
        .filter(
            Chapter.course_id.in_(enrolled_course_ids),
            Chapter.deleted_at.is_(None),
            # A deadline in a chapter nobody can open yet is not a date
            # anybody can keep (2026-10-03).
            ~chapter_awaits_first_release(),
        )
        .all()
    )
    for ch_id, crs_id in chapters:
        chapter_ids_by_course.setdefault(crs_id, []).append(ch_id)

    all_chapter_ids = [ch_id for ids in chapter_ids_by_course.values() for ch_id in ids]
    if all_chapter_ids:
        ch_to_course = {}
        for crs_id, ch_ids in chapter_ids_by_course.items():
            for ch_id in ch_ids:
                ch_to_course[ch_id] = crs_id

        assignments = (
            db.query(Assignment)
            .filter(
                Assignment.chapter_id.in_(all_chapter_ids),
                Assignment.due_date.isnot(None),
            )
            .all()
        )
        # assignments.title + description columns dropped —
        # one cv read covers every assignment, with the picker applying
        # the per-assignment course-declared source_locale fallback.
        asg_rows_by_pair_locale: dict[tuple[str, str, str], str] = {}
        any_for_pair: dict[tuple[str, str], str] = {}
        if assignments:
            from app.models.content_version import ContentVersion, ContentVersionStatus

            asg_ids = [str(a.id) for a in assignments]
            cv_rows = (
                db.query(
                    ContentVersion.entity_id,
                    ContentVersion.field,
                    ContentVersion.locale,
                    ContentVersion.text,
                )
                .filter(
                    ContentVersion.entity_type == "assignment",
                    ContentVersion.entity_id.in_(asg_ids),
                    ContentVersion.field.in_(["title", "description"]),
                    ContentVersion.superseded_by.is_(None),
                    ContentVersion.status == ContentVersionStatus.OK,
                )
                .order_by(ContentVersion.entity_id, ContentVersion.field, ContentVersion.created_at)
                .all()
            )
            for eid, fld, loc, txt in cv_rows:
                asg_rows_by_pair_locale.setdefault((eid, fld, loc), txt)
                any_for_pair.setdefault((eid, fld), txt)
        for a in assignments:
            assert a.due_date is not None
            crs_id = ch_to_course.get(a.chapter_id, "")
            aid = str(a.id)
            # Reader's locale or nothing. This used to walk
            # display → the course's source → any locale at all, a spare
            # language written out by hand in the one subsystem the
            # resolver does not cover — so a German student's calendar
            # listed Russian assignment names.
            asg_title = asg_rows_by_pair_locale.get((aid, "title", display_locale)) or ""
            # The brief is lesson HTML now; a calendar shows text (the card,
            # the .ics download and the iCal feed all read this field).
            asg_description = rich_or_plain_as_text(asg_rows_by_pair_locale.get((aid, "description", display_locale)))
            events.append(
                CalendarEvent(
                    id=f"assignment-{a.id}",
                    title=asg_title,
                    description=asg_description,
                    event_type="deadline",
                    event_date=a.due_date,
                    chapter_id=None if str(a.chapter_id) in closed else str(a.chapter_id),
                    assignment_id=aid,
                    course_id=crs_id,
                    course_title=course_titles.get(crs_id),
                    source="assignment_deadline",
                )
            )

    course_events = db.query(CourseEvent).filter(CourseEvent.course_id.in_(enrolled_course_ids)).all()
    positions = series_positions(db, course_events)

    # course_events.title + description columns dropped — one
    # cv read covers every event, with the picker applying the
    # per-event course-declared source_locale fallback in Python.
    # Mirrors the assignment-deadline pattern above.
    ce_rows_by_pair_locale: dict[tuple[str, str, str], str] = {}
    ce_any_for_pair: dict[tuple[str, str], str] = {}
    if course_events:
        from app.models.content_version import ContentVersion, ContentVersionStatus

        ce_ids = [str(ce.id) for ce in course_events]
        cv_rows = (
            db.query(
                ContentVersion.entity_id,
                ContentVersion.field,
                ContentVersion.locale,
                ContentVersion.text,
            )
            .filter(
                ContentVersion.entity_type == "course_event",
                ContentVersion.entity_id.in_(ce_ids),
                ContentVersion.field.in_(["title", "description"]),
                ContentVersion.superseded_by.is_(None),
                ContentVersion.status == ContentVersionStatus.OK,
            )
            .order_by(ContentVersion.entity_id, ContentVersion.field, ContentVersion.created_at)
            .all()
        )
        for eid, fld, loc, txt in cv_rows:
            ce_rows_by_pair_locale.setdefault((eid, fld, loc), txt)
            ce_any_for_pair.setdefault((eid, fld), txt)

    for ce in course_events:
        ce_id = str(ce.id)
        # ``GET /courses/{id}/events`` resolves these correctly through
        # ``localize_course_event_rows``; this route served the same rows
        # through its own three-tier chain and handed a German reader the
        # teacher's Russian.
        # Until a title reaches the reader's language — an event added to a
        # published course waits for every translation — say what kind of
        # event it is rather than show a blank row.
        kind = ce.event_type if ce.event_type in _EVENT_TYPE_LABELS else "other"
        title = ce_rows_by_pair_locale.get((ce_id, "title", display_locale)) or t(display_locale, f"event_type.{kind}")
        description = ce_rows_by_pair_locale.get((ce_id, "description", display_locale))
        events.append(
            CalendarEvent(
                id=str(ce.id),
                title=title,
                description=description,
                event_type=ce.event_type,
                event_date=ce.event_date,
                # The one event kind that can have somewhere to be. The
                # two deadline kinds above leave it at its default
                # ``None``: a module's due date is a moment, not a room.
                meeting_url=ce.meeting_url,
                recording_url=ce.recording_url,
                duration_minutes=ce.duration_minutes,
                series_id=str(ce.series_id) if ce.series_id else None,
                series_index=positions.get(ce_id, (None, None))[0],
                series_count=positions.get(ce_id, (None, None))[1],
                course_id=ce.course_id,
                course_title=course_titles.get(ce.course_id),
                source="course_event",
            )
        )

    events.extend(
        _cohort_days(db, user=user, course_ids=enrolled_course_ids, display_locale=display_locale, titles=course_titles)
    )

    events.sort(key=lambda e: e.event_date)
    # Apply defensive cap AFTER sorting so the oldest events
    # fall off the end first. Keeping the soonest ``limit`` events is the
    # right shape for a calendar UI (upcoming deadlines matter more than
    # ancient ones).
    return events[-limit:]
