#!/usr/bin/env python3
"""The structural floor a note has to clear, and the drift check for a pair.

This is the one thing in the harness that has no model in it. Everything else —
drafting a note, writing its other half — is judged by this, and by the same
rules a note already in the store is judged by, because a model asked to grade
its own output grades it generously (the lesson paper-notes wrote into
`check_draft`). So the floor lives here, in code, and is run over the store and
over a draft alike.

Defects come back as a **list of specific faults rather than a verdict**, for
the same reason: `note_draft.py` hands them to the model verbatim and asks it to
fix exactly those. A boolean would be useless to it.

Every threshold here was measured against the 501 notes in the store rather than
picked: title, classification, the stylesheet link and MathJax-when-math-is-used
hold for all 501, so they are errors; external images hold for all but 6 and
heading *ids* line up in only 2 of 11 pairs, so those are warnings or absent.

    python3 note_check.py                 # audit the whole store
    python3 note_check.py hnsw-en.html    # one note, plus its pair
"""

from __future__ import annotations

import html as htmllib
import os
import re
import sys
import urllib.parse
from pathlib import Path

from note_lang import split_lang_suffix

_DEFAULT_STORE = (
    Path.home()
    / "Library/Mobile Documents/com~apple~CloudDocs/database/knowledge-manager/notes"
)
STORE = Path(os.environ.get("KNOWLEDGE_HTML_PATH") or _DEFAULT_STORE).expanduser()

URL_PREFIX = "/notes-html/"

# The union of what the corpus actually uses and what a new note may reasonably
# want. Scanned after <pre>/<code> are removed, since a shell note full of
# `<prefix>` would otherwise report a tag it never used.
TAGS = set("""
a abbr area blockquote br caption center circle code col colgroup dd defs del details
div dl dt ellipse em figcaption figure g h1 h2 h3 h4 h5 h6 hr i iframe img ins kbd li
line map mark marker ol option p path polygon polyline pre rect s samp section select
small span strong style sub summary sup svg table tbody td text tfoot th thead time
title tr u ul var
""".split())

_PRE_RE = re.compile(r"(?is)<(pre|code)\b.*?</\1>")
_TAG_RE = re.compile(r"</?([a-zA-Z][a-zA-Z0-9]*)[\s/>]")
_BODY_RE = re.compile(r"(?is)<body[^>]*>(.*)</body>")
_SCRIPT_RE = re.compile(r"(?is)<script\b([^>]*)>(.*?)</script>")
_STRIP_RE = re.compile(r"(?s)<[^>]+>")

# Traces of a conversation rather than a note. AGENTS.md draws this line: 17 such
# files were removed in August 2026, and what comes back through iCloud with
# `You:` in it does not belong here either.
_CHAT_MARKS = (
    ("<p>You:</p>", "对话记录的痕迹：<p>You:</p>"),
    ('class="msg-user"', "对话记录的痕迹：msg-user"),
    ("chatgpt.com/c/", "对话记录的痕迹：chatgpt.com/c/ 来源链接"),
    ("ChatGPT Exporter", "对话记录的痕迹：ChatGPT Exporter 页脚"),
)

# Pair thresholds, measured over the store's 11 pairs. The healthy ones sit at an
# en/cn character ratio of 1.23–2.41 and match their <h2> count exactly; the one
# broken pair (hopkins-statistic, whose 中文 half is a fragment) is 3.86 with 5
# headings against 0, so a band this wide still catches it and flags nothing else.
PAIR_LEN_RATIO = (0.7, 3.0)
PAIR_MATH_RATIO = 0.8


def text_of(note: str) -> str:
    """Body text with tags, scripts and styles removed."""
    body = _BODY_RE.search(note)
    raw = body.group(1) if body else note
    raw = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw)
    return re.sub(r"\s+", " ", htmllib.unescape(_STRIP_RE.sub(" ", raw))).strip()


def _target_exists(href: str, store: Path) -> bool:
    rel = urllib.parse.unquote(href[len(URL_PREFIX):]).split("#")[0]
    if not rel:
        return False
    try:
        target = (store / rel).resolve()
        target.relative_to(store.resolve())
    except (OSError, ValueError):
        return False
    return target.is_file()


_SOURCE_META_RE = re.compile(r'(?is)<meta\s+name="drafted-from"\s+content="([^"]*)"')
_REF_ID_RE = re.compile(r'id="((?:[a-z0-9-]*-)?ref\d+)"')
_URL_RE = re.compile(r'https?://[^\s"<>]+')


def recorded_sources(note: str) -> list[str]:
    """What the harness observed this note being written from, if anything.

    Written by `note_draft.py` from the agent's own tool events, not by the
    model, and it survives the move into the store — which is the whole point:
    a note keeps saying where it came from after it stops being a draft.
    """
    return [htmllib.unescape(m) for m in _SOURCE_META_RE.findall(note)]


def _normalize_url(url: str) -> str:
    """Compare URLs the way a reader would: scheme, `www.`, trailing slash and
    query string are not what makes two references the same page."""
    # Query and fragment go before the trailing slash, not after: cutting `?…`
    # off `…/1603.09320/?utm=x` leaves the slash behind, and the two spellings
    # of the same page then fail to match.
    bare = re.sub(r"^https?://(www\.)?", "", url.strip().lower())
    return bare.split("#")[0].split("?")[0].rstrip("/")


def check_sourcing(note: str) -> list[tuple[str, str]]:
    """The provenance floor, applied to anything the harness wrote.

    Three rules, and the third is the one that needs a machine:

    1. the note records what it was written from;
    2. it has a reference list, and every entry in it is cited in the body —
       an uncited reference did not contribute, or its citation was dropped;
    3. **every URL it cites is one the agent actually opened.** A model can
       produce a plausible reference for a page it never read, and no amount of
       prompting reliably stops it; comparing the citations against the observed
       tool calls does.
    """
    faults: list[tuple[str, str]] = []
    body = _BODY_RE.search(note)
    inner = body.group(1) if body else note
    sources = recorded_sources(note)
    if not sources:
        faults.append(("error", '没有 <meta name="drafted-from">：这篇笔记没有留下它是根据什么写的。'))

    refs = _REF_ID_RE.findall(inner)
    if not refs:
        faults.append(("error", "没有参考文献列表：文末要有 <p id=\"ref1\">[1] …</p>，"
                                "并在正文里引用。"))
        return faults

    cited = set(re.findall(r'href="#((?:[a-z0-9-]*-)?ref\d+)"', inner))
    uncited = [r for r in refs if r not in cited]
    if uncited:
        faults.append(("error", f"这些参考文献没有在正文里被引用：{', '.join(uncited[:4])}；"
                                "没被引用的来源等于没有贡献。"))

    # Only the reference list is checked against what was opened. A URL quoted
    # in the prose as an example (a repository address in a table, say) is not a
    # claim about where a statement came from.
    reference_block = inner[inner.find('id="' + refs[0] + '"'):] if refs else ""
    # A record reads `webfetch:https://…` or `seed:…`, so the URL has to be dug
    # out of the entry rather than assumed to start it.
    opened = {_normalize_url(u) for s in sources for u in _URL_RE.findall(s)}
    if opened:
        invented = sorted({u for u in _URL_RE.findall(reference_block)
                           if _normalize_url(u) not in opened})
        if invented:
            faults.append(("error", f"引用了没有真正打开过的地址（凭空生成的引用）："
                                    f"{invented[0][:70]}"
                                    + (f" 等 {len(invented)} 条。" if len(invented) > 1 else "。")))
    return faults


# Measured across the store: every hand-written note sits at or below 0.6
# citations per 1000 characters of prose (hnsw-cn 0.3, ivf-index 0.6, anns-cn
# and vector-search-difficulty 0.0), while the first drafted note came in at
# 8.3 — one citation per 120 characters, which is a citation on nearly every
# sentence. That is what a gate that measures only citation produces: the model
# anchors every clause, and the sentences that would join one section to the
# next carry no citation and so never get written.
CITE_PER_1K = 3.0

_SUP_RE = re.compile(r"<sup\b")


# Register markers. Measured across the store: the notes written before this
# harness existed score **0** — anns-cn, ivf-index, gpu-anns-cn all clean — while
# the first draft under the "make it hold together" brief scored 11, and so does
# hnsw-cn, which the same hand wrote. That is the tell: the brief had been tuned
# toward one person's essay register rather than toward the store's reference
# register, and a gate that measured only citations could not see it.
#
# The list is deliberately short and unambiguous. `内存墙` (memory wall) is a real
# term and is not here; `唯一` and `这就是` occur in ordinary technical prose and
# are not here either. Three or more matches is the line, so one legitimate use
# of a listed phrase does not fail a note.
STYLE_MARKERS = [
    # authorial announcements
    "关键在于", "关键是", "值得记住", "真正的原因", "有意思的是", "值得留意",
    "最重要的是", "真正重要的是", "the key point", "worth remembering",
    "the interesting part", "what matters here", "the real reason",
    # the author in the foreground
    "我会", "我更", "我认为", "在我看来", "i would", "in my view",
    # talking to the reader
    "记住", "你会发现", "不要以为", "如果只记", "读者应该",
    "notice that", "keep in mind", "if you take away",
    # a trade-off written as a battle
    "攻击", "打败", "击败", "败给", "被超越", "撞上", "撞到", "死掉", "会崩",
    "守不住", "hits a wall", "collapses under", " defeated ", " dies ",
]
STYLE_LIMIT = 3

# The note is the artefact, not a report about writing it. A drafted note once
# opened with "上一稿把引用当成了逐句的脚注。这一稿……" — the agent had read the
# existing note out of the store and addressed its revision notes to whoever ran
# the harness. That belongs in the run log, if anywhere.
META_MARKERS = ["上一稿", "这一稿", "本稿", "前一版", "上一版", "本次修改", "改稿",
                "this draft", "the previous draft", "in this revision"]


def check_style(note: str) -> list[tuple[str, str]]:
    """Register: a reference someone rereads, not an essay.

    Returns the offending phrases rather than a count, because this is fed back
    to the model verbatim and "your tone is wrong" is not actionable.
    """
    prose = text_of(note)
    low = prose.lower()
    hits: list[str] = []
    for marker in STYLE_MARKERS:
        found = low.count(marker.lower())
        if found:
            hits += [marker] * found
    meta = [m for m in META_MARKERS if m.lower() in low]
    faults: list[tuple[str, str]] = []
    if meta:
        faults.append(("error",
                       f"正文里在谈这次写作本身（{'、'.join(meta[:3])}）。"
                       "笔记是成品，不是改稿说明：删掉这些句子。"))
    if len(hits) < STYLE_LIMIT:
        return faults
    shown = "、".join(sorted(set(hits))[:6])
    return faults + [("error",
             f"作者腔太重：出现 {len(hits)} 处这类说法（{shown}）。"
             "笔记要写机制、证据、前提和取舍，不要告诉读者什么重要、什么值得记住；"
             "不用第一人称和个人排序；取舍不是战斗，不要「攻击」「死掉」「撞上一堵墙」"
             "这类写法，改成「在什么条件下代价变得不可接受」这样的中性描述。")]


def check_prose(name: str, note: str) -> list[tuple[str, str]]:
    """Style the store keeps but the structural checks cannot see.

    Applied to drafted notes only. These are conventions rather than breakage,
    but a drafted note that ignores them reads as an import from somewhere else
    — which is exactly what the first one did.
    """
    faults: list[tuple[str, str]] = []
    body = _BODY_RE.search(note)
    inner = body.group(1) if body else note
    prose = text_of(note)
    if not prose:
        return faults

    density = _SUP_RE.subn("", inner)[1] / len(prose) * 1000
    if density > CITE_PER_1K:
        faults.append(("error",
                       f"引用密度 {density:.1f}/千字，超过 {CITE_PER_1K}/千字。"
                       "手写的笔记都在 0.6/千字以下：引用要落在可核对的论断上"
                       "——数字、结果、归属、有争议的说法——而不是每一句话后面都挂一个。"
                       "把承上启下的句子写出来，那些句子本来就不该有引用。"))

    return faults


def check_note(name: str, note: str, store: Path = STORE,
               drafted: bool | None = None) -> list[tuple[str, str]]:
    """Faults in one note, as (severity, message) with severity in {error, warn}.

    `name` is the stored filename; it is needed because a note's links are
    resolved against the store, not against the document. `drafted` adds the
    sourcing rules; left as None it is inferred from the note carrying a
    `drafted-from` record, so a draft stays held to them after it is moved in.
    """
    faults: list[tuple[str, str]] = []
    body = _BODY_RE.search(note)
    if not body:
        return [("error", "没有 <body>：这不是一篇完整的笔记 HTML。")]
    inner = body.group(1)

    if not re.search(r"<title>\s*\S", note):
        faults.append(("error", "没有 <title>：索引会退回用文件名当标题。"))
    if 'name="classification"' not in note:
        faults.append(("error", '没有 <meta name="classification">：这篇笔记会落在目录树根上。'))
    if "/assets/style.css" not in note:
        faults.append(("error", '没有 <link rel="stylesheet" href="/assets/style.css">：整篇会没有样式。'))
    if not re.search(r'charset="?utf-8', note, re.I):
        faults.append(("error", "没有声明 utf-8 charset。"))

    # Math that will never render is worse than no math: the reader sees raw TeX.
    if re.search(r"\\\(|\\\[|math (?:inline|display)", inner) and "mathjax" not in note.lower():
        faults.append(("error", "正文里有公式，但页面没有加载 MathJax，公式会以源码显示。"))

    for attrs, script in _SCRIPT_RE.findall(note):
        if "mathjax" in attrs.lower() or "window.MathJax" in script:
            continue
        faults.append(("error", f"除 MathJax 之外的脚本：<script{attrs.strip()[:40]}>。"))
        break

    ids = re.findall(r'\bid="([^"]+)"', inner)
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        faults.append(("error", f"重复的 id：{', '.join(duplicates[:4])}。"))
    anchors = [h for h in re.findall(r'href="#([^"]+)"', inner) if h not in set(ids)]
    if anchors:
        faults.append(("error", f"站内锚点找不到对应 id：{', '.join(sorted(set(anchors))[:4])}。"))

    dead = sorted({h for h in re.findall(r'href="(' + URL_PREFIX + r'[^"#]+)', inner)
                   if not _target_exists(h, store)})
    if dead:
        faults.append(("error", f"链接指向不存在的笔记：{', '.join(dead[:4])}"
                                + (f" 等 {len(dead)} 条。" if len(dead) > 4 else "。")))

    for mark, message in _CHAT_MARKS:
        if mark in note:
            faults.append(("error", message + "；对话属于 llm-chat-manager，不属于这里。"))
            break

    # Only a tag that is actually *used* as markup counts: `<home>` written as
    # prose in the vim note, or `<prefix>` in the tmux one, opens nothing and
    # closes nothing, and reporting it taught nobody anything.
    scanned = _PRE_RE.sub(" ", inner)
    closed = {t.lower() for t in re.findall(r"</([a-zA-Z][a-zA-Z0-9]*)\s*>", scanned)}
    stray = sorted(({t.lower() for t in _TAG_RE.findall(scanned)} - TAGS) & closed)
    if stray:
        faults.append(("warn", f"允许清单以外的标签：{', '.join(stray[:5])}。"))

    external = [s for s in re.findall(r'<img[^>]+src="([^"]+)"', inner)
                if s.startswith(("http://", "https://"))]
    if external:
        faults.append(("warn", f"外链图片会随对方站点失效，也会暴露谁读了这篇："
                               f"{external[0][:60]}"))

    if drafted is None:
        drafted = bool(_SOURCE_META_RE.search(note))
    if drafted:
        faults += check_sourcing(note)
        faults += check_prose(name, note)
        faults += check_style(note)
    return faults


def check_pair(base: str, variants: dict[str, str], notes: dict[str, str]) -> list[tuple[str, str]]:
    """Faults across the language halves of one note.

    A pair is two independent files with nothing in the app tying them together,
    so the only thing standing between them and silent divergence is this. The
    checks are deliberately structural rather than semantic: heading count,
    formula count and length, which is what a half-finished or half-updated
    translation actually looks like.
    """
    if len(variants) < 2:
        return []
    faults: list[tuple[str, str]] = []
    texts = {lang: notes[stem] for lang, stem in variants.items()}

    filings = {lang: (m.group(1) if (m := re.search(r'classification" content="([^"]*)"', t))
                      else "") for lang, t in texts.items()}
    if len(set(filings.values())) > 1:
        shown = "；".join(f"{lang}={v or '（无）'}" for lang, v in sorted(filings.items()))
        faults.append(("error", f"两半的 classification 不一致，目录树里会各归各的：{shown}"))

    heads = {lang: len(re.findall(r"<h2\b", t)) for lang, t in texts.items()}
    if len(set(heads.values())) > 1:
        shown = "；".join(f"{lang} {n} 个" for lang, n in sorted(heads.items()))
        faults.append(("error", f"两半的 <h2> 小节数不同，说明有一半没写完或没跟上：{shown}"))

    lengths = {lang: len(text_of(t)) for lang, t in texts.items()}
    lo, hi = min(lengths.values()), max(lengths.values())
    if lo and not PAIR_LEN_RATIO[0] <= hi / lo <= PAIR_LEN_RATIO[1]:
        shown = "；".join(f"{lang} {n} 字" for lang, n in sorted(lengths.items()))
        faults.append(("error", f"两半长度相差 {hi / lo:.1f} 倍，多半有一半是残篇：{shown}"))

    math = {lang: len(re.findall(r'class="math', t)) for lang, t in texts.items()}
    mlo, mhi = min(math.values()), max(math.values())
    if mhi and mlo / mhi < PAIR_MATH_RATIO:
        shown = "；".join(f"{lang} {n} 处" for lang, n in sorted(math.items()))
        faults.append(("warn", f"两半的公式数量对不上，翻译时可能丢了公式：{shown}"))
    return faults


def load_store(store: Path = STORE) -> dict[str, str]:
    return {p.stem: p.read_text(encoding="utf-8", errors="replace")
            for p in sorted(store.glob("*.html"))}


def group_langs(notes: dict[str, str]) -> dict[str, dict[str, str]]:
    """base name -> {lang: stem} for the notes that carry a language suffix."""
    groups: dict[str, dict[str, str]] = {}
    for stem in notes:
        base, lang = split_lang_suffix(stem)
        if lang:
            groups.setdefault(base, {})[lang] = stem
    return groups


def audit(store: Path = STORE) -> list[tuple[str, str, str]]:
    """Every fault in the store, as (subject, severity, message)."""
    notes = load_store(store)
    out: list[tuple[str, str, str]] = []
    for stem, note in notes.items():
        for severity, message in check_note(f"{stem}.html", note, store):
            out.append((f"{stem}.html", severity, message))
    for base, variants in sorted(group_langs(notes).items()):
        for severity, message in check_pair(base, variants, notes):
            out.append((f"{base}-*", severity, message))
    return out


def _report(rows: list[tuple[str, str, str]]) -> int:
    errors = sum(1 for _, s, _ in rows if s == "error")
    warns = len(rows) - errors
    subject = None
    for name, severity, message in rows:
        if name != subject:
            print(f"\n{name}")
            subject = name
        print(f"  {'✗' if severity == 'error' else '·'} {message}")
    print(f"\n{errors} 个错误，{warns} 个提示。" if rows else "没有发现问题。")
    return 1 if errors else 0


if __name__ == "__main__":
    if not STORE.is_dir():
        raise SystemExit(f"笔记目录不存在：{STORE}")
    args = sys.argv[1:]
    if not args:
        raise SystemExit(_report(audit()))
    everything = load_store()
    groups = group_langs(everything)
    rows: list[tuple[str, str, str]] = []
    for arg in args:
        path = Path(arg)
        stem, note = path.stem, path.read_text(encoding="utf-8", errors="replace")
        # Anything sitting in _drafts/ was written by the harness, so it is held
        # to the sourcing rules whether or not it remembered to record anything.
        drafted = True if path.parent.name == "_drafts" else None
        rows += [(path.name, s, m) for s, m in check_note(path.name, note, STORE, drafted)]
        base, lang = split_lang_suffix(stem)
        if lang and base in groups:
            merged = dict(everything, **{stem: note})
            rows += [(f"{base}-*", s, m) for s, m in check_pair(base, groups[base], merged)]
    raise SystemExit(_report(rows))
