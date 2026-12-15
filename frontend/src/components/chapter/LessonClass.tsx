import { useEffect, useState } from "react"
import { useTranslation } from "react-i18next"
import { Video } from "lucide-react"

import { EventCard } from "@/components/calendar/EventCard"
import { useNow } from "@/hooks/useNow"
import { formatDateLong } from "@/i18n/format"
import { calendarService } from "@/services/calendar"
import type { CalendarEvent, CourseEvent } from "@/types"
import { pickLessonClass } from "./pickLessonClass"

/** The calendar's card reads a calendar entry; a course event is one. */
function asCalendarEvent(event: CourseEvent): CalendarEvent {
  return {
    ...event,
    description: event.description ?? null,
    // Inside the course already: no link back to it on the card — and none
    // to this very lesson («Открыть урок» on a deadline), which is open.
    course_title: null,
    chapter_id: null,
    source: "course_event",
  }
}

/**
 * The class a lesson is about, on the lesson itself.
 *
 * Courses taught as «модуль = лекция в Zoom» kept the next session's date
 * and, afterwards, the recording's address in the lesson's text, retyped by
 * the teacher each week — and a date typed into prose is in the teacher's
 * zone, not the student's. The lesson now reads them off the event the
 * teacher linked to it: the time in the reader's zone, «Войти в Zoom»
 * (quiet until the class is about to start, solid while it is on), then the
 * recording. The card is the calendar's own, so the three places a class
 * shows up — calendar, course page, lesson — follow one clock.
 *
 * Nothing at all when no class names this lesson, which is most lessons,
 * and nothing when the list cannot be read: the course page and the
 * calendar still carry the class, as they do when their own read fails.
 */
export function LessonClass({ courseId, chapterId }: { courseId: string; chapterId: string }) {
  const { t } = useTranslation()
  const now = useNow()
  const [events, setEvents] = useState<CourseEvent[]>([])

  useEffect(() => {
    let cancelled = false
    setEvents([])
    // The course's whole list, filtered here: it is the list the course page
    // already holds in the cache, so stepping through lessons asks for it
    // once, not once a lesson. (The server can filter too —
    // ``?chapter_id=`` — for a client without the list.)
    calendarService
      .getCourseEvents(courseId)
      .then((list) => {
        if (!cancelled) setEvents(list.filter((e) => e.chapter_id === chapterId))
      })
      .catch(() => {
        if (!cancelled) setEvents([])
      })
    return () => {
      cancelled = true
    }
  }, [courseId, chapterId])

  const event = pickLessonClass(events, now)
  if (!event) return null

  return (
    <section aria-labelledby="lesson-class-heading" className="mb-8" data-testid="lesson-class">
      <h2
        id="lesson-class-heading"
        className="mb-2 flex items-center gap-2 font-serif text-sm font-semibold tracking-tight text-ink-muted"
      >
        <Video className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden />
        {t("chapter.liveClass.heading")}
      </h2>
      <EventCard
        event={asCalendarEvent(event)}
        now={now}
        // The day too: a lesson is read in any week, and «20:00» alone does
        // not say which Saturday.
        showDate={formatDateLong(event.event_date, { year: undefined, weekday: "short", month: "short", day: "numeric" })}
      />
    </section>
  )
}
