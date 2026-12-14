import type { ReactNode } from "react"
import { cleanup, render, screen, waitFor, within } from "@testing-library/react"
import { I18nextProvider } from "react-i18next"
import { MemoryRouter } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import i18n from "@/i18n/config"
import { readCourseStructure } from "@/lib/courseStructure"
import { coursesService } from "@/services/courses"
import { CourseOutline } from "../CourseOutline"
import type { Chapter, Course, Module } from "@/types"

/**
 * The course page's outline, for the course that started this: four lessons
 * and no modules.
 *
 * The screen this replaces could only draw modules. A course whose lessons sit
 * in no module rendered «Модули (0)» over «преподаватель не опубликовал
 * модулей» — the page telling a student their four lessons do not exist, and
 * telling their teacher to invent a container to hold them. That is what the
 * first live teacher did.
 */

function Wrapper({ children }: { children: ReactNode }) {
  return (
    <I18nextProvider i18n={i18n}>
      <MemoryRouter>{children}</MemoryRouter>
    </I18nextProvider>
  )
}

const chapter = (over: Partial<Chapter>): Chapter =>
  ({
    course_id: "c1",
    module_id: null,
    order_index: 0,
    chapter_type: "reading",
    requires_completion: false,
    is_locked: false,
    ...over,
  }) as Chapter

const module_ = (over: Partial<Module>): Module =>
  ({
    course_id: "c1",
    description: null,
    order_index: 0,
    due_date: null,
    chapters: [],
    ...over,
  }) as Module

function course(over: Partial<Course>): Course {
  return { id: "c1", modules: [], chapters: [], ...over } as unknown as Course
}

function show(c: Course, completed: Set<string> | null = new Set()) {
  return render(
    <CourseOutline
      courseId="c1"
      structure={readCourseStructure(c)}
      completedChapterIds={completed}
    />,
    { wrapper: Wrapper },
  )
}

/** Four lessons written straight into the course. */
const FOUR_LESSONS = course({
  chapters: [
    chapter({ id: "l1", title: "Pentecost", order_index: 0 }),
    chapter({ id: "l2", title: "The first sermon", order_index: 1 }),
    chapter({ id: "l3", title: "Quiz on Acts 2", order_index: 2, chapter_type: "quiz" }),
    chapter({ id: "l4", title: "Breaking bread", order_index: 3, is_locked: true }),
  ],
})

/** The course as it had to be built before: everything inside a module. */
const TWO_MODULES = course({
  modules: [
    module_({
      id: "m1",
      title: "Beginnings",
      order_index: 0,
      chapters: [
        chapter({ id: "a1", module_id: "m1", title: "Pentecost", order_index: 0 }),
        chapter({
          id: "a2",
          module_id: "m1",
          title: "Quiz on Acts 2",
          order_index: 1,
          chapter_type: "quiz",
        }),
      ],
    }),
    module_({
      id: "m2",
      title: "The road out",
      order_index: 1,
      chapters: [chapter({ id: "b1", module_id: "m2", title: "Antioch", order_index: 0 })],
    }),
  ],
})

beforeEach(async () => {
  await i18n.changeLanguage("en")
})

describe("a course of lessons and no modules", () => {
  it("is its lessons, and never mentions a module", () => {
    const { container } = show(FOUR_LESSONS)

    expect(screen.getByRole("heading", { name: /Lessons\s*\(4\)/ })).toBeInTheDocument()
    for (const title of ["Pentecost", "The first sermon", "Quiz on Acts 2", "Breaking bread"]) {
      expect(screen.getByText(title)).toBeInTheDocument()
    }
    // The word the course does not use appears nowhere on it.
    expect(container.textContent ?? "").not.toMatch(/module/i)
  })

  it("links each lesson by its course, which is the address it always has", () => {
    show(FOUR_LESSONS)
    expect(screen.getByRole("link", { name: /Pentecost/ })).toHaveAttribute(
      "href",
      "/courses/c1/chapters/l1",
    )
  })

  it("says the course has no lessons yet, not that it has no modules", () => {
    const { container } = show(course({}))
    expect(screen.getByText("No lessons yet")).toBeInTheDocument()
    expect(container.textContent ?? "").not.toMatch(/module/i)
  })
})

describe("what stands between a student and the next lesson", () => {
  it("locks a gated lesson while the assessment before it is unfinished", () => {
    // `l4` is gated and `l3` is a quiz: until the quiz is passed, `l4` is
    // shut. This rule existed only inside a module before — a lesson in no
    // module had no previous lesson under any rule, so nothing was ever
    // locked and `is_locked` meant nothing.
    show(FOUR_LESSONS)

    expect(screen.getByText("Locked")).toBeInTheDocument()
    expect(screen.queryByRole("link", { name: /Breaking bread/ })).not.toBeInTheDocument()
    expect(screen.getByText(/Finish the previous lesson/)).toBeInTheDocument()
  })

  it("opens it once that assessment is done", () => {
    show(FOUR_LESSONS, new Set(["l3"]))

    expect(screen.queryByText("Locked")).not.toBeInTheDocument()
    expect(screen.getByRole("link", { name: /Breaking bread/ })).toHaveAttribute(
      "href",
      "/courses/c1/chapters/l4",
    )
  })

  it("opens it when the progress request failed, rather than walling somebody out on a guess", () => {
    // `null` is "we could not find out", and it must not read as "you have
    // finished nothing". The server is the real gate; being wrong in this
    // direction costs a student nothing they earned.
    show(FOUR_LESSONS, null)
    expect(screen.queryByText("Locked")).not.toBeInTheDocument()
  })

  it("opens a locked lesson once the reading before it is marked read", () => {
    // Dmytro's preaching course, 2026-12-13: lesson 1 a reading, lessons 2-4
    // locked behind it. From 2026-09-12 a lock after a reading never opened —
    // it dated from before a reading could be marked read — so students who
    // had finished lesson 1 could not reach lesson 2 or its assignment for
    // two months. The teacher's toggle promised "open only after the
    // previous lesson"; that is what it does now.
    const preaching = course({
      chapters: [
        chapter({ id: "w1", title: "The topical sermon", order_index: 0 }),
        chapter({ id: "w2", title: "The textual sermon", order_index: 1, is_locked: true }),
        chapter({ id: "w3", title: "The expository sermon", order_index: 2, is_locked: true }),
        chapter({ id: "w4", title: "The art of delivery", order_index: 3, is_locked: true }),
      ],
    })

    show(preaching, new Set<string>())
    expect(screen.getAllByText("Locked")).toHaveLength(3)
    expect(screen.getAllByText(/Finish the previous lesson/)).toHaveLength(1)
    expect(screen.queryByText(/has not opened this lesson yet/)).not.toBeInTheDocument()
    cleanup()

    show(preaching, new Set(["w1"]))
    expect(screen.getByRole("link", { name: /The textual sermon/ })).toBeInTheDocument()
    expect(screen.getAllByText("Locked")).toHaveLength(2)
  })

  it("fails open after a reading when we could not find out what the reader finished", () => {
    // The same rule as after an assessment: the server is the real gate, and
    // a client guess must not wall a reader out of what they earned.
    show(
      course({
        chapters: [
          chapter({ id: "w1", title: "The topical sermon", order_index: 0 }),
          chapter({ id: "w2", title: "The textual sermon", order_index: 1, is_locked: true }),
        ],
      }),
      null,
    )

    expect(screen.queryByText("Locked")).not.toBeInTheDocument()
  })

  it("locks the very first lesson when it is the one the teacher shut", () => {
    show(
      course({
        chapters: [chapter({ id: "w1", title: "Not ready", order_index: 0, is_locked: true })],
      }),
      new Set<string>(),
    )

    expect(screen.getByText("Locked")).toBeInTheDocument()
  })

  it("explains the rule once, next to the first door it applies to", () => {
    show(
      course({
        chapters: [
          chapter({ id: "q1", title: "Quiz one", order_index: 0, chapter_type: "quiz" }),
          chapter({ id: "g1", title: "Gated one", order_index: 1, is_locked: true }),
          chapter({ id: "q2", title: "Quiz two", order_index: 2, chapter_type: "quiz" }),
          chapter({ id: "g2", title: "Gated two", order_index: 3, is_locked: true }),
        ],
      }),
    )

    expect(screen.getAllByText("Locked")).toHaveLength(2)
    expect(screen.getAllByText(/Finish the previous lesson/)).toHaveLength(1)
  })
})

describe("a course that does group its lessons", () => {
  it("still reads as its modules", () => {
    show(TWO_MODULES)

    expect(screen.getByRole("heading", { name: /Modules\s*\(2\)/ })).toBeInTheDocument()
    expect(screen.getByText("Beginnings")).toBeInTheDocument()
    expect(screen.getByText("The road out")).toBeInTheDocument()
    // The lessons stay behind their module's own page, as they were.
    expect(screen.queryByText("Pentecost")).not.toBeInTheDocument()
    const way = screen.getByRole("link", { name: "Beginnings" })
    expect(way).toHaveAttribute("href", "/courses/c1/modules/m1")
    // Stretched over the card: the title, the description and the lesson
    // count were what students tapped, and only «Open» used to answer.
    expect(way.className).toMatch(/(?<![\w-])after:absolute(?![\w-])/)
    expect(way.className).toMatch(/(?<![\w-])after:inset-0(?![\w-])/)
    // «Open» is drawn, not a second link to the same place.
    expect(screen.queryByRole("link", { name: /Open/ })).not.toBeInTheDocument()
  })

  it("still locks a module behind the one before it", () => {
    show(TWO_MODULES)

    expect(screen.getByText("Locked")).toBeInTheDocument()
    expect(screen.getByText(/Complete all assessments in the previous module/)).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Beginnings" })).toHaveAttribute("href", "/courses/c1/modules/m1")
    expect(screen.queryByRole("link", { name: "The road out" })).not.toBeInTheDocument()
  })

  it("unlocks it once that module's assessments are done", () => {
    show(TWO_MODULES, new Set(["a2"]))
    expect(screen.queryByText("Locked")).not.toBeInTheDocument()
  })

  it("counts a module's assessments, not its lessons, on the row", () => {
    show(TWO_MODULES, new Set(["a2"]))
    const beginnings = screen.getByText("Beginnings").closest("div")!
    expect(within(beginnings).getByText("1/1")).toBeInTheDocument()
  })
})

describe("a course that does both", () => {
  it("shows the modules and then the lessons no module holds", () => {
    const mixed = course({
      modules: [TWO_MODULES.modules![0]!],
      chapters: [chapter({ id: "loose", title: "A closing word", order_index: 0 })],
    })
    const { container } = show(mixed)

    // Counted in lessons, because that is the only unit the two halves share.
    expect(screen.getByRole("heading", { name: /Contents\s*\(3\)/ })).toBeInTheDocument()
    expect(screen.getByText("Beginnings")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: /A closing word/ })).toHaveAttribute(
      "href",
      "/courses/c1/chapters/loose",
    )
    // The loose lesson is third in the course, and its row says so rather
    // than restarting the count.
    expect(container.textContent).toMatch(/3A closing word/)
  })
})

describe("how long each part takes to read", () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it("puts the minutes on each lesson and the sum on each module", async () => {
    vi.spyOn(coursesService, "getReadingTime").mockResolvedValue({
      chapters: { a1: 12, a2: 0, b1: 7 },
      total_minutes: 19,
    })
    show(TWO_MODULES)
    const beginnings = (await screen.findByText("Beginnings")).closest("div")!
    expect(within(beginnings).getByText("12 min")).toBeInTheDocument()
    expect(screen.getByText("7 min")).toBeInTheDocument()
  })

  it("shows no time on a lesson with nothing to read, or when the numbers fail", async () => {
    const failing = vi.spyOn(coursesService, "getReadingTime").mockRejectedValue(new Error("offline"))
    const { container } = show(FOUR_LESSONS)
    await waitFor(() => expect(failing).toHaveBeenCalled())
    // Let the rejection settle before looking.
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(screen.getByText("Pentecost")).toBeInTheDocument()
    expect(container.textContent).not.toMatch(/\d min/)
  })
})

describe("a lesson the teacher put between two modules", () => {
  // One order for everybody (2026-10-16): the student reads the sequence the
  // teacher arranged, not modules first and loose lessons at the tail.
  const BETWEEN = course({
    modules: [
      module_({
        id: "m1",
        title: "Beginnings",
        order_index: 0,
        chapters: [chapter({ id: "a1", module_id: "m1", title: "Pentecost", order_index: 1 })],
      }),
      module_({
        id: "m2",
        title: "The road out",
        order_index: 3,
        chapters: [chapter({ id: "b1", module_id: "m2", title: "Antioch", order_index: 4 })],
      }),
    ],
    chapters: [chapter({ id: "q", title: "Midterm quiz", order_index: 2, chapter_type: "quiz" })],
  })

  it("is shown between them", () => {
    show(BETWEEN)

    const first = screen.getByText("Beginnings")
    const loose = screen.getByText("Midterm quiz")
    const second = screen.getByText("The road out")
    expect(first.compareDocumentPosition(loose) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(loose.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it("holds back the module after it until it is done", () => {
    const { unmount } = show(BETWEEN, new Set())
    expect(screen.getByText(i18n.t("courseDetail.moduleLocked"))).toBeInTheDocument()
    unmount()

    show(BETWEEN, new Set(["q"]))
    expect(screen.queryByText(i18n.t("courseDetail.moduleLocked"))).not.toBeInTheDocument()
  })
})
