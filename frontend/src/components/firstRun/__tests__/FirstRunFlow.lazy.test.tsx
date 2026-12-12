/**
 * The first-run screens are a chunk of their own, so the readers the gate has
 * nothing to show (almost all of them, on every page) never download the
 * animation library behind them. A reader it does have something for meets a
 * blank cover in the gate's place while the chunk arrives — never the page
 * underneath — and then the dialog.
 *
 * Its own file: the module graph is fresh here, so the chunk has not been
 * loaded by an earlier test.
 */
import { render, screen } from "@testing-library/react"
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

describe("FirstRunFlow screens load on demand", () => {
  it("covers the page while the screens load, then shows the dialog", async () => {
    render(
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
            <FirstRunFlow />
          </AuthContext.Provider>
        </I18nextProvider>
      </MemoryRouter>,
    )
    const cover = screen.getByTestId("first-run-cover")
    expect(cover).toHaveClass("fixed", "inset-0", "z-[2147483646]")
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument()

    expect(await screen.findByRole("dialog")).toBeInTheDocument()
    expect(screen.queryByTestId("first-run-cover")).not.toBeInTheDocument()
  })
})
