import { act, render, screen, waitFor } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"
import i18n from "@/i18n/config"

vi.mock("@/components/ui/alert-dialog", () => ({
  useConfirm: () => vi.fn().mockResolvedValue(true),
  usePrompt: () => vi.fn().mockResolvedValue(null),
}))

import RichTextEditor from "../RichTextEditor"

type Variant = "full" | "basic"

/** Open ``content``, type one word at the end, and return what would be saved. */
async function editAndSave(content: string, variant: Variant): Promise<string> {
  const onChange = vi.fn<(html: string) => void>()
  const { container } = render(<RichTextEditor variant={variant} content={content} onChange={onChange} />)
  await waitFor(() => expect(container.querySelector(".ProseMirror")).not.toBeNull())
  const { editor } = container.querySelector(".ProseMirror") as unknown as {
    editor: { commands: { insertContentAt: (at: number, text: string) => boolean } }
  }
  editor.commands.insertContentAt(1, "Новое ")
  expect(onChange).toHaveBeenCalled()
  return onChange.mock.lastCall![0]
}

/**
 * An assignment brief stored before the editor (pasted from a lesson, or
 * imported) can hold what the trimmed editor has no node for. TipTap drops
 * such an element when it opens the text, so one edited word removed the
 * teacher's image or table on save.
 */
describe("RichTextEditor — an edit keeps what the text already held", () => {
  it.each([
    ["an image", '<img src="https://x.test/map.png" alt="Карта">', 'img[src="https://x.test/map.png"][alt="Карта"]'],
    ["a table", "<table><tbody><tr><th>Стих</th></tr><tr><td>Ответ</td></tr></tbody></table>", "table th, table td"],
    ["a video", '<iframe src="https://www.youtube.com/embed/abc"></iframe>', 'iframe[src$="/embed/abc"]'],
    ["a recording", '<audio controls src="https://x.test/a.mp3"></audio>', 'audio[src="https://x.test/a.mp3"]'],
    ["a callout", '<div data-callout="verse"><p>Ин. 3:16</p></div>', 'div[data-callout="verse"]'],
    ["code", "<pre><code>x = 1</code></pre>", "pre code"],
    ["math", '<p><span data-type="inlineMath" data-latex="x^2">$x^2$</span></p>', 'span[data-latex="x^2"]'],
  ])("keeps %s in a brief", async (_what, html, selector) => {
    const saved = document.createElement("div")
    saved.innerHTML = await editAndSave(`<p>Задание</p>${html}`, "basic")
    expect(saved.textContent).toContain("Новое Задание")
    expect(saved.querySelector(selector)).not.toBeNull()
  })

  it.each<Variant>(["basic", "full"])("keeps every heading a heading (%s)", async (variant) => {
    const saved = await editAndSave("<p>a</p><h1>Один</h1><h2>Два</h2><h3>Три</h3><h4>Четыре</h4><p>я</p>", variant)
    expect(saved).toBe("<p>Новое a</p><h2>Один</h2><h2>Два</h2><h3>Три</h3><h3>Четыре</h3><p>я</p>")
  })

  it.each([
    ["a list", "<p>Читать:</p><ul><li><p>Деян. 1</p></li></ul>"],
    ["an image", '<p>Карта</p><img src="https://x.test/map.png">'],
    ["a heading", "<p>a</p><h1>Один</h1>"],
  ])("a visit is not an edit, in a text that ends with %s", async (_what, html) => {
    const onChange = vi.fn()
    const { container } = render(<RichTextEditor variant="basic" content={html} onChange={onChange} />)
    await waitFor(() => expect(container.querySelector(".ProseMirror")).not.toBeNull())
    const area = container.querySelector(".ProseMirror") as unknown as HTMLElement & {
      editor: { commands: { setTextSelection: (at: number) => boolean; insertContentAt: (at: number, text: string) => boolean } }
    }
    act(() => {
      area.dispatchEvent(new FocusEvent("focus"))
      area.editor.commands.setTextSelection(1)
      area.dispatchEvent(new FocusEvent("blur"))
    })
    expect(onChange).not.toHaveBeenCalled()
    act(() => void area.editor.commands.insertContentAt(1, "Новое "))
    expect(onChange).toHaveBeenCalledTimes(1)
  })

  it.each<Variant>(["basic", "full"])("the toolbar follows the cursor, not only the typing (%s)", async (variant) => {
    const { container } = render(<RichTextEditor variant={variant} content="<h2>Один</h2><p>Текст</p>" onChange={vi.fn()} />)
    const heading = await screen.findByRole("button", { name: i18n.t("blockEditor.toolbar.heading2") })
    const { editor } = container.querySelector(".ProseMirror") as unknown as {
      editor: { commands: { setTextSelection: (at: number) => boolean } }
    }
    act(() => void editor.commands.setTextSelection(2))
    expect(heading).toHaveAttribute("aria-pressed", "true")
    act(() => void editor.commands.setTextSelection(8))
    expect(heading).toHaveAttribute("aria-pressed", "false")
  })

  it("still opens an ordinary brief in the trimmed editor", async () => {
    render(<RichTextEditor variant="basic" content="<h2>Задание</h2><p>Текст</p>" onChange={vi.fn()} />)
    await screen.findByRole("toolbar")
    expect(screen.queryByTitle(i18n.t("blockEditor.toolbar.insertImage"))).toBeNull()
  })
})
