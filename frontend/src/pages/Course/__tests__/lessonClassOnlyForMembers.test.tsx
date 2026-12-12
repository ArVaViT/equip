import type { ReactNode } from "react"
import { render, screen, waitFor } from "@testing-library/react"
import { I18nextProvider } from "react-i18next"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"

import i18n from "@/i18n/config"
import type { Chapter, ChapterBlock, Course, CourseEvent } from "@/types"

/**
 * The lesson's class card reads the course's events, which are for its
 * members: a reader previewing the lesson gets no card and sends no request
 * (it would be a 403 for them anyway).
 */

const getCourse = vi.fn<(id: string) => Promise<Course>>()
const getCourseEvents = vi.fn<(id: string) => Promise<CourseEvent[]>>()

vi.mock("@/services/courses", () => ({
  coursesService: {
    getCourse: (id: string) => getCourse(id),
    getMyChapterProgress: vi.fn().mockResolvedValue([]),
    getChapterBlocks: vi.fn().mockResolvedValue([
      { id: "b1", chapter_id: "l1", block_type: "text", order_index: 0, content: "<p>Tongues of fire.</p>" } as ChapterBlock,
    ]),
    getCourseCohorts: vi.fn().mockResolvedValue([]),
  },
}))
vi.mock("@/services/calendar", () => ({
  calendarService: { getCourseEvents: (id: string) => getCourseEvents(id) },
}))
vi.mock("@/services/progress", () => ({ progressService: { markRead: vi.fn() } }))
vi.mock("@/services/storage", () => ({ storageService: {} }))
vi.mock("@/services/notes", () => ({
  NOTE_MAX_LENGTH: 4000,
  notesService: { get: vi.fn().mockResolvedValue({ body: "" }) },
}))
vi.mock("@/context/useAuth", () => ({ useAuth: () => ({ user: { id: "u-1", role: "student" } }) }))
vi.mock("@/hooks/useUserTour", () => ({ useUserTour: () => {} }))
vi.mock("@/lib/recentlyViewed", () => ({ recordCourseView: () => {} }))
vi.mock("@/lib/toast", () => ({ toast: vi.fn() }))

const { default: ChapterView } = await import("../ChapterView")

const course = (preview: string | null): Course =>
  ({
    id: "c1",
    access_mode: "public",
    preview_chapter_id: preview,
    modules: [],
    chapters: [
      { id: "l1", title: "Pentecost", course_id: "c1", module_id: null, order_index: 0, chapter_type: "reading" } as Chapter,
    ],
  }) as unknown as Course

const liveClass: CourseEvent = {
  id: "e1", course_id: "c1", title: "Lecture one", description: null, event_type: "live_session",
  event_date: "2099-10-24T17:00:00Z", meeting_url: "https://zoom.us/j/1", recording_url: null, duration_minutes: 90,
  series_id: null, created_by: "t", created_at: "2026-10-01T00:00:00Z", chapter_id: "l1",
}

function Wrapper({ children }: { children: ReactNode }) {
  return <I18nextProvider i18n={i18n}>{children}</I18nextProvider>
}

function open() {
  render(
    <MemoryRouter initialEntries={["/courses/c1/chapters/l1"]}>
      <Routes>
        <Route path="/courses/:courseId/chapters/:chapterId" element={<ChapterView />} />
      </Routes>
    </MemoryRouter>,
    { wrapper: Wrapper },
  )
}

beforeEach(async () => {
  await i18n.changeLanguage("en")
  vi.clearAllMocks()
  getCourseEvents.mockResolvedValue([liveClass])
})

describe("the lesson's class card", () => {
  it("is shown to a member", async () => {
    getCourse.mockResolvedValue(course(null))
    open()
    expect(await screen.findByText("Live class")).toBeInTheDocument()
    expect(getCourseEvents).toHaveBeenCalledWith("c1")
  })

  it("is not shown, nor asked for, while the lesson is a preview", async () => {
    getCourse.mockResolvedValue(course("l1"))
    open()
    await screen.findByText("Tongues of fire.")
    await waitFor(() => expect(getCourse).toHaveBeenCalled())
    expect(screen.queryByText("Live class")).toBeNull()
    expect(getCourseEvents).not.toHaveBeenCalled()
  })
})
