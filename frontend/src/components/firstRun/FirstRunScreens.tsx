import { useEffect, useRef } from "react"
import { useTranslation } from "react-i18next"
import { AnimatePresence, motion, useReducedMotion } from "motion/react"
import type { LegalDocumentSummary } from "@/services/legal"
import type { Course } from "@/types"
import { PrivacyPolicyStep } from "./PrivacyPolicyStep"
import { NameStep } from "./NameStep"
import { CoursePickerStep } from "./CoursePickerStep"
import { EnrollSplash } from "./EnrollSplash"
import { EDITORIAL_EASE } from "@/lib/motion"
import type { Step } from "./firstRunStep"

/** CSS selector for elements eligible for the focus trap. Mirrors
 *  the WAI-ARIA "tabbable elements" definition without depending on
 *  a focus-trap library — same shape used by Radix UI internally. */
const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

/**
 * What the first-run gate shows, once it has something to show.
 *
 * Split from ``FirstRunFlow`` and loaded lazily: the flow mounts for every
 * signed-in reader on every page and decides the step, and for almost all of
 * them the step is "done". These screens bring the animation library
 * (~40 kB gzip); a returning reader opening a lesson on a slow phone has no
 * use for it. The decisions, the server calls and the tour signal stay in
 * ``FirstRunFlow``; the dialog, its focus handling and its motion live here.
 */
export interface FirstRunScreensProps {
  step: Exclude<Step, "done">
  enrolledCourse: Course | null
  firstName: string | null
  acceptedBefore: boolean
  owed: LegalDocumentSummary[]
  onPrivacyAccept: () => void
  onNameDone: () => void
  onPickerEnrolled: (course: Course) => void
  onPickerSkip: () => void
  onSplashComplete: () => void
}

export default function FirstRunScreens({
  step,
  enrolledCourse,
  firstName,
  acceptedBefore,
  owed,
  onPrivacyAccept,
  onNameDone,
  onPickerEnrolled,
  onPickerSkip,
  onSplashComplete,
}: FirstRunScreensProps) {
  const { t } = useTranslation()
  const prefersReducedMotion = useReducedMotion()
  const dialogRef = useRef<HTMLDivElement>(null)

  // Autofocus the first focusable element on each step transition so
  // keyboard users land inside the dialog. Otherwise focus stays on
  // ``<body>`` and Tab walks into the hidden page underneath.
  useEffect(() => {
    const root = dialogRef.current
    if (!root) return
    // ``requestAnimationFrame`` instead of immediate query so React's
    // commit has settled and the focusable elements actually exist.
    // We yield to a step-specific autofocus (``NameStep`` focuses its
    // input) by skipping if focus is already inside the dialog.
    const id = window.requestAnimationFrame(() => {
      if (root.contains(document.activeElement)) return
      const focusable = root.querySelector<HTMLElement>(FOCUSABLE_SELECTOR)
      focusable?.focus()
    })
    return () => window.cancelAnimationFrame(id)
  }, [step])

  // Focus trap + Escape suppression. The gate is non-dismissable, so
  // Esc must not close it; Tab from the last focusable wraps back to
  // the first (and Shift+Tab from the first wraps to the last).
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault()
        e.stopPropagation()
        return
      }
      if (e.key !== "Tab") return
      const root = dialogRef.current
      if (!root) return
      const focusables = Array.from(
        root.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
      ).filter((el) => el.offsetParent !== null || el === document.activeElement)
      if (focusables.length === 0) return
      const first = focusables[0]
      const last = focusables[focusables.length - 1]
      if (!first || !last) return
      const active = document.activeElement as HTMLElement | null
      if (e.shiftKey && (active === first || !root.contains(active))) {
        e.preventDefault()
        last.focus()
      } else if (!e.shiftKey && active === last) {
        e.preventDefault()
        first.focus()
      }
    }
    document.addEventListener("keydown", handler, true)
    return () => document.removeEventListener("keydown", handler, true)
  }, [step])

  // Splash has its own fullscreen layout (typographic celebration);
  // skip the modal chrome so it's not constrained by overflow-y-auto
  // + padding. Falls through to ``done`` after ~1.2s via
  // ``onSplashComplete`` which also fires the navigate.
  if (step === "splash" && enrolledCourse) {
    return (
      <EnrollSplash
        course={enrolledCourse}
        firstName={firstName}
        onComplete={onSplashComplete}
      />
    )
  }

  // Editorial slide+fade between the pre-splash steps so the
  // transitions feel like scenes in a play rather than abrupt UI
  // swaps. Cuts to instant for reduced-motion users.
  const motionInitial = prefersReducedMotion
    ? false
    : { opacity: 0, y: 12, scale: 0.985 }
  const motionAnimate = { opacity: 1, y: 0, scale: 1 }
  const motionExit = prefersReducedMotion
    ? { opacity: 0 }
    : { opacity: 0, y: -8, scale: 0.99 }

  const heading =
    step === "privacy"
      ? t(acceptedBefore ? "firstRun.privacy.renewal.eyebrow" : "firstRun.privacy.eyebrow")
      : step === "name"
        ? t("firstRun.name.eyebrow")
        : t("firstRun.picker.eyebrow")

  return (
    <div
      ref={dialogRef}
      role="dialog"
      aria-modal="true"
      aria-labelledby="first-run-heading"
      className="fixed inset-0 z-[2147483646] flex items-start justify-center overflow-y-auto bg-surface px-4 py-10 sm:items-center sm:py-16"
    >
      {/* The name a screen reader announces for this dialog. It was written
          in English at the call site, so every reader who is not reading in
          English had the one part of the first-run flow they cannot see
          announced in a language they did not choose. */}
      <h1 id="first-run-heading" className="sr-only">
        {heading}
      </h1>
      <AnimatePresence mode="wait" initial={false}>
        {step === "privacy" && (
          <motion.div
            key="privacy"
            initial={motionInitial}
            animate={motionAnimate}
            exit={motionExit}
            transition={{ duration: 0.4, ease: EDITORIAL_EASE }}
            className="flex w-full justify-center"
          >
            <PrivacyPolicyStep onAccept={onPrivacyAccept} renewal={acceptedBefore} documents={owed} />
          </motion.div>
        )}
        {step === "name" && (
          <motion.div
            key="name"
            initial={motionInitial}
            animate={motionAnimate}
            exit={motionExit}
            transition={{ duration: 0.4, ease: EDITORIAL_EASE }}
            className="flex w-full justify-center"
          >
            <NameStep onDone={onNameDone} />
          </motion.div>
        )}
        {step === "picker" && (
          <motion.div
            key="picker"
            initial={motionInitial}
            animate={motionAnimate}
            exit={motionExit}
            transition={{ duration: 0.4, ease: EDITORIAL_EASE }}
            className="flex w-full justify-center"
          >
            <CoursePickerStep
              firstName={firstName}
              onEnrolled={onPickerEnrolled}
              onSkip={onPickerSkip}
            />
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
