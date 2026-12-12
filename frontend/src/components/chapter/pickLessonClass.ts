import { isOver } from "@/lib/eventTime"
import type { CourseEvent } from "@/types"

/**
 * The one class a lesson shows: the next one still ahead or on now, and
 * once they are all behind, the latest — whose card then offers its
 * recording. `events` is in date order, as the server sends it.
 */
export function pickLessonClass(events: readonly CourseEvent[], now: number): CourseEvent | null {
  return events.find((e) => !isOver(e, now)) ?? events[events.length - 1] ?? null
}
