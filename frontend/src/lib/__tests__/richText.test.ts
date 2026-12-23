// @vitest-environment jsdom
import { describe, expect, it } from "vitest"

import { briefAsHtml, isBlankBrief, isRichText, plainTextToHtml } from "../richText"
import { sanitizeHtml } from "../sanitize"

describe("plainTextToHtml — a brief typed before the editor", () => {
  it("keeps paragraphs and line breaks as they were typed", () => {
    expect(plainTextToHtml("Первое\nвторое\n\nТретье")).toBe("<p>Первое<br>второе</p><p>Третье</p>")
  })

  it("makes an address a link and leaves the full stop after it", () => {
    expect(plainTextToHtml("Откройте https://historyglobe.org/map.")).toBe(
      '<p>Откройте <a href="https://historyglobe.org/map">https://historyglobe.org/map</a>.</p>',
    )
  })

  it("escapes everything else: the text is words, not markup", () => {
    const html = plainTextToHtml('2 < 3 & <script>x()</script> "q"')
    expect(html).toBe("<p>2 &lt; 3 &amp; &lt;script&gt;x()&lt;/script&gt; &quot;q&quot;</p>")
  })

  it("an address cannot break out of its attribute", () => {
    const html = sanitizeHtml(plainTextToHtml('https://x.y/"onmouseover="alert(1)'))
    const doc = new DOMParser().parseFromString(html, "text/html")
    const a = doc.querySelector("a")!
    expect(a.getAttributeNames()).toEqual(["href"])
    expect(a.getAttribute("href")).toBe("https://x.y/")
  })
})

describe("briefAsHtml — whichever way the brief was stored", () => {
  it("passes editor HTML through", () => {
    const html = "<h2>Задание</h2><ul><li><p>Прочитать</p></li></ul>"
    expect(isRichText(html)).toBe(true)
    expect(briefAsHtml(html)).toBe(html)
  })

  it("turns plain text into paragraphs", () => {
    expect(isRichText("Прочитайте Рим 8")).toBe(false)
    expect(briefAsHtml("Прочитайте Рим 8")).toBe("<p>Прочитайте Рим 8</p>")
  })
})

describe("isBlankBrief", () => {
  it("an emptied editor is no brief", () => {
    expect(isBlankBrief("<p></p>")).toBe(true)
    expect(isBlankBrief("  ")).toBe(true)
    expect(isBlankBrief("<p>x</p>")).toBe(false)
    expect(isBlankBrief("x")).toBe(false)
  })

  it("a brief that is only a recording is a brief", () => {
    expect(isBlankBrief('<p></p><audio controls src="https://x.test/a.mp3"></audio>')).toBe(false)
  })
})
