/**
 * The loading cover takes focus while the first-run screens load. When it
 * leaves without them — a new device, where the cache said "consent owed"
 * and the server then answered "nothing owed" — focus goes back to where the
 * reader was, not to <body>.
 *
 * The screens' chunk never arrives here, so the cover is the only thing the
 * flow shows until the server's answer closes it.
 */
import { render, screen, waitFor } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"
import { I18nextProvider } from "react-i18next"
import { MemoryRouter } from "react-router-dom"
import i18n from "@/i18n/config"
import { AuthContext } from "@/context/auth-context"
import { FirstRunFlow } from "../FirstRunFlow"
import type { User } from "@/types"

vi.mock("../FirstRunScreens", () => new Promise(() => {}))
vi.mock("@/services/legal", () => ({
  legalService: {
    documents: vi.fn().mockResolvedValue([]),
    status: vi.fn().mockResolvedValue({ accepted: [], outstanding: [], notices: [] }),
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
  onboarding_completed_at: "2026-09-07T00:00:00Z",
}

describe("FirstRunFlow loading cover", () => {
  it("gives focus back when the server says nothing is owed", async () => {
    const before = document.createElement("button")
    before.textContent = "where the reader was"
    document.body.appendChild(before)
    before.focus()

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
    // No local record of consent: the cover goes up and takes focus.
    expect(document.activeElement).toBe(screen.getByTestId("first-run-cover"))

    await waitFor(() => expect(screen.queryByTestId("first-run-cover")).not.toBeInTheDocument())
    expect(document.activeElement).toBe(before)
    before.remove()
  })
})
