import { useContext, useEffect, useRef, useState } from "react"
import { useTranslation } from "react-i18next"
import { AuthContext } from "@/context/auth-context"
import { tieTypographyIn } from "@/lib/typography"
import { renderMathIn } from "@/lib/katex-render"
import { renderToggleCalloutsIn } from "@/lib/callout-toggle"
import { attachCopyButtonsIn } from "@/lib/codeblock-copy"
import { wrapTablesIn } from "@/lib/table-scroll"
import { linkScriptureIn, textForScripture } from "@/lib/scriptureLinks"
import { scriptureService, type Passage } from "@/services/scripture"
import { cn } from "@/lib/utils"
import { ImageLightbox } from "./ImageLightbox"
import { VerseCard } from "./VerseCard"

/**
 * Renders a sanitised text-block via ``dangerouslySetInnerHTML`` and
 * runs KaTeX over any ``<span data-type="inlineMath">`` markers the
 * math extension stored in the source. Lives outside BlockRenderer so
 * the ``useRef`` + ``useEffect`` for the post-render KaTeX pass have
 * a stable host element to anchor against.
 *
 * A lesson's text block and an assignment's brief are both rendered here, so
 * the two read the same: verses open over the page, math renders, images
 * enlarge.
 */
export function LessonHtml({
  html,
  className,
  newTabLinks = false,
}: {
  /** Already sanitized (``lib/sanitize``): this component only renders it. */
  html: string
  /** Added to ``prose``: an assignment's brief is set a little tighter. */
  className?: string
  /**
   * Open web addresses in a new tab. An assignment's brief is read beside
   * the answer being written, and a reader who follows a link wants to come
   * back to both. The sanitizer drops every stored ``target``; this one is
   * set here, in app code, always with ``rel="noopener noreferrer"``.
   */
  newTabLinks?: boolean
}) {
  const { t, i18n } = useTranslation()
  const ref = useRef<HTMLDivElement>(null)
  // Image-lightbox state — the rendered chapter HTML is injected via
  // ``dangerouslySetInnerHTML`` so we can't attach React onClick to
  // each ``<img>``. Instead, delegate clicks at the wrapper div and
  // open the lightbox with the clicked image's src + alt.
  const [lightbox, setLightbox] = useState<{ src: string; alt: string } | null>(null)
  // References in the block open their verse over the lesson (VerseCard).
  // Found by the server after the block renders; until then, plain text.
  const [passages, setPassages] = useState<Passage[]>([])
  const [verse, setVerse] = useState<{ anchor: HTMLElement; passage: Passage } | null>(null)
  // Verse lookups go to a paid scripture API and need an account; a guest
  // reads the references as plain text.
  const signedIn = Boolean(useContext(AuthContext)?.user)
  useEffect(() => {
    const root = ref.current
    if (!root || !signedIn) return
    let live = true
    setVerse(null)
    void scriptureService.passagesIn(textForScripture(root)).then((found) => {
      if (!live) return
      setPassages(found)
      linkScriptureIn(
        root,
        found.map((p) => p.written),
        (written) => t("scripture.open", { ref: written }),
      )
    })
    return () => {
      live = false
    }
  }, [html, t, signedIn])
  useEffect(() => {
    // Order matters: ``renderToggleCalloutsIn`` rewrites parent
    // elements (``div[data-callout="toggle"]`` → ``<details>``), so
    // run it before KaTeX touches descendant spans. Running KaTeX
    // first would still work — the rewrite copies child nodes into
    // ``<summary>`` and the rendered spans go along intact — but
    // toggle-first avoids extra DOM churn.
    renderToggleCalloutsIn(ref.current)
    // A wide table scrolls on its own instead of squeezing its words to a
    // letter a line on a phone (lib/table-scroll).
    wrapTablesIn(ref.current)
    if (newTabLinks) {
      ref.current?.querySelectorAll<HTMLAnchorElement>('a[href^="http://"], a[href^="https://"]').forEach((a) => {
        a.target = "_blank"
        a.rel = "noopener noreferrer"
      })
    }
    // Before KaTeX, which skips the text it has not rendered yet anyway:
    // «Ин 3:16» on one line, no «в» left hanging (lib/typography).
    tieTypographyIn(ref.current, i18n.resolvedLanguage ?? i18n.language)
    // Async fire-and-forget: KaTeX (and its stylesheet) load lazily and
    // only when the chapter actually contains math markers. Copy-button
    // wiring below doesn't depend on math rendering, so no need to await.
    void renderMathIn(ref.current)
    attachCopyButtonsIn(ref.current, {
      copy: t("blockEditor.codeBlock.copy"),
      copied: t("blockEditor.codeBlock.copied"),
      ariaLabel: t("blockEditor.codeBlock.copyAriaLabel"),
    })
  }, [html, t, i18n.resolvedLanguage, i18n.language, newTabLinks])

  const handleClick = (e: React.MouseEvent<HTMLDivElement>) => {
    const target = e.target as HTMLElement
    const cited = target.closest<HTMLElement>("[data-verse]")
    if (cited && ref.current?.contains(cited)) {
      const passage = passages[Number(cited.dataset.verse)]
      // A second tap on the same reference closes its card.
      if (verse?.anchor === cited) setVerse(null)
      else if (passage) setVerse({ anchor: cited, passage })
      return
    }
    if (target.tagName !== "IMG") return
    const img = target as HTMLImageElement
    // Skip tiny / decorative images (icons, small thumbs inside a
    // callout, an inline 16px badge): they shouldn't open a
    // fullscreen modal that hides surrounding content. 100×100 px
    // is the threshold modern editors converge on.
    if (img.naturalWidth < 100 || img.naturalHeight < 100) return
    setLightbox({ src: img.src, alt: img.alt })
  }

  return (
    <>
      <div
        ref={ref}
        onClick={handleClick}
        // `max-w-none` used to sit here and did nothing: `.prose{max-width:68ch}`
        // is later in the built stylesheet at equal specificity, so the measure
        // always won. One of the two was a lie; the measure is the one we meant.
        className={cn("prose", className)}
        // The one place the browser's translator is welcome, re-opening
        // what `translate="no"` on <html> closes (see index.html for why
        // it is closed). Equip ships four languages; a reader whose
        // language is not among them has no other way to read a lesson,
        // and refusing the translator everywhere would have cost them
        // the text rather than protected it.
        //
        // Safe here in a way it is not elsewhere: this subtree is set
        // through `dangerouslySetInnerHTML`, so React holds no child
        // fibers inside it and never tries to reconcile the nodes the
        // translator rewrites. That is exactly the mismatch that threw
        // `insertBefore` on the interface chrome.
        translate="yes"
        dangerouslySetInnerHTML={{ __html: html }}
      />
      {verse && <VerseCard anchor={verse.anchor} passage={verse.passage} onClose={() => setVerse(null)} />}
      {lightbox && (
        <ImageLightbox
          src={lightbox.src}
          alt={lightbox.alt}
          onClose={() => setLightbox(null)}
        />
      )}
    </>
  )
}
