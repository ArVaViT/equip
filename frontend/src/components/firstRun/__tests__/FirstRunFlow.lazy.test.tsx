/**
 * The first-run screens are a chunk of their own, so the readers the gate has
 * nothing to show (almost all of them, on every page) never download the
 * animation library behind them. A reader it does have something for meets a
 * modal loading cover in the gate's place while the chunk arrives — it holds
 * the pointer and the keyboard, so the page underneath cannot be reached —
 * and then the gate's own dialog.
 *
 * Its own file: the module graph is fresh here, so the chunk has not been
 * loaded by an earlier test.
 */
import { fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"
import { I18nextProvider } from "react-i18next"
import { MemoryRouter } from "react-router-dom"
import i18n from "@/i18n/config"
import { AuthContext } from "@/context/auth-context"
import { FirstRunFlow } from "../FirstRunFlow"
import type { User } from "@/types"

vi.mock("@/services/legal", () => ({
  legalService: {
    documents: vi.fn().mockResolvedValue([]),
    status: vi.fn().mockResolvedValue({
      accepted: [],
      outstanding: [
        { slug: "privacy", version: "1.0", effective: "2026-09-17", required_for: ["student"], requires_consent: true },
      ],
      notices: [],
    }),
  },
}))
vi.mock("@/services/onboarding", () => ({ onboardingService: { complete: vi.fn() } }))

const user: User = {
  id: "user-1",
  email: "test@example.com",
  full_name: "Test User",
  avatar_url: null,
  role: "student",
  preferred_locale: "en",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  onboarding_completed_at: null,
}

function renderFlow() {
  return render(
    <MemoryRouter>
      <I18nextProvider i18n={i18n}>
        <AuthContext.Provider
          value={{
            user,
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
          <button type="button">page underneath</button>
          <FirstRunFlow />
        </AuthContext.Provider>
      </I18nextProvider>
    </MemoryRouter>,
  )
}

describe("FirstRunFlow screens load on demand", () => {
  // One test: the chunk loads once per file, and only its first render waits.
  it("holds the page under a modal cover while the screens load, then shows the gate", async () => {
    renderFlow()
    const cover = screen.getByTestId("first-run-cover")
    expect(cover).toHaveClass("fixed", "inset-0", "z-[2147483646]")
    expect(cover).toHaveAttribute("role", "dialog")
    expect(cover).toHaveAttribute("aria-modal", "true")
    expect(cover).toHaveAttribute("aria-busy", "true")
    expect(cover).toHaveAccessibleName(i18n.t("common.loadingAccessible"))
    expect(screen.getByRole("status")).toBeInTheDocument()

    // The keyboard stays with the cover: focus is on it, Tab and Escape go
    // nowhere, and focus moved onto the page comes back.
    expect(document.activeElement).toBe(cover)
    for (const key of ["Tab", "Escape"]) {
      const event = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true })
      document.dispatchEvent(event)
      expect(event.defaultPrevented).toBe(true)
    }
    const underneath = screen.getByRole("button", { name: "page underneath", hidden: true })
    underneath.focus()
    fireEvent.focusIn(underneath)
    expect(document.activeElement).toBe(cover)

    expect(await screen.findByRole("heading", { name: i18n.t("firstRun.privacy.eyebrow") })).toBeInTheDocument()
    expect(screen.queryByTestId("first-run-cover")).not.toBeInTheDocument()
  })
})
