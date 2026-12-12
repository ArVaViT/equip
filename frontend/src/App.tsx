import { Suspense, useEffect, useRef, useSyncExternalStore } from "react"
import { lazyRoute } from "@/lib/lazyRoute"
import { BrowserRouter, Route, Navigate, useLocation } from "react-router-dom"
import { useTranslation } from "react-i18next"
import { Routes } from "@datadog/browser-rum-react/react-router-v6"
import { AuthProvider } from "./context/AuthContext"
import { ThemeProvider } from "./context/ThemeContext"
import { useAuth } from "./context/useAuth"
import { usePageTitle } from "./hooks/usePageTitle"
import { useCanonicalUrl } from "./hooks/useCanonicalUrl"
import { useLocaleSync } from "./i18n/useLocaleSync"
import { useTimeZoneSync } from "./i18n/useTimeZoneSync"
import ErrorBoundary from "./components/ErrorBoundary"
import { Toaster } from "./components/ui/sonner"
import { cn } from "@/lib/utils"
import { ConfirmProvider } from "./components/ui/alert-dialog"
import Header from "./components/layout/Header"
import { ViewAsBanner } from "./components/viewAs/ViewAsBanner"
import AnnouncementBanner from "./components/announcements/AnnouncementBanner"
import PageSpinner from "./components/ui/PageSpinner"
import ScrollToTop from "./components/layout/ScrollToTop";
import { MobileTabBar } from "./components/layout/MobileTabBar";
import { TooltipProvider } from "@/components/ui/tooltip"
import { useGrandTour } from "@/hooks/useGrandTour"
import { useClaimInvitations } from "@/hooks/useClaimInvitations"
import { peekReturnPath, returnPathFrom, takeReturnPath } from "@/lib/authRedirect"
import { canDirect, canTeach, isPlatformStaff } from "@/lib/roles"
import { DeniedRedirect } from "@/components/auth/DeniedRedirect"
import { getTeacherAgreementOwed, subscribeTeacherAgreement } from "@/components/legal/useTeacherAgreement"
import { hasStoredSupabaseSession } from "@/lib/storedSession"
import { getAccountDeleted, subscribeAccountDeleted } from "@/lib/accountDeleted"

// Lazy: FirstRunFlow renders null until a brand-new user's privacy/setup gate
// activates, so it never needs to be on the critical path — its component code
// is dead weight in the eager entry chunk for the 99% of loads that are
// returning/anonymous users. (Motion itself is kept out of the entry by the
// `codeSplitting` groups in vite.config.ts, not by this.)
// Suspense fallback is null because "not loaded yet" is visually identical to
// its own inactive state.
const FirstRunFlow = lazyRoute(() =>
  import("@/components/firstRun").then((m) => ({ default: m.FirstRunFlow })),
)

// Same reasoning: both render null until the server says somebody owes
// something, which for almost every load is never.
const TeacherAgreementGate = lazyRoute(() =>
  import("@/components/legal").then((m) => ({ default: m.TeacherAgreementGate })),
)
const LegalNoticeBanner = lazyRoute(() =>
  import("@/components/legal").then((m) => ({ default: m.LegalNoticeBanner })),
)

const NotFound = lazyRoute(() => import("./pages/NotFound"))
const AccountDeletedScreen = lazyRoute(() =>
  import("@/components/account/AccountDeletedScreen").then((m) => ({ default: m.AccountDeletedScreen })),
)

const Login = lazyRoute(() => import("./pages/Auth/Login"))
const Register = lazyRoute(() => import("./pages/Auth/Register"))
const ForgotPassword = lazyRoute(() => import("./pages/Auth/ForgotPassword"))
const ResetPassword = lazyRoute(() => import("./pages/Auth/ResetPassword"))
const AuthCallback = lazyRoute(() => import("./pages/Auth/AuthCallback"))
const AcceptInvite = lazyRoute(() => import("./pages/Invite/AcceptInvite"))
// The public landing is its own chunk (it carries the animation library a
// signed-in dashboard never uses). For a visitor with no stored session it is
// requested together with the dashboard chunk, so the landing costs no extra
// round trip; a signed-in reader never downloads it.
const DashboardPage = lazyRoute(() => {
  // A failed prefetch is not an error: the landing's own lazy load retries
  // (and recovers from a stale deploy) when it is actually rendered.
  if (!hasStoredSupabaseSession()) import("./pages/Dashboard/PublicLanding").catch(() => undefined)
  return import("./pages/Dashboard/DashboardPage")
})
const CoursesPage = lazyRoute(() => import("./pages/Courses/CoursesPage"))
const OrganizationPage = lazyRoute(() => import("./pages/Organization/OrganizationPage"))
const OrganizationsPage = lazyRoute(() => import("./pages/Organization/OrganizationsPage"))
const VerifyCertificatePage = lazyRoute(() => import("./pages/Verify/VerifyCertificatePage"))
const UnsubscribePage = lazyRoute(() => import("./pages/Unsubscribe/UnsubscribePage"))
const LegalDocumentPage = lazyRoute(() => import("./pages/Legal/LegalDocumentPage"))
const DmcaPage = lazyRoute(() => import("./pages/Legal/DmcaPage"))
const ProfilePage = lazyRoute(() => import("./pages/Profile/ProfilePage"))
const CourseDetail = lazyRoute(() => import("./pages/Course/CourseDetail"))
const ModuleView = lazyRoute(() => import("./pages/Course/ModuleView"))
const TeacherDashboard = lazyRoute(() => import("./pages/Teacher/TeacherDashboard"))
const CertificatesPage = lazyRoute(() => import("./pages/Certificates/CertificatesPage"))
const CourseEditor = lazyRoute(() => import("./pages/Teacher/CourseEditor"))
const ModuleEditor = lazyRoute(() => import("./pages/Teacher/ModuleEditor"))
const VedomostPage = lazyRoute(() => import("./pages/Teacher/vedomost/VedomostPage"))
const TeacherGradebook = lazyRoute(() => import("./pages/Teacher/TeacherGradebook"))
const GradingQueue = lazyRoute(() => import("./pages/Teacher/GradingQueue"))
const CertificateDocument = lazyRoute(() => import("./pages/Certificates/CertificateDocument"))
const TranscriptPage = lazyRoute(() => import("./pages/Certificates/TranscriptPage"))
const TeacherAnalytics = lazyRoute(() => import("./pages/Teacher/TeacherAnalytics"))
const StudentProgress = lazyRoute(() => import("./pages/Teacher/StudentProgress"))
const ChapterView = lazyRoute(() => import("./pages/Course/ChapterView"))
const ChapterEditor = lazyRoute(() => import("./pages/Teacher/ChapterEditor"))
const AdminDashboard = lazyRoute(() => import("./pages/Admin/AdminDashboard"))
const CohortDetailPage = lazyRoute(() => import("./pages/Admin/cohorts/CohortDetailPage"))
const CalendarPage = lazyRoute(() => import("./pages/Calendar/CalendarPage"))
const MyNotesPage = lazyRoute(() => import("./pages/Notes/MyNotesPage"))
const DailyChallengeArchivePage = lazyRoute(() => import("./pages/DailyChallengeArchive/DailyChallengeArchivePage"))
const DailyChallengeReviewPage = lazyRoute(() => import("./pages/Admin/dailyChallenge/DailyChallengeReviewPage"))
const DailyChallengeReviewDetailPage = lazyRoute(() => import("./pages/Admin/dailyChallenge/DailyChallengeReviewDetailPage"))

/**
 * Signed in on a public page (a password sign-in on /login): off to where
 * the person was going — the router state first, else the path kept across
 * a page load. Both stored copies are spent here either way, so the next
 * person to sign in on this browser is not sent to someone else's lesson.
 */
function ReturnFromPublic({ state }: { state: unknown }) {
  const target = returnPathFrom(state) ?? peekReturnPath() ?? "/"
  useEffect(() => {
    takeReturnPath()
  }, [])
  return <Navigate to={target} replace />
}

/**
 * a11y: after a client-side route change, move keyboard / screen-reader
 * focus to the ``#main-content`` landmark so the next Tab starts inside
 * the freshly-rendered page instead of wherever the clicked link left
 * it (often back at the top of the persistent Header). The initial mount
 * is skipped — a hard page load already lands focus at the document
 * start, and stealing it on first paint would fight the skip-link and
 * any autofocused field. ``preventScroll`` so focusing the landmark
 * doesn't yank the viewport; ``ScrollToTop`` owns scroll position.
 */
function useRouteFocus() {
  const { pathname } = useLocation()
  const isInitialMount = useRef(true)
  useEffect(() => {
    if (isInitialMount.current) {
      isInitialMount.current = false
      return
    }
    const main = document.getElementById("main-content")
    if (!main) return
    // Yield to a page that already placed focus inside itself. The register
    // form autofocuses its first field; before this check the landmark took
    // that focus back, and arriving at /register from /login left the cursor
    // out of the form a reader was about to type into.
    const active = document.activeElement
    if (active && active !== document.body && main.contains(active)) return
    main.focus({ preventScroll: true })
  }, [pathname])
}

type RouteMode = "private" | "public" | "open" | "teacher" | "admin" | "staff"

function Gate({ mode, children }: { mode: RouteMode; children: React.ReactNode }) {
  const { user, loading } = useAuth()
  const location = useLocation()
  // Published by ``useTeacherAgreement``, which owns the poll. Read here so a
  // teaching route is refused outright rather than merely covered by the
  // overlay: the overlay is what a person sees, and this is what happens if
  // they get past it — a deep link followed before the answer arrives, a
  // stale tab, anything that puts a /teacher route on screen underneath.
  const teacherAgreementOwed = useSyncExternalStore(
    subscribeTeacherAgreement,
    getTeacherAgreementOwed,
    getTeacherAgreementOwed,
  )
  if (loading) return <PageSpinner />
  // Anyone, signed in or not: the page decides what a guest may do. A
  // lesson is one — the course's first is open to a guest (guest_preview).
  if (mode === "open") return <>{children}</>
  if (mode === "public") {
    // Back to the page a private gate refused, once there is someone to
    // let in; the dashboard otherwise. See `lib/authRedirect.ts`.
    return user ? <ReturnFromPublic state={location.state} /> : <>{children}</>
  }
  if (!user) {
    return <Navigate to="/login" replace state={{ from: `${location.pathname}${location.search}` }} />
  }
  if (mode === "teacher" && !canTeach(user.role)) {
    return <DeniedRedirect />
  }
  if (mode === "teacher" && teacherAgreementOwed) {
    // Not ``DeniedRedirect``: they are not denied, they have not read the
    // thing yet, and the screen that says so is already up. Home is where
    // they land when they close it.
    return <Navigate to="/" replace />
  }
  if (mode === "admin" && !canDirect(user.role)) {
    return <DeniedRedirect />
  }
  if (mode === "staff" && !isPlatformStaff(user.role)) {
    return <DeniedRedirect />
  }
  return <>{children}</>
}

const AUTH_PATHS = [
  "/login",
  "/register",
  "/forgot-password",
  "/auth/reset-password",
  "/auth/callback",
  "/auth/confirm",
  "/invite/accept",
]

function AppRoutes() {
  const { loading, user } = useAuth()
  const location = useLocation()
  const { t } = useTranslation()
  const isAuthPage = AUTH_PATHS.some((p) => location.pathname.startsWith(p))
  usePageTitle()
  useCanonicalUrl()
  useLocaleSync()
  useTimeZoneSync()
  useClaimInvitations(!isAuthPage)
  useRouteFocus()
  // Grand tour lives here so it has access to React Router (for
  // programmatic navigation between steps) and AuthContext (for the
  // role gate). Mounts after auth is resolved; the hook itself gates
  // on userId so a logged-out render is a no-op. Don't mount it on
  // auth pages — the user isn't signed in there.
  useGrandTour()
  const accountDeleted = useSyncExternalStore(subscribeAccountDeleted, getAccountDeleted, getAccountDeleted)

  if (loading) {
    return <PageSpinner variant="screen" label={t("common.loading")} />
  }

  // An account its owner deleted: one screen, restore or sign out, in place
  // of the whole application — the profile says so when it loads, the API
  // says so to a tab that loaded the profile before the deletion.
  if (user && (user.deleted_at || accountDeleted)) {
    return (
      <Suspense fallback={<PageSpinner variant="screen" label={t("common.loading")} />}>
        <AccountDeletedScreen />
      </Suspense>
    )
  }

  if (isAuthPage) {
    return (
      <ErrorBoundary>
        <Suspense fallback={<PageSpinner />}>
          <Routes>
            <Route path="/login" element={<Gate mode="public"><Login /></Gate>} />
            <Route path="/register" element={<Gate mode="public"><Register /></Gate>} />
            <Route path="/forgot-password" element={<Gate mode="public"><ForgotPassword /></Gate>} />
            <Route path="/auth/reset-password" element={<ResetPassword />} />
            <Route path="/auth/callback" element={<AuthCallback />} />
            <Route path="/auth/confirm" element={<AuthCallback />} />
            {/* No <Gate> -- must render correctly for both an anonymous
                visitor (fresh invite link) and an authenticated one
                (back here from Google or the sign-in page). */}
            <Route path="/invite/accept" element={<AcceptInvite />} />
            <Route path="*" element={<Navigate to="/login" replace />} />
          </Routes>
        </Suspense>
      </ErrorBoundary>
    )
  }

  return (
    // Signed in, the shell is transparent over the body's own page colour
    // and carries `.app-canvas`, the sage light behind the application. Not
    // `isolate` with a solid fill: that made the shell a stacking context
    // and shut the toaster and the first-run gates, which render inside it,
    // under every Radix portal on `body` — a toast raised from a dialog
    // landed behind the dialog's veil. A guest's `/` is the landing, which
    // has its own scene and was measured for contrast without these pools.
    <div className={cn("app-shell min-h-screen flex flex-col text-ink", user ? "app-canvas" : "bg-surface")}>
      {/* Skip link — hidden until focused via Tab. First focusable element on
          every authenticated page so keyboard / screen-reader users can jump
          past the persistent Header + banners straight to page content. */}
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[100] focus:rounded-md focus:bg-brand focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-brand-foreground focus:shadow-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2"
      >
        {t("common.skipToContent")}
      </a>
      <ViewAsBanner />
      <Header />
      {/* A document changed in a way that changes nothing anybody agreed to.
          A strip rather than a modal, because nothing is being asked. */}
      <Suspense fallback={null}>
        <LegalNoticeBanner />
      </Suspense>
      <AnnouncementBanner />
      {/* ``flex-1`` alone: the shell is ``min-h-screen flex-col``, so main
          already fills whatever the header leaves.

          It also carried ``min-h-[calc(100dvh-header)]``, written for a
          footer that had to stay below the fold — and for a header of
          2.75/3rem. The footer left the application long ago and the header
          grew to 3.5/4rem plus its rule, so the calc made every page 17px
          taller than the window: a scrollbar on a dashboard that fits,
          «ползунок скрола активен и можно буквально пару пикселей скролить». */}
      {/* On a phone a signed-in page ends above the tab bar, not under it. */}
      <main
        id="main-content"
        tabIndex={-1}
        className={cn("flex-1 focus:outline-none", user && "pb-[calc(3.5rem+env(safe-area-inset-bottom))] md:pb-0")}
      >
        <ErrorBoundary>
          <Suspense fallback={<PageSpinner />}>
            <Routes>
              <Route path="/" element={<DashboardPage />} />
              <Route path="/dashboard" element={<Navigate to="/" replace />} />
              <Route path="/courses" element={<CoursesPage />} />
              {/* An organization's own page: public, where certificates point. */}
              <Route path="/o/:slug" element={<OrganizationPage />} />
              <Route path="/organizations" element={<OrganizationsPage />} />
              {/* Public. A policy you can only read after accepting it is not
                  a policy, and the consent checkbox has been naming these two
                  documents since long before they existed. */}
              {/* Public, and deliberately so: the reader is whoever was
                  handed the certificate. The number printed on every
                  certificate points here. */}
              <Route path="/verify" element={<VerifyCertificatePage />} />
              <Route path="/verify/:certificateNumber" element={<VerifyCertificatePage />} />
              {/* Public: the link at the foot of a course mail lands here,
                  often on a phone that has never signed in. */}
              <Route path="/unsubscribe" element={<UnsubscribePage />} />
              <Route path="/privacy" element={<LegalDocumentPage slug="privacy" />} />
              <Route path="/terms" element={<LegalDocumentPage slug="terms" />} />
              {/* Public like the other two: somebody deciding whether to accept
                  a teaching role has to be able to read what it binds them to
                  before they are standing in front of the checkbox. */}
              <Route path="/teacher-terms" element={<LegalDocumentPage slug="teacher-terms" />} />
              {/* Public for the same reason: a director is asked to bind a
                  whole school to this, and has to be able to read it first. */}
              <Route path="/school-agreement" element={<LegalDocumentPage slug="school-agreement" />} />
              {/* Linked from the privacy policy; read, never signed. */}
              <Route path="/privacy/providers" element={<LegalDocumentPage slug="providers" />} />
              {/* Public for the same reason. The person who needs it is a
                  publisher who has never heard of Equip and has no account
                  to sign into; a takedown procedure behind a login is not
                  one somebody can use. */}
              <Route path="/dmca" element={<DmcaPage />} />
              <Route path="/profile" element={<Gate mode="private"><ProfilePage /></Gate>} />
              <Route path="/calendar" element={<Gate mode="private"><CalendarPage /></Gate>} />
              <Route path="/notes" element={<Gate mode="private"><MyNotesPage /></Gate>} />
              <Route path="/daily-challenge/archive" element={<Gate mode="private"><DailyChallengeArchivePage /></Gate>} />
              <Route path="/certificates" element={<Gate mode="private"><CertificatesPage /></Gate>} />
              {/* No <Gate>: a course page is open to anyone, as the landing FAQ
                  promises; enrolling, lessons and progress still need an
                  account (the lesson routes below are private). CourseDetail
                  has its signed-out path — NotEnrolledView asks to sign in. */}
              <Route path="/courses/:id" element={<CourseDetail />} />
              <Route path="/courses/:courseId/modules/:moduleId" element={<Gate mode="private"><ModuleView /></Gate>} />
              {/* A lesson is addressed by its course, because that is what it
                  belongs to — a module is only a grouping, and one a teacher
                  may add or drop after the link was sent. The module-shaped
                  address below stays: bookmarks, e-mails and the readiness
                  checklist point at it, and it resolves to the same screen. */}
              <Route path="/courses/:courseId/chapters/:chapterId" element={<Gate mode="open"><ChapterView /></Gate>} />
              <Route path="/courses/:courseId/modules/:moduleId/chapters/:chapterId" element={<Gate mode="open"><ChapterView /></Gate>} />
              <Route path="/teacher" element={<Gate mode="teacher"><TeacherDashboard /></Gate>} />
              <Route path="/teacher/courses/:courseId" element={<Gate mode="teacher"><CourseEditor /></Gate>} />
              <Route path="/teacher/courses/:courseId/modules/:moduleId/edit" element={<Gate mode="teacher"><ModuleEditor /></Gate>} />
              <Route path="/teacher/courses/:courseId/chapters/:chapterId/edit" element={<Gate mode="teacher"><ChapterEditor /></Gate>} />
              <Route path="/teacher/courses/:courseId/modules/:moduleId/chapters/:chapterId/edit" element={<Gate mode="teacher"><ChapterEditor /></Gate>} />
              <Route path="/teacher/courses/:courseId/analytics" element={<Gate mode="teacher"><TeacherAnalytics /></Gate>} />
              <Route path="/certificates/transcript" element={<Gate mode="private"><TranscriptPage /></Gate>} />
              <Route path="/certificates/:certificateId" element={<Gate mode="private"><CertificateDocument /></Gate>} />
              <Route path="/teacher/review" element={<Gate mode="teacher"><GradingQueue /></Gate>} />
              {/* The queue's first address, kept so a bookmark still lands. */}
              <Route path="/teach/grading" element={<Gate mode="teacher"><Navigate to="/teacher/review" replace /></Gate>} />
              <Route path="/teacher/courses/:courseId/gradebook" element={<Gate mode="teacher"><TeacherGradebook /></Gate>} />
              <Route path="/teacher/courses/:courseId/progress" element={<Gate mode="teacher"><StudentProgress /></Gate>} />
              <Route path="/teacher/courses/:courseId/vedomost" element={<Gate mode="teacher"><VedomostPage /></Gate>} />
              <Route path="/admin" element={<Gate mode="admin"><AdminDashboard /></Gate>} />
              <Route path="/admin/cohorts/:cohortId" element={<Gate mode="admin"><CohortDetailPage /></Gate>} />
              <Route path="/admin/daily-challenge/review" element={<Gate mode="staff"><DailyChallengeReviewPage /></Gate>} />
              <Route path="/admin/daily-challenge/review/:questionId" element={<Gate mode="staff"><DailyChallengeReviewDetailPage /></Gate>} />
              <Route path="*" element={<NotFound />} />
            </Routes>
          </Suspense>
        </ErrorBoundary>
      </main>
      {/* No footer in the application shell.
       *
       * There was an inverted colophon under every screen — a serif wordmark,
       * a tagline and a right-aligned link list, on the dashboard, inside a
       * chapter, under the grading queue. Vercel's dashboard has no footer.
       * Linear's app has no footer. Notion has no footer. A footer is a
       * marketing-page organ, and bolting one under an application is the
       * clearest way to make the application look like a 2013 website.
       *
       * `Footer` still exists and is rendered by `PublicLanding`, which is the
       * page it was written for. The two legal documents it used to carry are
       * now in the account menu, where a signed-in person would look for them
       * anyway. */}
      {user && <MobileTabBar user={user} isTeacher={canTeach(user.role)} />}
      <ScrollToTop aboveTabBar={Boolean(user)} />
      <Toaster />
      {/* First-run gate: Privacy Policy + Quick Setup, blocking until
          the user accepts and finishes (or skips setup). Mounted
          after the main tree so its overlay sits above everything in
          DOM order; the explicit z-index in the component is the
          actual stacking source of truth.
          Signed-in only: for a guest it renders nothing and asks nothing
          (`if (!userId) return null`), yet mounting it fetched its chunk and
          the animation library behind it, ~45 kB gzip, on every guest page. */}
      {user && (
        <Suspense fallback={null}>
          <FirstRunFlow />
        </Suspense>
      )}
      {/* Congratulation and gate in one, the moment somebody becomes a
          teacher. Sits one z-index below the first-run gate and hides itself
          while that one is up, so a brand-new teacher is asked to consent
          before being congratulated. */}
      <Suspense fallback={null}>
        <TeacherAgreementGate />
      </Suspense>
    </div>
  )
}
export default function App() {
  return (
    <BrowserRouter>
      <ThemeProvider>
        <AuthProvider>
          <ConfirmProvider>
            <TooltipProvider>        
              <AppRoutes />
            </TooltipProvider>      
          </ConfirmProvider>
        </AuthProvider>
      </ThemeProvider>
    </BrowserRouter>
  )
}
