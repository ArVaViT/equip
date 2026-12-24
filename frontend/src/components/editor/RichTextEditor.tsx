import type { TFunction } from "i18next"
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useEditor, EditorContent } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import Link from "@tiptap/extension-link";
import Placeholder from "@tiptap/extension-placeholder";
import Image from "@tiptap/extension-image";
import { Table } from "@tiptap/extension-table";
import { TableRow } from "@tiptap/extension-table-row";
import { TableHeader } from "@tiptap/extension-table-header";
import { TableCell } from "@tiptap/extension-table-cell";
import { CharacterCount } from "@tiptap/extension-character-count";
import { CodeBlockLowlight } from "@tiptap/extension-code-block-lowlight";
import { MathExtension } from "@aarkue/tiptap-math-extension";
import DragHandle from "@tiptap/extension-drag-handle-react";
import { GripVertical } from "lucide-react";
import "katex/dist/katex.min.css";

import { Callout } from "./CalloutExtension";
import { YoutubeEmbed } from "./YoutubeExtension";
import { AudioEmbed } from "./AudioExtension";
import { EditorToolbar } from "./EditorToolbar";
import { lowlight } from "./lowlight";
import { useImageUpload } from "./useImageUpload";
import { useMediaPrompts } from "./useMediaPrompts";
import { cn } from "@/lib/utils";

interface RichTextEditorProps {
  content: string;
  onChange: (html: string) => void;
  placeholder?: string;
  editable?: boolean;
  /** Optional character cap. When set, displays a live count in the
   *  editor footer and enforces the limit via the CharacterCount
   *  extension's ``limit`` option (the cap matches the Pydantic
   *  ``max_length`` on the backing field — currently 500 000 for
   *  ``chapter_blocks.content``). Omit to show no counter at all. */
  characterLimit?: number;
  /** ``basic``: the lesson editor with only what a short text needs —
   *  bold, italic, two heading levels, lists, a quote and links. No
   *  images, video, audio, tables, callouts, code or math, and no drag
   *  handle. An assignment's brief is written in it: the same editor and
   *  the same HTML as a lesson, so it is stored, sanitized, translated and
   *  rendered the same way. A text that already holds one of those opens in
   *  the full editor instead: see ``NEEDS_FULL_EDITOR``. */
  variant?: "full" | "basic";
  /** The id of the element that names the editable area — a
   *  ``contenteditable`` is not labelable, so ``<label htmlFor>`` cannot. */
  labelledBy?: string;
}

/** What only the full editor has a node for. TipTap drops an element it has
 *  no node for as it opens the text, so an old brief opened in ``basic``
 *  lost its images and tables on the first edit. */
const NEEDS_FULL_EDITOR =
  "img, table, iframe, audio, pre, [data-callout], [data-type='inlineMath']";

function needsFullEditor(html: string): boolean {
  return new DOMParser().parseFromString(html, "text/html").querySelector(NEEDS_FULL_EDITOR) !== null;
}

/** The editor has two heading levels, and any other became a plain
 *  paragraph on open. The nearest level keeps it a heading. */
function withEditorHeadings(html: string): string {
  return html.replace(/(<\/?)h1\b/gi, "$1h2").replace(/(<\/?)h[4-6]\b/gi, "$1h3");
}

export default function RichTextEditor({
  content: storedContent,
  onChange,
  placeholder = "Start writing…",
  editable = true,
  characterLimit,
  variant = "full",
  labelledBy,
}: RichTextEditorProps) {
  const content = withEditorHeadings(storedContent);
  // Decided once, as the editor's extensions are.
  const [basic] = useState(() => variant === "basic" && !needsFullEditor(content));
  const { t } = useTranslation();
  const imageUpload = useImageUpload();

  const editor = useEditor({
    extensions: basic
      ? [
          StarterKit.configure({ heading: { levels: [2, 3] }, codeBlock: false }),
          Link.configure({
            openOnClick: false,
            HTMLAttributes: { class: "text-brand underline cursor-pointer" },
          }),
          Placeholder.configure({ placeholder }),
          CharacterCount.configure({ limit: characterLimit ?? null }),
        ]
      : [
          StarterKit.configure({
            heading: { levels: [2, 3] },
            // Disable the bundled plain-text code block so the
            // syntax-highlighted ``CodeBlockLowlight`` registered below
            // owns the node name without a conflict.
            codeBlock: false,
          }),
          Link.configure({
            openOnClick: false,
            HTMLAttributes: { class: "text-brand underline cursor-pointer" },
          }),
          Placeholder.configure({ placeholder }),
          Image.configure({
            HTMLAttributes: {
              class: "rounded-lg max-w-full h-auto my-4",
            },
          }),
          Callout,
          YoutubeEmbed,
          AudioEmbed,
          // ``resizable: false`` deliberately. Cell-resize emits a
          // ``<colgroup>`` with inline ``style="width: Npx"`` attrs that
          // bleach strips on save, so a teacher who resizes a column
          // would lose the width on the next reload — silently. Tables
          // stay flexible-width by default until we extend the bleach
          // allowlist to keep ``col[style]`` through round-trips.
          Table.configure({ resizable: false, HTMLAttributes: { class: "equip-table" } }),
          TableRow,
          TableHeader,
          TableCell,
          CodeBlockLowlight.configure({
            lowlight,
            defaultLanguage: "plaintext",
            // ``language-X`` class on the inner ``<code>`` element is what
            // highlight.js's themes target in CSS, matching the convention
            // every Markdown renderer and docs theme uses.
            languageClassPrefix: "language-",
          }),
          // The extension is always loaded so ``editor.storage.characterCount.characters()``
          // is available for the footer. The ``limit`` option only enforces a
          // hard cap when ``characterLimit`` is set — passing ``null`` /
          // ``undefined`` keeps input unbounded.
          CharacterCount.configure({ limit: characterLimit ?? null }),
          // ``MathExtension`` stores math as ``<span data-type="inlineMath"
          // data-latex="x^2">...</span>`` markers — tiny, sanitizer-friendly,
          // KaTeX renders them via NodeView at view time inside the editor.
          // Outside the editor (``BlockRenderer``) we re-run ``katex.render``
          // on each marker so the student sees the same math.
          // ``evaluation: false`` disables the symbolic-math evaluator that
          // ships with the extension — Bible-school context doesn't need
          // "$1+2=$" auto-expanding to 3.
          MathExtension.configure({
            evaluation: false,
            renderTextMode: "raw-latex",
          }),
        ],
    content,
    editable,
    onUpdate: ({ editor: e, transaction }) => {
      // Not an edit: the first focus or click makes StarterKit add an empty
      // paragraph after a closing list, table or image, and that alone would
      // save the text as changed and send it to be translated again.
      if (!transaction.docChanged) return;
      onChange(e.getHTML());
    },
    editorProps: basic
      ? {
          attributes: {
            class: "prose max-w-none min-h-[120px] px-4 py-3 focus:outline-none",
            ...(labelledBy ? { "aria-labelledby": labelledBy } : {}),
          },
        }
      : {
          attributes: {
            class: "prose max-w-none min-h-[200px] px-4 py-3 focus:outline-none",
            ...(labelledBy ? { "aria-labelledby": labelledBy } : {}),
          },
          handleDrop: (view, event, _slice, moved) =>
            imageUpload.handleDrop(view, event as DragEvent, moved),
          handlePaste: (view, event) =>
            imageUpload.handlePaste(view, event as ClipboardEvent),
          transformPastedHTML: (html) => imageUpload.transformPastedHTML(html),
        },
  });

  // Syncing the TipTap doc to an externally-controlled `content` prop
  // needs care: calling `setContent` echoes back through `onUpdate` if
  // we don't guard on the cached value, causing infinite update loops.
  const lastExternalContent = useRef(content);
  useEffect(() => {
    if (!editor || editor.isDestroyed) return;
    if (content === lastExternalContent.current) return;
    lastExternalContent.current = content;
    const currentHTML = editor.getHTML();
    if (currentHTML !== content) {
      editor.commands.setContent(content, { emitUpdate: false });
    }
  }, [content, editor]);

  const { setLink, addImage, addYoutube, addAudio, addMath } = useMediaPrompts(editor, imageUpload);

  // TipTap mutates the editor in place; reading
  // ``editor.storage.characterCount.characters()`` only refreshes on a
  // React re-render, and so do the toolbar's ``isActive`` buttons.
  // Subscribing to ``transaction`` (an edit or a cursor move; ``update``
  // is an edit only) and bumping ``tick`` is the cheapest way to drive
  // that re-render.
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!editor) return;
    const handler = () => setTick((v) => v + 1);
    editor.on("transaction", handler);
    return () => {
      editor.off("transaction", handler);
    };
  }, [editor]);

  const count = useMemo(() => {
    if (!editor) return 0;
    return editor.storage.characterCount?.characters?.() ?? 0;
    // ``tick`` is intentional: it drives the recompute. See above.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editor, tick]);

  if (!editor) return null;

  return (
    <div className="relative rounded-md -strong bg-surface">
      {editable && (
        <EditorToolbar
          editor={editor}
          variant={basic ? "basic" : "full"}
          uploading={imageUpload.uploading}
          onAddImage={addImage}
          onAddYoutube={addYoutube}
          onAddAudio={addAudio}
          onAddMath={addMath}
          onSetLink={setLink}
        />
      )}
      {editable && !basic && (
        // Floating drag-handle that follows the caret / hover. The
        // extension uses floating-ui to anchor itself to the block
        // under the cursor; ``nested`` widens the target set from
        // top-level blocks only to also include list items and table
        // cells, which is what teachers actually want to reorder.
        <DragHandle editor={editor} nested>
          <button
            type="button"
            aria-label={t("blockEditor.toolbar.dragHandle")}
            title={t("blockEditor.toolbar.dragHandle")}
            className="flex h-6 w-5 cursor-grab items-center justify-center rounded text-ink-muted transition-colors hover:bg-muted hover:text-ink active:cursor-grabbing focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand focus-visible:ring-offset-2 focus-visible:ring-offset-background"
          >
            <GripVertical size={14} strokeWidth={1.75} aria-hidden="true" />
          </button>
        </DragHandle>
      )}
      <EditorContent editor={editor} />
      {editable && characterLimit !== undefined && (
        <CharacterCounter count={count} limit={characterLimit} t={t} />
      )}
    </div>
  );
}

/**
 * Footer counter showing a slim progress bar + ``N / LIMIT`` label,
 * with editorial colour shifts as the user nears the cap. The bar
 * gives teachers an at-a-glance "how full is this block?" cue
 * without needing to read the digits — useful when the limit is
 * five-digit (``chapter_blocks.content`` is 500 000) and the absolute
 * count is hard to feel.
 *
 * Single caller; lives in this module to keep the editor's
 * presentational surface scoped to one file.
 */
function CharacterCounter({
  count,
  limit,
  t,
}: {
  count: number;
  limit: number;
  t: TFunction;
}) {
  const ratio = Math.min(count / limit, 1);
  const tone = ratio >= 1 ? "destructive" : ratio >= 0.9 ? "warning" : "muted";
  // Convert to a 0–100 integer so the inline ``width`` style stays
  // stable across renders; React would otherwise compare new float
  // strings ("23.4%") each keystroke even when visually unchanged.
  const percent = Math.round(ratio * 100);
  return (
    <div className="border-t border-edge-strong">
      <div
        className="h-0.5 w-full bg-muted/60"
        role="presentation"
        aria-hidden="true"
      >
        <div
          className={cn(
            "h-full transition-[width] duration-150 ease-out",
            tone === "muted" && "bg-ink-muted/40",
            tone === "warning" && "bg-warning",
            tone === "destructive" && "bg-destructive",
          )}
          style={{ width: `${percent}%` }}
        />
      </div>
      <div
        // ``aria-live: polite`` is intentional — at threshold crossings
        // the assertive tone change in the label below tells the user
        // they're nearing the cap without spamming every keystroke.
        aria-live="polite"
        className="flex items-center justify-between px-3 py-1.5 text-xs tabular-nums"
      >
        <span
          className={cn(
            "transition-colors",
            tone === "muted" && "text-ink-muted",
            tone === "warning" && "text-warning font-medium",
            tone === "destructive" && "text-destructive font-medium",
          )}
        >
          {t("blockEditor.toolbar.characters", { count, limit })}
        </span>
      </div>
    </div>
  );
}
