"""An author who stops quoting partway is quoting part of a verse.

    Psalm 1:1 states, "Blessed is the man that walketh not in the
    counsel of the ungodly..."

From 2026-08-22 such a quotation was taken as the verse it begins and the
whole verse pasted in its place (``_same_words`` scores the opening of a
verse as a match). On 2026-12-11 that was reversed: inside the author's
sentence the rest of the verse breaks the sentence — the English Acts
course read the believers "Every day they continued to meet together in
the temple courts and broke bread from house to house…" where the author
had quoted five words of Acts 2:46. A part of a verse now goes to the
model, which translates the author's words where the author put them;
see ``test_a_part_of_a_verse_is_not_the_verse``.

What stays from the old file: ``_same_words`` still reads an opening as
the verse's words (it answers *whose words*, not *how many*), and a
paraphrase is still nobody's verse.
"""

from __future__ import annotations

import pytest

from app.services.bible.references import BibleRef
from app.services.bible.substitution import _same_words, pre_substitute

_PSALM_1_1 = (
    "Blessed is the man that walketh not in the counsel of the ungodly, "
    "nor standeth in the way of sinners, nor sitteth in the seat of the scornful."
)
_THRESHOLD = 0.80


class TestTheOpeningWordsOfAVerse:
    def test_are_still_read_as_that_verses_words(self) -> None:
        quoted = "Blessed is the man that walketh not in the counsel of the ungodly..."
        assert _same_words(quoted, _PSALM_1_1) >= _THRESHOLD

    def test_are_left_to_the_translator(self) -> None:
        """The row that started the old rule, under the new one."""
        _markered, subs = pre_substitute(
            'Psalm 1:1 states, "Blessed is the man that walketh not in the counsel of the ungodly..."', "en"
        )
        assert subs == []

    @pytest.mark.parametrize(
        "text",
        [
            'Ruth 1:1 opens, "Now it came to pass in the days when the judges ruled, that there was a famine in the land."',
            'Job 1:1 begins, "There was a man in the land of Uz, whose name was Job."',
            'Joel 2:1 commands, "Blow ye the trumpet in Zion, and sound an alarm in my holy mountain."',
        ],
    )
    def test_more_of_the_live_corpus(self, text: str) -> None:
        """Three of the twenty-one documents the old rule reached, each an
        exact opening followed by a full stop the author chose: the
        author's sentence ends where they ended it."""
        _markered, subs = pre_substitute(text, "en")
        assert subs == []

    def test_the_whole_verse_quoted_whole_is_still_substituted(self) -> None:
        _markered, subs = pre_substitute(f'Psalm 1:1 states, "{_PSALM_1_1}"', "en")
        assert [sub.ref for sub in subs] == [BibleRef("psalms", 1, 1)]


class TestWhatItMustNotReach:
    def test_a_paraphrase_is_still_declined(self) -> None:
        """The 25 rows that match neither the whole verse nor its opening.
        These are the reason the ratio exists at all."""
        assert _same_words("The psalmist teaches that the happy person avoids bad company.", _PSALM_1_1) < _THRESHOLD

    def test_the_middle_of_a_verse_is_not_its_opening(self) -> None:
        """A span lifted from inside the verse scores low as a prefix,
        which is what leaves ``_MAX_CANONICAL_HEAD`` free to be the thing
        that decides where the author began."""
        assert (
            _same_words("nor standeth in the way of sinners, nor sitteth in the seat of the scornful.", _PSALM_1_1)
            < _THRESHOLD
        )

    def test_a_different_verse_is_not_this_one(self) -> None:
        assert _same_words("In the beginning God created the heaven and the earth.", _PSALM_1_1) < _THRESHOLD

    def test_a_quotation_too_short_to_place_is_asked_the_whole_verse(self) -> None:
        """Under forty characters only the whole verse is asked. A handful
        of words matched against the first handful of a verse is mostly
        noise, and acting on it would paste a whole verse where a phrase
        stood."""
        assert _same_words("Blessed is the man", _PSALM_1_1) < _THRESHOLD

    def test_a_quotation_longer_than_the_verse_has_no_prefix_to_be(self) -> None:
        longer = _PSALM_1_1 + " And also he was a very fine fellow indeed, said the commentator at length."
        assert _same_words(longer, _PSALM_1_1) < 1.0
