import { act, renderHook, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

vi.mock("@/lib/supabase", () => ({
  supabase: {
    auth: {
      getSession: vi.fn().mockResolvedValue({ data: { session: null } }),
      refreshSession: vi.fn(),
      signOut: vi.fn(),
      onAuthStateChange: vi.fn().mockReturnValue({ data: { subscription: { unsubscribe: vi.fn() } } }),
    },
  },
}))
vi.mock("@/lib/toast", () => ({ toast: vi.fn() }))

import { coursesService } from "@/services/courses"
import type { CourseEvent } from "@/types"
import type { EventFormState } from "../types"
import { useEventsSection } from "../useEventsSection"

const lesson = (description: string | null): CourseEvent => ({
  id: "a", course_id: "c1", title: "Урок", description, event_type: "live_session",
  event_date: "2026-12-20T18:00:00Z", meeting_url: null, recording_url: null, duration_minutes: 60,
  series_id: "s1", created_by: "t", created_at: "2026-10-01T00:00:00Z",
})

async function save(event: CourseEvent, edit: (form: EventFormState) => EventFormState) {
  vi.spyOn(coursesService, "getCourseEventsForEdit").mockResolvedValue([event])
  const update = vi.spyOn(coursesService, "updateCourseEvent").mockResolvedValue(event)
  const { result } = renderHook(() => useEventsSection("c1", vi.fn(async () => true)))
  await waitFor(() => expect(result.current.events).toHaveLength(1))
  act(() => result.current.startEdit(event))
  act(() => result.current.setForm(edit({ ...result.current.form })))
  await act(() => result.current.save())
  expect(result.current.pendingScope).toEqual({ action: "save", eventId: event.id })
  await act(async () => result.current.chooseScope("all"))
  await waitFor(() => expect(update).toHaveBeenCalled())
  expect(update.mock.calls[0]?.[3]).toBe("all")
  return JSON.parse(JSON.stringify(update.mock.calls[0]?.[2])) as Record<string, unknown>
}

describe("useEventsSection — the description in an edit", () => {
  beforeEach(() => vi.restoreAllMocks())

  it("an emptied description is sent as null, so the server removes it", async () => {
    // Sent as `undefined` it fell out of the JSON body: the server saw no
    // key, left the text in place, and students kept reading it.
    const payload = await save(lesson("Читаем Римлянам 1–8"), (form) => ({ ...form, description: "   " }))
    expect(payload).toHaveProperty("description", null)
  })

  it("a class moved without touching its description does not send one", async () => {
    // Opened without a description and moved for the whole series, a
    // `description: null` would take every other class's description away.
    const payload = await save(lesson(null), (form) => ({ ...form, event_date: "2026-12-20T15:00" }))
    expect(payload).not.toHaveProperty("description")
  })

  it("nor does a described class whose description was left as it was", async () => {
    const payload = await save(lesson("Читаем Римлянам 1–8"), (form) => ({ ...form, title: "Урок 2" }))
    expect(payload).not.toHaveProperty("description")
  })
})
