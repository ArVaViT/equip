import { describe, expect, it } from "vitest"
import { wrapTablesIn } from "../table-scroll"

function makeContainer(innerHTML: string): HTMLDivElement {
  const div = document.createElement("div")
  div.innerHTML = innerHTML
  return div
}

describe("wrapTablesIn", () => {
  it("puts each table inside a scrolling wrapper, in place", () => {
    const container = makeContainer(
      '<p>before</p><table class="equip-table"><tbody><tr><td>Антиохия</td></tr></tbody></table><p>after</p>',
    )
    wrapTablesIn(container)
    const children = Array.from(container.children)
    expect(children.map((el) => el.tagName)).toEqual(["P", "DIV", "P"])
    expect(children[1]?.className).toBe("table-scroll")
    expect(children[1]?.querySelector(":scope > table.equip-table")).not.toBeNull()
  })

  it("wraps a table without the editor's class too", () => {
    const container = makeContainer("<table><tr><td>x</td></tr></table>")
    wrapTablesIn(container)
    expect(container.querySelector(".table-scroll > table")).not.toBeNull()
  })

  it("is idempotent", () => {
    const container = makeContainer("<table><tr><td>x</td></tr></table>")
    wrapTablesIn(container)
    wrapTablesIn(container)
    expect(container.querySelectorAll(".table-scroll").length).toBe(1)
  })

  it("tolerates a null container", () => {
    expect(() => wrapTablesIn(null)).not.toThrow()
  })
})
