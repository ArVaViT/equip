/**
 * What a reading lesson downloads before the student sees text.
 *
 * Datadog RUM, 2026-12-06: a student in Ghana on Android 10 over 3G waited
 * 10.4 s for the first paint of a lesson. On such a connection every chunk
 * the lesson does not need is time spent on the way to the text, so two
 * things that used to load on every lesson are kept off it:
 *
 * - the first-run gate, whose chunk brings the animation library (~45 kB
 *   gzip), mounted for a guest it renders nothing for;
 * - the assignment form, parsed on every lesson, most of which have none.
 *
 * Read from the sources rather than rendered, as `chapterRoutes.test.ts`
 * does: what is in question is which import the bundler sees.
 */
import { readFileSync } from "node:fs"
import { join } from "node:path"
import { describe, expect, it } from "vitest"

const APP = readFileSync(join(__dirname, "..", "App.tsx"), "utf8")
const CHAPTER_VIEW = readFileSync(join(__dirname, "..", "pages", "Course", "ChapterView.tsx"), "utf8")

describe("a lesson's first load", () => {
  it("mounts the first-run gate only for a signed-in reader", () => {
    const mounts = APP.match(/<FirstRunFlow\s*\/>/g) ?? []
    expect(mounts).toHaveLength(1)
    expect(APP).toMatch(/\{user && \(\s*<Suspense fallback=\{null\}>\s*<FirstRunFlow \/>/)
  })

  it("loads the assignment panel only when the lesson has an assignment", () => {
    expect(CHAPTER_VIEW).not.toMatch(/^import\s+AssignmentPanel\b/m)
    expect(CHAPTER_VIEW).toContain('lazy(() => import("@/components/assignment/AssignmentPanel"))')
  })
})
