import { useTranslation } from "react-i18next"
import { DateTimePicker } from "@/components/ui/datetime-picker"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import RichTextEditor from "@/components/editor/RichTextEditor"
import { briefAsHtml } from "@/lib/richText"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Loader2, Save, X } from "lucide-react"
import type { AssignmentFormState } from "./types"

interface Props {
  value: AssignmentFormState
  onChange: (next: AssignmentFormState) => void
  onSubmit: () => void
  onCancel: () => void
  submitting: boolean
  mode: "create" | "edit"
}

/**
 * Shared form used for both creating a new assignment and editing an
 * existing one. The original file duplicated the markup twice — this
 * component collapses that into a single source of truth.
 */
export function AssignmentForm({ value, onChange, onSubmit, onCancel, submitting, mode }: Props) {
  const { t } = useTranslation()
  const patch = (p: Partial<AssignmentFormState>) => onChange({ ...value, ...p })

  const submitLabel =
    mode === "create"
      ? submitting
        ? t("assignmentEditor.form.creating")
        : t("assignmentEditor.form.create")
      : submitting
        ? t("assignmentEditor.form.updating")
        : t("assignmentEditor.form.update")

  return (
    <Card className="bg-muted/30">
      <CardContent className="p-4 space-y-3">
        <div className="space-y-1.5">
          <Label className="text-xs" htmlFor="assignment-title">
            {t("assignmentEditor.form.title")}
          </Label>
          <Input
            id="assignment-title"
            value={value.title}
            onChange={(e) => patch({ title: e.target.value })}
            placeholder={t("assignmentEditor.form.titlePlaceholder")}
            fieldSize="sm"
          />
        </div>
        <div className="space-y-1.5">
          <Label className="text-xs" id="assignment-description-label">
            {t("assignmentEditor.form.description")}
          </Label>
          {/* The lesson editor, trimmed to what a brief needs: headings,
              lists and links that the student sees as written. A brief
              from before it was plain text; it opens as the paragraphs it
              was typed in, and is stored unchanged unless it is edited. */}
          <RichTextEditor
            variant="basic"
            labelledBy="assignment-description-label"
            content={briefAsHtml(value.description)}
            onChange={(html) => patch({ description: html })}
            placeholder={t("assignmentEditor.form.descriptionPlaceholder")}
          />
        </div>
        <div className="flex gap-3">
          <div className="space-y-1.5">
            <Label className="text-xs" htmlFor="assignment-max-score">
              {t("assignmentEditor.form.maxScore")}
            </Label>
            <Input
              id="assignment-max-score"
              type="number"
              min={1}
              value={value.maxScore}
              onChange={(e) => patch({ maxScore: Number(e.target.value) || 100 })}
              fieldSize="sm"
              className="w-24"
            />
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs" htmlFor="assignment-due">
              {t("assignmentEditor.form.dueDate")}
            </Label>
            <DateTimePicker
              id="assignment-due"
              value={value.dueDate}
              onChange={(next) => patch({ dueDate: next })}
              className="w-full"
              defaultTime={{ hh: 23, mm: 59 }}
            />
          </div>
        </div>
        <div className="flex gap-2">
          <Button size="sm" onClick={onSubmit} disabled={submitting}>
            {submitting ? (
              <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" strokeWidth={1.75} />
            ) : (
              <Save className="h-3.5 w-3.5 mr-1.5" strokeWidth={1.75} />
            )}
            {submitLabel}
          </Button>
          <Button size="sm" variant="ghost" onClick={onCancel}>
            {mode === "edit" && <X className="h-3.5 w-3.5 mr-1.5" strokeWidth={1.75} />}
            {t("assignmentEditor.form.cancel")}
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}
