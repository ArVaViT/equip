/**
 * What a reading lesson downloads before the student sees text.
 *
 * Datadog RUM, 2026-12-06: a student in Ghana on Android 10 over 3G waited
 * 10.4 s for the first paint of a lesson. On such a connection every chunk
 * the lesson does not need is time spent on the way to the text, so two
 * things that used to load on every lesson are kept off it:
 *
 * - the first-run gate's screens and the animation library behind them
 *   (~45 kB gzip): the gate mounts on every page and almost always has
 *   nothing to show, so only its decision logic loads with it;
 * - the assignment form, parsed on every lesson, most of which have none.
 *
 * Read from the sources rather than rendered, as `chapterRoutes.test.ts`
 * does: what is in question is which import the bundler sees.
 */
import { readFileSync } from "node:fs"
import { join } from "node:path"
import { describe, expect, it } from "vitest"

const FIRST_RUN = readFileSync(join(__dirname, "..", "components", "firstRun", "FirstRunFlow.tsx"), "utf8")
const CHAPTER_VIEW = readFileSync(join(__dirname, "..", "pages", "Course", "ChapterView.tsx"), "utf8")

describe("a lesson's first load", () => {
  it("loads the first-run screens and the animation library only when a step is shown", () => {
    expect(FIRST_RUN).not.toMatch(/from\s+["']motion/)
    expect(FIRST_RUN).not.toMatch(/^import[^\n]*["']\.\/(FirstRunScreens|EnrollSplash|PrivacyPolicyStep|NameStep|CoursePickerStep)["']/m)
    expect(FIRST_RUN).toContain('lazyRoute(() => import("./FirstRunScreens"))')
  })

  it("loads the assignment panel only when the lesson has an assignment", () => {
    expect(CHAPTER_VIEW).not.toMatch(/^import\s+AssignmentPanel\b/m)
    expect(CHAPTER_VIEW).toContain('lazy(() => import("@/components/assignment/AssignmentPanel"))')
  })
})
