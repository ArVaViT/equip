import { useCallback, useEffect, useRef, useState } from "react"
import { useTranslation } from "react-i18next"
import { coursesService } from "@/services/courses"
import { getErrorDetail } from "@/lib/errorDetail"
import { toast } from "@/lib/toast"
import { isoToLocalInput, localInputToIso } from "@/i18n/format"
import { getDisplayTimeZone } from "@/i18n/timeZone"
import { seriesLastDay } from "@/lib/eventTime"
import type { CourseEventPayload, SeriesScope } from "@/services/calendar"
import type { CourseEvent } from "@/types"
import type { useConfirm } from "@/components/ui/alert-dialog"
import { EMPTY_EVENT_FORM, MAX_SERIES, takesTime, type EventFormState } from "./types"

type Confirm = ReturnType<typeof useConfirm>

/** The server lists events by date; keep that order after a local insert
 *  or a moved date, so a new event lands where it belongs in the list
 *  instead of at the bottom until the next reload. */
function byDate(events: CourseEvent[]): CourseEvent[] {
  return [...events].sort((a, b) => a.event_date.localeCompare(b.event_date))
}

/** A save or a delete waiting for "which lessons of the series?". */
export interface PendingScope {
  action: "save" | "delete"
  eventId: string
}

/** The form as `startEdit` opens it for this event — also what "untouched" means. */
function formForEvent(ev: CourseEvent): EventFormState {
  return {
    title: ev.title,
    description: ev.description ?? "",
    event_type: ev.event_type,
    event_date: isoToLocalInput(ev.event_date),
    meeting_url: ev.meeting_url ?? "",
    recording_url: ev.recording_url ?? "",
    duration_minutes: ev.duration_minutes ? String(ev.duration_minutes) : "",
    repeat_every: "0",
    repeat_count: EMPTY_EVENT_FORM.repeat_count,
    chapter_id: ev.chapter_id ?? "",
  }
}

function sameForm(a: EventFormState, b: EventFormState): boolean {
  return (Object.keys(EMPTY_EVENT_FORM) as (keyof EventFormState)[]).every((k) => a[k] === b[k])
}

interface EventsSection {
  events: CourseEvent[]
  /** The list could not be read — not the same as an empty list. */
  loadFailed: boolean
  reloadList: () => void
  form: EventFormState
  setForm: (v: EventFormState) => void
  editingId: string | null
  /** True when the form holds something not yet saved: a blank form typed
   *  into, or an edit that differs from the event it was opened from. What
   *  «close without saving?» is asked about. */
  dirty: boolean
  /** The event being edited, when it belongs to a weekly series. */
  editingSeries: boolean
  saving: boolean
  startEdit: (ev: CourseEvent) => void
  save: () => Promise<void>
  remove: (id: string) => Promise<void>
  resetForm: () => void
  pendingScope: PendingScope | null
  chooseScope: (scope: SeriesScope) => void
  cancelScope: () => void
}

/**
 * Owns the "Events" modal state: list, the inline edit form, and
 * create/update/delete handlers.
 */
export function useEventsSection(
  courseId: string | undefined,
  confirm: Confirm,
  /** What a blank form starts with — the calendar prefills a class from
   *  the course's last one. Read when the form is (re)set, never pushed
   *  into a form the teacher is typing in. */
  defaults?: Partial<EventFormState>,
): EventsSection {
  const { t } = useTranslation()
  const [events, setEvents] = useState<CourseEvent[]>([])
  const [form, setForm] = useState<EventFormState>(() => ({ ...EMPTY_EVENT_FORM, ...defaults }))
  // Read when the form is reset (an event handler), so the latest
  // defaults apply without re-creating every callback below.
  const defaultsRef = useRef(defaults)
  const blankForm = useCallback((): EventFormState => ({ ...EMPTY_EVENT_FORM, ...defaultsRef.current }), [])
  const [editingId, setEditingId] = useState<string | null>(null)
  const editingRef = useRef<string | null>(null)
  useEffect(() => {
    editingRef.current = editingId
  }, [editingId])
  // New defaults (another course picked, or the calendar loaded after the
  // dialog opened) fill only the fields still holding the old ones: what
  // the teacher typed stays, and an event open for editing is left alone.
  useEffect(() => {
    const before = defaultsRef.current
    defaultsRef.current = defaults
    if (before === defaults || editingRef.current) return
    setForm((f) => {
      const next = { ...f }
      const keys = new Set([...Object.keys(before ?? {}), ...Object.keys(defaults ?? {})]) as Set<keyof EventFormState>
      for (const k of keys) {
        const was = before?.[k] ?? EMPTY_EVENT_FORM[k]
        if (f[k] === was) (next as Record<string, unknown>)[k] = defaults?.[k] ?? EMPTY_EVENT_FORM[k]
      }
      return next
    })
  }, [defaults])
  const [saving, setSaving] = useState(false)
  const [pendingScope, setPendingScope] = useState<PendingScope | null>(null)
  // See `useAnnouncementsSection`: a failed read shown as «No events yet»
  // invites the teacher to create the weekly series a second time.
  const [loadFailed, setLoadFailed] = useState(false)
  const [loadAttempt, setLoadAttempt] = useState(0)
  const reloadList = useCallback(() => setLoadAttempt((n) => n + 1), [])

  const reload = useCallback(async (): Promise<CourseEvent[] | null> => {
    if (!courseId) return null
    try {
      const fresh = await coursesService.getCourseEventsForEdit(courseId)
      setEvents(fresh)
      setLoadFailed(false)
      return fresh
    } catch {
      // The save itself already succeeded; the list is what is unknown. Shown
      // as failed with a retry rather than left as it was — a stale list
      // under «Created 8 events» invited the series a second time.
      setLoadFailed(true)
      return null
    }
  }, [courseId])

  useEffect(() => {
    // Another course's list and a half-asked series question must not
    // linger while this one loads (the calendar's course picker).
    setEvents([])
    setPendingScope(null)
    setLoadFailed(false)
    if (!courseId) return
    let cancelled = false
    coursesService
      .getCourseEventsForEdit(courseId)
      .then((e) => {
        if (!cancelled) setEvents(e)
      })
      .catch(() => {
        if (!cancelled) setLoadFailed(true)
      })
    return () => {
      cancelled = true
    }
  }, [courseId, loadAttempt])

  const resetForm = useCallback(() => {
    setForm(blankForm())
    setEditingId(null)
  }, [blankForm])

  const startEdit = useCallback((ev: CourseEvent) => {
    setForm(formForEvent(ev))
    setEditingId(ev.id)
  }, [])

  const editing = editingId ? events.find((e) => e.id === editingId) : undefined
  const editingSeries = Boolean(editing?.series_id)
  // Against the event as it stands when editing, against the blank form
  // (defaults included) when composing: an untouched form has nothing to
  // lose, and the calendar's prefilled class is not something the teacher
  // typed.
  const dirty = editing
    ? !sameForm(form, formForEvent(editing))
    : !sameForm(form, { ...EMPTY_EVENT_FORM, ...defaults })

  const submit = useCallback(
    async (scope: SeriesScope) => {
      if (!courseId || !form.title.trim() || !form.event_date) return
      setSaving(true)
      // An untouched date goes back as the instant it came as. The field
      // holds a wall time, and inside the hour a clock change repeats
      // (01:30 twice in Indiana on November 1) the second 01:30 reads back
      // as the first: saving only a new title would move the class an hour
      // and tell every student it was rescheduled.
      const original = editingId ? events.find((e) => e.id === editingId) : undefined
      const isoDate =
        original && form.event_date === isoToLocalInput(original.event_date)
          ? original.event_date
          : localInputToIso(form.event_date)
      if (!isoDate) {
        setSaving(false)
        return
      }
      const timeZone = getDisplayTimeZone()
      // Sent only when the teacher changed it, and then `null` when emptied
      // (an absent key is "unchanged" to the server). Not sent otherwise:
      // a class opened without a description and moved "for every class"
      // would otherwise take every other class's description away with it.
      const description = form.description.trim() || null
      const descriptionChanged = !original || description !== (original.description?.trim() || null)
      const payload: CourseEventPayload = {
        title: form.title.trim(),
        ...(descriptionChanged ? { description } : {}),
        event_type: form.event_type,
        event_date: isoDate,
        // `null`, not `undefined`, when the field is empty: on an update
        // this is how a teacher takes a link back off an event. Sent
        // `undefined` it would be dropped from the JSON body, the server
        // would see an absent key, and `exclude_unset` would leave the old
        // link in place — the field would look cleared and would not be.
        meeting_url: form.meeting_url.trim() || null,
        // `null` for the same reason: clearing the field clears the link.
        recording_url: form.recording_url.trim() || null,
        // A deadline has no length, whatever the select last held.
        duration_minutes:
          takesTime(form.event_type) && form.duration_minutes ? Number(form.duration_minutes) : null,
      }
      // Hidden controls keep their values: a teacher who picked "every
      // week" and then turned the class into a deadline must not get
      // eight deadlines.
      const every = takesTime(form.event_type) ? Number(form.repeat_every) : 0
      const count = Math.min(MAX_SERIES, Math.max(1, Number(form.repeat_count) || 1))
      const lastDay = every > 0 && count > 1 ? seriesLastDay(form.event_date, every, count) : null
      // The lesson, sent on every save: `null` takes the class off its
      // lesson, and a form opened from an event carries its link back
      // unchanged (the calendar's dialog has no lesson picker and must not
      // drop it). A new series names none — the picker is hidden there,
      // as each of its classes is its own lecture — and neither does a
      // deadline, which is not a class.
      payload.chapter_id =
        (!editingId && lastDay) || !takesTime(form.event_type) ? null : form.chapter_id || null
      try {
        if (editingId) {
          const updated = await coursesService.updateCourseEvent(
            courseId,
            editingId,
            { ...payload, time_zone: timeZone },
            scope,
          )
          if (scope === "this") {
            setEvents((p) => byDate(p.map((ev) => (ev.id === editingId ? updated : ev))))
          } else {
            await reload()
          }
          toast({ title: t("teacherEditor.toast.eventUpdated"), variant: "success" })
        } else if (lastDay) {
          await coursesService.createCourseEvent(courseId, {
            ...(payload as CourseEventPayload & { title: string; event_date: string }),
            repeat: { every_weeks: every, until: lastDay, time_zone: timeZone },
          })
          await reload()
          toast({ title: t("eventSeries.created", { count }), variant: "success" })
        } else {
          const created = await coursesService.createCourseEvent(
            courseId,
            payload as CourseEventPayload & { title: string; event_date: string },
          )
          setEvents((p) => byDate([...p, created]))
          toast({ title: t("teacherEditor.toast.eventCreated"), variant: "success" })
        }
        resetForm()
      } catch (err) {
        // Was a fixed "could not save the event", which is true and
        // useless: the commonest way to fail here is now a meeting link
        // the server refused, and the server says exactly what is wrong
        // with it. `getErrorDetail` renders that 422 in the reader's
        // language and falls back to the old sentence for everything else.
        toast({
          title: getErrorDetail(err, t("teacherEditor.toast.eventSaveFailed")),
          variant: "destructive",
        })
      } finally {
        setSaving(false)
      }
    },
    [courseId, form, editingId, events, resetForm, reload, t],
  )

  const save = useCallback(async () => {
    if (editingId && editingSeries) {
      setPendingScope({ action: "save", eventId: editingId })
      return
    }
    await submit("this")
  }, [editingId, editingSeries, submit])

  const destroy = useCallback(
    async (id: string, scope: SeriesScope) => {
      if (!courseId) return
      try {
        await coursesService.deleteCourseEvent(courseId, id, scope)
        let remaining: CourseEvent[] | null
        if (scope === "this") {
          setEvents((p) => p.filter((e) => e.id !== id))
          remaining = null
        } else {
          remaining = await reload()
        }
        // The lesson open in the form may have gone with the series —
        // saving it then would answer 404.
        const editedGone = editingId === id || (remaining !== null && !remaining.some((e) => e.id === editingId))
        if (editingId && editedGone) resetForm()
        toast({ title: t("teacherEditor.toast.eventDeleted"), variant: "success" })
      } catch {
        toast({ title: t("teacherEditor.toast.eventDeleteFailed"), variant: "destructive" })
      }
    },
    [courseId, editingId, reload, resetForm, t],
  )

  const remove = useCallback(
    async (id: string) => {
      if (!courseId) return
      if (events.find((e) => e.id === id)?.series_id) {
        // The scope dialog is the confirmation: it names what goes.
        setPendingScope({ action: "delete", eventId: id })
        return
      }
      const ok = await confirm({
        title: t("teacherEditor.confirm.deleteEventTitle"),
        confirmLabel: t("teacherEditor.confirm.deleteEventAction"),
        tone: "destructive",
      })
      if (!ok) return
      await destroy(id, "this")
    },
    [courseId, events, confirm, destroy, t],
  )

  const chooseScope = useCallback(
    (scope: SeriesScope) => {
      const pending = pendingScope
      setPendingScope(null)
      if (!pending) return
      if (pending.action === "save") void submit(scope)
      else void destroy(pending.eventId, scope)
    },
    [pendingScope, submit, destroy],
  )

  const cancelScope = useCallback(() => setPendingScope(null), [])

  return {
    events,
    loadFailed,
    reloadList,
    form,
    setForm,
    editingId,
    dirty,
    editingSeries,
    saving,
    startEdit,
    save,
    remove,
    resetForm,
    pendingScope,
    chooseScope,
    cancelScope,
  }
}
