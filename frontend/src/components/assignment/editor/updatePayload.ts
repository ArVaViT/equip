import type { Assignment } from "@/types"
import { formStateToPayload, type AssignmentFormState } from "./types"

/**
 * The update for an assignment being edited: the form's payload without
 * a description the teacher did not change.
 *
 * A cleared description goes as `null`, and the server removes it in every
 * language; one left as it was is not sent, so a save made to fix a title
 * or a deadline does not write the description again.
 */
export function assignmentUpdatePayload(form: AssignmentFormState, saved: Assignment) {
  const { description, ...rest } = formStateToPayload(form)
  const unchanged = description === (saved.description?.trim() || null)
  return unchanged ? rest : { ...rest, description }
}
