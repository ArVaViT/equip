import { describe, expect, it } from "vitest"
import type { Assignment } from "@/types"
import { assignmentToFormState } from "../types"
import { assignmentUpdatePayload } from "../updatePayload"

const saved = (description: string | null) =>
  ({
    id: "a1",
    chapter_id: "ch1",
    title: "Эссе",
    description,
    max_score: 100,
    due_date: null,
  }) as unknown as Assignment

describe("assignmentUpdatePayload — the description in an edit", () => {
  it("an emptied description is sent as null, so the server removes it", () => {
    const a = saved("Прочитайте Римлянам 1–8")
    const payload = assignmentUpdatePayload({ ...assignmentToFormState(a), description: "  " }, a)
    expect(JSON.parse(JSON.stringify(payload))).toHaveProperty("description", null)
  })

  it("a changed description is sent", () => {
    const a = saved("Прочитайте Римлянам 1–8")
    const payload = assignmentUpdatePayload({ ...assignmentToFormState(a), description: "Римлянам 9–16" }, a)
    expect(payload).toHaveProperty("description", "Римлянам 9–16")
  })

  it.each([["Прочитайте Римлянам 1–8"], [null]])("one left as it was (%s) is not sent", (description) => {
    const a = saved(description)
    const payload = assignmentUpdatePayload({ ...assignmentToFormState(a), title: "Эссе 2" }, a)
    expect(payload).not.toHaveProperty("description")
    expect(payload).toHaveProperty("title", "Эссе 2")
  })
})
