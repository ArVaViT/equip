import { linkifySegments } from "@/components/announcements/linkify"
import { MARKUP } from "./plainText"

/**
 * An assignment's brief is written in the lesson editor now, and stored as
 * the HTML it produces. Briefs written before that are plain text typed into
 * a textarea, and they stay as they were stored — no migration. The two are
 * told apart by the same test ``asPlainText`` has always used: a formatting
 * tag means HTML. The backend sanitizes on the same rule
 * (``app/core/sanitize.py::looks_like_markup``), so a text the reader
 * renders as HTML is one the server has cleaned.
 */
export function isRichText(text: string): boolean {
  return MARKUP.test(text)
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
}

function linkified(line: string): string {
  return linkifySegments(line)
    .map((segment) =>
      segment.kind === "link"
        ? `<a href="${escapeHtml(segment.value)}">${escapeHtml(segment.value)}</a>`
        : escapeHtml(segment.value),
    )
    .join("")
}

/**
 * Plain text as the HTML a reader would have expected from it: a blank line
 * starts a paragraph, a single line break stays a line break, an address
 * becomes a link. Everything else is escaped — the text is the teacher's
 * words, not markup.
 */
export function plainTextToHtml(text: string): string {
  const paragraphs = text
    .replace(/\r\n?/g, "\n")
    .split(/\n[ \t]*\n+/)
    .map((p) => p.replace(/^\n+|\n+$/g, ""))
    .filter((p) => p.trim() !== "")
  return paragraphs.map((p) => `<p>${p.split("\n").map(linkified).join("<br>")}</p>`).join("")
}

/** The brief as HTML, whichever way it was stored. Not sanitized: the caller does that. */
export function briefAsHtml(text: string): string {
  return isRichText(text) ? text : plainTextToHtml(text)
}

/** An editor left empty still says ``<p></p>``; that is no brief at all. */
export function isBlankBrief(text: string): boolean {
  if (!isRichText(text)) return text.trim() === ""
  const parsed = new DOMParser().parseFromString(text, "text/html")
  return (parsed.body.textContent ?? "").trim() === "" && !parsed.body.querySelector("img, iframe, audio, hr")
}
