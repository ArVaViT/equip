import type { ReactNode } from "react"
import { render, screen } from "@testing-library/react"
import { I18nextProvider } from "react-i18next"
import { beforeEach, describe, expect, it, vi } from "vitest"
import i18n from "@/i18n/config"
import { AuthContext } from "@/context/auth-context"
import { coursesService } from "@/services/courses"
import { rubricsService } from "@/services/rubrics"
import { scriptureService } from "@/services/scripture"
import AssignmentPanel from "../AssignmentPanel"
import type { Assignment } from "@/types"

/**
 * The brief used to be plain text only: no heading, no list, and the link
 * to the History Globe in it could not be clicked. It is written in the
 * lesson editor now and shown through the lesson renderer; a brief from
 * before is shown as the paragraphs it was typed in, its links clickable.
 */
const STUDENT = { id: "student-1", email: "s@example.org" } as never

function Wrapper({ children }: { children: ReactNode }) {
  return (
    <I18nextProvider i18n={i18n}>
      <AuthContext.Provider
        value={{
          user: STUDENT,
          loading: false,
          login: vi.fn(),
          register: vi.fn(),
          signInWithGoogle: vi.fn(),
          sendSignInLink: vi.fn(),
          resetPassword: vi.fn(),
          logout: vi.fn(),
          refreshUser: vi.fn().mockResolvedValue(undefined),
          applyUser: vi.fn(),
        }}
      >
        {children}
      </AuthContext.Provider>
    </I18nextProvider>
  )
}

async function showBrief(description: string) {
  vi.spyOn(coursesService, "getChapterAssignments").mockResolvedValue([
    { id: "a-1", chapter_id: "ch-1", title: "Карта", description, max_score: 10, due_date: null } as Assignment,
  ])
  const view = render(<AssignmentPanel courseId="c-1" chapterId="ch-1" assignmentId="a-1" />, { wrapper: Wrapper })
  await screen.findByText("Карта")
  return view
}

describe("AssignmentPanel — the brief", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("ru")
    vi.restoreAllMocks()
    vi.spyOn(coursesService, "getMySubmissions").mockResolvedValue([])
    vi.spyOn(rubricsService, "forSubmission").mockResolvedValue({ rubric: null, marks: [], earned: null, out_of: null })
    vi.spyOn(scriptureService, "passagesIn").mockResolvedValue([])
  })

  it("shows the editor's heading, list and link, the link opening safely in a new tab", async () => {
    await showBrief(
      '<h2>Что сделать</h2><ul><li><p>Откройте <a href="https://historyglobe.org">глобус</a></p></li></ul>',
    )
    expect(screen.getByRole("heading", { name: "Что сделать" })).toBeInTheDocument()
    expect(screen.getByRole("listitem")).toBeInTheDocument()
    const link = screen.getByRole("link", { name: "глобус" })
    expect(link).toHaveAttribute("href", "https://historyglobe.org")
    expect(link).toHaveAttribute("target", "_blank")
    expect(link).toHaveAttribute("rel", "noopener noreferrer")
  })

  it("runs nothing that came in with the brief", async () => {
    const { container } = await showBrief(
      '<p onclick="window.__ran=1">Текст</p><img src="x" onerror="window.__ran=1"><script>window.__ran=1</script><a href="javascript:alert(1)">ссылка</a>',
    )
    expect(screen.getByText("Текст")).toBeInTheDocument()
    expect(container.innerHTML).not.toMatch(/onclick|onerror|<script|javascript:/)
  })

  it("a plain brief from before keeps its paragraphs and its address becomes a link", async () => {
    const { container } = await showBrief("Прочитайте Деяния 2.\nОткройте https://historyglobe.org\n\nВторой абзац")
    expect(screen.getByRole("link", { name: "https://historyglobe.org" })).toHaveAttribute("rel", "noopener noreferrer")
    expect(container.querySelectorAll(".prose-brief p")).toHaveLength(2)
    expect(container.querySelector(".prose-brief br")).not.toBeNull()
  })
})
