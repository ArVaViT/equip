import type { TFunction } from "i18next"
import type { QuizQuestionType } from "@/types"

export interface DraftOption {
  id: string
  option_text: string
  is_correct: boolean
  order_index: number
}

export interface DraftQuestion {
  id: string
  question_text: string
  question_type: QuizQuestionType
  order_index: number
  points: number
  min_words: number | null
  /** As typed; blank means none. */
  explanation: string
  options: DraftOption[]
}

let _uid = 0
function uid(): string {
  return `draft-${++_uid}-${Date.now()}`
}

export function makeTrueFalseOptions(): DraftOption[] {
  return [
    { id: uid(), option_text: "True", is_correct: true, order_index: 0 },
    { id: uid(), option_text: "False", is_correct: false, order_index: 1 },
  ]
}

/**
 * Map a True/False option's persisted English value to the localized
 * display string. The DB stores ``"True"`` / ``"False"`` literally
 * (legacy + keeps the schema locale-neutral); the UI renders the
 * translation via the ``quizEditor.questions.trueFalseOption.*`` keys.
 *
 * Unknown values fall back to the raw text so nothing silently
 * disappears if a future option type slips through.
 */
export function getTrueFalseLabel(optionText: string, t: TFunction): string {
  if (optionText === "True") return t("quizEditor.questions.trueFalseOption.True")
  if (optionText === "False") return t("quizEditor.questions.trueFalseOption.False")
  return optionText
}

/** What the server is sent for a draft's explanation: blank is none. */
export function explanationToSend(text: string): string | null {
  return text.trim() ? text : null
}

export function makeDefaultOption(order: number): DraftOption {
  return { id: uid(), option_text: "", is_correct: false, order_index: order }
}

export function makeDefaultQuestion(order: number): DraftQuestion {
  return {
    id: uid(),
    question_text: "",
    question_type: "multiple_choice",
    order_index: order,
    points: 1,
    min_words: null,
    explanation: "",
    options: [makeDefaultOption(0), makeDefaultOption(1)],
  }
}
