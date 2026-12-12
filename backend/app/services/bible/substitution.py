"""Pre/post-translation Bible verse substitution.

The translation pipeline calls these around each Gemini request that
carries HTML content. The point: the teacher writes a Russian Synodal
quote, but an English-locale student should see the canonical KJV text
— not Gemini's paraphrase, not the source-locale verse.

Algorithm (``pre_substitute``):

1. Walk every ``<blockquote>...</blockquote>`` in the source HTML.
2. Look at the ~80 chars immediately following the closing ``</blockquote>``
   for a parenthesized reference (``(Деян. 20:28)`` / ``(Acts 1:8)``).
3. Parse the reference. If it doesn't resolve to a known book, leave alone.
4. Look up the canonical text in the ``source_locale``. If we don't have
   it bundled, leave alone.
5. Compare the author's blockquote text (HTML-stripped, whitespace-folded)
   to the canonical text using ``difflib.SequenceMatcher``. If
   similarity ≥ 0.80, this is a canonical quote — replace the
   blockquote's inner text with a marker token. Track the substitution.
6. Markers are plain-ASCII ``VERSE_<random hex>`` strings. They survive
   JSON encoding to Gemini, the Postgres ``TEXT`` column they end up
   stored in (NUL bytes are forbidden there — that was the v1 bug
   that left raw markers visible in students' EN view), and the
   prompt's "preserve placeholders verbatim" rule which the model
   honours for identifier-shaped tokens.

``post_substitute`` is the inverse: replace each marker in the
translated HTML with the canonical ``target_locale`` text. If the
target-locale lookup fails (e.g. an exotic verse missing from the
bundled file), restore the original blockquote text instead — better
than leaving a marker visible in the rendered output.

The canonical text arrives **bare**: an edition prints Scripture, not
somebody's quotation of it, so there are no quotation marks around it.
The author's marks, meanwhile, were part of the span the marker ate. Put
back naively, that is a verse presented two ways in one lesson — the
recognised quotation restored without marks, the unrecognised one a few
lines down still carrying the author's — which is what a bilingual
editor found across the whole of generation 8: Russian source 18 of 18
featured verses quoted, German 5, Ukrainian 5, English 6. So
``pre_substitute`` also records *whether the author quoted*, and
``post_substitute`` re-wraps the canonical text in the marks the target
language sets a quotation in. See ``_swallowed_quotes`` for what counts
as quoted and why one mark is not enough.

"Bare" needs one qualification, and it is the second half of what the
editor found. An edition that sets direct speech in quotation marks
prints a *fragment* of one when the speech runs across a verse boundary:
the Berean Standard Bible answers a request for Acts 1:8 with
``But you will receive power … to the ends of the earth.”`` — a closing
mark whose opening is in verse 7. Of the four editions quoted here, only
the English one does this (verified against the live API on 2026-08-20),
which is precisely why the English column was the one with blockquotes
that open without a mark and close with one. ``_drop_unpaired_edge_mark``
removes it, and only where "unpaired" is provable rather than guessed.

Why ≥ 0.80: SequenceMatcher tolerates minor punctuation/hyphenation
differences (em-dash variants, ё vs е, smart quotes, "the" / "ye")
without false-matching paraphrases. We tested empirically on the Acts
course's blockquotes — author copy-pasted Synodal hits ≥ 0.95;
paraphrases land below 0.6.
"""

from __future__ import annotations

import logging
import re
import secrets
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from html import unescape
from typing import TYPE_CHECKING, Final

from app.core.sanitize import html_to_plain_text
from app.schemas.locale import QUOTATION_MARKS
from app.services.bible.api_source import (
    API_BIBLE_IDS,
    TRUSTED_BUNDLE_LOCALES,
    absence_is_remembered,
    fetch_verse,
)
from app.services.bible.books import display_book_name
from app.services.bible.psalm_numbering import as_reference_numbering, remap_psalm
from app.services.bible.references import (
    BareReference,
    BibleRef,
    ParsedReference,
    parse_bare_references,
    parse_references,
)
from app.services.bible.store import lookup

if TYPE_CHECKING:
    from app.schemas.locale import LocaleCode

logger = logging.getLogger(__name__)


# Match a blockquote and capture its inner text + the position of the
# closing tag so we can scan for an adjacent reference.
_BLOCKQUOTE_PATTERN = re.compile(
    r"<blockquote\b[^>]*>(?P<inner>.*?)</blockquote>",
    re.IGNORECASE | re.DOTALL,
)

#: A blockquote whose whole content is one block element, and the three
#: pieces of it: the opening tag, what it holds, the closing tag.
#:
#: This exists because the marker replaces the blockquote's *inner*, and
#: an inner that is ``<p>verse</p>`` takes the paragraph with it. The
#: canonical text is then pasted back bare, the translation has one
#: fewer paragraph than the source, and ``validation._check_tags``
#: parks the row — in every target language, on every retry, because
#: the translation is correct and the shape is not.
#:
#: Measured against production on 2026-08-24: two blocks quoting the
#: same verse, one written ``<blockquote><p>…</p></blockquote>`` and one
#: ``<blockquote>…</blockquote>``. The first parked in all three
#: languages; the second came back translated with the reference
#: renumbered. Nothing else differed.
#:
#: It is the editor's own shape. TipTap declares blockquote as
#: ``content: "block+"`` (``@tiptap/extension-blockquote``), so every
#: quotation a teacher inserts with the toolbar button is wrapped in a
#: paragraph. The eighteen blockquotes in the live courses have no
#: wrapper only because those courses were seeded by script.
#:
#: Deliberately narrow: one element, filling the whole inner, with no
#: second one of the same name nested inside it. Anything else is left
#: exactly as it was — a blockquote holding two paragraphs is a shape
#: this has no opinion about, and guessing at it would be worse than
#: the defect.
_LONE_BLOCK_WRAPPER = re.compile(
    r"^\s*(?P<open><(?P<tag>p|div)\b[^>]*>)(?P<body>.*)(?P<close></(?P=tag)\s*>)\s*$",
    re.IGNORECASE | re.DOTALL,
)


#: Block-level markup that must not be swallowed by a marker.
_BLOCK_INSIDE = re.compile(r"<(?:p|div|h[1-6]|ul|ol|li|blockquote|pre|table|details)\b", re.IGNORECASE)


def _peel_wrapper(inner: str) -> tuple[str, str, str]:
    """``inner`` split into (opening tag, content, closing tag).

    Empty strings for the tags when there is nothing to peel, so the
    caller can always concatenate the three parts back and get what it
    started with.
    """
    match = _LONE_BLOCK_WRAPPER.match(inner)
    if match is None:
        return "", inner, ""
    body = match.group("body")
    if re.search(rf"<{match.group('tag')}\b", body, re.IGNORECASE):
        # Two of them nested, or two side by side sharing one closing
        # tag by the greedy match. Not one wrapper, so not ours.
        return "", inner, ""
    return match.group("open"), body, match.group("close")


# How far past the closing </blockquote> to look for "(Acts 1:8)".
# Most academic prose puts the reference immediately after; 120 chars
# leaves room for a small leading phrase like " — see also " before
# the parens. Going much wider invites false matches.
_REFERENCE_LOOKAHEAD = 120

# Similarity threshold between the author's blockquote text and the
# canonical source-locale verse. Below this we assume the author
# paraphrased and leave the quote alone.
_SIMILARITY_THRESHOLD = 0.80

# How much of the canonical verse may stand *in front of* the author's
# quotation before the two stop being the same span.
#
# A verse is one span of words and a quotation of it is another, and
# similarity alone cannot tell "the same words" from "those words and a
# clause before them". Both score high; only one of them is safe to
# paste back. An author who quotes ``Glaube an den Herrn Jesus…`` from
# Acts 16:31 has deliberately left the narrator behind, and putting the
# whole verse in their marks gives a German reader
# ``„Sie aber sprachen: Glaube an den Herrn Jesus…“`` — the sentence
# that introduces the verse, presented as the verse. Measured over the
# live catalogue on 2026-08-22: of 163 quotations the Daily Challenge
# sources hand this module, ten begin partway into their verse and
# every one of them reaches the reader with the head of the verse
# inside the quotation marks. ``John 14:6`` opens with ``Jesus saith
# unto him,``; ``Exodus 32:1`` with a hundred and forty-five characters
# of narrative before ``make us gods``.
#
# So a head is measured, and a substantial one declines the
# substitution. The author's own words then stand and the model
# translates them — a rendering that is not the edition's, in the span
# the author chose, which is the trade this layer already makes
# everywhere the canonical text cannot be had (see
# ``canonical_for_display``). The alternative is cutting the target
# edition at the place we cut the source one, and where that place is in
# a language nobody here is reading is a guess.
#
# The *tail* is not measured and deliberately. A quotation that stops
# early is still the beginning of the verse the citation names, and a
# reader shown the rest of it has been shown the cited verse — nothing
# is attributed to Scripture that Scripture does not say. Editors
# reported both as one complaint; they are not one, and only the head
# can change what the verse means.
#
# Superseded for the tail on 2026-12-11: a quotation that stops early is
# no longer substituted at all (``_left_out``), because the rest of the
# verse pasted into the author's sentence breaks the sentence. The head
# is still measured here, first, and for the reason above.
#
# Twelve characters, because that is where the two populations part.
# Measured over every quotation in the live sources: 163 of 232 have no
# head at all, and of the rest the ones under twelve are a conjunction
# the author dropped — ``И``, ``Итак``, ``And``, ``Now``, ``Между тем``
# — while from twelve up they are almost uniformly somebody speaking:
# ``Павел сказал:``, ``Они же сказали:``, ``Петр же сказал им:``,
# ``Но Петр сказал ему:``, ``Jesus saith unto him,``. Fifty
# substitutions decline at this bar and 182 stand.
#
# Two of the fifty are not heads at all but the same verse worded by a
# different edition — the KJV's ``Wherewithal shall a young man cleanse
# his way?`` against an author quoting ``How can a young man keep his
# way pure?`` — and both disappear when the measurement is made with a
# key in the environment, because ``canonical_candidates_for_source``
# then offers the edition the author was actually reading and the head
# against *that* is nought. The number above is the offline one, which
# is the pessimistic one.
_MAX_CANONICAL_HEAD = 12

# Below this many characters, "the author quoted part of the verse" is
# not a claim the arithmetic can support: a short quotation matched at
# all is mostly noise, and the head measurement is noise with it.
_MIN_HEAD_MEASURABLE = 40

# When the words apparently skipped are the author's own opening said
# differently, there is no head and nothing was skipped.
#
# The measurement finds where the author's words first line up with the
# canonical ones, and a *rewording* moves that line-up as surely as a
# skipped clause does: an author quoting "For God did not send his Son"
# against a bundled KJV reading "For God sent not his Son" anchors
# sixteen characters in, exactly like an author who began after "Они же
# сказали:". The two are told apart by asking whether the skipped text
# is present in the author's opening at all — 0.60 for the John 3:17
# rewording against 0.15 for the Acts 16:31 frame, 0.27 for
# ``Jesus saith unto him,`` and 0.26 for ``Петр же сказал им:``.
#
# This matters most where it is least visible: with a key in the
# environment the author's own edition is usually among the candidates
# and the question never arises, and CI has no key. A bar that only
# holds when the network answers is not a bar.
_HEAD_IS_A_REWORDING = 0.5


@dataclass(frozen=True, slots=True)
class Substitution:
    """One verse substitution recorded by ``pre_substitute`` and consumed
    by ``post_substitute``. ``marker`` is the ASCII ``VERSE_<hex>``
    sentinel that replaces the blockquote's inner text in the markered
    HTML; ``ref`` points at the canonical Bible passage;
    ``original_inner`` is the author's text (stripped of HTML), kept
    for safe fallback when the target locale's lookup misses;
    ``ref_tail`` is the parenthesized reference text that lived
    immediately after the verse (e.g. ``(Matt. 28:19).``) and is
    re-localized by ``post_substitute`` so a Russian reader sees
    ``(Матф. 28:19).`` instead of the source-locale form.

    ``opening_quote_lost`` / ``closing_quote_lost`` say that the author
    presented this verse as a quotation and that the mark on that side
    went into the marker with the verse. They are the two halves of one
    answer, and they are answered separately because the marks do not
    always fall on the same side of the span: an author who wrote
    ``«…до края земли (Деян. 1:8)»`` put the opening mark inside the
    replaced text and the closing mark after the citation, where it
    survives the round trip untouched. Restoring both would give that
    verse two closing marks. Both default to ``False``, so a
    ``Substitution`` built by hand — or unpickled from a queue written by
    the previous version — adds nothing, which is exactly the old
    behaviour."""

    marker: str
    ref: BibleRef
    original_inner: str
    ref_tail: str = ""
    opening_quote_lost: bool = False
    closing_quote_lost: bool = False


def _strip_html(html: str) -> str:
    """Crude HTML → plain text. Sufficient for similarity comparison.

    The tag pass lives in ``core.sanitize`` now — one implementation
    for the three places that read prose out of markup. Entities are
    decoded afterwards: a verse pasted from Word carries ``&nbsp;`` where
    the canonical text has a space, and the similarity ratio should be
    measured on the words, not on how the spaces between them were
    spelled.
    """
    return unescape(html_to_plain_text(html))


# An inline tag that opens just before a citation and closes just after
# it: ``<strong>(Ин. 3:16)</strong>``. Nothing block-level — a citation
# never sits alone in its own paragraph inside the blockquote.
_OPENING_INLINE_TAG_AT_END = re.compile(
    r"<(?:strong|b|em|i|u|s|span|mark|sup|sub|small)\b[^>]*>\s*$",
    re.IGNORECASE,
)
# The tags a citation tail may start with, before its first visible
# character — the same ones ``_citation_start`` walked back over.
_LEADING_INLINE_TAGS = re.compile(r"^(?:\s*<[^>]+>)*")


def _citation_start(inner: str, ref_start: int) -> int:
    """Where the citation begins in ``inner``, given where its book name
    does.

    The reference regex starts at ``Acts`` / ``Деян.``; the citation the
    author wrote starts earlier — at the ``(`` in front of it, and at any
    inline tag wrapping the pair. Both are walked back over, in whichever
    order they come: ``<strong>(Ин. 3:16)</strong>`` and
    ``(<strong>Ин. 3:16</strong>)`` are both one citation.

    Until 2026-09-05 only the ``(`` was, and a citation set in bold —
    what Word produces when the author bolded it — lost its opening tag
    to the marker: ``<strong>`` went into the verse text the marker
    replaced and ``</strong>`` stayed in the tail. The source had two
    ``strong`` tags and the translation one; the validator parked the
    row as ``markup_mismatch`` and the course sat in ``publishing``.
    """
    start = ref_start
    while True:
        left = inner[:start]
        stripped = left.rstrip()
        if stripped.endswith("("):
            start = len(stripped) - 1
            continue
        opening = _OPENING_INLINE_TAG_AT_END.search(left)
        if opening is not None:
            start = opening.start()
            continue
        return start


def _normalize_for_compare(s: str) -> str:
    """Fold case and replace known-confusable punctuation so that
    SequenceMatcher's edit-distance is dominated by real word changes,
    not stylistic variants."""
    s = s.lower()
    # Smart quotes / em-dashes / non-breaking spaces → plain.
    table = str.maketrans(
        {
            "«": '"',
            "»": '"',
            "“": '"',
            "”": '"',
            "‘": "'",
            "’": "'",
            "—": "-",
            "–": "-",
            "−": "-",
            "\xa0": " ",
            "ё": "е",
            "Ё": "е",
        }
    )
    s = s.translate(table)
    return " ".join(s.split())


def _canonical_head(author_text: str, canonical: str) -> int:
    """How much of ``canonical`` stands in front of the words the author
    quoted, in characters.

    Zero when the author began where the verse begins, which is the
    ordinary case and the only one that can be pasted back whole. See
    ``_MAX_CANONICAL_HEAD`` for what a large answer means and why it
    declines rather than trims.

    A short quotation gets zero unconditionally: three words matched
    somewhere in the middle of a verse says nothing about where the
    author started, and measuring it would decline substitutions that
    are perfectly sound.
    """
    normalized_author = _normalize_for_compare(author_text)
    if len(normalized_author) < _MIN_HEAD_MEASURABLE:
        return 0
    normalized_canonical = _normalize_for_compare(canonical)
    matcher = SequenceMatcher(None, normalized_author, normalized_canonical)
    anchors = [block for block in matcher.get_matching_blocks() if block.size >= 12]
    if not anchors:
        return 0
    head = anchors[0].b
    if head <= _MAX_CANONICAL_HEAD:
        return head
    skipped = normalized_canonical[:head]
    opening = normalized_author[: head + 8]
    if SequenceMatcher(None, skipped, opening).ratio() >= _HEAD_IS_A_REWORDING:
        # Not skipped at all — see ``_HEAD_IS_A_REWORDING``.
        return 0
    return head


#: How much an author has to have written before "these are the opening
#: words of that verse" is a claim worth acting on.
#:
#: The same floor ``_MIN_HEAD_MEASURABLE`` sets and for the same reason:
#: a handful of words matched against the first handful of a verse is
#: mostly noise, and acting on it would paste a whole verse in place of
#: a phrase. Every one of the 28 live quotations this exists for is well
#: over it — the shortest is 94 characters.
_MIN_QUOTATION_FOR_PREFIX: Final[int] = 40


def _same_words(author_text: str, canonical: str) -> float:
    """How nearly ``author_text`` is *the words of* ``canonical``.

    The whole verse and the beginning of it, whichever the author was
    quoting, because measuring only against the whole penalises the
    author for stopping early — and stopping early is the ordinary way
    to quote:

        Psalm 1:1 states, "Blessed is the man that walketh not in the
        counsel of the ungodly..."

    Word for word the opening of the verse, and 0.61 against the whole
    of it, so the substitution was declined and the model translated
    Scripture itself. It rendered *in the counsel of the ungodly* into
    Russian as «во тьме нечестивых» — *in the darkness of the wicked* —
    which is a different sentence, served to a reader as the Psalm.

    This is the rule ``_MAX_CANONICAL_HEAD`` already states, applied
    where it was missing. A quotation that stops early is still the
    beginning of the verse the citation names, so nothing is attributed
    to Scripture that Scripture does not say; a quotation that *starts*
    late is a different span and the head gate declines it. The
    similarity ratio was the one place that still read a truncated
    quotation as a poor match rather than a partial one.

    Measured over the 1 687 live English sources on 2026-08-22: 81
    quotations match the whole verse and substitute today; 28 more match
    its opening exactly — every one of them scores 1.00 as a prefix —
    and 25 are paraphrases that match neither and stay declined, which
    is the population this must not touch.

    Below ``_MIN_QUOTATION_FOR_PREFIX`` characters only the whole verse
    is asked, and a quotation at least as long as the verse has no
    prefix to be.

    Since 2026-12-11 this answers only "are these the verse's words".
    Whether they are *all* of the verse is ``_left_out``'s question, and
    a prefix that scores 1.00 here is declined there — see
    ``_first_verse_these_words_are`` for why.
    """
    author = _normalize_for_compare(author_text)
    verse = _normalize_for_compare(canonical)
    whole = SequenceMatcher(None, author, verse).ratio()
    if len(author) < _MIN_QUOTATION_FOR_PREFIX or len(author) >= len(verse):
        return whole
    return max(whole, SequenceMatcher(None, author, verse[: len(author)]).ratio())


#: Words a quotation may leave off its verse and still be the whole verse.
#:
#: Conjunctions and particles that tie a verse to the one before it —
#: «И», «Итак», «ибо», *And*, *For*, *Now* — and nothing that carries
#: content. An author drops them as a matter of course when the verse
#: stands in their own sentence, and the verse the reader is shown in
#: their place is still the verse the author quoted. A pronoun, a name,
#: a verb of speech is a different matter: «говоря:» left off Acts 11:3
#: is the edition's ``and said,`` arriving in the middle of the author's
#: sentence, which is one of the defects this list exists to keep out.
#:
#: One set for the four languages rather than four: a quotation is
#: compared against the source language's edition, the sets do not
#: collide in any way that matters, and a word missing from the right
#: list costs a substitution, never a broken sentence.
_CONNECTIVES: Final[frozenset[str]] = frozenset(
    {
        # ru
        "и", "а", "но", "да", "ибо", "итак", "же", "ж", "тогда", "даже", "се", "вот",
        "ведь", "или", "так", "также", "тоже", "потому", "притом", "впрочем", "однако",
        "между", "тем",  # «Между тем», which opens Acts 8:4 and many a verse after it
        # uk
        "і", "й", "та", "але", "бо", "отже", "тоді", "навіть", "ось", "от", "адже",
        "або", "чи", "тож", "також", "проте", "однак",
        # en
        "and", "but", "for", "now", "then", "so", "therefore", "behold", "lo", "yea",
        "verily", "truly", "also", "even", "or", "nor", "yet", "thus", "wherefore", "moreover",
        # de
        "und", "aber", "denn", "nun", "da", "siehe", "doch", "auch", "oder",
        "sondern", "darum", "deshalb", "dann", "ja",
    }
)  # fmt: skip

_WORDS: Final = re.compile(r"[^\W\d_]+", re.UNICODE)

#: How alike two words have to be to count as one word spelled two ways —
#: ``святаго`` against ``святого``, ``Петр`` against ``Пётр`` before
#: folding. Below it they are two different words.
_SAME_WORD: Final[float] = 0.6


def _left_out(author_text: str, canonical: str) -> list[str]:
    """Words of ``canonical`` the author did not quote, connectives aside.

    Empty when the author quoted the whole verse — the only quotation
    whose place the whole verse can take. See ``_first_verse_these_words_are``
    for why a part of a verse is no longer pasted over with all of it.

    Read word by word, and generously where the two disagree on wording
    rather than on extent. A stretch the author worded differently —
    another edition, ``did not send`` for ``sent not`` — is a rewording
    and leaves nothing out unless the verse's stretch is the longer one,
    and then only the words that resemble nothing the author wrote. A
    stretch the author simply does not have is left out, word for word.
    """
    author = _WORDS.findall(_normalize_for_compare(author_text))
    verse = _WORDS.findall(_normalize_for_compare(canonical))
    missing: list[str] = []
    # The author's words the alignment could not place. Another edition
    # orders a clause differently — ``that the world through him might be
    # saved`` against ``that the world might be saved through him`` — and
    # a word the verse has *here* that the author has *there* was quoted.
    unplaced: list[str] = []
    matcher = SequenceMatcher(None, author, verse, autojunk=False)
    for tag, a_from, a_to, v_from, v_to in matcher.get_opcodes():
        if tag == "insert":
            missing.extend(verse[v_from:v_to])
        elif tag == "delete":
            unplaced.extend(author[a_from:a_to])
        elif tag == "replace":
            ours = author[a_from:a_to]
            if (v_to - v_from) > (a_to - a_from):
                missing.extend(
                    word
                    for word in verse[v_from:v_to]
                    if not any(SequenceMatcher(None, word, mine).ratio() >= _SAME_WORD for mine in ours)
                )
            else:
                unplaced.extend(ours)
    left_out: list[str] = []
    for word in missing:
        if word in _CONNECTIVES:
            continue
        if word in unplaced:
            unplaced.remove(word)
            continue
        left_out.append(word)
    return left_out


def _goes_on(author_text: str, canonical: str) -> list[str]:
    """Words the author quoted past the end of the verse, connectives
    aside — the tail-end mirror of ``_left_out``.

    A quotation that runs on into the next verse is not this verse
    either, and substituting it drops the rest: «…открывая и доказывая
    им, что Христу надлежало пострадать и воскреснуть из мертвых» cited
    (17:2–3) was matched, through the document's own «(17:2)», to 17:2
    alone, and the English lesson lost "the Christ had to suffer and rise
    from the dead". Three such quotations in the Acts course (17:2,
    2 Cor. 11:32, 13:9 running into 13:10's «сказал»).

    Only what follows the last word the two share. Words the author has
    *in front of* the verse are where editions draw a verse boundary
    differently — «И нет ни в ком ином спасения» opens Acts 4:12 in the
    printed Synodal and closes 4:11 in the bundle — and the head gate
    (``_canonical_head``) already answers for the front.
    """
    author = _WORDS.findall(_normalize_for_compare(author_text))
    verse = _WORDS.findall(_normalize_for_compare(canonical))
    blocks = [
        block for block in SequenceMatcher(None, author, verse, autojunk=False).get_matching_blocks() if block.size
    ]
    if not blocks:
        return []
    last = blocks[-1]
    # A word the verse has but the alignment left unplaced is the verse's
    # own, moved or spelled another way — ``Святого`` / ``Святаго``, or
    # ``might be saved through him`` against ``through him might be
    # saved`` — not one past it.
    placed = {index for block in blocks for index in range(block.b, block.b + block.size)}
    unplaced = [(index, word) for index, word in enumerate(verse) if index not in placed]
    beyond: list[str] = []
    for word in author[last.a + last.size :]:
        if word in _CONNECTIVES:
            continue
        twin = next(
            (pair for pair in unplaced if SequenceMatcher(None, word, pair[1]).ratio() >= _SAME_WORD),
            None,
        )
        if twin is not None:
            # Spent: one verse word answers for one author word, never two.
            unplaced.remove(twin)
            continue
        beyond.append(word)
    # Where the verse too goes on past the last shared word, the two
    # endings are one ending worded twice (``Leben haben`` / ``Leben
    # hat``): only what the author has beyond the verse's words still
    # unanswered is more.
    still_unanswered = sum(1 for index, _word in unplaced if index >= last.b + last.size)
    return beyond[still_unanswered:]


#: What the bundled Synodal file prints that is not the verse: the
#: Slavic number in front of a psalm verse, ``(15-10) ибо Ты не
#: оставишь…``, and a psalm's heading between ``^^`` marks. The file is
#: keyed in the reference numbering and carries its own numbers inline;
#: neither is anything an author quotes.
_BUNDLE_VERSE_NUMBER: Final = re.compile(r"^\s*\(\d+-\d+\)\s*")
_BUNDLE_HEADING: Final = re.compile(r"\^\^.*?\^\^\s*", re.DOTALL)


def _comparable(wording: str) -> str:
    """``wording`` without the bundle's own apparatus (see above)."""
    return _BUNDLE_HEADING.sub("", _BUNDLE_VERSE_NUMBER.sub("", wording)).strip() or wording


#: Words that say a passage is being discussed as a *reading* — what one
#: manuscript or printed Greek text has and another does not — in the
#: languages lessons are written in. See ``_readings_under_discussion``.
#:
#: Text-critical words only. «Синодальный», «курсив», *KJV* were here in
#: the first cut and fired in 68 paragraphs of the Acts course, nearly
#: every «📖 Текст» note, because those talk about how a *translator*
#: worded a verse — a choice the target edition makes its own way and
#: the model can carry over — not about which words the verse has.
_TEXTUAL_DISCUSSION: Final = re.compile(
    r"рукопис|textus\s+receptus|критическ\w*(?:\s+\w+)?\s+(?:текст|издани)"
    r"|византийск\w*\s+(?:текст|тип)|александрийск\w*\s+(?:текст|тип)|разночтен|різночитан"
    r"|manuscript|critical\s+text|byzantine\s+text|alexandrian\s+text|\bvariants?\b"
    r"|handschrift|lesart|textkriti",
    re.IGNORECASE,
)

#: Where one stretch of reading ends: a paragraph, an item, a cell, a
#: heading, a toggle's summary.
_READING_STRETCH_BOUNDARY: Final = re.compile(
    r"(</?(?:p|li|td|th|tr|summary|details|h[1-6]|blockquote|div|ul|ol|table|dd|dt)\b[^>]*>)",
    re.IGNORECASE,
)

#: Where a sentence ends inside a stretch.
_SENTENCE_END: Final = re.compile(r"(?<=[.!?…])\s+(?=[^\W\d_]|[«\"„(<])")

#: Words that end in a full stop without ending the sentence: «см.»,
#: «ср.», «еп. Кассиана», *cf.*, *vgl.* — and any single letter, which is
#: an initial («Б. Мецгер»). Cutting there splits a remark from the
#: verses it names.
_ABBREVIATIONS: Final[frozenset[str]] = frozenset(
    {
        "см", "ср", "еп", "ред", "прим", "греч", "лат", "евр", "англ", "нем", "гл", "ст", "напр", "др", "вв", "гг", "проф", "свт", "прот", "св", "им", "пер", "изд",
        "тж", "т", "д", "п", "cf", "vgl", "e.g", "i.e", "ed", "eds", "vol", "ch", "vv", "bzw", "usw", "ff",
    }
)  # fmt: skip
_LAST_WORD: Final = re.compile(r"([^\W\d_]+(?:\.[^\W\d_]+)*)\.$")


def _sentences(text: str) -> list[str]:
    """``text`` cut into sentences, not at an abbreviation or an initial."""
    out: list[str] = []
    start = 0
    for end in _SENTENCE_END.finditer(text):
        word = _LAST_WORD.search(text[start : end.start()])
        if word is not None and (len(word.group(1)) == 1 or word.group(1).lower() in _ABBREVIATIONS):
            continue
        out.append(text[start : end.start()])
        start = end.end()
    out.append(text[start:])
    return out


#: A chapter:verse written anywhere, parenthesised or not — «В 10:48
#: Синодальный читает…» is how such a remark is written. Not a span of
#: chapters (``1:1–6:7``), which ``_CHAPTER_SPAN`` blanks first, and not
#: a decimal (``8,5%``).
_ANY_CHAPTER_VERSE: Final = re.compile(
    r"(?<![\d.,:])(?P<chapter>\d{1,3})[:,](?P<start>\d{1,3})(?:\s*[-–—]\s*(?P<end>\d{1,3}))?(?![\d%]|\s*%|[:,]\d)"
)
_CHAPTER_SPAN: Final = re.compile(r"\d{1,3}[:,]\d{1,3}\s*[-–—]\s*\d{1,3}[:,]\d{1,3}")


@dataclass(frozen=True, slots=True)
class _Disputed:
    """Verses a document discusses as readings. ``named`` holds
    ``(book, chapter, verse)`` the remark cites with its book; ``bare``
    holds ``(chapter, verse)`` it cites without one («В 10:48 Синодальный
    читает…»).

    A bare number is matched only against a quotation that is itself
    cited bare. Both then lean on the same unnamed book — the lesson's —
    and neither is stretched over every book the Bible has, which is how
    the first cut declined Luke 1:3–4 for a remark about Acts."""

    named: frozenset[tuple[str, int, int]] = frozenset()
    bare: frozenset[tuple[int, int]] = frozenset()
    #: The book this document's bare citations turned out to mean, once
    #: their words were matched — Acts, in a lesson on Acts. A bare
    #: remark («"с радостью" (20:24) есть в византийском тексте») covers a
    #: quotation that names that book («(Деян. 20:24)»), and no other:
    #: Luke 1:3 quoted in a lesson on Acts is not Acts 1:3.
    lesson_books: frozenset[str] = frozenset()

    def covers(self, ref: BibleRef, *, cited_bare: bool) -> bool:
        for verse in range(ref.verse_start, (ref.verse_end or ref.verse_start) + 1):
            if (ref.book, ref.chapter, verse) in self.named:
                return True
            if (cited_bare or ref.book in self.lesson_books) and (ref.chapter, verse) in self.bare:
                return True
        return False


def _verses_named(sentence: str, source_locale: LocaleCode) -> tuple[set[tuple[str, int, int]], set[tuple[int, int]]]:
    """Every verse ``sentence`` names: with a book, and without one."""
    named: set[tuple[str, int, int]] = set()
    bare: set[tuple[int, int]] = set()
    parsed_refs = parse_references(sentence, source_locale)
    for parsed in parsed_refs:
        ref = parsed.ref
        named.update((ref.book, ref.chapter, v) for v in range(ref.verse_start, (ref.verse_end or ref.verse_start) + 1))
    masked = _CHAPTER_SPAN.sub(lambda m: " " * len(m.group(0)), sentence)
    for parsed in parsed_refs:
        start, end = parsed.span
        masked = masked[:start] + " " * (end - start) + masked[end:]
    for loose in _ANY_CHAPTER_VERSE.finditer(masked):
        start = int(loose.group("start"))
        end = max(start, int(loose.group("end") or start))
        bare.update((int(loose.group("chapter")), v) for v in range(start, end + 1))
    return named, bare


def _readings_under_discussion(html: str, source_locale: LocaleCode) -> _Disputed:
    """Every verse ``html`` discusses as a reading — what one manuscript
    or printed Greek text has and another does not.

    Such a verse is not substituted, anywhere in the document. A lesson
    that says "the Synodal reads «во имя Иисуса Христа» in 10:48, as does
    the critical Greek text; the Byzantine text and the Textus Receptus
    read «во имя Господа»" is teaching the words the author quoted, and
    the target edition's words for that verse are exactly what is in
    question. Pasting them in is how the English Acts course came to
    quote the King James ``in the name of the Lord`` a few lines above a
    paragraph explaining that the lesson's text says Jesus Christ. The
    model then translates the author's own quotation, literally (rule 2c
    of the prompt), and the lesson's discussion still has its subject.

    The remark is about the verses its own sentence names; a sentence
    that names none («Так читают и критическое греческое издание…») is
    about the verses of the nearest sentence before it in the same
    paragraph that does. A verse merely mentioned elsewhere in such a
    paragraph — «те же слова стоят в пересказе Петра (11:14)» — is not
    under discussion. The remark and the quotation are usually far apart
    (a toggle titled «О тексте» several screens below), so verses, not
    places, are remembered for the whole document.
    """
    named: set[tuple[str, int, int]] = set()
    bare: set[tuple[int, int]] = set()
    Verses = tuple[set[tuple[str, int, int]], set[tuple[int, int]]]
    # A toggle titled «О тексте: … (20:28) — три чтения» names its verse
    # once, in the summary, and discusses it in paragraphs that name
    # none: those inherit the summary's verses. One entry per open
    # ``<details>``, innermost last.
    toggles: list[Verses] = []
    in_summary = False
    for piece in _READING_STRETCH_BOUNDARY.split(html):
        tag = _TAG_NAME.match(piece) if piece.startswith("<") else None
        if tag is not None and _READING_STRETCH_BOUNDARY.fullmatch(piece):
            name = tag.group(1).lower()
            closing = piece.startswith("</")
            if name == "details":
                if closing:
                    if toggles:
                        toggles.pop()
                else:
                    toggles.append((set(), set()))
            elif name == "summary":
                in_summary = not closing
            continue
        verses_here = _verses_named(piece, source_locale)
        if in_summary and toggles:
            toggles[-1] = verses_here
        if not _TEXTUAL_DISCUSSION.search(piece):
            continue
        last: Verses = toggles[-1] if toggles and not in_summary else (set(), set())
        for sentence in _sentences(piece):
            verses = _verses_named(sentence, source_locale)
            if _TEXTUAL_DISCUSSION.search(sentence):
                # Inherited, only the numbers written without a book —
                # the lesson's own verses. A remark that names none is
                # about the passage the lesson is reading, not about an
                # epistle quoted beside it: «…поправку греческого текста,
                # которой нет в рукописях» follows «(26:20) … (Гал. 1:22)»
                # in lesson 18 and is about Acts 26:20.
                chosen = verses if (verses[0] or verses[1]) else (set(), last[1])
                named |= chosen[0]
                bare |= chosen[1]
            if verses[0] or verses[1]:
                last = verses
    return _Disputed(named=frozenset(named), bare=frozenset(bare))


def _first_verse_these_words_are(
    author_text: str,
    candidates: list[BibleRef],
    source_locale: LocaleCode,
    threshold: float,
    disputed: _Disputed | None = None,
    *,
    cited_bare: bool = False,
) -> BibleRef | None:
    """The first of ``candidates`` whose canonical text is the same span
    of words as ``author_text``, or ``None``.

    Four questions, and all have to answer yes. *Are these the words of
    this verse* is the similarity ratio the module has always asked.
    *Is this the same span* is ``_canonical_head``, and it is the one
    that stops a quotation being replaced by itself plus the clause in
    front of it. *Is it the whole verse* is ``_left_out``. *Is the
    verse's wording itself the lesson's subject* is ``disputed``.

    **The whole verse, or nothing.** Until 2026-12-11 a quotation that
    stopped early was taken as the verse it began (``_same_words``), on
    the reasoning that a reader shown the rest of the verse has been
    shown nothing Scripture does not say. True, and beside the point
    once the quotation is part of the author's sentence: «верующие
    "каждый день единодушно пребывали в храме"» came back in English as
    the believers "Every day they continued to meet together in the
    temple courts and broke bread from house to house…" — the whole of
    Acts 2:46 pasted into the middle of a clause. A reviewer of the
    English Acts course counted fifteen such places in four lessons;
    over the course's Russian source, 142 of 310 recognised quotations
    were a part of their verse. A part is now left to the model, which
    translates the author's words where the author put them (rule 2c of
    the prompt). An explicitly cited range is the same question asked of
    the joined verses.

    Candidates are written in the author's numbering, which for the
    Psalms in a Russian source is the Synodal one, and are read back
    into the platform's reference numbering before anything is looked
    up — the bundle and ``fetch_verse`` both expect it, and the reader's
    edition is asked for in it. Until then «Пс. 15:10» was looked up as
    Hebrew Psalm 15, matched nothing, and no psalm quoted from a Russian
    lesson was ever recognised.

    Candidates are walked in the order the caller offers them and the
    first that passes wins. Where they came from a book-less citation
    that order is proximity, and the words are what actually decide —
    the same division of labour ``_candidate_references`` draws.

    The bundled edition is asked first, and the publisher only when the
    bundle does not settle it. Until 2026-12-11 every candidate went to
    YouVersion in the *source* language before the bundle was looked
    at, although for a Russian author the bundle's Synodal text is the
    one that matches (see ``canonical_candidates_for_source``). A lesson
    of the Acts course cites 60 to 90 verses, so one pass spent the key's
    quota on Russian lookups whose answers decided nothing; the 429 that
    followed holds *every* lookup in the process (``api_source``), and
    the Ukrainian and German verses the translation actually needed were
    never asked for. Every lesson body in both languages sat at
    ``scripture_withheld`` night after night. A quotation the bundle
    already recognises needs nothing from the network.
    """
    for cited in candidates:
        if disputed is not None and disputed.covers(cited, cited_bare=cited_bare):
            logger.info("scripture_reading_under_discussion ref=%s locale=%s", cited, source_locale)
            continue
        for ref in as_reference_numbering(cited, source_locale):
            bundled = lookup(ref, source_locale)
            if bundled is not None and _these_are_the_words(
                author_text, [bundled], ref, source_locale, threshold, quiet=True
            ):
                return ref
            if _these_are_the_words(
                author_text, canonical_candidates_for_source(ref, source_locale), ref, source_locale, threshold
            ):
                return ref
    return None


def _these_are_the_words(
    author_text: str,
    wordings: list[str],
    ref: BibleRef,
    source_locale: LocaleCode,
    threshold: float,
    *,
    quiet: bool = False,
) -> bool:
    """Whether ``author_text`` is the same span of words as the best of
    ``wordings`` — and the whole of one of them (``_left_out``), on the
    bundle's first look and the publisher's second alike. ``quiet`` for a
    first look that will be repeated with more editions, so a decline is
    logged once, by the full answer."""
    wordings = [_comparable(wording) for wording in wordings]
    if not wordings:
        return False
    # Best of every wording we hold, not the first one that
    # answered: the author quoted *some* edition, and which one is
    # not ours to assume.
    best = max(wordings, key=lambda wording: _same_words(author_text, wording))
    ratio = _same_words(author_text, best)
    if ratio < threshold:
        if not quiet:
            logger.debug("Bible quote similarity %.2f below threshold for %s — leaving as-is", ratio, ref)
        return False
    head = _canonical_head(author_text, best)
    if head > _MAX_CANONICAL_HEAD:
        if not quiet:
            logger.info(
                "scripture_quotation_starts_inside_verse ref=%s locale=%s head=%d",
                ref,
                source_locale,
                head,
            )
        return False
    # Whole against *some* wording the author could have been reading —
    # the best match is not always the one they quoted entire.
    if all(
        _left_out(author_text, wording) or _goes_on(author_text, wording)
        for wording in wordings
        if _same_words(author_text, wording) >= threshold
    ):
        if not quiet:
            logger.info("scripture_quotation_is_part_of_verse ref=%s locale=%s", ref, source_locale)
        return False
    return True


def _bare_reference_candidates(
    bare: BareReference,
    document_refs: list[ParsedReference],
    position: int,
) -> list[BibleRef]:
    """``bare`` as a reference into each book the document names, nearest
    citation first. ``position`` is where the citation sits in the whole
    document, since ``bare.span`` is relative to the fragment it was
    found in.

    The book is never invented. It has to be one this document already
    wrote out in full somewhere — a lesson that says "Деяния 1:1–26" at
    the top and "(1:8)" four paragraphs down has named its book, and a
    document that never names one gets no candidates and no
    substitution. Ordering by proximity is a convenience; the caller
    checks the words against every candidate in turn, so a wrong book
    answers with a verse that does not resemble the quotation and is
    dropped rather than pasted.
    """
    seen: list[str] = []
    for parsed in sorted(document_refs, key=lambda parsed: abs(parsed.span[0] - position)):
        if parsed.ref.book not in seen:
            seen.append(parsed.ref.book)
    return [
        BibleRef(book=book, chapter=bare.chapter, verse_start=bare.verse_start, verse_end=bare.verse_end)
        for book in seen
    ]


# ---------------------------------------------------------------------------
# Did the author quote this?
# ---------------------------------------------------------------------------

# Marks that can open a quotation, and marks that can close one. ``“``
# and ``‘`` are in both sets deliberately: English opens with them and
# German closes with them, and this layer reads text written in four
# languages by authors who mix the conventions freely.
_OPENING_MARKS: Final[frozenset[str]] = frozenset("\"'«„“‘‚")
_CLOSING_MARKS: Final[frozenset[str]] = frozenset("\"'»“”’‘")

# The same, minus the single marks. An apostrophe is a single mark and a
# genitive both, and no rule that *deletes* a character may be allowed to
# read ``the disciples'`` as half a quotation.
_DOUBLE_OPENING: Final[frozenset[str]] = frozenset('"«„“')
_DOUBLE_CLOSING: Final[frozenset[str]] = frozenset('"»“”')
_DOUBLE_MARKS: Final[frozenset[str]] = _DOUBLE_OPENING | _DOUBLE_CLOSING

# Punctuation that may stand between a quotation mark and the words it
# encloses. Russian sets the full stop outside the closing mark
# (``«…земли».``), English inside it (``"…earth."``), and a citation
# brings its own comma; stepping over these is what lets one rule read
# both conventions.
_EDGE_PUNCTUATION: Final[str] = ".,;:!?…"

# Elements that end a line of reading. A quotation mark on the far side
# of ``</p>`` belongs to the previous paragraph, not to this verse — and
# treating it as this verse's mark is how a restored quotation would
# quietly lose its opening or gain a third. Inline elements (``<em>``,
# ``<strong>``, ``<a>``) stay transparent: ``«<em>`` still reads as ``«``.
_BLOCK_ELEMENTS: Final[frozenset[str]] = frozenset(
    {
        "address", "article", "aside", "blockquote", "br", "dd", "div", "dl", "dt",
        "figcaption", "figure", "footer", "h1", "h2", "h3", "h4", "h5", "h6",
        "header", "hr", "li", "main", "nav", "ol", "p", "pre", "section", "table",
        "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
    }
)  # fmt: skip

_TAG_NAME = re.compile(r"</?([A-Za-z][A-Za-z0-9]*)")

# How far outside the replaced span to look for a mark that survived it.
# The only thing that legitimately sits between a verse and its closing
# quote is the citation, and the longest of those is some forty
# characters; this leaves room for the markup around it and still stops
# well short of the next sentence.
_QUOTE_EDGE_WINDOW: Final[int] = 240


def _is_block_tag(tag: str) -> bool:
    name = _TAG_NAME.match(tag)
    return name is not None and name.group(1).lower() in _BLOCK_ELEMENTS


def _visible_before(text: str, *, skip_punctuation: bool) -> str:
    """The last character of ``text`` a reader actually sees, or ``""``.

    Whitespace and inline markup are transparent — ``«</em> `` ends, to a
    reader, in ``«``. A block element, an unterminated tag, or running
    out of text all answer ``""``: we are no longer reading the same line
    of prose, and "no mark here" is the answer that changes nothing.
    """
    index = len(text) - 1
    while index >= 0:
        char = text[index]
        if char.isspace():
            index -= 1
        elif char == ">":
            opened = text.rfind("<", 0, index)
            if opened == -1 or _is_block_tag(text[opened : index + 1]):
                return ""
            index = opened - 1
        elif skip_punctuation and char in _EDGE_PUNCTUATION:
            index -= 1
        else:
            return char
    return ""


def _visible_after(text: str, *, skip_citation: bool) -> str:
    """The first character of ``text`` a reader actually sees, or ``""``.

    ``skip_citation`` steps over the reference that follows a verse —
    sentence punctuation and one parenthesized group — because an
    author's closing mark falls after ``(Деян. 1:8)`` about as often as
    before it, and both spellings mean the same thing to a reader.
    """
    index = 0
    parenthesis_skipped = False
    while index < len(text):
        char = text[index]
        if char.isspace():
            index += 1
        elif char == "<":
            closed = text.find(">", index)
            if closed == -1 or _is_block_tag(text[index : closed + 1]):
                return ""
            index = closed + 1
        elif skip_citation and char in _EDGE_PUNCTUATION:
            index += 1
        elif skip_citation and char == "(" and not parenthesis_skipped:
            closed = text.find(")", index)
            if closed == -1:
                return ""
            index = closed + 1
            parenthesis_skipped = True
        else:
            return char
    return ""


def _swallowed_quotes(replaced: str, before: str, after: str) -> tuple[bool, bool]:
    """Which of the author's quotation marks the marker is about to eat.

    Returns ``(opening, closing)`` — whether ``post_substitute`` has to
    set an opening and a closing mark around the canonical text it pastes
    in. The canonical text itself is always bare, so this is the whole of
    what decides how a quoted verse reaches the reader.

    The question underneath is "did the author present this as a
    quotation", and the replaced span alone cannot answer it. Where the
    marks fall relative to the span depends on where the author put the
    citation, and the two placements are not the same case:

    * A mark **inside** the span is destroyed with the verse and has to
      be put back.
    * A mark **outside** it survives the round trip untouched, and
      putting it back too is how a verse ends up in doubled marks. This
      is the ordinary case for an inline quotation, where the marks are
      deliberately left standing in the prose.

    So the sides are read independently, and the asymmetric layout —
    ``«…до края земли (Деян. 1:8)»``, opening mark eaten, closing mark
    surviving after the citation — restores one mark rather than two.

    A quotation needs both ends before anything is restored. A single
    mark is as likely to be a stray apostrophe, a plural possessive, or
    half a pair the author never closed, and we cannot tell which. Bare
    is also the right answer for the common ``<blockquote>`` an author
    set with no marks at all: it is already a quotation to the eye, and
    this must not give it any.
    """
    opening_inside = _visible_after(replaced, skip_citation=False) in _OPENING_MARKS
    closing_inside = _visible_before(replaced, skip_punctuation=True) in _CLOSING_MARKS
    opens = opening_inside or _visible_before(before[-_QUOTE_EDGE_WINDOW:], skip_punctuation=False) in _OPENING_MARKS
    closes = closing_inside or _visible_after(after[:_QUOTE_EDGE_WINDOW], skip_citation=True) in _CLOSING_MARKS
    if not (opens and closes):
        return False, False
    return opening_inside, closing_inside


def _drop_unpaired_edge_mark(canonical: str) -> str:
    """Canonical text without an edge mark that has nothing to pair with.

    Some editions set direct speech in quotation marks, and speech runs
    across verse boundaries. Ask the API for Acts 1:8 in English and the
    Berean Standard Bible answers

        But you will receive power … to the ends of the earth.”

    — a closing mark whose opening lives in verse 7, which nobody
    reading this lesson can see. Verified against the live API on
    2026-08-20: of the four editions this platform quotes, only the
    English one does this, and it is the whole reason the English column
    of the corpus reads ``…ends of the earth." (Acts 1:8)`` — a verse
    that opens with nothing and closes with a mark. That is not the
    author's punctuation surviving; it is the edition's, orphaned by
    being shown one verse at a time.

    So it goes. Narrowly: only when the text holds **exactly one** double
    quotation mark and that mark stands at an edge, which is proof it has
    no partner in the text rather than a guess that it hasn't. A verse
    that quotes something in full (``“Repent and be baptized…”``) has
    two, and keeps both. An unpaired mark in the *middle* of a verse
    (``Jesus answered, “I am the way…``) is left where it is: it is the
    edition's, it is unbalanced, and there is no safe way to tell from
    one verse whether removing it or completing it is the smaller lie.
    """
    text = canonical.strip()
    if len([char for char in text if char in _DOUBLE_MARKS]) != 1:
        return canonical
    if text[0] in _DOUBLE_OPENING:
        return text[1:].lstrip()
    if text[-1] in _DOUBLE_CLOSING:
        return text[:-1].rstrip()
    return canonical


def _requote(canonical: str, sub: Substitution, html: str, target_locale: LocaleCode) -> str:
    """``canonical`` presented the way the author presented it: wrapped
    in quotation marks if they quoted it, bare if they did not, and in
    the marks ``target_locale`` writes rather than the ones they typed.

    Three things can already have supplied a mark, and each is a reason
    not to supply a second:

    * The **edition**, which may print the verse as speech. ``“Repent
      and be baptized…”`` needs no marks around it, it has them.
    * The **surrounding text**, when the author's mark fell outside the
      replaced span and survived the round trip untouched.
    * **This function**, on a previous pass over the same document.

    All three are answered by the same check — look before adding — and
    it is the third that makes the pass idempotent.
    """
    canonical = _drop_unpaired_edge_mark(canonical)
    marks = QUOTATION_MARKS.get(target_locale)
    if marks is None or not (sub.opening_quote_lost or sub.closing_quote_lost):
        return canonical
    opening, closing = marks
    if opening == closing and opening in canonical:
        # English opens and closes with the same character, so a verse
        # that already sets speech in quotation marks cannot be wrapped
        # in another pair — there is nothing in the result to say which
        # mark answers which. Production reads
        # ``"They replied, "Believe in the Lord Jesus…""`` where the
        # Berean text of Acts 16:31 already carried its own pair. The
        # blockquote is a quotation to the eye without any of this, so
        # the marks that are there stay and no more are added.
        return canonical
    index = html.find(sub.marker)
    if index == -1:
        return canonical
    lead = html[max(0, index - _QUOTE_EDGE_WINDOW) : index]
    trail = html[index + len(sub.marker) : index + len(sub.marker) + _QUOTE_EDGE_WINDOW]
    if (
        sub.opening_quote_lost
        and canonical[:1] not in _OPENING_MARKS
        and _visible_before(lead, skip_punctuation=False) not in _OPENING_MARKS
    ):
        canonical = opening + canonical
    if (
        sub.closing_quote_lost
        and canonical[-1:] not in _CLOSING_MARKS
        and _visible_after(trail, skip_citation=True) not in _CLOSING_MARKS
    ):
        canonical = canonical + closing
    return canonical


#: Punctuation that says a verse goes on into the next one. An edition
#: prints Romans 1:1 ending in a comma because the sentence runs to
#: verse 7 — the Berean Standard Bible ends it on a dash — and quoted
#: on its own, that mark is the last thing before the closing one.
_CONTINUES: Final[str] = ",;:—–"

#: Punctuation that ends a sentence.
_STOPS: Final[str] = ".!?…"

#: What may stand between a closing mark and the next sentence.
_SPACE_OR_TAGS: Final[re.Pattern[str]] = re.compile(r"^(?:\s|<[^>]+>)*")


def _settle_the_end(html: str, sub: Substitution, verse: str, target_locale: LocaleCode) -> str:
    """Put ``verse`` where ``sub.marker`` stands, and make the end of the
    quotation read as the end of a quotation.

    The edition's text is not a sentence the author wrote; it is a verse,
    and a verse ends however the verse ends. Three defects followed from
    pasting it in as it comes, all counted on live rows on 2026-09-26:

    * **The verse runs on.** Romans 1:1 ends in a comma in every
      edition, because the sentence runs on; quoted alone it read
      «…Божьей Радостной Вести,». 47 German and 53 Ukrainian Daily
      Challenge rows closed a quotation on a comma, colon or semicolon.
      The mark is dropped; the words are the edition's.
    * **The author's full stop went with the verse.** English writes
      ``'…gospel of God.' This verse…`` — the stop inside the marks, so
      inside the marker, so gone. Where the edition's verse has none,
      the next sentence began straight after the closing mark:
      „…Evangelium Gottes“ Dieser Vers. The stop is put back, after the
      mark, only when the author had one and what follows is a new
      sentence — nothing, or a capital. Never before a citation or a
      lowercase continuation.
    * **Two stops.** The edition's verse ends in a full stop and the
      model, having been handed one, wrote another after the marker:
      «…из императорского полка.». Russian and Ukrainian set the stop
      after the guillemet; German and English keep the edition's.

    Only when the verse is in quotation marks. A bare verse — a
    blockquote the author set without marks — is left as the edition
    prints it; its end is a paragraph's end, not a sentence's.
    """
    index = html.find(sub.marker)
    if index == -1:
        return html.replace(sub.marker, verse)
    before, after = html[:index], html[index + len(sub.marker) :]

    body, closing = verse, ""
    if body[-1:] in _CLOSING_MARKS:
        body, closing = body[:-1], body[-1:]
    elif after[:1] in _CLOSING_MARKS:
        # The author's own mark survived outside the marker.
        closing, after = after[:1], after[1:]
    if not closing:
        return before + verse + after

    # ``in`` on a string is a substring test, and "" is a substring of
    # everything — so every character test below names its own emptiness.
    body = body.rstrip()
    if body and body[-1] in _CONTINUES:
        body = body[:-1].rstrip()

    authors = sub.original_inner.rstrip().rstrip("\"'»“”’").rstrip()
    author_stopped = bool(authors) and authors[-1] in ".!?"
    rest = after[_SPACE_OR_TAGS.match(after).end() :]  # type: ignore[union-attr]
    new_sentence = rest == "" or rest[:1].isupper()
    stop_outside = target_locale in ("ru", "uk")
    body_stops = bool(body) and body[-1] in _STOPS
    stop_follows = bool(after) and after[0] in _STOPS

    if body.endswith(".") and not body.endswith("..") and after[:1] == ".":
        # Two stops. One of them goes.
        if stop_outside:
            body = body[:-1]
        else:
            after = after[1:]
    elif body.endswith(".") and not body.endswith("..") and stop_outside and new_sentence:
        # «…полка.» Этот → «…полка». Этот
        body, after = body[:-1], "." + after
    elif not body_stops and not stop_follows and author_stopped and new_sentence:
        if target_locale == "en":
            body += "."  # English sets the stop inside the marks.
        else:
            after = "." + after

    # A marker is unique to one substitution; a second copy would be the
    # model's doing, and gets the verse as it is.
    return (before + body + closing + after).replace(sub.marker, verse)


def _localize_ref_tail(
    tail: str,
    target_locale: LocaleCode,
    *,
    book: str | None = None,
    renumber: bool = False,
    cited: BibleRef | None = None,
) -> str:
    """Rewrite the book name in a parenthesized reference like
    ``(Matt. 28:19)`` so it reads naturally in ``target_locale``
    (``(Матф. 28:19)``). Uses the locale's conventional short form
    from ``books.display_book_name``. Falls back to the original tail
    when no parsable reference is found or no display name exists for
    the target locale — never raises, so a stray edge case can't break
    the whole post-substitute pass.

    ``renumber`` moves the chapter and verse into the target edition's
    own numbering as well. It belongs on exactly when the quoted text
    beside the label came from that edition: the Russian edition
    answers a request for Psalm 23:1 with its own 22:1, so a label
    reading "(Пс. 23:1)" over that text sends a reader who wants to
    check it to a different psalm. It belongs off on the fallback path,
    where the author's own quotation survived and their own numbers
    still describe it.

    ``book`` is the slug the caller already resolved, in the source
    language, back when it still knew what that language was. The tail
    is re-parsed only to find where in the string the reference sits —
    asking it *which book* again, with no locale, would read a Ukrainian
    author's ``1 Цар.`` as 1 Samuel and re-label their 1 Kings quotation
    with the wrong book.
    """
    parsed = parse_references(tail)
    if not parsed:
        return tail
    p = parsed[0]
    display = display_book_name(book or p.ref.book, target_locale)
    if not display:
        return tail
    ref = p.ref if book is None else replace(p.ref, book=book)
    if renumber:
        # From the reference the verse was looked up by, not the numbers
        # printed in the tail. Those are the author's, and a Russian
        # author's «Пс. 15:10» is the platform's Psalm 16:10 — remapping
        # the printed 15:10 as if it were the platform's own sent an
        # English reader to Psalm 15.
        renumbered = remap_psalm(cited or ref, target_locale)
        if renumbered is None:
            return tail
        ref = renumbered
    if ref.verse_end is not None:
        formatted = f"{display} {ref.chapter}:{ref.verse_start}-{ref.verse_end}"
    else:
        formatted = f"{display} {ref.chapter}:{ref.verse_start}"
    start, end = p.span
    return tail[:start] + formatted + tail[end:]


def _marker_token() -> str:
    """Produce a sentinel that survives the full round-trip.

    Constraints satisfied:
    * Plain ASCII — no Unicode Private-Use Area characters (the v1.5
      attempt did that, and the invisible ``\\ue000`` / ``\\ue001`` chars
      broke editor round-trips and the test suite's ASCII assertions).
    * Valid UTF-8, so it survives JSON encoding to Gemini and back.
    * Valid in Postgres TEXT (unlike NUL bytes, which the type
      explicitly rejects — that was the v1 bug that left raw markers
      visible in students' EN view of the Acts course).
    * The prefix is ``EQV`` and not ``VERSE_``, which is the whole
      point of this note. ``VERSE`` is an English word, and a
      translator asked for Ukrainian translated it: production has a
      row reading ``"ВЕРС_0c0214d57ac3a0bb"`` where Scripture belongs.
      The marker then matches nothing on the way back, the verse is
      dropped, and the reference is left standing over an empty space.
      ``EQV`` is a word in none of the four languages, so there is
      nothing to translate — and it is still greppable and still
      identifier-shaped, so the prompt's "preserve placeholders
      verbatim" rule applies.
    * The random hex suffix lets multiple substitutions in one
      document round-trip independently and means an attacker can't
      pre-craft a marker to confuse ``post_substitute``.
    """
    return f"EQV{secrets.token_hex(8)}"


def pre_substitute(
    html: str,
    source_locale: LocaleCode,
) -> tuple[str, list[Substitution]]:
    """Detect canonical scripture quotes in ``html``, replace each
    blockquote's inner text with a unique marker, and return the
    transformed HTML plus the list of substitutions performed.

    ``html`` is returned unchanged when:
    * The locale isn't bundled (we can't compare to canonical).
    * No blockquote / reference pair is detected.
    * The author paraphrased (similarity < 0.80).
    """
    if not html:
        return html, []
    # Verses whose wording the document itself is discussing. Asked of
    # the source once, before any marker replaces anything.
    disputed = _readings_under_discussion(html, source_locale)
    bare_books: set[str] = set()
    markered, subs = _pre_substitute(html, source_locale, disputed, bare_books)
    if disputed.bare and bare_books:
        # Which book a bare remark is about is known only now, from the
        # bare citations whose words matched. If it reaches a quotation
        # that named its book, ask again with that known.
        knowing = replace(disputed, lesson_books=frozenset(bare_books))
        if any(knowing.covers(sub.ref, cited_bare=False) for sub in subs):
            markered, subs = _pre_substitute(html, source_locale, knowing, set())
    return markered, subs


def _pre_substitute(
    html: str,
    source_locale: LocaleCode,
    disputed: _Disputed,
    bare_books: set[str],
) -> tuple[str, list[Substitution]]:
    """``pre_substitute`` against a known ``disputed``; adds to
    ``bare_books`` the book of every bare citation it matched."""
    subs: list[Substitution] = []
    out_parts: list[str] = []
    cursor = 0
    # Every book this document names, wherever it names it. A book-less
    # citation is resolved against these and nothing else.
    document_refs = parse_references(html, source_locale)

    for bm in _BLOCKQUOTE_PATTERN.finditer(html):
        bq_start, bq_end = bm.span()
        inner = bm.group("inner")
        # A lone paragraph wrapping the whole quotation is the editor's
        # doing, not the author's. Set it aside before anything measures
        # or replaces the text, and put it back around the marker below;
        # otherwise it goes into the marker with the verse and never
        # comes out. See ``_LONE_BLOCK_WRAPPER``.
        wrapper_open, inner, wrapper_close = _peel_wrapper(inner)
        if _BLOCK_INSIDE.search(inner):
            # More structure than one wrapper: a quotation of two verses
            # typed as two paragraphs, a list, a nested quote. The marker
            # replaces the inner as one span, so substituting here would
            # flatten all of it and the row would park on markup for
            # good. Declining costs the edition's wording and keeps the
            # lesson — the same trade this layer makes everywhere the
            # canonical text cannot be had.
            continue

        # Two real-world layouts for the reference:
        #
        #   A) Inside, at the end of the blockquote text:
        #        <blockquote>«…verse…» (Acts 1:8).</blockquote>
        #   B) Outside, immediately after the closing tag:
        #        <blockquote>…verse…</blockquote> (Acts 1:8)
        #
        # Try inside first — that's where Synodal-style citations sit in
        # most academic prose. Fall back to the lookahead window after
        # the closing tag so older content keeps working.
        candidate_refs: list[BibleRef] = []
        book_named = True
        verse_text_inner: str = inner
        ref_tail_inner: str = ""
        # ``stored_ref_tail`` is the text we hand to ``post_substitute``
        # for target-locale rewriting. Same as ``ref_tail_inner`` in
        # the inner case (the marker re-emits it inside the
        # blockquote), but in the outside case it points at the
        # source-locale ref text that's still sitting in the
        # surrounding HTML — so post can find and localize it without
        # us re-emitting anything here.
        stored_ref_tail: str = ""
        inner_refs = parse_references(inner, source_locale)
        if inner_refs:
            # Take the *last* reference inside (it's almost always the
            # citation appended after the verse, even when the prose
            # happens to mention an earlier verse number conversationally).
            last = inner_refs[-1]
            # Extend the citation tail leftwards to include a leading
            # ``(`` if present and any inline tag wrapping the citation.
            # The regex starts at "Acts" / "Деян." so we'd otherwise
            # leave a stray ``(`` — or an unclosed ``<strong>`` — inside
            # the marker-replaced verse text.
            tail_start = _citation_start(inner, last.span[0])
            verse_text_inner = inner[:tail_start]
            ref_tail_inner = inner[tail_start:]
            candidate_refs = [last.ref]
        else:
            tail = html[bq_end : bq_end + _REFERENCE_LOOKAHEAD]
            outside_refs = parse_references(tail, source_locale)
            if outside_refs:
                candidate_refs = [outside_refs[0].ref]
                verse_text_inner = inner
                ref_tail_inner = ""
                # The outside ref lives in the original HTML after the
                # closing </blockquote>; we don't re-emit it here.
                # ``post_substitute`` looks for ``stored_ref_tail`` in
                # the translated HTML and rewrites the book name into
                # the target locale (``Acts 1:8`` → ``Деян. 1:8``).
                # Best-effort: if the LLM mutated the substring in
                # transit, the literal replace becomes a no-op and the
                # source-locale ref survives — never breaks rendering.
                stored_ref_tail = outside_refs[0].raw_text
            else:
                # No book named anywhere near it. A lesson inside one
                # book of the Bible cites ``(1:8)`` and means the book
                # it is about — see ``parse_bare_references`` for how
                # often, and ``_bare_reference_candidates`` for how the
                # book is recovered without being guessed at.
                book_named = False
                bare_inside = parse_bare_references(inner)
                if bare_inside:
                    bare = bare_inside[-1]
                    verse_text_inner = inner[: bare.span[0]]
                    ref_tail_inner = inner[bare.span[0] :]
                    candidate_refs = _bare_reference_candidates(bare, document_refs, bm.start("inner") + bare.span[0])
                else:
                    bare_after = parse_bare_references(tail)
                    if bare_after:
                        candidate_refs = _bare_reference_candidates(
                            bare_after[0], document_refs, bq_end + bare_after[0].span[0]
                        )

        author_text = _strip_html(verse_text_inner)
        if not author_text:
            continue

        ref = _first_verse_these_words_are(
            author_text, candidate_refs, source_locale, _SIMILARITY_THRESHOLD, disputed, cited_bare=not book_named
        )
        if ref is None:
            continue
        if not book_named:
            bare_books.add(ref.book)

        marker = _marker_token()
        # Re-derive the opening/closing tags from the match so we don't
        # lose attributes like ``class="quote"``.
        opening_tag = html[bq_start : bq_start + html[bq_start:bq_end].index(">") + 1]
        closing_tag = "</blockquote>"
        out_parts.append(html[cursor:bq_start])
        out_parts.append(opening_tag)
        out_parts.append(wrapper_open)
        out_parts.append(marker)
        # The marker swallowed the verse text including any trailing
        # whitespace/quote chars; re-introduce a single space before
        # ``(Acts 1:8)`` so the post-substituted output reads
        # ``…canonical text. (Acts 1:8).`` and not
        # ``…canonical text.(Acts 1:8).``. Only when the tail's first
        # visible character is ``(`` (the parenthesized-reference form
        # we walked back to include) — looking past any inline tag that
        # opens the tail, so ``<strong>(Acts 1:8)</strong>`` gets its
        # space too; the no-paren form is rare and uses ref_tail="".
        emitted_tail = ref_tail_inner
        leading_tags = _LEADING_INLINE_TAGS.match(emitted_tail)
        visible_from = leading_tags.end() if leading_tags is not None else 0
        if emitted_tail[visible_from:].startswith("(") and not emitted_tail[:1].isspace():
            emitted_tail = " " + emitted_tail
        out_parts.append(emitted_tail)
        out_parts.append(wrapper_close)
        out_parts.append(closing_tag)
        cursor = bq_end
        # ``ref_tail`` on Substitution is what post_substitute scans for
        # to localize the book name. For inner-ref blockquotes it's the
        # exact tail we just emitted; for outside-ref blockquotes it's
        # the ref text we left untouched in the surrounding HTML so
        # post can find and rewrite it (``stored_ref_tail`` set above).
        #
        # Whether the author quoted is asked of the *source* HTML, where
        # their own marks are still standing, and about the exact span
        # the marker replaces: everything before ``verse_text_inner``,
        # and everything after it including the citation.
        inner_start = bm.start("inner") + len(wrapper_open)
        opening_lost, closing_lost = _swallowed_quotes(
            verse_text_inner,
            html[:inner_start],
            html[inner_start + len(verse_text_inner) :],
        )
        subs.append(
            Substitution(
                marker=marker,
                ref=ref,
                original_inner=verse_text_inner,
                # A citation the author wrote without a book name is
                # left exactly as they wrote it. There is no book name
                # in it to localize, and putting one in would print a
                # word the author chose not to.
                ref_tail=(emitted_tail or stored_ref_tail) if book_named else "",
                opening_quote_lost=opening_lost,
                closing_quote_lost=closing_lost,
            )
        )

    if cursor == 0:
        # No blockquote substitutions — the original string, so the
        # inline pass sees exactly what the author wrote.
        markered = html
    else:
        out_parts.append(html[cursor:])
        markered = "".join(out_parts)

    markered = _substitute_inline_quotes(markered, source_locale, subs, disputed, bare_books)
    if not subs:
        # Nothing matched at all — return the original to avoid any
        # incidental whitespace / encoding fiddling.
        return html, []
    return markered, subs


# A verse quoted inside a sentence rather than set in a blockquote:
#
#     John 3:17 states, "For God did not send his Son…"
#     «Ибо так возлюбил Бог мир…» (Ин. 3:16)
#
# Both orders occur, and both are common in the Daily Challenge
# explanations, where there is no markup at all to hang a blockquote on.
# Until this existed, those verses went to the model as ordinary prose
# and came back as ordinary prose — which for a German reader meant an
# English verse sitting inside a German sentence, because the prompt
# tells the model to leave quoted Scripture untouched. Rightly: the
# alternative is a model reciting Scripture from memory, and that was
# tried and abandoned.
# A double mark is closed by a double mark and a single mark by a single
# one. One pattern holding all of them in both classes reads
# ``…a centurion of Augustus' band."`` as a quotation ending at the
# apostrophe, and production carries the result: the German row of Acts
# 27:1 says ``…von der Schar des Augustus. Trupp.“`` and the Ukrainian
# one ``…Августової роти.' загін`` — the verse pasted in, and the two
# words the apostrophe cut off it translated separately and left
# standing behind the closing mark. Three quotations in the live
# catalogue are cut this way and two more are invented out of a
# possessive.
_DOUBLE_QUOTED_SPAN = re.compile(
    r"(?P<open>[\"«„“])(?P<inner>[^\"«»„“”]{16,900}?)(?P<close>[\"»“”])",
)

# The single mark is an apostrophe as often as it is a quotation mark,
# and the difference is entirely in what stands next to it: a quotation
# opens where a word does not end and closes where one does not begin.
# ``Augustus' band`` fails the first test, ``Israel's covenant`` fails
# it too, and ``'How can a young man keep his way pure?'`` — which is
# how the Daily Challenge sources quote, 47 rows of them — passes both.
#
# A mark welded between two letters stays inside the quotation: it is a
# possessive, and ``…from thy father's house, unto a land that I will
# show thee.'`` has to reach the closing mark with the whole verse
# behind it.
_SINGLE_QUOTED_SPAN = re.compile(
    r"(?<!\w)(?P<open>['‘‚])(?P<inner>(?:[^'‘’‚]|(?<=\w)['’](?=\w)){16,900}?)(?P<close>['’])(?!\w)",
)


def _quoted_spans(text: str) -> list[tuple[int, int, str]]:
    """``(start, end, inner)`` for every quotation in ``text``, in order,
    with the marks excluded and no two spans overlapping.

    Where a double-marked and a single-marked reading of the same
    stretch of text both offer themselves, the one that starts earlier
    wins and the other is dropped rather than nested — a quotation
    inside a quotation is a thing this module has no use for, and
    substituting into both would replace the same words twice.
    """
    found = [
        (match.start(), rank, *match.span("inner"), match.group("inner"))
        for pattern, rank in ((_DOUBLE_QUOTED_SPAN, 0), (_SINGLE_QUOTED_SPAN, 1))
        for match in pattern.finditer(text)
    ]
    accepted: list[tuple[int, int, str]] = []
    taken_to = -1
    for _mark, _rank, start, end, inner in sorted(found):
        if start < taken_to:
            continue
        accepted.append((start, end, inner))
        taken_to = end
    return accepted


# How far a quotation may sit from its reference and still be read as
# that reference's text. Real prose puts a clause between them —
# "John 3:14 links the lifting up of the Son of Man directly to the
# wilderness event: '…'" is 73 characters of lead-in — so this is
# generous. Attaching to the *nearest* reference is what actually
# prevents a mis-pairing; the distance is a backstop for a quotation
# that belongs to no reference at all.
_INLINE_WINDOW = 300

# The inline path is more forgiving than the blockquote path, and
# deliberately.
#
# Quotation marks next to a reference are the author asserting "these
# are the words of this verse". They may be the words of a different
# English edition than the one bundled — the Daily Challenge generator
# quotes ESV-ish wording, which scores 0.79 against KJV for John 3:17
# and would fail the blockquote bar by a hair. Refusing there means the
# German reader gets the English sentence, which is the worse outcome
# by a wide margin: the source is untouched either way, and what
# changes is only whether the *translation* carries Luther or English.
#
# Below this, it is a paraphrase and the author's own words stand.
_INLINE_SIMILARITY_THRESHOLD = 0.65


def _substitute_inline_quotes(
    text: str,
    source_locale: LocaleCode,
    subs: list[Substitution],
    disputed: _Disputed | None = None,
    bare_books: set[str] | None = None,
) -> str:
    """Marker-replace quoted verses that sit inside ordinary prose.

    Appends to ``subs`` in place and returns the markered text. Walks
    quotations rather than references, and pairs each with the nearest
    reference: a paragraph that cites three verses and quotes two of
    them has to get both pairings right, and "nearest" is the rule a
    reader applies too.
    """
    named = parse_references(text, source_locale)
    if not named:
        return text
    refs = _with_bare_references(text, named)

    replacements: list[tuple[int, int, Substitution]] = []
    claimed: set[int] = set()

    for span_start, span_end, inner in _quoted_spans(text):
        for index, parsed in _candidate_references(refs, span_start, span_end, claimed):
            matched = _first_verse_these_words_are(
                inner,
                [parsed.ref],
                source_locale,
                _INLINE_SIMILARITY_THRESHOLD,
                disputed,
                cited_bare=not parsed.book_named,
            )
            if matched is None:
                continue
            if bare_books is not None and not parsed.book_named:
                bare_books.add(matched.book)

            claimed.add(index)
            # No ``*_quote_lost`` here, and none is needed:
            # ``_quoted_spans`` reports the text *between* the marks and
            # only that is replaced, so the author's own marks are still
            # standing in the prose on either side of the marker. This
            # path was never the defect — it is the one that already did
            # the right thing, and the blockquote path has now been
            # taught to match it.
            replacements.append(
                (
                    span_start,
                    span_end,
                    Substitution(
                        marker=_marker_token(),
                        ref=matched,
                        original_inner=inner,
                        ref_tail=parsed.raw_text if parsed.book_named else "",
                    ),
                )
            )
            break

    if not replacements:
        return text

    # Right to left, so the earlier offsets stay valid.
    for span_start, span_end, sub in reversed(replacements):
        text = text[:span_start] + sub.marker + text[span_end:]
    subs.extend(sub for _, _, sub in replacements)
    return text


def _with_bare_references(text: str, named: list[ParsedReference]) -> list[ParsedReference]:
    """``named`` plus every book-less citation, offered once per book the
    document names, in document order.

    One citation becomes several entries, which is the point: they are
    candidates and not answers. ``_candidate_references`` orders them by
    distance like any other reference and the caller takes the first
    whose words match, so a paragraph that names three books offers
    ``(1:8)`` as all three and pastes at most one of them.

    A document that names no book at all never gets here — the caller
    has already returned.
    """
    extra: list[ParsedReference] = []
    for bare in parse_bare_references(text):
        extra.extend(
            ParsedReference(ref=ref, span=bare.span, raw_text=bare.raw_text, book_named=False)
            for ref in _bare_reference_candidates(bare, named, bare.span[0])
        )
    if not extra:
        return named
    return sorted([*named, *extra], key=lambda parsed: parsed.span[0])


def _candidate_references(
    refs: list[ParsedReference],
    span_start: int,
    span_end: int,
    claimed: set[int],
) -> list[tuple[int, ParsedReference]]:
    """References this quotation could belong to, nearest first.

    Nearest alone is not enough. In "Ин. 3:16 говорит: «…» А в Деян. 1:8
    сказано: «…»" the *second* reference sits two characters after the
    *first* quotation, closer than the reference that introduced it — so
    a greedy nearest-wins pairing hands John's words to Acts, fails the
    similarity check, and drops a verse it could have matched. The
    caller therefore walks these in order and takes the first that the
    text actually resembles. Distance decides the order; the words
    decide the answer.

    A reference already claimed by an earlier quotation is not offered
    again, and one sitting inside the quotation is not a pairing — that
    is the citation being quoted along with the verse.
    """
    scored: list[tuple[int, int, ParsedReference]] = []
    for index, parsed in enumerate(refs):
        if index in claimed:
            continue
        ref_start, ref_end = parsed.span
        if ref_end <= span_start:
            distance = span_start - ref_end
        elif ref_start >= span_end:
            distance = ref_start - span_end
        else:
            continue
        if distance > _INLINE_WINDOW:
            continue
        scored.append((distance, index, parsed))
    scored.sort(key=lambda item: item[0])
    return [(index, parsed) for _distance, index, parsed in scored]


def canonical_for_display(ref: BibleRef, locale: str) -> str | None:
    """Canonical text for a student's page: API where we have one, file
    where the file is sound, and `None` — meaning "keep what the author
    wrote" — whenever neither can answer.

    No bundle fallback for the API locales. The Russian file was
    misaligned (#990: `romans.1.1` returned James) until it was rebuilt
    by content, and a wrong verse shown to a student is the one outcome
    worse than the author's own quotation surviving in the wrong
    language. Rebuilt, it is still the Synodal text and not the edition
    Russian readers are shown, so the fallback stays off.
    """
    if locale in API_BIBLE_IDS:
        from_api = fetch_verse(ref, locale)  # type: ignore[arg-type]
        if from_api is not None or locale not in TRUSTED_BUNDLE_LOCALES:
            return from_api
        # English only, and only when the API's silence is *final*: the
        # edition does not carry this verse (a remembered 404), or there
        # is no key at all (CI, preview, local — where every verse comes
        # from the file and the result is one edition throughout).
        #
        # Not when the publisher merely refused this minute. Until
        # 2026-12-11 a 429 fell through to the King James file too, and
        # one lesson translated across a refusal came out in two
        # editions: the verses asked before it in the Berean Standard
        # Bible, the rest in KJV — ``Holy Ghost`` and ``unto`` in one
        # quotation in ten of the English Acts course, and Acts 10:48
        # reading ``in the name of the Lord`` (Textus Receptus) beside a
        # lesson explaining that its text says Jesus Christ. A refused
        # verse now answers ``None`` like every other language's, and
        # the row waits for the edition (``absence_is_remembered``,
        # ``scripture_withheld``) rather than being finished in another.
        if not absence_is_remembered(ref, locale):  # type: ignore[arg-type]
            return None
        # Russian gets no such fallback: its bundle printed James where the
        # lesson said Romans until #990 was rebuilt, which is worse than a
        # gap, and it is not the edition Russian pages quote. German and
        # Ukrainian have no bundle at all.
    return lookup(ref, locale)  # type: ignore[arg-type]


#: Source languages whose authors quote the bundled edition, so that
#: recognising their quotations needs nothing from the network. Russian:
#: the catalogue's authors quote the Synodal text the bundle carries.
#: Not English — its bundle is the KJV, and authors here also quote modern
#: editions only the API has (see ``_MAX_CANONICAL_HEAD``).
_AUTHORS_QUOTE_THE_BUNDLE: Final[frozenset[str]] = frozenset({"ru"})


def canonical_candidates_for_source(ref: BibleRef, locale: str) -> list[str]:
    """Every wording of this verse worth comparing an author against.

    Used only to answer "did the author quote this verse?" — never
    rendered, so more candidates can only help.

    Why a list rather than one text. The Russian edition behind the API
    is a modern paraphrase; the authors here quote the Synodal text, and
    the two disagree far more than the 0.80 bar allows. Acts 8:4 as an
    author writes it scores **0.42** against the API wording and
    **0.89** against the bundled Synodal one. Asking the API first and
    stopping there meant no Russian quotation was ever recognised — and
    Russian is the language this catalogue is written in. Every quoted
    verse went to the model to be re-worded, in every course, which is
    exactly the failure this whole layer exists to prevent.

    Returning both and taking the best match costs one dictionary lookup
    and cannot mislead a reader: the text is discarded after the
    comparison. That is also why the bundle is safe here while it stays
    barred from the display direction, where a misaligned file (#990, since
    rebuilt)
    would put the wrong verse in front of a student.

    Russian is not sent to the API at all (``_AUTHORS_QUOTE_THE_BUNDLE``).
    The 0.42 above says the API wording cannot be what a Russian author
    quoted, so asking it decides nothing, and it is not free: recognising
    one lesson of the Acts course tries every citation, including every
    bare ``(ст. 5)`` against every book the lesson names, and asked the
    API for 8 832 Russian verses across 23 lessons (2026-12-11). The
    first 429 holds every lookup in the process, so the Ukrainian and
    German verses the translation was waiting for were never asked, in
    23 lessons of 23, and the lesson bodies stayed untranslated.
    """
    candidates: list[str] = []
    if locale in API_BIBLE_IDS and locale not in _AUTHORS_QUOTE_THE_BUNDLE:
        from_api = fetch_verse(ref, locale)  # type: ignore[arg-type]
        if from_api is not None:
            candidates.append(from_api)
    from_bundle = lookup(ref, locale)  # type: ignore[arg-type]
    if from_bundle is not None and from_bundle not in candidates:
        candidates.append(from_bundle)
    return candidates


def post_substitute(
    html: str,
    subs: list[Substitution],
    target_locale: LocaleCode,
    *,
    withheld: list[BibleRef] | None = None,
) -> str:
    """Replace every marker in ``html`` with the canonical
    ``target_locale`` text for its substitution and rewrite the
    surviving reference tail (``(Matt. 28:19)``) into the same locale's
    conventional form (``(Матф. 28:19)``). A verse the author set in
    quotation marks is re-wrapped in the marks ``target_locale`` uses —
    ``«»`` for Russian and Ukrainian, ``„“`` for German, straight ``"``
    for English — because the canonical editions print Scripture bare
    and the author's own marks went into the marker with the verse. A
    verse the author did not set in marks gets none.

    Falls back to the original
    (source-locale) inner text when the target lookup misses — better
    than leaking a sentinel marker into the rendered page. Tail-rewrite
    is best-effort: if the LLM mutated the tail in transit, the literal
    string-replace becomes a no-op and the (slightly less native) tail
    survives instead of disappearing."""
    if not subs:
        return html
    for sub in subs:
        canonical_target = canonical_for_display(sub.ref, target_locale)
        if canonical_target is None:
            # The fallback below hands the reader the *source* language:
            # a German student sees a Russian verse inside German prose.
            # That is still better than a visible marker, and better than
            # the model's paraphrase — but it is a defect, and until now
            # it happened in silence, on a row stored as ``ok``. Logged
            # with a stable code so the rate is countable rather than
            # anecdotal.
            logger.warning(
                "verse_fallback_to_source ref=%s target=%s",
                sub.ref_tail or "?",
                target_locale,
            )
            # A verse the publisher merely would not hand over this
            # minute, told apart from one this edition will never carry.
            # The first is worth holding the row back for and the second
            # is not, and ``absence_is_remembered`` draws the line off
            # the cache without asking the service again — which matters,
            # because this is asked exactly when the service is refusing.
            if withheld is not None and not absence_is_remembered(sub.ref, target_locale):
                withheld.append(sub.ref)
        # Re-wrapping applies only to the canonical text. The fallback
        # path restores the author's own span, which still carries
        # whatever marks the author put inside it.
        if canonical_target is not None:
            html = _settle_the_end(html, sub, _requote(canonical_target, sub, html, target_locale), target_locale)
        else:
            html = html.replace(sub.marker, sub.original_inner)
        if sub.ref_tail:
            # The numbers follow the text: they move only when the text
            # beside them came from an edition that numbers differently.
            localized = _localize_ref_tail(
                sub.ref_tail,
                target_locale,
                book=sub.ref.book,
                renumber=canonical_target is not None and target_locale in API_BIBLE_IDS,
                cited=sub.ref,
            )
            if localized != sub.ref_tail:
                html = html.replace(sub.ref_tail, localized, 1)
    # The fallback path restores the author's inner text *with* its closing
    # quote, and the tail already carries a leading space — so a refused
    # lookup left «…Духа:”  (Матф. 28:19)» with a double space. One space
    # before an opening paren, always; the test that guards this predates the
    # fallback and was right to keep failing.
    return html.replace("  (", " (")


__all__ = [
    "Substitution",
    "canonical_for_display",
    "post_substitute",
    "pre_substitute",
]
