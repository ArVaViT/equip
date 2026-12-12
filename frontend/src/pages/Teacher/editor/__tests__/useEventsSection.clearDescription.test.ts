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
import { useEventsSection } from "../useEventsSection"

const described: CourseEvent = {
  id: "a", course_id: "c1", title: "Урок", description: "Читаем Римлянам 1–8", event_type: "live_session",
  event_date: "2026-12-20T18:00:00Z", meeting_url: null, recording_url: null, duration_minutes: 60,
  series_id: null, created_by: "t", created_at: "2026-10-01T00:00:00Z",
}

describe("useEventsSection — taking a description away", () => {
  const confirm = vi.fn(async () => true)
  beforeEach(() => vi.restoreAllMocks())

  it("an emptied description is sent as null, so the server removes it", async () => {
    // Sent as `undefined` it fell out of the JSON body: the server saw no
    // key, left the text in place, and students kept reading it.
    vi.spyOn(coursesService, "getCourseEventsForEdit").mockResolvedValue([described])
    const update = vi
      .spyOn(coursesService, "updateCourseEvent")
      .mockResolvedValue({ ...described, description: null })
    const { result } = renderHook(() => useEventsSection("c1", confirm))
    await waitFor(() => expect(result.current.events).toHaveLength(1))
    act(() => result.current.startEdit(described))
    act(() => result.current.setForm({ ...result.current.form, description: "   " }))
    await act(() => result.current.save())
    const payload = update.mock.calls[0]?.[2]
    expect(payload).toHaveProperty("description", null)
    expect(JSON.parse(JSON.stringify(payload))).toHaveProperty("description", null)
  })
})
