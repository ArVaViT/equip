"""Canonical Scripture from YouVersion, for locales we cannot ship a file for.

Why this exists rather than another vendored JSON bundle: the vendored Russian
one was misaligned — `romans.1.1` returned James — and shipped that way for
long enough to reach students (#990). A bundle is a copy of somebody else's
data that silently rots. An API is the publisher's own copy, and it also
carries the two things a bundle cannot: the licence, and the versification.

Measured against the real key on 2026-08-13:

    de → 7 editions available   (51 Luther 1912 chosen)
    uk → 1 edition available    (188 Kulish 1905 — complete, verified from
                                 Genesis through Revelation)
    ru → 143 Новый Русский Перевод, already serving verse-of-the-day in prod

English keeps its bundled file. It is healthy — 31,103 verses, 66 books, no
misattribution — and it is the hot path: an in-memory dict beats a network
call, and the translation pipeline calls `lookup` synchronously, once per
quoted verse.

**Failure is always silent and always safe.** Every path here returns `None`
on any problem — no key, timeout, 404, malformed body, and now a body that
parses but is not a verse. `post_substitute` treats `None` as "no canonical
text" and keeps the author's own quotation, which is the behaviour that was
already correct.

That last case is the one this module used to have no answer for. A 200 with
a well-formed JSON body was taken as Scripture and pasted into a reader's
page, and Куліш 1905 answers Psalm 23:1 with `Г осподь пастирь мій` — the
psalm's opening capital, set apart from the word it belongs to. Where that
split can be undone without a guess it is undone here, before anything else
sees the text; where it cannot, the verse is refused and the author's own
words stand. See `well_formed` for what makes a mend provable and, more to
the point, for what this deliberately does not attempt.

**One network call per verse, per process, ever.** `_cache` is keyed on
(locale, USFM) and never invalidated, and the mend happens before the text
goes into it — so a course quoting the same psalm in a dozen lessons pays
once, and re-reading a page costs nothing. Nothing here loops or retries;
the only path that asks twice is a transient failure, which is deliberately
not cached.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from typing import TYPE_CHECKING

import httpx

from app.services.bible.books import _BOOKS
from app.services.bible.psalm_numbering import remap_psalm
from app.services.bible.well_formed import malformed_fragment, mend

if TYPE_CHECKING:
    from app.schemas.locale import LocaleCode
    from app.services.bible.references import BibleRef

logger = logging.getLogger(__name__)

API_BASE = "https://api.youversion.com/v1"

#: Locale → YouVersion bible id. Adding a locale is one line here; it is
#: deliberately not derived from `LOCALE_CODES`, because a UI language the
#: product speaks is not the same thing as a Bible edition somebody chose.
#: Locales whose bundled file may stand in when the API cannot answer.
#: Only English qualifies: its file is complete and verified against the
#: reference. Russian's is the Synodal text — misaligned until rebuilt
#: (#990), and in any case not the edition Russian readers are shown;
#: German and Ukrainian have no file at all.
TRUSTED_BUNDLE_LOCALES: frozenset[str] = frozenset({"en"})

API_BIBLE_IDS: dict[str, int] = {
    "ru": 143,  # Новый Русский Перевод — modern, and what verse-of-the-day
    # already uses. Ends the split where two subsystems served
    # two different Russian Bibles.
    "de": 2351,  # Elberfelder (bibelkommentare.de edition). Literal, which
    # is what a Bible school quoting a verse to study it needs,
    # and — the reason for the change — written in current
    # orthography.
    #
    # This was Luther 1912 (id 51) until an editor read the
    # German corpus and counted `daß` in 35 of 252 Daily
    # Challenge explanations, alongside `ward`, `gen Himmel`
    # and `Jesu Christo`. To a German reader that is not
    # biblical register; the 1996 reform abolished it, so it
    # reads as a spelling mistake — in the one part of the page
    # that is supposed to be authoritative. Verified against
    # the live API: Luther 1912 returns "daß er seinen
    # eingeborenen Sohn gab", this edition returns "dass".
    #
    # Hoffnung für alle (id 73) was the other candidate and is
    # the more familiar book in German free churches, but it
    # is a dynamic paraphrase — "Gott hat die Menschen so sehr
    # geliebt" for John 3:16 — and a course that teaches how to
    # read a verse closely cannot quote a translation that has
    # already done the reading.
    "en": 3034,  # Berean Standard Bible. English previously had no API
    # edition at all and fell through to the bundled KJV, which
    # is why 80 of 252 English explanations carry `spake`,
    # `saith`, `unto`, `thee` — Early Modern English inside a
    # product whose every other sentence is contemporary.
    # BSB is modern, close to the text, and freely licensed.
    "uk": 188,  # Кулиш & Пулюй 1905 — still the ONLY Ukrainian edition the
    # API offers (verified 2026-08-19: one result for `ukr`).
    # Its pre-1928 orthography is a genuine cost — 90 of 252
    # Ukrainian explanations carry `ї` inside words (`малолїток`,
    # `дїло`), 16 carry `сьв`. A Ukrainian reader does not see an
    # old translation; they see a broken one. There is nothing to
    # switch to, so this stays until the API offers Огієнко or
    # a modern edition, and it is the strongest argument for
    # asking for one.
}

#: USFM book codes in the canonical 66-book order, aligned position-by-position
#: with `_BOOKS`. Zipping rather than hand-writing 66 slug→code pairs means one
#: list to get wrong instead of two — and `test_api_source.py` pins named pairs
#: so a reordering of either list fails loudly rather than quietly citing the
#: wrong book, which is the exact defect this module exists to end.
_USFM_ORDER: tuple[str, ...] = (
    "GEN",
    "EXO",
    "LEV",
    "NUM",
    "DEU",
    "JOS",
    "JDG",
    "RUT",
    "1SA",
    "2SA",
    "1KI",
    "2KI",
    "1CH",
    "2CH",
    "EZR",
    "NEH",
    "EST",
    "JOB",
    "PSA",
    "PRO",
    "ECC",
    "SNG",
    "ISA",
    "JER",
    "LAM",
    "EZK",
    "DAN",
    "HOS",
    "JOL",
    "AMO",
    "OBA",
    "JON",
    "MIC",
    "NAM",
    "HAB",
    "ZEP",
    "HAG",
    "ZEC",
    "MAL",
    "MAT",
    "MRK",
    "LUK",
    "JHN",
    "ACT",
    "ROM",
    "1CO",
    "2CO",
    "GAL",
    "EPH",
    "PHP",
    "COL",
    "1TH",
    "2TH",
    "1TI",
    "2TI",
    "TIT",
    "PHM",
    "HEB",
    "JAS",
    "1PE",
    "2PE",
    "1JN",
    "2JN",
    "3JN",
    "JUD",
    "REV",
)

SLUG_TO_USFM: dict[str, str] = {slug: code for (slug, _aliases), code in zip(_BOOKS, _USFM_ORDER, strict=True)}

#: Process-local, never invalidated — Scripture does not change. The pipeline
#: quotes the same handful of verses across a course, so this turns a
#: per-verse network call into a per-verse-per-process one.
#:
#: Bounded since readers' lessons reach it too (the verse card): a cap on
#: entries, oldest out first, so no stream of distinct references can grow
#: it without limit. Generous for real use — a course cites hundreds of
#: verses, not tens of thousands.
_cache: dict[tuple[str, str], str | None] = {}
_CACHE_MAX = 20_000
#: And a cap on the text it holds: a whole psalm is 13 000 characters, and
#: entries alone would let distinct long ranges grow it to hundreds of MB.
_CACHE_MAX_CHARS = 8_000_000
_cache_chars = 0
_MISS = object()
_lock = threading.Lock()

#: Until when (``time.monotonic``) the publisher has asked us to stay away.
#: A 429 comes with ``Retry-After``; until 2026-10-27 the next verse was
#: asked anyway, and the next — one pass of one held block sent 122
#: requests into a key that refused every one of them, every half hour,
#: which is how a five-minute refusal became a day-long one.
_refusing_until = 0.0
_DEFAULT_RETRY_AFTER = 300.0


#: A psalm's heading as Elberfelder prints it: a parenthesised group at
#: the very start of the verse.
_PARENTHESISED_HEADING = re.compile(r"^\(\s*[^()]{2,120}\)\s*")


def _without_edition_heading(text: str, ref: BibleRef) -> str:
    """``text`` without the psalm heading the edition printed in front
    of it.

    A psalm may carry a heading, and it is not a verse of the psalm — it
    is a note to the choirmaster. English editions leave it unnumbered,
    so a reference to Psalm 23:1 means "The LORD is my shepherd" to
    everyone who wrote one here. Elberfelder numbers the heading where
    it is long enough to be its own verse (that is
    ``psalm_numbering.SUPERSCRIPTION_NUMBERING_LOCALES``) and *prints it
    inside verse 1* where it is not:

        (Ein Psalm von David.) Der HERR ist mein Hirte, mir wird nichts
        mangeln.

    Five live rows carry that parenthesis into a Daily Challenge
    explanation, verified against the API on 2026-08-22 — Psalms 23:1,
    103:1, 110:1, 121:1 and 139:1. The parentheses are the edition's own
    marking of what is heading and what is psalm, which is what makes
    this a reading rather than a guess, and it is the only place they
    appear at the head of a verse.

    Narrow on purpose: psalms only, verse 1 only, the group has to open
    the string, and something has to be left after it. Куліш prints the
    same heading with no marking at all — «Псальма Давидова. Господь
    пастирь мій» — and nine Ukrainian rows carry it for want of any
    signal a rule could read. That is left alone rather than cut at a
    guessed sentence boundary; the psalm is still there behind the
    rubric, which is more than the German reader had.
    """
    if ref.book != "psalms" or ref.verse_start != 1:
        return text
    without = _PARENTHESISED_HEADING.sub("", text, count=1)
    return without if without.strip() else text


def _usfm_ref(ref: BibleRef) -> str | None:
    book = SLUG_TO_USFM.get(ref.book)
    if book is None:
        return None
    if ref.verse_end is None:
        return f"{book}.{ref.chapter}.{ref.verse_start}"
    # ``JHN.3.14-15``, not ``JHN.3.14-JHN.3.15``. The fully-qualified form
    # reads like the obvious one and answers 404 for every range — which
    # meant every quotation spanning two verses fell back to the author's
    # own language. Verified against the live API on 2026-08-15: the short
    # form returns both verses joined, the long form returns nothing.
    return f"{book}.{ref.chapter}.{ref.verse_start}-{ref.verse_end}"


def absence_is_remembered(ref: BibleRef, locale: LocaleCode) -> bool:
    """True when this verse is missing from this edition and we know it.

    The distinction the cache already draws, made available to a caller
    who needs it. ``fetch_verse`` remembers a 404 — the publisher looked
    and this edition does not carry that verse, a versification
    difference, which is data — and deliberately does *not* remember a
    429 or an outage, because a service having a moment says nothing
    about whether a verse exists.

    So an empty answer means two different things, and the caller that
    has to decide what to serve needs to know which. A verse this
    edition will never carry is the case the fallback in
    ``substitution.post_substitute`` was written for: the reader is
    given the author's own quotation, in the author's language, and
    that is the best there is. A verse the publisher merely would not
    hand over this minute is not that case at all, and serving the
    author's language there is a defect that lasts as long as nobody
    retranslates the row — on 2026-08-22 it lasted forty minutes and
    reached sixteen rows.

    Reads the cache and nothing else. No network call, which is the
    whole point: this is asked exactly when the service is refusing to
    answer, and asking it again would be asking the thing that is
    already failing.
    """
    bible_id = API_BIBLE_IDS.get(locale)
    if bible_id is None:
        # No edition configured for this language at all. Permanent, and
        # nothing to retry.
        return True
    localized = remap_psalm(ref, locale)
    if localized is None:
        # The two numbering systems split this psalm and no honest
        # mapping exists. Also permanent — see ``psalm_numbering``.
        return True
    usfm = _usfm_ref(localized)
    if usfm is None:
        return True
    if not os.getenv("YOUVERSION_API_KEY"):
        # CI, preview and local development have no key. Nothing is
        # coming, and a row must not be held back over it.
        return True
    return _cache.get((locale, usfm), "") is None


def _remember(key: tuple[str, str], text: str | None) -> None:
    """Keep ``text`` for ``key``, oldest out first, within both caps."""
    global _cache_chars
    with _lock:
        if not _cache:
            _cache_chars = 0  # emptied from outside (tests do) — start counting again
        _cache_chars -= len(_cache.pop(key, None) or "")
        while _cache and (len(_cache) >= _CACHE_MAX or _cache_chars + len(text or "") > _CACHE_MAX_CHARS):
            _cache_chars -= len(_cache.pop(next(iter(_cache))) or "")
        _cache[key] = text
        _cache_chars += len(text or "")


def _stay_away(retry_after: str | None) -> None:
    """Hold every lookup in this process for as long as the publisher asked."""
    global _refusing_until
    try:
        seconds = float(retry_after) if retry_after else _DEFAULT_RETRY_AFTER
    except ValueError:  # an HTTP date rather than seconds: not worth parsing
        seconds = _DEFAULT_RETRY_AFTER
    _refusing_until = max(_refusing_until, time.monotonic() + min(max(seconds, 1.0), 3600.0))


def publisher_is_refusing() -> bool:
    """Whether the publisher asked this process to wait, and the wait is not over.

    One key serves every caller of YouVersion here — lessons, the Daily
    Challenge and the verse of the day — so a refusal heard by one is a
    refusal for all of them.
    """
    return time.monotonic() < _refusing_until


def publisher_refused(retry_after: str | None) -> None:
    """Record a 429 heard outside this module (see ``publisher_is_refusing``)."""
    _stay_away(retry_after)


def _count_call(bible_id: int, status_code: int) -> None:
    """One data point per request to the publisher, whatever came back.

    Until 2026-10-27 only the verse of the day was counted, and the
    publisher began answering every request with 429 while the lessons'
    own lookups — most of the traffic — went unseen: nobody could say
    whose requests had spent the key. ``status_code`` 0 is "no response".
    A metric failure must never break a lookup.
    """
    try:
        from app.core.metrics import increment

        outcome = {200: "success", 404: "not_in_bible", 429: "rate_limited"}.get(status_code, "fatal")
        increment(
            "equip.youversion.api_calls_total",
            caller="passage",
            bible_id=str(bible_id),
            outcome=outcome,
            status_code=str(status_code),
        )
    except Exception:
        pass


def fetch_verse(ref: BibleRef, locale: LocaleCode) -> str | None:
    """Canonical text for `ref` in `locale`, or `None` for any reason at all.

    `None` is not an error condition to handle upstream — it is the ordinary
    answer meaning "no canonical text", and the caller already falls back to
    the author's own quotation.
    """
    bible_id = API_BIBLE_IDS.get(locale)
    if bible_id is None:
        return None
    # Hebrew numbers in, this edition's numbers out. A Septuagint-numbered
    # bible does not refuse a Hebrew psalm reference — it answers a
    # different psalm, fluently, and nothing reports a problem. ``None``
    # means the two systems split that psalm and no honest mapping exists.
    localized = remap_psalm(ref, locale)
    if localized is None:
        return None
    usfm = _usfm_ref(localized)
    if usfm is None:
        return None

    key = (locale, usfm)
    # One lookup, not "in" then "[]": another thread may evict the key between.
    cached = _cache.get(key, _MISS)
    if cached is not _MISS:
        return cached  # type: ignore[return-value]

    api_key = os.getenv("YOUVERSION_API_KEY")
    if not api_key:
        # No key in CI, preview and local development. Not worth a warning on
        # every quoted verse — the fallback is correct and visible.
        return None
    if time.monotonic() < _refusing_until:
        # Told to wait. Not cached, the same as the 429 itself: the verse
        # exists, the publisher is just not answering yet.
        return None

    text: str | None = None
    try:
        with httpx.Client(timeout=8.0) as client:
            response = client.get(
                f"{API_BASE}/bibles/{bible_id}/passages/{usfm}",
                headers={"X-YVP-App-Key": api_key},
            )
        _count_call(bible_id, response.status_code)
        if response.status_code == 200:
            content = response.json().get("content")
            if isinstance(content, str) and content.strip():
                folded = _without_edition_heading(" ".join(content.split()), localized)
                # The publisher answered, and the answer is not a verse.
                # Куліш 1905 comes back with the initial capital of a
                # psalm's first word set apart from the rest of it —
                # ``Г осподь пастирь мій`` — and that text was pasted
                # into a Ukrainian reader's page as Scripture, on a row
                # stored as ``ok``, because nothing looked at it.
                #
                # This happens *here*, where the text enters the process,
                # rather than at substitution or in validation. Here it
                # is one fact about one string, every caller already
                # knows what ``None`` means, and the mended text is
                # cached once for the process — so the reader's page,
                # the similarity match that decides whether the author
                # quoted this verse at all, and the Daily Challenge
                # generator all get the mended text without any of them
                # asking. At substitution it would reach one of those
                # three; in validation it would arrive as a verdict on
                # the translation, which is the wrong artifact — the
                # model did nothing wrong — and would park a whole
                # question a reader could otherwise answer.
                #
                # Mended where the mend is provable, refused where it is
                # not, and counted either way: one ``verse_malformed``
                # line per defect, carrying which of the two happened.
                # See ``well_formed`` for what makes a mend provable.
                broken = malformed_fragment(folded, locale)
                if broken is None:
                    text = folded
                else:
                    mended = mend(folded, locale)
                    unmendable = malformed_fragment(mended, locale)
                    logger.warning(
                        "verse_malformed usfm=%s locale=%s outcome=%s fragment=%r",
                        usfm,
                        locale,
                        "refused" if unmendable else "mended",
                        broken,
                    )
                    # Half a mend is not Scripture: if anything is still
                    # stranded the whole verse goes back, rather than a
                    # verse that reads as sound and is not.
                    text = None if unmendable else mended
        elif response.status_code == 429:
            _stay_away(response.headers.get("retry-after"))
            logger.info("Bible API 429 for %s in %s", usfm, locale)
            return None
        elif response.status_code != 404:
            # Anything that is not 200 or 404 is the service having a
            # moment — rate limiting, a bad gateway, an expired key — and
            # says nothing about whether this verse exists. Returning
            # without caching is the whole point: a 429 during a backfill
            # would otherwise mean "this verse has no text" for the rest
            # of the run, and every quotation of it would quietly fall
            # back to the author's language.
            logger.info("Bible API %s for %s in %s", response.status_code, usfm, locale)
            return None
        # 404 means the verse is genuinely absent from this edition — a
        # versification difference, which is data rather than a fault, and
        # worth remembering so we do not ask again.
    except (httpx.HTTPError, ValueError) as exc:
        if isinstance(exc, httpx.HTTPError):
            _count_call(bible_id, 0)  # a ValueError came after a response already counted
        logger.info("Bible API unreachable for %s in %s", usfm, locale)
        return None  # Not cached: a transient outage must not poison the verse.

    _remember(key, text)
    return text


__all__ = ["API_BIBLE_IDS", "SLUG_TO_USFM", "absence_is_remembered", "fetch_verse"]
