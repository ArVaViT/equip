import { render, screen, waitFor } from "@testing-library/react"
import { I18nextProvider } from "react-i18next"
import { MemoryRouter } from "react-router-dom"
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

import i18n from "@/i18n/config"
import { calendarService } from "@/services/calendar"
import type { CourseEvent } from "@/types"
import { LessonClass } from "../LessonClass"
import { pickLessonClass } from "../pickLessonClass"

const NOW = Date.parse("2026-10-24T16:00:00Z")
const ZOOM = "https://zoom.us/j/123"

const cls = (id: string, date: string, over: Partial<CourseEvent> = {}): CourseEvent => ({
  id, course_id: "c1", title: `Лекция ${id}`, description: null, event_type: "live_session",
  event_date: date, meeting_url: ZOOM, recording_url: null, duration_minutes: 90,
  series_id: null, created_by: "t", created_at: "2026-10-01T00:00:00Z", chapter_id: "ch-1", ...over,
})

describe("pickLessonClass", () => {
  const past = cls("1", "2026-10-17T16:00:00Z", { recording_url: "https://youtu.be/x" })
  const onNow = cls("2", "2026-10-24T15:30:00Z")
  const next = cls("3", "2026-10-31T16:00:00Z")

  it("is the class on now, before one further ahead", () => {
    expect(pickLessonClass([past, onNow, next], NOW)?.id).toBe("2")
  })
  it("is the next class once the last one is over", () => {
    expect(pickLessonClass([past, next], NOW)?.id).toBe("3")
  })
  it("is the latest class once all are over — the one with the recording", () => {
    expect(pickLessonClass([cls("0", "2026-10-10T16:00:00Z"), past], NOW)?.id).toBe("1")
  })
  it("is never a deadline: the card is a class", () => {
    expect(pickLessonClass([cls("d", "2026-10-31T16:00:00Z", { event_type: "deadline" })], NOW)).toBeNull()
    expect(pickLessonClass([cls("d", "2026-10-25T16:00:00Z", { event_type: "deadline" }), next], NOW)?.id).toBe("3")
  })

  it("is nothing when no class names the lesson", () => {
    expect(pickLessonClass([], NOW)).toBeNull()
  })
})

function renderCard() {
  return render(
    <I18nextProvider i18n={i18n}>
      <MemoryRouter>
        <LessonClass courseId="c1" chapterId="ch-1" />
      </MemoryRouter>
    </I18nextProvider>,
  )
}

describe("LessonClass", () => {
  beforeEach(async () => {
    vi.useFakeTimers({ toFake: ["Date"] })
    vi.setSystemTime(NOW)
    await i18n.changeLanguage("ru")
  })
  afterEach(async () => {
    vi.useRealTimers()
    vi.restoreAllMocks()
    await i18n.changeLanguage("en")
  })

  it("asks for this lesson's classes and shows the one on now with a solid Join", async () => {
    const get = vi.spyOn(calendarService, "getCourseEvents").mockResolvedValue([cls("2", "2026-10-24T15:50:00Z")])
    renderCard()
    expect(await screen.findByText("Занятие")).toBeInTheDocument()
    expect(get).toHaveBeenCalledWith("c1")
    const join = screen.getByRole("link", { name: /Лекция 2/ })
    expect(join).toHaveAttribute("href", ZOOM)
  })

  it("shows only this lesson's class out of the course's list", async () => {
    vi.spyOn(calendarService, "getCourseEvents").mockResolvedValue([
      cls("9", "2026-10-24T15:50:00Z", { chapter_id: "ch-other" }),
      cls("8", "2026-10-24T15:55:00Z", { chapter_id: null }),
      cls("3", "2026-10-31T16:00:00Z"),
    ])
    renderCard()
    expect(await screen.findByText("Лекция 3")).toBeInTheDocument()
    expect(screen.queryByText("Лекция 9")).toBeNull()
    expect(screen.queryByText("Лекция 8")).toBeNull()
  })

  it("never offers «open the lesson» on the lesson itself", async () => {
    vi.spyOn(calendarService, "getCourseEvents").mockResolvedValue([cls("2", "2026-10-24T15:50:00Z")])
    renderCard()
    await screen.findByText("Занятие")
    expect(screen.getAllByRole("link").map((a) => a.getAttribute("href"))).not.toContain("/courses/c1/chapters/ch-1")
  })

  it("after the class, offers its recording and no Join", async () => {
    vi.spyOn(calendarService, "getCourseEvents").mockResolvedValue([
      cls("1", "2026-10-17T16:00:00Z", { recording_url: "https://youtu.be/x" }),
    ])
    renderCard()
    await screen.findByText("Занятие")
    const links = screen.getAllByRole("link").map((a) => a.getAttribute("href"))
    expect(links).toContain("https://youtu.be/x")
    expect(links).not.toContain(ZOOM)
  })

  it("renders nothing for a lesson no class names, or when the list cannot be read", async () => {
    const get = vi.spyOn(calendarService, "getCourseEvents").mockRejectedValue(new Error("down"))
    const { container } = renderCard()
    await waitFor(() => expect(get).toHaveBeenCalled())
    expect(container).toBeEmptyDOMElement()
  })
})
