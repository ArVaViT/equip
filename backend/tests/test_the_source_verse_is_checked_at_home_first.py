# ruff: noqa: RUF001
# A real lesson of the Acts course, quoted verbatim: Cyrillic is the point.
"""Recognising the author's quotation must not spend the key the translation needs.

2026-12-11, the Acts course: every lesson body in Ukrainian and German
stayed untranslated, night after night. To decide whether a Russian
author quoted a verse, the substitution layer asked YouVersion for the
*Russian* text of every cited verse before looking at the bundled
Synodal file — which is the edition the authors quote and the one that
actually decides the match. A lesson cites 60 to 90 verses; the publisher
answered 429; a 429 holds every lookup in the process; and the
Ukrainian and German verses were never asked for. Each pass ended at
``scripture_withheld`` and the next pass did the same.

A quotation the bundle already recognises is settled without the
network.
"""

from __future__ import annotations

import httpx
import pytest

from app.services.bible import api_source
from app.services.bible.references import BibleRef
from app.services.bible.substitution import post_substitute, pre_substitute
from app.services.translation.gemini import _verses_not_yet_had

SOURCE = "<p>«Между тем рассеявшиеся ходили и благовествовали слово» (Деян. 8:4).</p>"
ACTS_8_4_UK = "Тим часом розпорошені ходили й звіщали слово."


class _Response:
    def __init__(self, status_code: int, content: str = "") -> None:
        self.status_code = status_code
        self._content = content
        self.headers = {"retry-after": "300"} if status_code == 429 else {}

    def json(self) -> dict[str, str]:
        return {"content": self._content}


@pytest.fixture
def publisher(monkeypatch):
    """YouVersion as it was that night: every Russian request refused,
    the Ukrainian edition ready to answer. Returns the bible ids asked."""
    api_source._cache.clear()
    monkeypatch.setenv("YOUVERSION_API_KEY", "test-key")
    asked: list[int] = []
    ru, uk = api_source.API_BIBLE_IDS["ru"], api_source.API_BIBLE_IDS["uk"]

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def get(self, url: str, **_kwargs):
            bible_id = int(url.split("/bibles/")[1].split("/")[0])
            asked.append(bible_id)
            if bible_id == ru:
                return _Response(429)
            if bible_id == uk:
                return _Response(200, ACTS_8_4_UK)
            return _Response(404)

    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: _Client())
    yield asked
    api_source._cache.clear()


def test_a_quotation_the_bundle_recognises_costs_no_request(publisher) -> None:
    _, subs = pre_substitute(SOURCE, "ru")

    assert [sub.ref.book for sub in subs] == ["acts"], "the Synodal quotation is still recognised"
    assert api_source.API_BIBLE_IDS["ru"] not in publisher, "the bundle settled it; Russian was asked anyway"


def test_the_target_verse_is_still_asked_for_and_served(publisher) -> None:
    markered, subs = pre_substitute(SOURCE, "ru")

    assert _verses_not_yet_had(subs, "uk") == [], "the Ukrainian verse was withheld behind a Russian 429"
    assert ACTS_8_4_UK in post_substitute(markered, subs, "uk")
    assert not api_source.publisher_is_refusing()


def test_a_russian_quotation_the_bundle_does_not_recognise_is_not_sent_to_the_publisher(publisher, monkeypatch) -> None:
    # Russian authors quote the Synodal text, and the API's Russian edition
    # is a paraphrase that scores 0.42 against it: its answer cannot make a
    # quotation recognisable, so it is not asked even when the bundle
    # declines.
    from app.services.bible import substitution

    monkeypatch.setattr(substitution, "lookup", lambda ref, locale: None)
    pre_substitute(SOURCE, "ru")

    assert api_source.API_BIBLE_IDS["ru"] not in publisher


def test_an_english_quotation_the_bundle_does_not_recognise_still_asks_the_publisher(publisher) -> None:
    # English authors also quote modern editions only the API carries; the
    # bundle there is the KJV, and it is not the last word.
    pre_substitute('<p>"How can a young man keep his way pure?" (Ps. 119:9)</p>', "en")

    assert api_source.API_BIBLE_IDS["en"] in publisher


#: Lesson 8 of the Acts course (Cornelius), verbatim: quotations cited by
#: book and by bare ``(11:3)``, and quotation marks that are not Scripture
#: at all («газель», «серна», «следами оков»).
LESSON_8_FRAGMENT = """
<blockquote>«Истинно познаю, что Бог нелицеприятен, но во всяком народе боящийся Его и поступающий по правде приятен Ему» (Деян. 10:34–35).</blockquote>
<p>Когда Пётр вернулся в Иерусалим, его встретили упрёком: «ты ходил к людям необрезанным и ел с ними» (11:3). Его упрекают не за проповедь и не за крещение, а за то, что он вошёл в дом и сел за стол. Для благочестивого иудея I века это была граница: по словам самого Петра, иудею это было «возбранено» (10:28).</p>
<p>Как Пётр оказался по ту сторону этой границы, Лука рассказывает очень подробно: две главы, два видения, и каждое пересказано не один раз. Здесь книга делает один из главных поворотов. Евангелие открывается народам, а сам Пётр поначалу не понимает, куда его ведут.</p>
<h2>Лидда и Иоппия: Эней и Тавифа (9:32–43)</h2>
<p>Пётр обходит общины и приходит «к святым, живущим в Лидде» (9:32). Там человек по имени Эней восемь лет лежит в расслаблении. Пётр не говорит: «я исцеляю тебя». Он говорит: «Эней! исцеляет тебя Иисус Христос; встань с постели твоей» (9:34).</p>
<p>В соседней Иоппии умирает «одна ученица, именем Тавифа» (9:36). ✅ <strong>Факт.</strong> «Тавифа» по-арамейски значит «газель»; Лука даёт и греческое имя с тем же значением, Доркас, а Синодальный переводит: «серна». Вдовы «со слезами» показывают Петру «рубашки и платья, какие делала Серна, живя с ними» (9:39). Так Лука показывает, что значит «творила много милостынь».</p>
<p>📖 <strong>Текст.</strong> Пётр высылает всех, молится на коленях и говорит: «Тавифа! встань» (9:40). Так когда-то в доме Иаира поступил Иисус: «выслав всех вон и взяв ее за руку, возгласил: девица! встань» (Лк. 8:54). Ученик делает то, что видел у Учителя, и чудо снова указывает на Господа: «многие уверовали в Господа» (9:42).</p>
<p>Пётр остаётся в Иоппии «у некоторого Симона кожевника» (9:43). Отсюда, из дома у моря, начнётся следующая история.</p>
<p>🔶 <strong>Полуправда.</strong> Часто говорят, что кожевник был ритуально нечист и Пётр, поселившись у него, уже нарушил Закон. Мишна (около 200 года) и правда относится к этому ремеслу с неприязнью: кожевню выносили за город. Но о ритуальной нечистоте ремесла она не говорит, и Лука ничего такого не пишет.</p>
<p>📖 <strong>Текст.</strong> Из Иоппии пророк Иона когда-то пытался уплыть от лица Господня, чтобы не идти к язычникам Ниневии (Иона 1:3). 💬 <strong>Толкование.</strong> Толкователи сопоставляют двух посланников к народам в одном городе; Лука на Иону здесь не ссылается.</p>
<p>✅ <strong>Факт.</strong> Иосиф Флавий и Плиний Старший пишут, что в Иоппии показывали скалу со «следами оков» Андромеды из греческого мифа. Деяния об этом молчат: это фон города, а не толкование текста.</p>
<h2>Сотник из Кесарии (10:1–8)</h2>
<p>«В Кесарии был некоторый муж, именем Корнилий, сотник из полка, называемого Италийским» (10:1). ✅ <strong>Факт.</strong> «Полк» здесь — римская когорта, воинская часть. Надпись II Италийской когорты нашли далеко на Дунае: её воин служил в сирийском войске. ⚖️ <strong>Спорно.</strong> Стояла ли эта когорта в Кесарии во времена Корнилия, учёные спорят.</p>
<p>Лука описывает Корнилия так: «благочестивый и боящийся Бога со всем домом своим, творивший много милостыни народу и всегда молившийся Богу» (10:2). 📖 <strong>Текст.</strong> Лука различает прозелитов, принявших обрезание и Закон, и «боящихся Бога» — язычников, которые верили в Бога Израиля и ходили в синагогу, но не стали иудеями. Строгими терминами эти слова у Луки не были (ср. 13:43), но Корнилий явно из вторых. Именно поэтому позже будут упрекать: «ты ходил к людям необрезанным» (11:3).</p>
"""


def test_a_real_lesson_asks_nothing_in_russian_and_gets_its_ukrainian_verses(publisher) -> None:
    # The reviewer's measurement on all 23 lessons: with the first fix
    # alone, bare citations tried against every book the lesson names, and
    # quotations that are not Scripture, still went to the API in Russian
    # (8 832 requests for the course), and the first 429 withheld the
    # Ukrainian verses in 23 lessons of 23.
    markered, subs = pre_substitute(LESSON_8_FRAGMENT, "ru")

    # The whole verses, and only those: «ты ходил к людям необрезанным»
    # (11:3, twice) and «выслав всех вон…» (Лк. 8:54) are parts of their
    # verses and go to the model (``test_a_part_of_a_verse_is_not_the_verse``).
    assert [sub.ref for sub in subs] == [BibleRef("acts", 10, 1), BibleRef("acts", 10, 2)], (
        "the lesson's quotations are still recognised"
    )
    assert api_source.API_BIBLE_IDS["ru"] not in publisher, "Russian was asked for a verse"
    assert _verses_not_yet_had(subs, "uk") == []
    assert ACTS_8_4_UK in post_substitute(markered, subs, "uk")
