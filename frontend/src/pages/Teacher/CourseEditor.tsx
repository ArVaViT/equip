import { useCallback, useRef, useState } from "react"
import { Link, useNavigate, useParams } from "react-router-dom"
import { useTranslation } from "react-i18next"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { useConfirm } from "@/components/ui/alert-dialog"
import {
  Calendar,
  CalendarDays,
  Eye,
  EyeOff,
  FileDown,
  GraduationCap,
  Loader2,
  Lock,
  Megaphone,
  MoreHorizontal,
  Paperclip,
} from "lucide-react"
import { useAuth } from "@/context/useAuth"
import { ROLES } from "@/types"
import { coursesService } from "@/services/courses"
import { toast } from "@/lib/toast"
import {
  ErrorState,
  InlineEdit,
  InlineEditCover,
  PageHeader,
} from "@/components/patterns"
import { useUserTour } from "@/hooks/useUserTour"
import { courseEditorSteps } from "@/lib/tourSteps"
import {
  AccessModeModal,
  AnnouncementsModal,
  CourseEditorSkeleton,
  CourseReadinessCard,
  CourseTranslationCard,
  EnrollmentModal,
  EventsModal,
  CourseOutline,
  MaterialsModal,
  useAnnouncementsSection,
  useCourseData,
  useCourseReadiness,
  useCourseTranslation,
  useEventsSection,
  useGuardedClose,
  useMaterialsSection,
} from "./editor"
import type { CourseEditorModal } from "./editor/types"
import { readinessMessage } from "./editor/readinessMessage"
import type { ReadinessAction } from "@/services/courseReadiness"
import { chapterEditHref } from "@/lib/courseStructure"

/**
 * Course editor: the one place teachers edit everything about a course.
 *
 * This component is deliberately thin. Every concern (course basics,
 * announcements, materials, cohorts, events) is owned by a dedicated hook
 * from `./editor/`; this file just wires those hooks up to their modal
 * components and manages which modal is currently open.
 */
export default function CourseEditor() {
  const { courseId } = useParams<{ courseId: string }>()
  const navigate = useNavigate()
  const confirm = useConfirm()
  const { t } = useTranslation()
  const { user } = useAuth()
  const isAdmin = user?.role === ROLES.ADMIN

  const [modal, setModal] = useState<CourseEditorModal>(null)
  const [savingAccessMode, setSavingAccessMode] = useState(false)
  const closeModal = useCallback(() => setModal(null), [])
  // Escape or a click beside the announcements / events dialog used to blank
  // a half-written form without a word. Now it asks, if there is anything
  // typed to ask about.
  const closeGuarded = useGuardedClose(confirm, closeModal)
  const goBack = useCallback(() => navigate("/teacher"), [navigate])

  const data = useCourseData(courseId, confirm)
  const announcements = useAnnouncementsSection(courseId, confirm)
  const materials = useMaterialsSection(courseId, confirm)
  // Cohort management lives in the admin UI per ADR-010 — teachers
  // don't create or manage cohorts. Their only cohort surface is the
  // gradebook filter for their course.
  const events = useEventsSection(courseId, confirm)

  const downloadPdf = async () => {
    if (!courseId) return
    toast({ title: t("courseEditor.pdf.preparing"), duration: 4000 })
    try {
      const blob = await coursesService.exportCoursePdf(courseId)
      const url = URL.createObjectURL(blob)
      const a = document.createElement("a")
      a.href = url
      a.download = `${(data.course?.title ?? "course").replace(/[^\p{L}\p{M}\p{N}]+/gu, "-").replace(/^-+|-+$/g, "").slice(0, 60) || "course"}.pdf`
      document.body.appendChild(a)
      a.click()
      a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch {
      toast({ title: t("courseEditor.pdf.failed"), variant: "destructive" })
    }
  }
  const readiness = useCourseReadiness(courseId)
  const translation = useCourseTranslation(courseId)
  const descriptionAnchorRef = useRef<HTMLDivElement | null>(null)
  const coverAnchorRef = useRef<HTMLDivElement | null>(null)
  useUserTour({
    tourId: "course-editor-v1",
    steps: courseEditorSteps(t),
    ready: !data.loading && data.course !== null,
  })

  // Three states, not two. ``publishing`` is a course the teacher has
  // published that the server is still holding back from the catalog
  // until every language has it. Reading it as "not published" put a
  // DRAFT badge on a course the teacher had just seen "Published".
  const pub = data.published
  const publishing = data.publishing
  const isOut = pub || publishing

  // ── Publish-flow with critical-readiness confirm ────────────────
  // When the teacher tries to publish a course that has critical
  // readiness failures, we warn instead of blocking. They can still
  // proceed (no hard gate) but they have to make a deliberate choice.
  const handleTogglePublish = useCallback(async () => {
    if (!isOut && readiness.report && readiness.report.critical_failing > 0) {
      const failing = readiness.report.checks
        .filter((c) => c.severity === "critical" && !c.passed)
        .map((c) => readinessMessage(t, c))
      const ok = await confirm({
        title: t("courseReadiness.publishConfirm.title"),
        description: t("courseReadiness.publishConfirm.description", {
          count: readiness.report.critical_failing,
        }),
        // Show up to 5 specific issues inline so the teacher knows what
        // they're shipping; one-line, comma-joined feels truthful without
        // a wall of bullet points.
        bulletList: failing.slice(0, 5),
        confirmLabel: t("courseReadiness.publishConfirm.confirm"),
        tone: "destructive",
      })
      if (!ok) return
    }
    // Taking a course out of the catalog is one click away from the same
    // button that put it in, and it took effect without a word: students
    // lose the course from their catalog at once. Asked, like publishing
    // with problems is.
    if (isOut) {
      const ok = await confirm({
        title: t("courseEditor.unpublishConfirm.title"),
        description: t("courseEditor.unpublishConfirm.description"),
        confirmLabel: t("courseEditor.unpublishConfirm.confirm"),
        tone: "destructive",
      })
      if (!ok) return
    }
    await data.togglePublish()
    void readiness.refresh()
  }, [confirm, data, isOut, readiness, t])

  // ── Deep-link fix actions ───────────────────────────────────────
  const handleFix = useCallback(
    (action: ReadinessAction) => {
      const params = action.params
      switch (action.type) {
        case "set_description": {
          descriptionAnchorRef.current?.scrollIntoView({ behavior: "smooth", block: "center" })
          const editButton =
            descriptionAnchorRef.current?.querySelector<HTMLButtonElement>("button")
          editButton?.click()
          break
        }
        case "set_cover_image": {
          coverAnchorRef.current?.scrollIntoView({ behavior: "smooth", block: "center" })
          break
        }
        case "open_enrollment":
          setModal("enroll")
          break
        case "add_module":
          void data.addModule().then(() => void readiness.refresh())
          break
        case "open_module":
          if (params.module_id)
            navigate(`/teacher/courses/${courseId}/modules/${params.module_id}/edit`)
          break
        case "open_chapter":
        case "open_quiz":
        case "open_assignment":
          // Course-shaped, so the button also works for a lesson that is
          // in no module — where the check now sends no ``module_id`` at
          // all, and requiring one left "Fix" doing nothing at all.
          if (params.chapter_id) navigate(chapterEditHref(courseId ?? "", params.chapter_id))
          break
        case "open_grading_weights":
          navigate(`/teacher/courses/${courseId}/gradebook`)
          break
      }
    },
    [courseId, data, navigate, readiness],
  )

  if (data.loading) return <CourseEditorSkeleton />
  if (!data.course)
    return (
      <div className="container mx-auto px-4">
        <ErrorState
          title={t("courseEditor.notFound.title")}
          description={data.loadError ?? t("courseEditor.notFound.description")}
          action={
            data.loadError ? (
              <Button size="sm" onClick={data.retryLoad}>
                {t("common.tryAgain")}
              </Button>
            ) : undefined
          }
          secondaryAction={
            <Button variant="outline" size="sm" onClick={goBack}>
              {t("courseEditor.notFound.backToCourses")}
            </Button>
          }
        />
      </div>
    )

  const { course } = data

  return (
    <div className="container mx-auto max-w-4xl px-4 py-6 sm:py-8">
      <div data-tour="course-editor-header">
      <PageHeader
        backTo="/teacher"
        backLabel={t("courseEditor.myCourses")}
        cover={
          <div ref={coverAnchorRef}>
            <InlineEditCover
              value={course.image_url}
              onUpload={data.uploadCover}
              onRemove={data.removeCover}
              alt={course.title}
            />
          </div>
        }
        titleSlot={
          <InlineEdit
            size="h1"
            value={course.title}
            onSave={(v) => data.savePatch({ title: v })}
            required
            placeholder={t("courseEditor.untitledCourse")}
            ariaLabel={t("courseEditor.editTitle")}
            maxLength={200}
          />
        }
        description={
          <div ref={descriptionAnchorRef}>
            <InlineEdit
              size="body"
              multiline
              value={course.description ?? ""}
              onSave={(v) => data.savePatch({ description: v || null })}
              placeholder={t("courseEditor.addDescription")}
              ariaLabel={t("courseEditor.editDescription")}
              maxLength={2000}
            />
          </div>
        }
        meta={
          <Badge
            variant={pub ? "success" : publishing ? "warningSubtle" : "warning"}
            className="uppercase tracking-wide"
          >
            {pub
              ? t("courseEditor.published")
              : publishing
                ? t("courseEditor.publishing")
                : t("courseEditor.draft")}
          </Badge>
        }
        actions={
          <>
            {/* The course as a student will see it. Before publication the
                student page shows the author every module and chapter of
                the draft; the only other route there was typing the URL. */}
            <Link to={`/courses/${courseId}`}>
              <Button variant="outline" size="sm">
                <GraduationCap className="h-3.5 w-3.5 mr-1.5" strokeWidth={1.75} />
                {t("courseEditor.viewAsStudent")}
              </Button>
            </Link>
            {/* A course in ``publishing`` is already on its way out;
                offering "Publish" again would change nothing on the
                server and tell the teacher their click did not count. */}
            {/* "Publish" is the step a draft is waiting for: the primary
                button. "Unpublish" is the quiet one. They looked the same. */}
            <Button
              variant={isOut ? "outline" : "default"}
              size="sm"
              onClick={handleTogglePublish}
              disabled={data.publishPending}
            >
              {data.publishPending ? (
                <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" strokeWidth={1.75} aria-hidden />
              ) : isOut ? (
                <EyeOff className="h-3.5 w-3.5 mr-1.5" strokeWidth={1.75} />
              ) : (
                <Eye className="h-3.5 w-3.5 mr-1.5" strokeWidth={1.75} />
              )}
              {isOut ? t("courseEditor.unpublish") : t("courseEditor.publish")}
            </Button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button data-tour="course-editor-tabs" variant="outline" size="sm" aria-label={t("courseEditor.moreActions")}>
                  <MoreHorizontal className="h-4 w-4" strokeWidth={1.75} />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onSelect={() => setModal("enroll")}>
                  <Calendar strokeWidth={1.75} /> {t("courseEditor.menu.enrollment")}
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => setModal("announce")}>
                  <Megaphone strokeWidth={1.75} /> {t("courseEditor.menu.announcements")}
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => setModal("materials")}>
                  <Paperclip strokeWidth={1.75} /> {t("courseEditor.menu.materials")}
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem
                  onSelect={() => {
                    events.resetForm()
                    setModal("events")
                  }}
                >
                  <CalendarDays strokeWidth={1.75} /> {t("courseEditor.menu.events")}
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                {/* The server has rendered courses to PDF since spring; there
                    was no way to ask for one. For the teacher: a printout for
                    a class without screens, a copy to send to a pastor. */}
                <DropdownMenuItem onSelect={() => void downloadPdf()}>
                  <FileDown strokeWidth={1.75} /> {t("courseEditor.menu.downloadPdf")}
                </DropdownMenuItem>
                {isAdmin && (
                  <>
                    <DropdownMenuSeparator />
                    <DropdownMenuItem onSelect={() => setModal("access")}>
                      <Lock strokeWidth={1.75} /> {t("courseEditor.menu.accessMode")}
                    </DropdownMenuItem>
                  </>
                )}
              </DropdownMenuContent>
            </DropdownMenu>
          </>
        }
      />
      </div>

      <CourseReadinessCard
        report={readiness.report}
        loading={readiness.loading}
        onFix={handleFix}
      />

      {/* Readiness answers "is this course finished?" for the author.
          This answers the same question for everybody who does not read
          the language it was written in — which, on this platform, is
          most of the audience. */}
      <CourseTranslationCard
        progress={translation.progress}
        loading={translation.loading}
        preparing={translation.preparing}
        status={course.status}
        onPrepare={() => void translation.prepare()}
        reviewHref={isAdmin && courseId ? `/admin?tab=translations&course=${courseId}` : null}
      />

      <div data-tour="course-editor-content">
      <CourseOutline
        courseId={courseId ?? ""}
        structure={data.structure}
        onOutlineDragEnd={data.reorderOutline}
        onAddModule={async () => {
          await data.addModule()
          void readiness.refresh()
        }}
        onAddChapter={async (type, moduleId) => {
          await data.addChapter(type, moduleId)
          void readiness.refresh()
        }}
        onModuleChapterDragEnd={data.reorderModuleChapters}
        onRemoveModule={async (id) => {
          await data.removeModule(id)
          void readiness.refresh()
        }}
        onChapterTitleChange={(id, title) => data.updateChapterLocal(id, { title })}
        onRenameChapter={data.renameChapter}
        onToggleChapterLock={data.toggleChapterLock}
        onDeleteChapter={async (id) => {
          await data.deleteChapter(id)
          void readiness.refresh()
        }}
        onMoveChapter={async (id, moduleId) => {
          await data.moveChapter(id, moduleId)
          void readiness.refresh()
        }}
      />
      </div>

      <EnrollmentModal
        open={modal === "enroll"}
        onClose={closeModal}
        start={data.enrollStart}
        end={data.enrollEnd}
        onStartChange={data.setEnrollStart}
        onEndChange={data.setEnrollEnd}
        saving={data.savingEnrollment}
        onSave={async () => {
          if (await data.saveEnrollment()) closeModal()
        }}
      />

      <AnnouncementsModal
        open={modal === "announce"}
        onClose={() => void closeGuarded(announcements.dirty, announcements.resetForm)}
        announcements={announcements.announcements}
        title={announcements.title}
        content={announcements.content}
        onTitleChange={announcements.setTitle}
        onContentChange={announcements.setContent}
        editingId={announcements.editingId}
        posting={announcements.posting}
        onPost={announcements.post}
        onEdit={announcements.startEdit}
        onCancelEdit={announcements.resetForm}
        onDelete={announcements.remove}
        loadFailed={announcements.loadFailed}
        onReload={announcements.reload}
      />

      <MaterialsModal
        open={modal === "materials"}
        onClose={closeModal}
        materials={materials.materials}
        uploading={materials.uploading}
        onUploadClick={materials.triggerUpload}
        onUploadChange={materials.handleUpload}
        onDownload={materials.download}
        onDelete={materials.remove}
        fileInputRef={materials.inputRef}
      />

      <EventsModal
        open={modal === "events"}
        onClose={() => void closeGuarded(events.dirty, events.resetForm)}
        events={events.events}
        loadFailed={events.loadFailed}
        onReload={events.reloadList}
        form={events.form}
        onFormChange={events.setForm}
        editingId={events.editingId}
        saving={events.saving}
        onSave={events.save}
        onCancelEdit={events.resetForm}
        onEdit={events.startEdit}
        onDelete={events.remove}
        pendingScope={events.pendingScope}
        onChooseScope={events.chooseScope}
        onCancelScope={events.cancelScope}
        chapters={data.structure.chapters}
      />

      {isAdmin && (
        <AccessModeModal
          open={modal === "access"}
          onClose={closeModal}
          current={course.access_mode}
          saving={savingAccessMode}
          onSave={async (next) => {
            setSavingAccessMode(true)
            try {
              await data.savePatch({ access_mode: next })
              closeModal()
            } finally {
              setSavingAccessMode(false)
            }
          }}
        />
      )}
    </div>
  )
}
