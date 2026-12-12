import { isOver } from "@/lib/eventTime"
import type { CourseEvent } from "@/types"

/**
 * The one class a lesson shows: the next one still ahead or on now, and
 * once they are all behind, the latest — whose card then offers its
 * recording. `events` is in date order, as the server sends it.
 *
 * A class, not a deadline: the card is headed «Занятие», and a due date
 * linked to a lesson is the calendar's business (the form offers the lesson
 * only for kinds that take time).
 */
export function pickLessonClass(events: readonly CourseEvent[], now: number): CourseEvent | null {
  const classes = events.filter((e) => e.event_type !== "deadline")
  return classes.find((e) => !isOver(e, now)) ?? classes[classes.length - 1] ?? null
}
