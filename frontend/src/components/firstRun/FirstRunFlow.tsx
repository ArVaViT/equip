import { Suspense, useCallback, useEffect, useRef, useState } from "react"
import { useTranslation } from "react-i18next"
import { useLocation, useNavigate } from "react-router-dom"
import { legalService, type LegalDocumentSummary } from "@/services/legal"
import { onboardingService } from "@/services/onboarding"
import { useAuth } from "@/context/useAuth"
import { setFirstRunActive } from "@/lib/tourState"
import type { Course } from "@/types"
import { firstNameOf } from "@/lib/names"
import { firstRunCompletedKey, privacyAcceptedKey, grandTourSeenKey } from "@/lib/storageKeys"
import { clearFlag, decideInitialStep, readFlag, writeFlag, type Step } from "./firstRunStep"
import { lazyRoute } from "@/lib/lazyRoute"
import PageSpinner from "@/components/ui/PageSpinner"

const FirstRunScreens = lazyRoute(() => import("./FirstRunScreens"))

/**
 * Full-screen first-run orchestrator: consent → (name) → course picker →
 * done. Which step applies is decided in ``firstRunStep.ts``, from the
 * server's answers: `legalService.status()` for consent and
 * `profiles.onboarding_completed_at` for the rest. The two `localStorage`
 * flags are caches of those answers, so nothing flashes before they arrive.
 *
 * Rendered above everything else (z-index above the grand tour overlay's
 * 1000000000) so it blocks all interaction until the person is through, or
 * closes the browser.
 *
 * Signals to the ``tourState`` module while it's mounted so the grand tour
 * and every per-page tour bail their own auto-starts. They resume the
 * moment this component unmounts.
 *
 * Mount once inside ``AppRoutes`` (after AuthProvider) — see ``App.tsx``.
 * Mounting in multiple places will race the modal stack.
 */
export function FirstRunFlow() {
  const { user, applyUser } = useAuth()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  // Primitives rather than the ``user`` object: a Supabase TOKEN_REFRESHED
  // rewrites the object without changing any of these, and the effects
  // below must not re-derive the step over nothing.
  const userId = user?.id
  const role = user?.role
  const fullName = user?.full_name ?? null
  const completedAt = user?.onboarding_completed_at ?? null
  const firstName = firstNameOf(user?.full_name)

  /**
   * The two routes the gate itself points at.
   *
   * Found on production within minutes of shipping: this component mounts on
   * every route, so clicking «Политика конфиденциальности» from the gate
   * opened the document in a new tab — where the gate mounted again and
   * covered it. Different mechanism from the original bug, identical outcome:
   * the platform asking somebody to accept a text they cannot read.
   *
   * A gate that blocks its own escape hatch is not a gate, it is a wall.
   *
   * `/unsubscribe` for the same reason from the other side: the policy
   * promises every course mail can be stopped from its own link, with no
   * "after you have accepted" clause. The server exempts the route too.
   */
  // `/privacy/providers` is part of what the privacy policy asks people to
  // accept — it links there for the list of providers.
  const exempt =
    pathname === "/privacy" ||
    pathname === "/privacy/providers" ||
    pathname === "/terms" ||
    pathname === "/unsubscribe"

  // null until the server has answered. See `decideInitialStep`.
  const [legalOutstanding, setLegalOutstanding] = useState<boolean | null>(null)
  // Whether this person has accepted *some* version before. When they have
  // and something is outstanding anyway, the documents changed under them —
  // and the screen must say so rather than greet them as a newcomer.
  const [acceptedBefore, setAcceptedBefore] = useState(false)
  // Exactly which documents this person owes, as the server named them. The
  // gate hands the list to the consent step rather than letting it ask again:
  // one round-trip, and — since the teacher agreement is asked of teachers
  // only — the list a student ticks is the list a student was asked for.
  const [owed, setOwed] = useState<LegalDocumentSummary[]>([])
  // Skipped the name step this session. Without this, the legal answer
  // landing a moment after the skip would re-derive the step and send the
  // person back to the question they had just declined.
  const nameDeclined = useRef(false)
  // The completion report already sent (or in flight) for this user, so the
  // picker closing and the cache-heal effect below cannot both post it.
  const reportedFor = useRef<string | null>(null)
  const [step, setStep] = useState<Step>(() => (exempt ? "done" : decideInitialStep(user, null)))
  // The course the user enrolled in via the picker. Drives the
  // EnrollSplash celebration and the post-splash navigation. We
  // keep it as state (not a ref) so the splash re-renders on
  // ``setStep("splash")`` with the freshest value.
  const [enrolledCourse, setEnrolledCourse] = useState<Course | null>(null)

  useEffect(() => {
    if (!userId) {
      setLegalOutstanding(null)
      setAcceptedBefore(false)
      setOwed([])
      return
    }
    let cancelled = false
    legalService
      .status()
      .then((status) => {
        if (cancelled) return
        // Only the documents everybody signs. A role-scoped one — the
        // Teacher & Contributor Agreement — has its own screen, with its own
        // words and its own checkbox, and letting it ride along here would
        // record a teacher agreeing to it under a sentence that names the
        // privacy policy and the terms of use and nothing else. The test for
        // "everybody" is the server's own: does a student owe it.
        const universal = status.outstanding.filter((doc) => doc.required_for.includes("student"))
        const stillOwed = universal.length > 0
        setLegalOutstanding(stillOwed)
        setOwed(universal)
        setAcceptedBefore(status.accepted.length > 0)
        // Keep the cache honest in both directions, including the case that
        // matters: somebody who accepted on their phone should not meet the
        // gate again on the laptop just because this browser never saw it.
        if (stillOwed) clearFlag(privacyAcceptedKey(userId))
        else writeFlag(privacyAcceptedKey(userId))
      })
      .catch(() => {
        // A failed check must not become a gate nobody can pass, and must not
        // become a silent pass either. Staying at `null` leaves the product
        // usable and asks again on the next load — the same behaviour as
        // somebody who closed the browser mid-gate.
        if (!cancelled) setLegalOutstanding(null)
      })
    return () => {
      cancelled = true
    }
  }, [userId])

  // Re-derive the step whenever a fact it depends on changes. The splash is
  // the one step that must survive this: the completion report lands while
  // it plays, and "done" here would cut it short and lose the navigation
  // into the course.
  useEffect(() => {
    const next = exempt
      ? "done"
      : decideInitialStep(
          userId && role
            ? { id: userId, role, full_name: fullName, onboarding_completed_at: completedAt }
            : null,
          legalOutstanding,
          nameDeclined.current,
        )
    setStep((prev) => (prev === "splash" ? prev : next))
  }, [userId, role, fullName, completedAt, legalOutstanding, exempt])

  const reportCompletion = useCallback(() => {
    if (!userId || reportedFor.current === userId) return
    reportedFor.current = userId
    onboardingService.complete().then(applyUser, () => {
      // The cache still closes the gate in this browser; the next visit
      // reports again. Nothing to tell the person.
      reportedFor.current = null
    })
  }, [userId, applyUser])

  // The server has no record that this person finished the flow, but the
  // flow is not going to show them anything: either this browser holds the
  // old flag (they finished before the server kept a record), or they are
  // not a student and never had a picker to finish. Tell the server, so the
  // next device does not depend on this one. Waits for consent to settle —
  // the mark means "through the flow", and consent is the flow's first step.
  useEffect(() => {
    if (!userId || !role || completedAt || legalOutstanding !== false) return
    const finished = readFlag(firstRunCompletedKey(userId)) || role !== "student"
    if (finished) reportCompletion()
  }, [userId, role, completedAt, legalOutstanding, reportCompletion])

  // Drive the shared signal exactly while the flow is visible.
  // The orchestrators (grand tour + per-page useUserTour hooks)
  // subscribe and bail their own work until this flips back to
  // false.
  useEffect(() => {
    const active = step !== "done"
    setFirstRunActive(active)
    return () => {
      // Unmount cleanup — if the flow tears down mid-step (e.g. user
      // signs out), make sure the signal can't be stuck on.
      setFirstRunActive(false)
    }
  }, [step])

  const handlePrivacyAccept = useCallback(() => {
    if (userId) writeFlag(privacyAcceptedKey(userId))
    // The step effect takes it from here: name, picker, or — for somebody
    // re-accepting changed documents — straight back into the product.
    setLegalOutstanding(false)
  }, [userId])

  const handleNameDone = useCallback(() => {
    nameDeclined.current = true
    setStep("picker")
  }, [])

  const closePickerFlow = useCallback(() => {
    if (!userId) return
    writeFlag(firstRunCompletedKey(userId))
    // Also tick the grand-tour-seen flag so the cross-page
    // popover tour doesn't auto-fire on top of the user's brand-
    // new enrollment / dashboard. Manual replay via the
    // WelcomeCard "Take a tour" link still works.
    writeFlag(grandTourSeenKey(userId))
    reportCompletion()
  }, [userId, reportCompletion])

  const handlePickerEnrolled = useCallback(
    (course: Course) => {
      // Persist the gate-closing flags FIRST so a page refresh
      // mid-splash doesn't loop the user back into the picker. The
      // splash itself is a soft transition — losing it on refresh
      // is fine; losing the enrolled state is not.
      closePickerFlow()
      setEnrolledCourse(course)
      setStep("splash")
    },
    [closePickerFlow],
  )

  const handleSplashComplete = useCallback(() => {
    setStep("done")
    if (enrolledCourse) {
      navigate(`/courses/${enrolledCourse.id}`)
    }
  }, [navigate, enrolledCourse])

  const handlePickerSkip = useCallback(() => {
    closePickerFlow()
    setStep("done")
  }, [closePickerFlow])

  if (!userId) return null
  if (step === "done") return null

  // The screens arrive on their own (``FirstRunScreens``): almost every
  // reader this mounts for gets "done" and never downloads them. Until they
  // do, ``FirstRunCover`` holds the gate's place.
  return (
    <Suspense fallback={<FirstRunCover />}>
      <FirstRunScreens
        step={step}
        enrolledCourse={enrolledCourse}
        firstName={firstName}
        acceptedBefore={acceptedBefore}
        owed={owed}
        onPrivacyAccept={handlePrivacyAccept}
        onNameDone={handleNameDone}
        onPickerEnrolled={handlePickerEnrolled}
        onPickerSkip={handlePickerSkip}
        onSplashComplete={handleSplashComplete}
      />
    </Suspense>
  )
}

/**
 * The gate while its screens load: already a modal, already in the gate's
 * layer. It covers the page for the pointer, and it takes the keyboard too —
 * focus moves onto it, Tab and Escape go nowhere, and focus that escapes is
 * brought back — so nothing under it can be reached for the moment the chunk
 * takes on a slow connection. Leaving, it hands focus back to where it was.
 */
function FirstRunCover() {
  const { t } = useTranslation()
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const cover = ref.current
    if (!cover) return
    // Where the reader was, to go back to if the cover leaves without the
    // gate: the server can answer "nothing owed" before the screens arrive.
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    cover.focus()
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Tab" && e.key !== "Escape") return
      e.preventDefault()
      e.stopPropagation()
    }
    const onFocus = (e: FocusEvent) => {
      if (!cover.contains(e.target as Node)) cover.focus()
    }
    document.addEventListener("keydown", onKey, true)
    document.addEventListener("focusin", onFocus)
    return () => {
      document.removeEventListener("keydown", onKey, true)
      document.removeEventListener("focusin", onFocus)
      if (previous && previous !== document.body && previous.isConnected) previous.focus()
    }
  }, [])
  return (
    <div
      ref={ref}
      role="dialog"
      aria-modal="true"
      aria-busy="true"
      aria-label={t("common.loadingAccessible")}
      tabIndex={-1}
      data-testid="first-run-cover"
      className="fixed inset-0 z-[2147483646] bg-surface focus:outline-none"
    >
      <PageSpinner variant="screen" />
    </div>
  )
}
