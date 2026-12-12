import { render, screen, waitFor } from "@testing-library/react"
import { I18nextProvider } from "react-i18next"
import { beforeEach, describe, expect, it, vi } from "vitest"
import i18n from "@/i18n/config"

vi.mock("@/components/ui/alert-dialog", () => ({
  useConfirm: () => vi.fn().mockResolvedValue(true),
  usePrompt: () => vi.fn().mockResolvedValue(null),
}))

import { AssignmentForm } from "../AssignmentForm"
import { EMPTY_ASSIGNMENT_FORM, formStateToPayload } from "../types"

/**
 * The brief is written in the lesson editor. A brief from before it is plain
 * text: it opens as the paragraphs it was typed in, and unless it is edited
 * it goes back exactly as stored — a teacher moving a deadline must not
 * rewrite (and send back for translation) a text they did not touch.
 */
describe("AssignmentForm — the brief", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("ru")
  })

  it("opens a plain brief as its paragraphs, in the lesson editor with a link button", async () => {
    const { container } = render(
      <I18nextProvider i18n={i18n}>
        <AssignmentForm
          value={{ ...EMPTY_ASSIGNMENT_FORM, title: "T", description: "Первый\nвторой\n\nТретий" }}
          onChange={vi.fn()}
          onSubmit={vi.fn()}
          onCancel={vi.fn()}
          submitting={false}
          mode="edit"
        />
      </I18nextProvider>,
    )
    await waitFor(() => expect(container.querySelectorAll(".ProseMirror p")).toHaveLength(2))
    expect(container.querySelector(".ProseMirror br")).not.toBeNull()
    expect(container.querySelector("textarea")).toBeNull()
    expect(screen.getByRole("toolbar")).toBeInTheDocument()
    // The trimmed toolbar: no image or video in a brief.
    expect(screen.queryByTitle(i18n.t("blockEditor.toolbar.insertImage"))).toBeNull()
    expect(screen.getByTitle(i18n.t("blockEditor.toolbar.link"))).toBeInTheDocument()
    expect(container.querySelector(".ProseMirror")).toHaveAttribute("aria-labelledby", "assignment-description-label")
  })

  it("sends an untouched plain brief back as it was stored", () => {
    const form = { ...EMPTY_ASSIGNMENT_FORM, title: "T", description: "Первый\nвторой" }
    expect(formStateToPayload(form).description).toBe("Первый\nвторой")
  })

  it("an emptied editor clears the brief", () => {
    expect(formStateToPayload({ ...EMPTY_ASSIGNMENT_FORM, title: "T", description: "<p></p>" }).description).toBeNull()
    expect(formStateToPayload({ ...EMPTY_ASSIGNMENT_FORM, title: "T", description: "<h2>Задание</h2>" }).description).toBe(
      "<h2>Задание</h2>",
    )
  })
})
