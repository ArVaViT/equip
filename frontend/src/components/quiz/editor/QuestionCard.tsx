import { ArrowDown, ArrowUp, Plus, Trash2 } from "lucide-react"
import { useLayoutEffect, useRef } from "react"
import { useTranslation } from "react-i18next"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { Label } from "@/components/ui/label"
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { getTrueFalseLabel, type DraftOption, type DraftQuestion } from "./types"
import { MAX_POINTS, MIN_POINTS } from "./validateDraft"

interface Props {
  question: DraftQuestion
  index: number
  total: number
  /** A student has answered this question: its type cannot change any
   *  more (the server answers 409), so the selector is disabled and says why. */
  typeLocked?: boolean
  onRemove: () => void
  onMove: (direction: "up" | "down") => void
  onUpdate: (patch: Partial<DraftQuestion>) => void
  onAddOption: () => void
  onRemoveOption: (oIdx: number) => void
  onUpdateOption: (oIdx: number, patch: Partial<DraftOption>) => void
}

export function QuestionCard({
  question: q,
  index: qIdx,
  total,
  onRemove,
  onMove,
  onUpdate,
  onAddOption,
  onRemoveOption,
  onUpdateOption,
  typeLocked = false,
}: Props) {
  const { t } = useTranslation()
  return (
    <Card className="bg-muted/30">
      <CardContent className="p-4 space-y-3">
        <div className="flex items-start gap-2">
          <div className="flex flex-col gap-0.5 shrink-0 mt-1">
            <button
              type="button"
              onClick={() => onMove("up")}
              disabled={qIdx === 0}
              className="p-0.5 rounded hover:bg-muted disabled:opacity-30 disabled:cursor-not-allowed text-ink-muted"
            >
              <ArrowUp className="h-3.5 w-3.5" strokeWidth={1.75} />
            </button>
            <button
              type="button"
              onClick={() => onMove("down")}
              disabled={qIdx === total - 1}
              className="p-0.5 rounded hover:bg-muted disabled:opacity-30 disabled:cursor-not-allowed text-ink-muted"
            >
              <ArrowDown className="h-3.5 w-3.5" strokeWidth={1.75} />
            </button>
          </div>
          <div className="flex-1 space-y-3">
            <div className="flex items-start gap-2">
              <span className="pt-2 text-xs font-semibold text-ink-muted">
                {t("quizEditor.questions.questionPrefix", { n: qIdx + 1 })}
              </span>
              {/* Grows with the question. A one-line input cut every long
                  question off at the edge — on a phone after twenty
                  letters — so the teacher could not read what they were
                  correcting. */}
              <GrowingTextarea
                value={q.question_text}
                onChange={(value) => onUpdate({ question_text: value })}
                placeholder={t("quizEditor.questions.questionPlaceholder")}
              />
              <Button
                variant="ghost"
                size="sm"
                className="text-destructive hover:text-destructive h-7 w-7 p-0 shrink-0"
                onClick={onRemove}
                aria-label={t("quizEditor.questions.removeQuestionAria", { n: qIdx + 1 })}
              >
                <Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} />
              </Button>
            </div>

            <div className="flex items-center gap-3">
              <Select
                value={q.question_type}
                disabled={typeLocked}
                onValueChange={(v) =>
                  onUpdate({ question_type: v as DraftQuestion["question_type"] })
                }
              >
                <SelectTrigger
                  size="xs"
                  aria-label={t("quizEditor.questions.questionTypeAria")}
                  title={typeLocked ? t("quizEditor.questions.typeLocked") : undefined}
                  className="w-auto"
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="multiple_choice">{t("quizEditor.questions.types.multiple_choice")}</SelectItem>
                  <SelectItem value="true_false">{t("quizEditor.questions.types.true_false")}</SelectItem>
                  <SelectItem value="short_answer">{t("quizEditor.questions.types.short_answer")}</SelectItem>
                  <SelectItem value="essay">{t("quizEditor.questions.types.essay")}</SelectItem>
                </SelectContent>
              </Select>
              {q.question_type === "essay" && (
                <div className="flex items-center gap-1">
                  <Label className="text-xs text-ink-muted">
                    {t("quizEditor.questions.minWords")}
                  </Label>
                  <Input
                    type="number"
                    min={1}
                    placeholder="—"
                    aria-label={t("quizEditor.questions.minWords")}
                    value={q.min_words ?? ""}
                    onChange={(e) =>
                      onUpdate({
                        min_words:
                          e.target.value === ""
                            ? null
                            : Math.max(1, Number(e.target.value) || 1),
                      })
                    }
                    className="h-7 text-xs w-20"
                  />
                </div>
              )}
              <div className="flex items-center gap-1">
                <Label className="text-xs text-ink-muted">
                  {t("quizEditor.questions.points")}
                </Label>
                <Input
                  type="number"
                  min={MIN_POINTS}
                  max={MAX_POINTS}
                  aria-label={t("quizEditor.questions.points")}
                  value={q.points}
                  // Kept as typed, out-of-range included: ``|| 1`` used to
                  // turn 0 into 1 without a word, and 150 went to the server
                  // to come back as an English 422. The save button names
                  // the question and the range instead.
                  onChange={(e) => {
                    const n = Number(e.target.value)
                    onUpdate({ points: Number.isFinite(n) ? n : 0 })
                  }}
                  className="h-7 text-xs w-16"
                />
              </div>
            </div>

            {q.question_type === "multiple_choice" && (
              <RadioGroup
                className="space-y-2"
                value={q.options.find((o) => o.is_correct)?.id ?? ""}
                onValueChange={(v) => {
                  const idx = q.options.findIndex((o) => o.id === v)
                  if (idx >= 0) onUpdateOption(idx, { is_correct: true })
                }}
              >
                {q.options.map((opt, oIdx) => (
                  <div key={opt.id} className="flex items-center gap-2">
                    <RadioGroupItem
                      value={opt.id}
                      title={t("quizEditor.questions.markCorrect")}
                      aria-label={t("quizEditor.questions.markCorrect")}
                    />
                    <GrowingTextarea
                      value={opt.option_text}
                      onChange={(value) => onUpdateOption(oIdx, { option_text: value })}
                      placeholder={t("quizEditor.questions.optionPlaceholder", { n: oIdx + 1 })}
                      small
                    />
                    {q.options.length > 2 && (
                      <Button
                        variant="ghost"
                        size="sm"
                        className="h-6 w-6 p-0 text-ink-muted hover:text-destructive shrink-0"
                        onClick={() => onRemoveOption(oIdx)}
                        aria-label={t("quizEditor.questions.removeOptionAria", { n: oIdx + 1 })}
                      >
                        <Trash2 className="h-3 w-3" strokeWidth={1.75} />
                      </Button>
                    )}
                  </div>
                ))}
                <Button variant="ghost" size="sm" className="h-7 text-xs" onClick={onAddOption}>
                  <Plus className="h-3 w-3 mr-1" strokeWidth={1.75} />
                  {t("quizEditor.questions.addOption")}
                </Button>
              </RadioGroup>
            )}

            {q.question_type === "true_false" && (
              <RadioGroup
                className="flex gap-3"
                value={q.options.find((o) => o.is_correct)?.id ?? ""}
                onValueChange={(v) => {
                  const idx = q.options.findIndex((o) => o.id === v)
                  if (idx >= 0) onUpdateOption(idx, { is_correct: true })
                }}
              >
                {q.options.map((opt) => (
                  <label
                    key={opt.id}
                    htmlFor={`tf-${q.id}-${opt.id}`}
                    className={`flex items-center gap-2 px-3 py-1.5 rounded-md border text-xs cursor-pointer ${
                      opt.is_correct
                        ? "border-success/50 bg-success/10"
                        : "border-edge"
                    }`}
                  >
                    <RadioGroupItem id={`tf-${q.id}-${opt.id}`} value={opt.id} />
                    {getTrueFalseLabel(opt.option_text, t)}
                  </label>
                ))}
              </RadioGroup>
            )}

            {q.question_type === "short_answer" && (
              <p className="text-xs text-ink-muted italic">
                {t("quizEditor.questions.shortAnswerHint")}
              </p>
            )}

            {q.question_type === "essay" && (
              <p className="text-xs text-ink-muted italic">
                {t("quizEditor.questions.essayHint")}
              </p>
            )}

            {/* Why the right answer is right. The student reads it beside
                the verdict after submitting — the moment they want it —
                and never before (the server leaves it out of the quiz
                being answered, and out of an exam entirely). */}
            <div className="space-y-1">
              <Label htmlFor={`explanation-${q.id}`} className="text-xs text-ink-muted">
                {t("quizEditor.questions.explanationLabel")}
              </Label>
              <GrowingTextarea
                id={`explanation-${q.id}`}
                value={q.explanation}
                onChange={(value) => onUpdate({ explanation: value })}
                placeholder={t("quizEditor.questions.explanationPlaceholder")}
                maxLength={EXPLANATION_MAX_LENGTH}
                describedBy={`explanation-hint-${q.id}`}
                small
              />
              <p id={`explanation-hint-${q.id}`} className="text-xs text-ink-muted">
                {/* On an open question it would be the model answer, handed
                    over after a blank attempt; the server keeps it back. */}
                {q.question_type === "short_answer" || q.question_type === "essay"
                  ? t("quizEditor.questions.explanationHintOpen")
                  : t("quizEditor.questions.explanationHint")}
              </p>
            </div>
          </div>
        </div>
      </CardContent>
    </Card>
  )
}

/** Mirrors ``EXPLANATION_MAX_LENGTH`` in ``backend/app/schemas/quiz.py``. */
const EXPLANATION_MAX_LENGTH = 4000

function GrowingTextarea({
  value,
  onChange,
  placeholder,
  small = false,
  id,
  maxLength,
  describedBy,
}: {
  value: string
  onChange: (value: string) => void
  placeholder?: string
  /** The answer options' size: a step smaller than the question. */
  small?: boolean
  id?: string
  maxLength?: number
  describedBy?: string
}) {
  const ref = useRef<HTMLTextAreaElement>(null)
  // Height follows the text on every change (and on mount, for a long
  // question loaded from the server). `field-sizing: content` would do it
  // in CSS, but not yet in every browser a teacher uses.
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const fit = () => {
      el.style.height = "auto"
      // scrollHeight leaves out the border; without it the last line sits
      // 2px under the edge.
      el.style.height = `${el.scrollHeight + el.offsetHeight - el.clientHeight}px`
    }
    fit()
    // And when the width changes (a phone turned, a window resized): the
    // same text wraps into a different number of lines.
    if (typeof ResizeObserver === "undefined") return
    let lastWidth = el.clientWidth
    const observer = new ResizeObserver(() => {
      if (el.clientWidth === lastWidth) return
      lastWidth = el.clientWidth
      fit()
    })
    observer.observe(el)
    return () => observer.disconnect()
  }, [value])
  return (
    <Textarea
      ref={ref}
      id={id}
      rows={1}
      maxLength={maxLength}
      aria-describedby={describedBy}
      value={value}
      // Enter makes a new line: the quiz a student takes shows line breaks
      // (`whitespace-pre-line`), so they are the teacher's to use.
      onChange={(e) => onChange(e.target.value)}
      placeholder={placeholder}
      className={
        small
          ? "min-h-7 flex-1 resize-none overflow-hidden py-1 text-xs sm:text-xs"
          : "min-h-8 flex-1 resize-none overflow-hidden py-1.5 text-sm sm:text-sm"
      }
    />
  )
}
