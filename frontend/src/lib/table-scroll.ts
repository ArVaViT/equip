/**
 * Wraps every ``<table>`` under ``container`` in a
 * ``<div class="table-scroll">`` that scrolls sideways.
 *
 * Why: on a 390px phone a table with four or five columns does not fit.
 * Cells used to squeeze to one letter per line instead — «Ан-тио-хия»,
 * «15:3 / 5» — because the reading surface lets a word break anywhere and
 * hyphenates, and both lower the narrowest width a column will accept.
 * ``index.css`` now keeps words whole inside cells; the table may then be
 * wider than the screen, and this wrapper lets the reader scroll it instead
 * of the whole page sliding sideways.
 *
 * Why a DOM walk: the chapter HTML arrives through
 * ``dangerouslySetInnerHTML`` and the stored HTML has no wrapper (TipTap
 * writes a bare ``<table>``), the same view-time rewrite the toggle-callout
 * and copy-button helpers use. Idempotent: a table already inside a
 * wrapper is left alone.
 */
export function wrapTablesIn(container: HTMLElement | null): void {
  if (!container) return
  for (const table of container.querySelectorAll("table")) {
    const parent = table.parentElement
    if (!parent || parent.classList.contains("table-scroll")) continue
    const wrapper = document.createElement("div")
    wrapper.className = "table-scroll"
    parent.insertBefore(wrapper, table)
    wrapper.appendChild(table)
  }
}
