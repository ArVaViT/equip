import React from "react"
import { act, render, renderHook, screen, waitFor } from "@testing-library/react"
import { I18nextProvider } from "react-i18next"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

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

import i18n from "@/i18n/config"
import { coursesService } from "@/services/courses"
import type { CourseEvent } from "@/types"
import { EventsModal } from "../EventsModal"
import { EMPTY_EVENT_FORM, type EventFormState } from "../types"
import { useEventsSection } from "../useEventsSection"

/** A class can name the lesson it is about («модуль = лекция»). */

const CHAPTERS = [
  { id: "ch-1", title: "Деяния 1" },
  { id: "ch-2", title: "Деяния 2" },
]

const event = (over: Partial<CourseEvent> = {}): CourseEvent => ({
  id: "e1", course_id: "c1", title: "Лекция", description: null, event_type: "live_session",
  event_date: "2099-10-24T17:00:00Z", meeting_url: null, recording_url: null, duration_minutes: 90,
  series_id: null, created_by: "t", created_at: "2026-10-01T00:00:00Z", chapter_id: null, ...over,
})

function Wrapper({ children }: { children: React.ReactNode }) {
  return <I18nextProvider i18n={i18n}>{children}</I18nextProvider>
}

function renderModal(form: Partial<EventFormState>, opts: { chapters?: typeof CHAPTERS; events?: CourseEvent[] } = {}) {
  render(
    <EventsModal
      open
      onClose={vi.fn()}
      events={opts.events ?? []}
      form={{ ...EMPTY_EVENT_FORM, title: "Лекция", event_date: "2099-10-24T20:00", ...form }}
      onFormChange={vi.fn()}
      editingId={null}
      saving={false}
      onSave={vi.fn()}
      onCancelEdit={vi.fn()}
      onEdit={vi.fn()}
      onDelete={vi.fn()}
      chapters={opts.chapters}
    />,
    { wrapper: Wrapper },
  )
}

describe("EventsModal — the lesson picker", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("ru")
  })
  afterEach(async () => {
    await i18n.changeLanguage("en")
  })

  it("is offered when the course's lessons are at hand, and shows the one picked", () => {
    renderModal({ event_type: "live_session", chapter_id: "ch-2" }, { chapters: CHAPTERS })
    expect(screen.getByLabelText("Урок курса")).toHaveTextContent("2. Деяния 2")
  })

  it("is not offered where the lessons are not at hand (the calendar's dialog)", () => {
    renderModal({ event_type: "live_session" })
    expect(screen.queryByLabelText("Урок курса")).toBeNull()
  })

  it("is not offered on a new series: each class is its own lecture", () => {
    renderModal({ event_type: "live_session", repeat_every: "1" }, { chapters: CHAPTERS })
    expect(screen.queryByLabelText("Урок курса")).toBeNull()
  })

  it("is not offered on a deadline: a due date is not a class", () => {
    renderModal({ event_type: "deadline" }, { chapters: CHAPTERS })
    expect(screen.queryByLabelText("Урок курса")).toBeNull()
  })

  it("names a lesson that is no longer in the course rather than showing «none»", () => {
    renderModal({ event_type: "live_session", chapter_id: "ch-gone" }, { chapters: CHAPTERS })
    expect(screen.getByLabelText("Урок курса")).toHaveTextContent("Урок удалён")
  })

  it("shows the linked lesson on the event's row", () => {
    renderModal({}, { chapters: CHAPTERS, events: [event({ chapter_id: "ch-1" })] })
    expect(screen.getByText("1. Деяния 1")).toBeInTheDocument()
  })
})

describe("useEventsSection — the lesson on the way to the server", () => {
  const confirm = vi.fn(async () => true)
  beforeEach(() => {
    vi.restoreAllMocks()
    vi.spyOn(coursesService, "getCourseEventsForEdit").mockResolvedValue([event({ chapter_id: "ch-1" })])
  })

  it("an edit carries the link back unchanged — the calendar's dialog has no picker", async () => {
    const update = vi.spyOn(coursesService, "updateCourseEvent").mockResolvedValue(event({ chapter_id: "ch-1" }))
    const { result } = renderHook(() => useEventsSection("c1", confirm))
    await waitFor(() => expect(result.current.events).toHaveLength(1))
    act(() => result.current.startEdit(result.current.events[0]!))
    expect(result.current.form.chapter_id).toBe("ch-1")
    act(() => result.current.setForm({ ...result.current.form, title: "Лекция 1" }))
    await act(() => result.current.save())
    expect(update.mock.calls[0]![2]).toMatchObject({ chapter_id: "ch-1" })
  })

  it("«none» is sent as null, which takes the class off its lesson", async () => {
    const update = vi.spyOn(coursesService, "updateCourseEvent").mockResolvedValue(event())
    const { result } = renderHook(() => useEventsSection("c1", confirm))
    await waitFor(() => expect(result.current.events).toHaveLength(1))
    act(() => result.current.startEdit(result.current.events[0]!))
    act(() => result.current.setForm({ ...result.current.form, chapter_id: "" }))
    await act(() => result.current.save())
    expect(update.mock.calls[0]![2]).toMatchObject({ chapter_id: null })
  })

  it("a new series names no lesson, whatever the hidden picker last held", async () => {
    const create = vi.spyOn(coursesService, "createCourseEvent").mockResolvedValue(event())
    vi.spyOn(coursesService, "getCourseEventsForEdit").mockResolvedValue([])
    const { result } = renderHook(() => useEventsSection("c1", confirm))
    act(() =>
      result.current.setForm({
        ...EMPTY_EVENT_FORM, title: "Лекция", event_type: "live_session", event_date: "2099-10-24T20:00",
        repeat_every: "1", repeat_count: "4", chapter_id: "ch-2",
      }),
    )
    await act(() => result.current.save())
    expect(create.mock.calls[0]![1]).toMatchObject({ chapter_id: null })
  })

  it("a deadline names no lesson, whatever the hidden picker last held", async () => {
    const create = vi.spyOn(coursesService, "createCourseEvent").mockResolvedValue(event())
    vi.spyOn(coursesService, "getCourseEventsForEdit").mockResolvedValue([])
    const { result } = renderHook(() => useEventsSection("c1", confirm))
    act(() =>
      result.current.setForm({
        ...EMPTY_EVENT_FORM, title: "Сдать эссе", event_type: "deadline", event_date: "2099-10-24T20:00", chapter_id: "ch-2",
      }),
    )
    await act(() => result.current.save())
    expect(create.mock.calls[0]![1]).toMatchObject({ chapter_id: null })
  })

  it("a single new class takes the lesson picked", async () => {
    const create = vi.spyOn(coursesService, "createCourseEvent").mockResolvedValue(event())
    vi.spyOn(coursesService, "getCourseEventsForEdit").mockResolvedValue([])
    const { result } = renderHook(() => useEventsSection("c1", confirm))
    act(() =>
      result.current.setForm({
        ...EMPTY_EVENT_FORM, title: "Лекция", event_type: "live_session", event_date: "2099-10-24T20:00", chapter_id: "ch-2",
      }),
    )
    await act(() => result.current.save())
    expect(create.mock.calls[0]![1]).toMatchObject({ chapter_id: "ch-2" })
  })
})
