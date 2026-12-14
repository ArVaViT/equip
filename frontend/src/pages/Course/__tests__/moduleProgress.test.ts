import { describe, expect, it } from "vitest"
import {
  isChapterComplete,
  isChapterLocked,
  isChapterRead,
  isModuleLocked,
} from "../moduleProgress"

const CH = { id: "ch-2", is_locked: true }
const PREV = { id: "ch-1" }

describe("isChapterComplete", () => {
  it("marks a chapter the student finished", () => {
    expect(isChapterComplete(new Set(["ch-2"]), CH, true)).toBe(true)
  })

  it("claims nothing when progress could not be loaded", () => {
    // Not the same as "finished nothing". A student who completed this module
    // used to meet a page of empty circles because a request timed out.
    expect(isChapterComplete(null, CH, true)).toBe(false)
  })
})

describe("isChapterLocked", () => {
  it("locks a gated chapter whose predecessor is unfinished", () => {
    expect(isChapterLocked(new Set(), CH, PREV)).toBe(true)
  })

  it("opens it once the predecessor is done", () => {
    expect(isChapterLocked(new Set(["ch-1"]), CH, PREV)).toBe(false)
  })

  it("fails OPEN when progress is unknown", () => {
    // The bug: `!completed.has(prev)` on an empty fallback set is `true`, so a
    // failed request walled a student out of chapters they had earned. The
    // server is the real gate; a client guess that denies somebody their own
    // progress is the worse of the two ways to be wrong.
    expect(isChapterLocked(null, CH, PREV)).toBe(false)
  })

  it("opens after a reading once it is marked read", () => {
    // 2026-12-13: a lock after a reading never opened. Lessons 2-4 of a live
    // course stood shut for two months to students who had finished lesson 1.
    expect(isChapterLocked(new Set(), CH, PREV)).toBe(true)
    expect(isChapterLocked(new Set(["ch-1"]), CH, PREV)).toBe(false)
  })

  it("keeps a locked first lesson shut: nothing before it to finish", () => {
    expect(isChapterLocked(new Set(["ch-1"]), CH, null)).toBe(true)
    expect(isChapterLocked(null, CH, null)).toBe(true)
  })

  it("never locks a chapter that is not gated", () => {
    expect(isChapterLocked(new Set(), { id: "ch-2" }, PREV)).toBe(false)
  })
})

describe("isModuleLocked — it gates more than a chapter", () => {
  it("locks the next module while the previous one is unfinished", () => {
    expect(isModuleLocked(new Set(["a"]), ["a", "b"])).toBe(true)
  })

  it("opens it once the previous module is done", () => {
    expect(isModuleLocked(new Set(["a", "b"]), ["a", "b"])).toBe(false)
  })

  it("never locks behind a module with nothing gradable in it", () => {
    expect(isModuleLocked(new Set(), [])).toBe(false)
  })

  it("fails OPEN when progress is unknown", () => {
    // The worst of the three sites: a failed request walled a student out of
    // everything after the module they had actually completed.
    expect(isModuleLocked(null, ["a", "b"])).toBe(false)
  })
})

describe("isChapterRead", () => {
  const LESSON = { id: "ch-1" }

  it("marks a lesson the student said they had read", () => {
    // The read control shipped without this: the server stored the fact, the
    // API returned it, and every list dropped it — so the button looked dead.
    expect(isChapterRead(new Set(["ch-1"]), LESSON, false)).toBe(true)
  })

  it("never claims it for an assessment", () => {
    // Passing a quiz and reading a page are different facts, and the progress
    // percentage rests on the difference.
    expect(isChapterRead(new Set(["ch-1"]), LESSON, true)).toBe(false)
  })

  it("claims nothing when progress is unknown", () => {
    expect(isChapterRead(null, LESSON, false)).toBe(false)
  })
})
