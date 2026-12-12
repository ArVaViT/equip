import type { ChapterType } from '@/lib/chapterTypes'
import type { SupportedLocale } from '@/i18n/config'

export type UserRole = 'admin' | 'director' | 'teacher' | 'student'
/**
 * The language on a profile.
 *
 * Was a hand-written `'ru' | 'en'` and stayed that way through the
 * release that added German and Ukrainian — so TypeScript had no idea
 * those were possible values, and every place that switched on a
 * profile's locale was being checked against a set two languages short.
 * Now it follows `SUPPORTED_LOCALES`, which the rest of the i18n layer
 * already derives from, and adding the fifth language updates this with
 * it.
 */
type PreferredLocale = SupportedLocale

/**
 * Single source of truth for role string literals. Use ``ROLES.ADMIN``
 * etc. instead of the bare ``"admin"`` everywhere — a typo in
 * ``"adimn"`` is caught by TypeScript at the call site, whereas the
 * bare string silently fails the role check.
 *
 * Mirrors the ``UserRole`` union (which mirrors the Pydantic
 * Literal that mirrors the Postgres CHECK constraint on
 * ``profiles.role``). All four representations stay in lockstep.
 */
export const ROLES = {
  /** Platform staff: the translation queue, users, health, the audit log. */
  ADMIN: 'admin',
  /** An organization's own administrator: its cohorts, ведомости, invitations, certificates, settings. */
  DIRECTOR: 'director',
  TEACHER: 'teacher',
  STUDENT: 'student',
} as const satisfies Record<string, UserRole>

/**
 * The role a person holds inside one organization — a row of
 * ``organization_members``, not the platform-wide ``UserRole``. Platform
 * ``admin`` is deliberately not one: it is a role over the platform.
 * ``profiles.role`` (``User.role``) mirrors the highest active membership.
 *
 * Mirrors ``MembershipRole`` / ``MembershipStatus`` / ``MembershipSource``
 * in ``backend/app/models/organization.py`` and the CHECK constraints on
 * ``organization_members``. All four representations stay in lockstep.
 */
export type MembershipRole = 'director' | 'teacher' | 'student'
export type MembershipStatus = 'active' | 'suspended'
/** How the person got into the organization. */
export type MembershipSource = 'invitation' | 'join_link' | 'appointment' | 'migration'

export const MEMBERSHIP_ROLES = {
  DIRECTOR: 'director',
  TEACHER: 'teacher',
  STUDENT: 'student',
} as const satisfies Record<string, MembershipRole>

export const MEMBERSHIP_STATUSES = {
  ACTIVE: 'active',
  SUSPENDED: 'suspended',
} as const satisfies Record<string, MembershipStatus>

export const MEMBERSHIP_SOURCES = {
  INVITATION: 'invitation',
  JOIN_LINK: 'join_link',
  APPOINTMENT: 'appointment',
  MIGRATION: 'migration',
} as const satisfies Record<string, MembershipSource>

export interface User {
  id: string
  email: string
  full_name: string | null
  avatar_url: string | null
  role: UserRole
  preferred_locale: PreferredLocale
  /**
   * Whether anybody actually chose that language.
   *
   * `default` means the column simply had to hold a value — a Google
   * sign-up carries no locale into the signup trigger, so the profile
   * is created Russian regardless of what the person was reading. Left
   * optional so an older cached profile shape does not break typing;
   * absent is treated as `chosen`, which is the safe reading (never
   * overwrite what might be a real preference).
   */
  locale_source?: 'default' | 'detected' | 'chosen'
  created_at: string
  updated_at: string
  // Present on the admin user-list rows; non-null when the account is
  // soft-deleted (deactivated). Optional because the current-user profile
  // shape doesn't always carry it.
  deactivated_at?: string | null
  /**
   * When the person deleted the account themselves (`DELETE /users/me`).
   * Set, the application is replaced by the restore screen. Optional for
   * the same reason as `deactivated_at`.
   */
  deleted_at?: string | null
  /**
   * When the first-run flow was finished, on any device. `null` means it has
   * not been and the flow shows; the browser's own flag is a cache of this.
   * Optional because an older cached profile shape may not carry it — absent
   * reads as `null`.
   */
  onboarding_completed_at?: string | null
  /** IANA zone the person reads times in; `null` until one is known. */
  time_zone?: string | null
  /** As `locale_source`: `chosen` is never overwritten by the browser's zone. */
  time_zone_source?: 'default' | 'detected' | 'chosen'
  /** Reserved until phone verification exists; the client cannot write it. */
  phone?: string | null
  /** Optional personal details, written by the person themselves. */
  birth_date?: string | null
  country_code?: string | null
  region?: string | null
  city?: string | null
  church?: string | null
  /** Kinds of course mail this person turned off. Empty or absent: all of it. */
  email_off?: MailKind[]
}

/**
 * Course mail a person can turn off — the kinds the privacy policy names,
 * the same list `profiles_email_off_check` holds. Account mail (sign-in,
 * password, invitations) is not one of them: it cannot be turned off.
 */
export const MAIL_KINDS = ["work_returned", "certificate_decided", "session_starting", "deadline_moved", "announcement"] as const
export type MailKind = (typeof MAIL_KINDS)[number]

export interface Course {
  id: string
  /** The lesson a guest may read before signing up; set only on a guest's course page. */
  preview_chapter_id?: string | null
  title: string
  description: string | null
  image_url: string | null
  // 'publishing' is a course the teacher has sent out that is not in the
  // catalog yet: some language does not have it, or a translation is
  // waiting on a person. Invisible to students — every check compares
  // against 'published' — and promoted by the translation worker once
  // every language has it.
  status: 'draft' | 'publishing' | 'published'
  // Controls enrollment policy independently from `status` (ADR-010):
  // - 'public'    catalog enroll button works (subject to enrollment_start/end)
  // - 'institute' enroll button is shown disabled with the
  //              'Доступно только по приглашению' label
  /** The organization the course belongs to, as catalog cards show it. */
  organization_name?: string | null
  organization_slug?: string | null
  access_mode: 'public' | 'institute'
  /**
   * Whether the reader may edit this course — its author, or platform
   * staff. Decided by the server (`is_owner_or_admin`), so the page never
   * has to know who the author is; absent on list shapes.
   */
  viewer_can_edit?: boolean
  /**
   * The author's account id. The course page sends it only to the reader
   * who may edit; a guest or a student reads `null`. Nothing on the client
   * decides ownership from it — that is `viewer_can_edit`.
   */
  created_by?: string | null
  created_at: string
  updated_at: string
  deleted_at: string | null
  enrollment_start: string | null
  enrollment_end: string | null
  modules?: Module[]
  /**
   * The course's lessons that are in **no** module — never the grouped ones,
   * which live under `modules[].chapters`. The server enforces the split, so
   * the two lists are a partition: joining them yields every live lesson
   * exactly once. Read both through `readCourseStructure` rather than by
   * hand; the catalog list endpoints omit this field entirely.
   */
  chapters?: Chapter[]
  /**
   * Lessons and modules in the course, counted by the server rather than
   * measured off the lists above — which is why they are right on a catalog
   * card, where no lesson row was ever fetched. Absent (or null) means this
   * endpoint did not count; that is not zero, and must not be shown as zero.
   */
  chapter_count?: number | null
  module_count?: number | null
}

export interface Module {
  id: string
  course_id: string
  title: string
  description: string | null
  order_index: number
  due_date: string | null
  chapters?: Chapter[]
  /** Soft-delete stamp. The API filters deleted modules out before they get
   *  here; declared so that the one reader of course shape can refuse a row
   *  that still carries it. */
  deleted_at?: string | null
}

export interface Chapter {
  id: string
  /** The course the lesson belongs to. Always set: a lesson is a lesson of a
   *  course, whether or not a module happens to group it. */
  course_id: string
  /**
   * The module grouping this lesson, or `null` when nothing groups it — the
   * ordinary shape for a short course, and what a lesson falls back to when
   * the module around it is deleted.
   */
  module_id: string | null
  title: string
  order_index: number
  chapter_type: ChapterType
  requires_completion: boolean
  is_locked: boolean
  /** Soft-delete stamp; see `Module.deleted_at`. */
  deleted_at?: string | null
}

export interface Enrollment {
  id: string
  user_id: string
  course_id: string
  cohort_id: string | null
  enrolled_at: string
  /** Assessment only — quizzes, exams and assignments. Reading does not
   *  move it, by design; see ``pages/Course/moduleProgress.ts``. */
  progress: number
  /** The other half of the story, so a dashboard showing only the
   *  percentage cannot report 0% to somebody who has read the whole
   *  course. Both default to 0 for a course with nothing to read. */
  chapters_read: number
  chapters_to_read: number
  course?: Course
}

export interface StudentGrade {
  id: string
  student_id: string
  course_id: string
  /** Символ ручной оценки в схеме курса: «A», «5», «pass». Свободный текст
   *  больше не хранится — «Aa+» непредставимо (D7). */
  override_code: string | null
  /** Числовая ручная оценка — только для процентной схемы. */
  override_score: number | null
  /** Что насчитала система в момент простановки ручной оценки: оба числа
   *  показываются рядом, чтобы правка руками была видна как правка. */
  computed_score: number | null
  /** Необязательное обоснование, видно директору. */
  reason: string | null
  comment: string | null
  graded_by: string
  graded_at: string
  updated_at: string
}

export interface GradingConfig {
  quiz_weight: number
  assignment_weight: number
  participation_weight: number
}

/** Mirrors `GradingScheme` in `backend/app/services/grading_scheme.py`. */
export const GRADING_SCHEMES = ["pass_fail", "percent", "five_point", "letter"] as const
export type GradingScheme = (typeof GRADING_SCHEMES)[number]

/**
 * How one course is graded, as `GET /grades/course/{id}/scheme` answers it.
 *
 * `bands` is `[floor, symbol]`, highest floor first, and empty for the two
 * schemes that have none (`pass_fail`, `percent`). Decimals arrive as strings.
 */
export interface GradingSchemeResponse {
  grading_scheme: string
  pass_threshold: string
  bands: [string, string][]
  /** «With honors» for a top-band result. Meaningful only when `bands` is non-empty. */
  with_honors?: boolean
}

/** Scheme and pass line, written together or not at all (D8.1). */
export interface GradingSchemeUpdate {
  grading_scheme: GradingScheme
  pass_threshold: number
  reason?: string
}

export interface GradeBreakdown {
  quiz_avg: number
  quiz_weighted: number
  assignment_avg: number
  assignment_weighted: number
  participation_pct: number
  /** Retired as a weighted category (D5) — always 0, kept for wire compatibility. */
  participation_weighted: number
  final_score: number
  letter_grade: string
  /** Weights the score was actually computed from: an empty category drops out
   *  and hands its weight to the other one. Equal to the configured weights
   *  when both categories have items. */
  effective_quiz_weight: number
  effective_assignment_weight: number
  /** Содержит ли курс элементы каждого вида — отдельный факт от весов:
   *  задания могут быть, но пока ничего не весить, потому что не проверены. */
  has_quiz_items: boolean
  has_assignment_items: boolean
  /** Whether **this student** has at least one marked piece of work in each
   *  category. Separates "0% because they got it wrong" from "0% because
   *  nobody has read theirs" — identical arithmetic, opposite meanings, and
   *  only one of them belongs on a screen as a number. Per student, unlike the
   *  course-wide liveness that drives weight redistribution. */
  student_has_quiz_marks: boolean
  student_has_assignment_marks: boolean
  /** Есть ли главы, предназначенные для оценивания. Глава типа «тест»
   *  существует сразу, а сам тест сохраняется только с вопросами — курс в
   *  процессе сборки имеет главы, но не имеет оцениваемых элементов. */
  has_gradable_chapters: boolean
  /** True when the effective weights differ from the configured ones, so the
   *  UI can explain why instead of showing a number that contradicts the
   *  settings page. */
  weights_redistributed: boolean
  /** `completion_pass` — the course has nothing gradable; `final_score` and
   *  `letter_grade` carry no meaning.
   *  `not_assessed` — every item this student owed was excused, so there is no
   *  denominator left. Distinct from `completion_pass`: excusing an item also
   *  completes its chapter, so these students sit at progress 100 and reading
   *  them as "passed by completion" would certify a course nobody graded. */
  /** «Текущая» — the same marks over only the work that has been marked.
   *  `final_score` counts outstanding work as zero. Both, always as a pair
   *  (D10): one without the other is how a student and a teacher end up with
   *  two numbers neither can explain. */
  current_score: number
  current_letter_grade: string
  scores_differ: boolean
  result_state:
    | "graded"
    | "completion_pass"
    | "not_graded_yet"
    | "zero_weighted"
    | "not_assessed"
}

export interface StudentCalculatedGrade {
  student_id: string
  student_name: string | null
  student_email: string
  breakdown: GradeBreakdown
  manual_grade: string | null
}

export interface GradeSummaryResponse {
  course_id: string
  config: GradingConfig
  students: StudentCalculatedGrade[]
  /** How this course is graded, and the bands its symbols are read against —
   *  sent so the client renders from the school's own scale instead of a
   *  hardcoded copy of A–F. `[floor, symbol]`, highest floor first. */
  grading_scheme: string
  bands: [string, string][]
  /** null — усреднять нечего: курс без оцениваемого или ещё не проверенный. */
  class_average: number | null
}

export interface Announcement {
  id: string
  title: string
  content: string
  course_id: string | null
  created_by: string
  created_at: string
  updated_at: string
}

interface QuizOption {
  id: string
  question_id: string
  option_text: string
  is_correct?: boolean
  order_index: number
}

export type QuizQuestionType = 'multiple_choice' | 'true_false' | 'short_answer' | 'essay'

export interface QuizQuestion {
  id: string
  quiz_id: string
  question_text: string
  question_type: QuizQuestionType
  order_index: number
  points: number
  min_words: number | null
  /** Why the right answer is right. The teacher's routes only: the quiz a
   *  student answers never carries it (see `QuizAnswerResult.explanation`). */
  explanation?: string | null
  options: QuizOption[]
}

export interface Quiz {
  id: string
  chapter_id: string
  title: string
  description: string | null
  quiz_type: 'quiz' | 'exam'
  max_attempts: number | null
  passing_score: number
  questions: QuizQuestion[]
  created_at: string
}

export interface QuizAnswerResult {
  id: string | null
  question_id: string
  selected_option_id: string | null
  text_answer: string | null
  is_correct: boolean | null
  points_earned: number
  grader_comment: string | null
  correct_option_id: string | null
  /** The teacher's explanation, in the reader's language. Sent with a
   *  finished attempt under the rule `correct_option_id` is (never on an
   *  exam); absent where there is none or it is not translated yet. */
  explanation?: string | null
}

export interface PendingAnswer {
  answer_id: string
  attempt_id: string
  question_id: string
  question_text: string
  question_type: QuizQuestionType
  max_points: number
  min_words: number | null
  text_answer: string | null
  points_earned: number
  grader_comment: string | null
  student_id: string
  student_name: string | null
  student_email: string
  submitted_at: string | null
  /** The attempt came in after its module's due date. Derived by the server;
   *  absent on objects the client assembles itself (2026-10-03). */
  is_late?: boolean
}

export interface QuizAttempt {
  id: string
  quiz_id: string
  user_id: string
  score: number | null
  max_score: number | null
  passed: boolean | null
  started_at: string
  completed_at: string | null
  answers?: QuizAnswerResult[]
  /** Completed after the module's due date — see `PendingAnswer.is_late`. */
  is_late?: boolean
}

export interface Assignment {
  id: string
  chapter_id: string
  title: string
  description: string | null
  max_score: number
  due_date: string | null
  created_at: string
}

export interface AssignmentSubmission {
  id: string
  assignment_id: string
  student_id: string
  content: string | null
  file_url: string | null
  /** The file uploaded into the private `submissions` bucket — all three or
   *  none. The client signs a URL on every click; nothing is stored. */
  file_bucket?: string | null
  file_path?: string | null
  file_name?: string | null
  submitted_at: string
  status: 'submitted' | 'graded' | 'returned'
  grade: number | null
  feedback: string | null
  graded_by: string | null
  graded_at: string | null
  /** Handed in after the assignment's `due_date`. Derived by the server from
   *  `submitted_at` against the deadline; late work is accepted and marked,
   *  what it costs is the teacher's call (2026-10-03). */
  is_late?: boolean
}

export interface Certificate {
  id: string
  user_id: string
  course_id: string | null
  archived_course_title?: string | null
  issued_at: string | null
  /** `YYYY-MM-DD` on the issuing school's clock — the date every surface prints. */
  issued_on?: string | null
  certificate_number: string | null
  status: 'pending' | 'teacher_approved' | 'approved' | 'rejected'
  requested_at: string | null
  teacher_approved_at?: string | null
  teacher_approved_by?: string | null
  admin_approved_at?: string | null
  admin_approved_by?: string | null
  // Enrichment populated by the pending-cert listing endpoints
  // (teacher + admin panels); absent on the slim "/my" + course-detail
  // payloads. Optional because every other consumer ignores them.
  student_name?: string | null
  student_email?: string | null
  course_title?: string | null
  teacher_approver_name?: string | null
  /** The letterhead, frozen at issuance and never re-read. A school that
   *  renames itself does not rewrite what it already certified. */
  school_name?: string | null
  school_city?: string | null
  teacher_name?: string | null
  /** The result this certificate was issued on, frozen at issuance (M6).
   *  NULL on certificates issued before the platform kept it. */
  grading_scheme?: string | null
  official_code?: string | null
  official_score?: string | number | null
  graded_via?: 'computed' | 'override' | 'completion' | null
  /** «With honors», decided at issuance and never recomputed. */
  with_honors?: boolean
  /** Hours the course carried when this was issued. */
  academic_hours?: number | null
  /** What still stands between this student and the certificate they asked
   *  for (D9). Present only on the pending listings a reviewer sees; empty
   *  means the request is earned. */
  blockers?: CertificateBlocker[]
}

export type BlockType = 'text' | 'quiz' | 'assignment' | 'file'

export interface ChapterBlock {
  id: string
  chapter_id: string
  block_type: BlockType
  order_index: number
  content: string | null
  quiz_id: string | null
  assignment_id: string | null
  file_bucket: string | null
  file_path: string | null
  file_name: string | null
}

export interface CourseReview {
  id: string
  user_id: string
  course_id: string
  rating: number
  comment: string | null
  created_at: string
  reviewer_name?: string | null
}

export interface Cohort {
  id: string
  name: string
  start_date: string
  end_date: string
  enrollment_start: string | null
  enrollment_end: string | null
  // Mirrors backend `CohortStatus` literal + Postgres `cohorts_status_check`.
  // `archived` is in the type for completeness with the DB CHECK; no UX
  // sets it today.
  status: 'upcoming' | 'active' | 'completed' | 'archived'
  max_students: number | null
  created_by: string | null
  created_at: string
  updated_at: string | null
  // Computed on the server from cohort_courses + enrollments — see ADR-010.
  course_ids: string[]
  student_count: number
  /** The window's days, `YYYY-MM-DD` on the school's clock — the same for
   *  every reader. The instants above stay for everything that is not a date. */
  start_on?: string | null
  end_on?: string | null
  enrollment_start_on?: string | null
  enrollment_end_on?: string | null
}

// InvitationRole deliberately excludes 'admin' -- mirrors the backend
// Pydantic Literal["teacher", "student"] and the Postgres CHECK
// constraint on invitations.role. An invite can never grant admin.
export type InvitationRole = 'teacher' | 'student'
// 'fulfilled': the person got what the invitation offered without using its
// link (enrolled, joined, signed up) -- set by the database, migration
// 20260917023526. 'accepted': they used the link.
export type InvitationStatus = 'pending' | 'accepted' | 'revoked' | 'fulfilled'

export const INVITATION_STATUSES = {
  PENDING: 'pending',
  ACCEPTED: 'accepted',
  REVOKED: 'revoked',
  FULFILLED: 'fulfilled',
} as const satisfies Record<string, InvitationStatus>

export interface Invitation {
  id: string
  email: string
  role: InvitationRole
  status: InvitationStatus
  invited_by: string | null
  created_at: string | null
  accepted_at: string | null
  fulfilled_at?: string | null
  expires_at: string
  // Derived server-side: a 'pending' row past expires_at. Only
  // meaningful when status === 'pending'.
  is_expired: boolean
  // When the sender stated this person is 13 or older. Null on an
  // invitation written before the statement was asked for — a record of
  // nothing, which is the honest value; it is never backfilled.
  age_attested_at?: string | null
  /** What accepting grants: an account only, a place in the school, or a
   *  course seat. Older clients read every row as the school's. */
  scope?: "platform" | "organization" | "course"
  course_id?: string | null
  /** Where it leads, by name — filled by the list route, for the list only. */
  organization_name?: string | null
  course_title?: string | null
}

/**
 * The kinds the backend actually writes — mirrors `NOTIFICATION_TYPES` in
 * `backend/app/schemas/notification.py`.
 *
 * `retake_requested` was missing from both sides, and on the server side its
 * absence made `GET /api/v1/notifications` answer 500 for every user holding
 * one. `course_update` and `enrollment_confirmed` were the opposite mistake:
 * declared here and emitted by nothing.
 */
export type NotificationType =
  | 'certificate_approved'
  | 'certificate_rejected'
  | 'assignment_graded'
  | 'new_announcement'
  | 'new_event'
  | 'event_rescheduled'
  | 'recording_ready'
  | 'event_reminder'
  | 'retake_requested'
  | 'invitation_unanswered'

export interface Notification {
  id: string
  user_id: string
  /**
   * Deliberately widened past `NotificationType`: the server no longer
   * validates this on read, so a kind added by a newer backend must render
   * rather than break the list. `NOTIFICATION_ICONS` falls back to a bell.
   */
  type: NotificationType | (string & {})
  title: string
  message: string
  link: string | null
  is_read: boolean
  created_at: string
  metadata: Record<string, unknown> | null
}

export interface NotificationListResponse {
  items: Notification[]
  total: number
  page: number
  page_size: number
}

export interface AuditLogEntry {
  id: string
  user_id: string | null
  action: string
  resource_type: string
  resource_id: string
  details: Record<string, unknown> | null
  created_at: string
}

export interface AuditLogPage {
  items: AuditLogEntry[]
  total: number
  page: number
  page_size: number
}

export interface Profile {
  id: string
  email: string
  full_name: string | null
  avatar_url: string | null
  role: UserRole
  preferred_locale: PreferredLocale
  created_at: string
  updated_at: string | null
  onboarding_completed_at?: string | null
  time_zone?: string | null
  time_zone_source?: 'default' | 'detected' | 'chosen'
  phone?: string | null
  birth_date?: string | null
  country_code?: string | null
  region?: string | null
  city?: string | null
  church?: string | null
  email_off?: MailKind[]
}

type CalendarEventType = 'deadline' | 'live_session' | 'exam' | 'other'
type CalendarEventSource = 'module_deadline' | 'assignment_deadline' | 'course_event' | 'cohort_start' | 'cohort_end'

export interface CalendarEvent {
  id: string
  title: string
  description: string | null
  event_type: CalendarEventType
  event_date: string
  /** Where a live session happens. Only a `course_event` can carry one;
   *  the two deadline sources are always `null`. Render the join action
   *  on this being present, never on `event_type`. */
  meeting_url: string | null
  /** Where to watch it afterwards, once the teacher has added it. */
  recording_url?: string | null
  /** Minutes, when the event is a span (a class, an exam) and its teacher
   *  gave a length. Absent on deadlines and on events from before lengths. */
  duration_minutes?: number | null
  /** Shared by the occurrences of one weekly series. */
  series_id?: string | null
  /** This lesson's place in its series (1-based) and the series' length,
   *  from the server — the client may not hold the whole series. */
  series_index?: number | null
  series_count?: number | null
  /** Where a deadline leads: the lesson to open (a module's first, or the
   *  one holding the assignment), and the assignment itself when it is one. */
  chapter_id?: string | null
  assignment_id?: string | null
  /** A day rather than a moment — a group's first or last day. Shown as
   *  "all day", never as 00:00. */
  all_day?: boolean
  /** The `YYYY-MM-DD` of an all-day item, fixed on the server for every
   *  reader. Filed under this day, never under the instant's day here. */
  day?: string | null
  course_id: string
  course_title: string | null
  source: CalendarEventSource
}

/**
 * One heading on a teacher's board — the report's own grouping, which is not
 * quite the course's: a module, or the stand-in group holding the lessons
 * that are in no module.
 *
 * The stand-in has `id === UNGROUPED_GROUP_ID` (see `lib/courseStructure`),
 * an empty `title` — the screen supplies the wording — and an `order_index`
 * that is its rank in the course's reading order (where its first lesson
 * stands). It appears only when the course actually has a loose lesson.
 */
export interface CourseGroupInfo {
  id: string
  title: string
  order_index: number
  is_ungrouped: boolean
}

export interface StudentChapterInfo {
  id: string
  title: string
  /**
   * Which heading on the board holds this lesson. Never null here, unlike
   * `Chapter.module_id`: the report substitutes `UNGROUPED_GROUP_ID` for a
   * lesson in no module, so every value is a key in the response's `modules`
   * and a board can group by it without a special case.
   */
  module_id: string
  chapter_type: ChapterType
  requires_completion: boolean
  completed: boolean
  /** How the chapter came to be complete. `excused` means a teacher waived the
   *  work — the tick is the same green as any other, so only this tells them
   *  apart, and a certificate gets signed on the difference. */
  completed_by: 'teacher' | 'self' | 'quiz' | 'excused' | null
  /** `awaiting_grading` — the attempt is in, but its open answers are still
   *  unread, so `score` is a running total and not a result. Rendering it as
   *  an ordinary mark shows a teacher a red 0% for work nobody has looked at. */
  quiz_result: {
    score: number
    max_score: number
    passed: boolean
    awaiting_grading?: boolean
  } | null
  assignment_result: { status: string; grade: number | null; max_score: number } | null
  /** The piece of work behind this chapter, present whether or not the student
   *  ever touched it — which is exactly when a teacher reaches for an
   *  exemption, and exactly when the result blocks above are null. */
  gradable_item: { type: 'quiz' | 'assignment'; id: string } | null
}

/** One waiver: this student does not owe this piece of work (D6). */
export interface GradeExemption {
  id: string
  student_id: string
  course_id: string
  item_type: 'quiz' | 'assignment'
  item_id: string
  reason: string | null
  created_by: string | null
  created_at: string | null
}

export interface StudentQuizResult {
  chapter_title: string
  chapter_id: string
  quiz_id: string
  score: number
  max_score: number
  passed: boolean
  attempts_used: number
}

export interface StudentAssignmentResult {
  chapter_title: string
  chapter_id: string
  title: string
  status: string
  grade: number | null
  max_score: number
}

/**
 * Lightweight per-student summary row for the progress-board LIST. The heavy
 * per-chapter breakdown + quiz/assignment result arrays are NOT here — they're
 * fetched per student via ``getStudentProgressDetail`` when a row expands. The
 * averages are computed server-side so the board never has to hold every
 * student's full result set in memory.
 */
export interface StudentProgressEntry {
  id: string
  full_name: string
  email: string
  enrolled_at: string | null
  progress: number
  chapters_completed: number
  total_chapters: number
  /** Category averages, present only once something in that category has
   *  actually been marked. `null` means "nobody has read it yet" — a distinct
   *  fact from 0%, which on a teacher's board reads as failure. */
  quiz_avg: number | null
  assignment_avg: number | null
  /** The official weighted grade, from the same service the gradebook uses
   *  (D14). `null` whenever `result_state` says there is no honest number. */
  overall_grade: number | null
  /** «Текущая» beside «итоговая» — see `GradeBreakdown.current_score`. */
  current_grade: number | null
  current_letter_grade: string | null
  scores_differ: boolean
  /** The hand-set grade, when a teacher set one. The override IS the official
   *  grade (D7), so it wins the display; the computed number stays beside it
   *  rather than being replaced, because seeing the pair is the point. */
  manual_grade: string | null
  result_state: GradeBreakdown["result_state"]
  letter_grade: string | null
  last_activity: string | null
}

/** Per-student detail fetched lazily on progress-board row expansion. */
export interface StudentProgressDetail {
  student_id: string
  chapters: StudentChapterInfo[]
  quiz_results: StudentQuizResult[]
  assignment_results: StudentAssignmentResult[]
}

/** One row of the gradebook spreadsheet: a student + their full chapter matrix. */
interface StudentGradebookEntry {
  id: string
  full_name: string
  email: string
  progress: number
  chapters_completed: number
  total_chapters: number
  chapters: StudentChapterInfo[]
}

/**
 * Full students x chapters matrix for the gradebook. Distinct from the slim
 * ``StudentProgressResponse`` (progress-board list) because the gradebook
 * renders every student against every chapter at once.
 */
export interface CourseGradebookMatrix {
  course_id: string
  course_title: string
  total_chapters: number
  total_students: number
  modules: CourseGroupInfo[]
  students: StudentGradebookEntry[]
}

export interface StudentProgressResponse {
  course_id: string
  course_title: string
  total_chapters: number
  total_students: number
  modules: CourseGroupInfo[]
  students: StudentProgressEntry[]
}

export interface CourseEvent {
  id: string
  course_id: string
  title: string
  description: string | null
  event_type: CalendarEventType
  event_date: string
  meeting_url: string | null
  recording_url?: string | null
  duration_minutes?: number | null
  series_id?: string | null
  /** As on `CalendarEvent`: «2 из 4» next to the repeat mark. */
  series_index?: number | null
  series_count?: number | null
  created_by: string
  created_at: string
}


/** One piece of work, as its owner sees it (D10.3). */
export interface MyGradeItem {
  /** The quiz or assignment itself. A chapter can hold two, so the chapter is
   *  not an identity. */
  item_id: string
  chapter_id: string
  title: string
  kind: "quiz" | "assignment"
  /** `pending_review` is the one that matters: an essay sits at 0 with
   *  `passed = false` from submission until somebody reads it, and a student
   *  shown that number concludes they failed work nobody has opened. */
  /** `returned` is not a variant of `pending_review`: pending work waits on
   *  the teacher, returned work waits on the student. A returned essay carries
   *  a grade, so without its own status it rendered as «проверено» while the
   *  course result said «незачёт». */
  status: "graded" | "pending_review" | "returned" | "not_submitted" | "excused"
  /** Present only for `graded`. A number on a pending row is the running
   *  total, which is precisely the thing being withheld. */
  score: number | null
  /** What the teacher wrote on this piece of work. Reachable before this only
   *  by navigating back into the chapter — and for a school teaching by
   *  correspondence the written note *is* the teaching.
   *
   *  Present on `returned` too, unlike the score: "handed back" with nothing
   *  said about what to change is the one row here a student cannot act on. */
  feedback: string | null
}

/**
 * One reason a certificate is not available yet (D9).
 *
 * A code and numbers, never a sentence: the words live in the locale
 * catalogues, so adding a language is a translation change rather than a
 * backend release, and the student's card and the teacher's cannot word the
 * same obstacle differently.
 */
export interface CertificateBlocker {
  code: string
  params: Record<string, string | number | boolean>
  /** Where the work is. A refusal that names a problem without saying where it
   *  is sends the student to the teacher instead of to the work. */
  chapter_ids: string[]
}

/**
 * One thing that happened to a student's grade, and who did it.
 *
 * Teacher-facing only: `reason` is the note written about the student for the
 * institution (D7) and never reaches the student.
 */
export interface GradeHistoryEntry {
  id: string
  action: string
  at: string
  actor_id: string | null
  actor_name: string | null
  override_code: string | null
  override_score: string | null
  /** What the calculator said when the grade was set by hand. */
  computed_score: string | null
  reason: string | null
  item_type: string | null
  item_id: string | null
  blockers: string[]
}

/**
 * What the school has decided about itself (D1).
 *
 * The identity fields are printed on every ведомость. `grade_bands` is shared:
 * changing it re-labels every live grade on the platform at once, which is why
 * the write is admin-only and audited.
 */
export interface OrgSettings {
  school_name_ru: string | null
  school_name_en: string | null
  city: string | null
  default_grading_scheme: string
  default_pass_threshold: string
  grade_bands: Record<string, [number, string][]>
  updated_at: string | null
  updated_by: string | null
}

/** Partial by design — see `adminService.updateOrgSettings`. */
export type OrgSettingsUpdate = Partial<
  Pick<
    OrgSettings,
    "school_name_ru" | "school_name_en" | "city" | "default_grading_scheme" | "default_pass_threshold" | "grade_bands"
  >
>

/** One open «запросить пересдачу», as the teacher's course pages see it. */
export interface RetakeRequest {
  student_id: string
  requested_at: string | null
  /** What was blocking them when they asked, so the teacher arrives already
   *  knowing which of their four powers this calls for. */
  blockers: string[]
}

/**
 * One item with work waiting on it, as the grading queue lists it.
 *
 * Grouped by item rather than by student because that is how marking goes:
 * thirty answers to one prompt in a row, the standard loaded once.
 */
export interface WaitingGroup {
  kind: "quiz_answer" | "assignment"
  item_id: string
  course_id: string
  chapter_id: string
  title: string
  waiting: number
  /** The oldest thing in the group — what the queue is ordered by. */
  oldest: string | null
  /** What a mark is out of, for an assignment; the grade route refuses more. */
  max_score?: number | null
}

/** One piece of work to mark, with what is needed to mark it. */
export interface WaitingSubmission {
  submission_id: string
  student_id: string
  student_name: string | null
  submitted_at: string | null
  content: string | null
  file_url: string | null
  /** See `AssignmentSubmission.file_bucket`. */
  file_bucket?: string | null
  file_path?: string | null
  file_name?: string | null
  /** After the assignment's deadline — see `AssignmentSubmission.is_late`. */
  is_late?: boolean
}

/**
 * One piece of work in the marking run, with what it takes to mark it.
 * `id` is what the existing grade route takes: the answer id for an open quiz
 * answer, the submission id for an assignment.
 */
export interface WaitingWork {
  kind: "quiz_answer" | "assignment"
  id: string
  /** The question or assignment it answers — the group it belongs to. */
  item_id: string
  course_id: string
  course_title: string
  chapter_id: string
  title: string
  /** What was asked, for an open quiz answer. */
  prompt: string | null
  student_name: string | null
  /** The student's language — ready comments are written in it. */
  student_locale: string
  submitted_at: string | null
  content: string | null
  file_url?: string | null
  file_bucket?: string | null
  file_path?: string | null
  file_name?: string | null
  /** What a mark is out of; the grade routes refuse more. */
  max_points: number | null
  is_late: boolean
}

/** The first stretch of the run; `total` is the dashboard's whole number. */
export interface WaitingRun {
  items: WaitingWork[]
  total: number
}

/**
 * What a course allows a student to use (§4.1).
 *
 * Disclosure is the default rather than a ban: a ban nobody can enforce is
 * broken silently, and it teaches students to conceal rather than to say.
 */
export type AiPolicy = "ai_forbidden" | "ai_with_disclosure" | "ai_open"

/** One rung on a criterion, and what it is worth. */
export interface RubricLevel {
  id: string
  label: string
  points: number
  description: string | null
  order_index: number
}

/** One thing being judged. «Аргумент опирается на текст», not «Качество». */
export interface RubricCriterion {
  id: string
  title: string
  description: string | null
  order_index: number
  levels: RubricLevel[]
}

/**
 * A named marking standard.
 *
 * `max_score` is the sum of the best level of each criterion — and the
 * assignment's maximum, because there cannot be two of those.
 */
export interface Rubric {
  id: string
  course_id: string
  title: string
  max_score: number
  criteria: RubricCriterion[]
}

export interface RubricCreatePayload {
  course_id: string
  title: string
  criteria: {
    title: string
    description?: string | null
    levels: { label: string; points: number; description?: string | null }[]
  }[]
}

/** What the teacher chose on one criterion. Points are the server's answer. */
export interface RubricMark {
  criterion_id: string
  level_id: string
  points: number
  comment: string | null
}

/**
 * The grid and the marks for one piece of work.
 *
 * `rubric === null` means the assignment is not marked by one at all, which is
 * a different screen from «rubric, nothing chosen yet».
 */
export interface SubmissionRubric {
  rubric: Rubric | null
  marks: RubricMark[]
  earned: number | null
  out_of: number | null
}

/** The answer to «запросить пересдачу». `already_requested` is not an error:
 *  the teacher already has the request. */
export interface RetakeRequestResult {
  status: "requested" | "already_requested"
}

/**
 * A student's own standing in one course.
 *
 * Carries no class average, no other student's name, no rank — absent from the
 * type rather than filtered out downstream, so putting one back would take a
 * deliberate change (D10.4). `comment` is the teacher's note *to* the student;
 * the `reason` on the same row is the note about them, written for the
 * institution, and never leaves the backend (D7).
 */
export interface MyCourseGrade {
  course_id: string
  grading_scheme: string
  pass_threshold: string
  progress: number
  current_score: number | null
  current_symbol: string | null
  final_score: number | null
  final_symbol: string | null
  scores_differ: boolean
  result_state: string
  /** True for a scheme whose rule is completion-based rather than arithmetic
   *  (`pass_fail`, D2) — the weighted percentage is not the result there. */
  scores_withheld: boolean
  /** For a completion-graded course, the verdict itself. No percentage sits
   *  behind it by design (D2): the rule is whether every required piece of
   *  work was accepted. */
  zachet: "zachet" | "nezachet" | "not_attested" | null
  official_grade: string | null
  comment: string | null
  /** Empty means nothing stands in the way. Shipped ahead of the gate that
   *  will enforce it, so no student meets a refusal they have never seen
   *  explained. */
  certificate_blockers: CertificateBlocker[]
  items: MyGradeItem[]
}

/** One line of a closed ведомость, as it was signed. */
export interface SheetRow {
  student_id: string
  /** The name the document was signed under — not the current one. */
  student_name: string | null
  result_state: "pass" | "fail" | "completion_pass" | "not_attested"
  official_code: string | null
  official_score: string | null
  /** Set by hand rather than computed — the director-visible glyph. */
  is_override: boolean
}

/**
 * A closed ведомость. Everything here came off the snapshot: the grades, the
 * names, the поток, the letterhead and the language. Nothing on this page is
 * looked up again, because a document whose words move after signature is not
 * a document.
 */
export interface GradeSheet {
  id: string
  course_id: string
  course_title: string | null
  locale: string
  cohort_id: string | null
  cohort_name: string | null
  cohort_start: string | null
  cohort_end: string | null
  school_name: string | null
  school_city: string | null
  teacher_name: string | null
  academic_hours: number | null
  grading_scheme: string
  pass_threshold: string | null
  finalized_at: string
  /** The document's days, `YYYY-MM-DD` on the school's clock. */
  finalized_on?: string | null
  cohort_start_on?: string | null
  cohort_end_on?: string | null
  finalized_by: string | null
  reopened_at: string | null
  reopen_reason: string | null
  /** Set when this sheet replaced a reopened one — «была переоткрыта». */
  corrects_sheet_id: string | null
  correction_reason: string | null
  rows: SheetRow[]
}

/**
 * Work waiting on the teacher, counted once.
 *
 * Only their move: an unread open answer, a submitted assignment with no mark.
 * Work the student owes — never handed in, or handed back for revision — is
 * deliberately absent. A number a teacher cannot act on is a number they stop
 * reading.
 */
export interface PendingGrading {
  total: number
  by_course: Record<string, number>
}
