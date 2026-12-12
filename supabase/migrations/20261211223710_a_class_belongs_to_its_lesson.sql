-- A class on the calendar can name the lesson it is about.
--
-- Courses taught as "one module = one Zoom lecture" have a lesson for each
-- lecture, and the teacher kept retyping the lesson's text to say when the
-- next session was and, afterwards, where the recording was. With the link
-- the lesson shows its class itself — the time in the reader's zone, the
-- Zoom button, then the recording — read from the event, not from prose.
--
-- Nullable: most events are about no lesson in particular, and every event
-- written before this column is one of them. ON DELETE SET NULL: a lesson
-- that goes takes the link with it, not the class. That the lesson is one of
-- the event's own course is checked by the API (api/v1/calendar.py,
-- `_chapter_of_course`) — a foreign key cannot say it without a composite
-- key on chapters.
--
-- The partial index serves "the classes of this lesson" and keeps the
-- SET NULL on a chapter's hard delete (a course purge) from scanning the
-- table.
--
-- Only adds a nullable column: safe to apply before the backend that writes
-- it, and must be applied before that backend is deployed.

alter table public.course_events
  add column if not exists chapter_id character varying;

alter table public.course_events
  drop constraint if exists course_events_chapter_id_fkey;
alter table public.course_events
  add constraint course_events_chapter_id_fkey
  foreign key (chapter_id) references public.chapters(id) on delete set null;

create index if not exists ix_course_events_chapter_id
  on public.course_events using btree (chapter_id) where (chapter_id is not null);
