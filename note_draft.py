#!/usr/bin/env python3
"""Draft a note from material you hand it, and hold the draft to the same floor.

The loop is paper-notes' (8035), and it is deliberately driven **here** rather
than inside the model:

    draft → clean → note_check → hand the named faults back → redraft   (×3)

Two reasons, both learned over there. A model asked to grade its own output
grades it generously, so the judge has to be the same `note_check` a note
already in the store is judged by. And the faults are handed over *verbatim and
specific* — "小节 X 下面没有正文" — because a draft told only that it failed
rewrites the parts that were fine.

Where it departs from paper-notes is what the agent is allowed to do. Over there
the drafter may fetch only from an allow-list of preprint hosts, because a paper
lives at known addresses. A topic note's sources are wherever they are, so **the
research loop here is free**: the agent searches and fetches as it likes, and the
harness does not curate its reading.

The control is at the other end instead, and it is the rule this app now runs on:
**a note records every source that went into it, and cites each one in the text.**
Provenance is *observed*, not asked for — `note_llm.agent` reads the CLI's own
tool events, so a page the agent opened is on the record whether or not the model
mentions it, and `note_check.check_sourcing` refuses a reference to a URL that
was never opened. That last check is the one a prompt cannot replace: a model
will produce a plausible citation for a page it never read, and comparing the
reference list against the observed fetches is what catches it.

Nothing is published. A draft lands in `<store>/_drafts/`, which the index does
not read, and becomes a note only when you move it up by hand.

    python3 note_draft.py --title "Product Quantization" \\
        --classification engineering/computer-science/database/vector-database/anns \\
        --lang en --source pq-paper.txt --source https://…  --source note:ivf-index.html
"""

from __future__ import annotations

import html as htmllib
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

import note_check
import note_llm
import note_normalize
import note_versions
from note_lang import lang_label

DRAFTS = note_check.STORE / "_drafts"
ROUNDS = 3
SOURCE_CHARS = 120_000        # ~30k tokens, the same ceiling paper-notes uses
MIN_SOURCE_CHARS = 400        # below this there is nothing to write from

# The head every note in this store carries. Reproduced rather than asked for:
# `note_check` requires the stylesheet, the charset and MathJax-where-math-is-used,
# and there is no reason to spend revise rounds on boilerplate a template gets
# right every time.
_HEAD = """<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" lang="" xml:lang="">
<head>
  <meta name="classification" content="{classification}" />
{sources}  <meta charset="utf-8" />
  <meta name="generator" content="pandoc" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, user-scalable=yes" />
  <title>{title}</title>
  <style>
    code{{white-space: pre-wrap;}}
    span.smallcaps{{font-variant: small-caps;}}
    div.columns{{display: flex; gap: min(4vw, 1.5em);}}
    div.column{{flex: auto; overflow-x: auto;}}
    div.hanging-indent{{margin-left: 1.5em; text-indent: -1.5em;}}
    ul.task-list[class]{{list-style: none;}}
  </style>
  <link rel="stylesheet" href="/assets/style.css" />
  <script>
  window.MathJax = {{
    loader: {{ load: ['[tex]/mhchem'] }},
    tex: {{ packages: {{ '[+]': ['mhchem'] }} }}
  }};
  </script>
  <script
  src="https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-chtml-full.js"
  type="text/javascript"></script>
</head>
<body>
"""
_TAIL = "\n</body>\n</html>\n"

_SOURCING = {
    "en": """\
Research this yourself. Search and fetch whatever you need — the tools are open and
nothing curates your reading. What is required is that the reading is on the record:

- **Cite claims, not sentences.** A citation belongs on something a reader could go
  and check: a number, a benchmark result, an attribution ("the authors report…"), a
  contested point, a definition taken from a specific paper. It does not belong on
  every sentence. The notes in this base sit below one citation per 1000 characters
  and are checked against that; a draft that anchors every clause is rejected.
- **The sentences that carry the argument have no citation, and must still be
  written.** "This is why the next section matters", "the two disagree about…",
  "which leaves one question open" — these come from your understanding of the
  material, not from any one page in it. A note whose every sentence is sourced is
  a pile of facts, not an explanation.
- **Never cite a page you did not open.** Every fetch is recorded from the tool log
  and the reference list is checked against it, so a plausible-looking citation to a
  page you did not read is caught, not missed.
- References at the end, as
  `<div class="references"><p id="ref1">[1] <a href="URL">Title</a></p>…</div>`;
  the citation in the sentence it supports, as `<sup><a href="#ref1">[1]</a></sup>`.
  A reference nothing cites did not contribute — cite it or drop it.
- Where your sources disagree, say so and cite both. Where you could not establish
  something, write that the sources do not settle it rather than filling the gap.""",
    "cn": """\
材料自己去找。检索和抓取都不受限制，没有人替你挑读什么。要求只有一条：读了什么
必须留下记录。

- **引用落在论断上，不是落在句子上。** 引用应该挂在读者能去核对的东西上：一个数字、
  一个实验结果、一处归属（「作者称……」）、一个有争议的说法、一个取自某篇论文的定义。
  它不该挂在每一句话后面。这个库里的笔记引用密度都低于每千字一处，而且会被检查；
  每个分句后面都挂引用的稿子会被打回。
- **承担论证的那些句子没有引用，而且必须写出来。** 「这就是下一节要处理的问题」
  「这两条路线在这里分歧」「于是剩下一个没有解决的问题」——这些出自你对材料的理解，
  而不是材料里的某一页。每句话都有出处的笔记是一堆事实，不是一篇讲清楚了的笔记。
- **不要引用你没有真正打开过的页面。** 你的每一次抓取都会从工具日志里记录下来，
  参考文献列表会和它对照，凭空写出来的引用会被查出来。
- 参考文献放在文末，写成
  `<div class="references"><p id="ref1">[1] <a href="URL">标题</a></p>…</div>`；
  引用放在它支撑的那句话后面，写成 `<sup><a href="#ref1">[1]</a></sup>`。
  没有被正文引用的参考文献视为没有贡献——要么引用它，要么删掉。
- 来源之间有分歧就写出来，两边都引。查不实的事情就写明来源没有定论，不要替它补。""",
}

_BRIEF = {
    "en": """\
You are writing one page for someone's personal knowledge base. It is a topic note,
not a summary of a document and not a conversation: it explains a thing to a reader
who will come back to it in a year.

{sourcing}

Structure: `<h1 id="{slug}">{title}</h1>`, then numbered `<h2 id="…">1 Title</h2>`
sections, `<h3>` where a section needs splitting. Every heading needs an id, and the
ids must be unique within the page.

Voice: explain the mechanism, not the vocabulary. Where a general statement and a
concrete one say the same thing, give the concrete one — the number, the name, the
condition. Say plainly where a thing fails or is disputed. No filler openings ("In
recent years", "This note will"), no addressing the reader.

The note should be organised so a reader can follow it, which the structure alone
will not do:

- Open with what the thing is and what question the note answers, before any
  section.
- A section states what it covers and, where there is one, its relation to the
  previous section. Logical organisation is the goal; literary cohesion is not.
  Do not invent a transition to make the note feel like one story.
- A paragraph may simply state a definition, a measurement, an implementation
  detail, a limitation or an unresolved discrepancy. It does not need a closing
  line.

**Register: a reference someone rereads in three years, not an essay.** The note
describes mechanisms, evidence, assumptions and trade-offs; it does not tell the
reader what is important, surprising or worth remembering.

- No authorial announcements — "the key point is", "what matters here", "this is
  the real reason", "worth remembering", "the interesting part is". State the
  evidence and let the conclusion follow.
- No first person and no personal ranking: not "I would always use OPQ", but "OPQ
  helps when the coordinate partition is poorly aligned with the data".
- No reader-directed commentary — "notice that", "keep in mind", "we will see
  later", "if you take away one thing".
- **A trade-off is not a battle.** Not "PQ loses here", "ScaNN attacks this",
  "three things die", "hits a wall", "collapses" — write "becomes infeasible
  because…", "ScaNN optimises a different objective", "this constraint motivates
  later work". Only describe a comparison as a conflict if a source does.
- Technical verbs over vivid ones: *becomes infeasible*, not *dies*; *stores the
  table in SIMD registers*, not *stuffs it in*; *relaxes the constraint*, not
  *breaks* it.
- Do not close paragraphs with aphorisms. A high density of memorable one-liners
  reads as a blog post, not a reference.
- **Match the strength of a claim to its evidence**, and say which kind it is: a
  cited measurement, something the source concludes, common engineering practice,
  or your own inference from the above. Where sources disagree or use different
  configurations, say so and say that the evidence does not settle it — do not
  smooth it into one clean statement.
- Prefer observation → mechanism → implication over claim → evidence →
  restatement.

Markup: HTML only, no Markdown and no code fences. Formulas as MathJax
`<span class="math inline">\\(x\\)</span>` and `<span class="math display">\\[x\\]</span>`.
Code and identifiers in `<code>`. Comparisons in `<table>`. Links to other notes in
this base as `<a href="/notes-html/NAME.html">`, using only names given to you below.
Output the contents of `<body>` only — no `<html>`, `<head>` or `<body>` tags.""",
    "cn": """\
你在为一个人的个人知识库写一页笔记。这是一篇主题笔记，不是某份文档的摘要，
也不是对话记录：它要把一件事讲清楚，讲给一年后再回来看的人。

{sourcing}

结构：先 `<h1 id="{slug}">{title}</h1>`，然后是编号的 `<h2 id="…">1 标题</h2>`
小节，需要细分时用 `<h3>`。每个标题都要有 id，且页内不重复。

写法：讲机制，不要讲名词。同一件事既能笼统地说也能具体地说时，给具体的那个——
数字、名字、条件。方法在哪里输了、哪里还有争议，直说。不要「近年来」「本文将」
这类开头，不要对读者说话。

整篇要能顺着读下来，光靠分节做不到这一点：

- 开头先说清楚这是什么、这篇笔记要回答什么问题，放在第一节之前。
- 每一节交代清楚它讲什么；跟上一节确实有关系的，就把关系说出来。目标是条理清楚，
  不是把整篇写成一个故事——不要为了「连贯」硬造过渡句。
- 一段话可以只是一个定义、一组实测数据、一个实现细节、一条限制或者一处没有解决的
  分歧，不需要每段都有一句收尾。

**语气：这是三年后还要翻回来查的参考资料，不是一篇文章。** 笔记描述机制、证据、
前提和取舍；不要告诉读者什么重要、什么出人意料、什么值得记住。

- 不要作者式的宣告——「关键在于」「真正的原因是」「值得记住的是」「有意思的是」
  「最重要的是」。把证据摆出来，结论自己会出来。
- 不用第一人称，不做个人排序：不写「我会一律先用 OPQ」，写「当坐标划分与数据
  分布不匹配时 OPQ 有帮助」。
- 不要对读者说话——「注意」「记住这句话」「后面会看到」「如果只记一件事」。
- **取舍不是战斗。** 不写「PQ 在这里输了」「ScaNN 攻击的正是它」「同时死掉三件事」
  「撞上一堵墙」「这里就崩了」；写「在……条件下代价变得不可接受」「ScaNN 优化的是
  另一个目标」「这条限制促成了后来的工作」。只有材料本身把两者摆成对立时才那样写。
- 用技术动词，不用生动动词：「变得不可行」而不是「死掉」；「把查找表放进 SIMD
  寄存器」而不是「塞进去」；「放松了这个约束」而不是「打破」。
- 不要每段都用一句金句收尾。警句密度一高，读起来就是博客而不是参考资料。
- **论断的强度要和证据的强度相称**，并且说清楚它是哪一类：某篇实验测出来的、
  某份材料自己下的结论、工程上通行的做法，还是你从上面推出来的。材料之间用的配置
  不同或者结论打架，就直说不可比、证据不足以判断，不要为了写得干净把它抹平。
- 先给观察，再给机制，再给影响；不要先抛论断、再补证据、最后再用一句话重述一遍。

标点：中文正文用半角逗号句号，后面加一个空格（「向量被分配到最近质心, 因此……」），
不要用全角的「，。」。这个库里所有中文笔记都是这样写的。

标记：只用 HTML，不要 Markdown，不要代码围栏。公式用 MathJax
`<span class="math inline">\\(x\\)</span>` 和 `<span class="math display">\\[x\\]</span>`。
代码和标识符用 `<code>`。对比用 `<table>`。链接到本库其他笔记写成
`<a href="/notes-html/NAME.html">`，只能用下面给出的文件名。
只输出 `<body>` 里面的内容——不要 `<html>`、`<head>`、`<body>` 标签。""",
}


_OPENING = {
    "en": {"topic": "Topic to write: ", "filed": "Filed under: ",
           "seed": "starting material: ",
           "not_a_boundary": "These are a starting point, not a boundary — go and find "
                             "whatever else you need.",
           "no_seed": "You have been given no starting material. Go and research it.",
           "linkable": "Notes in this base you may link to (only these):",
           "fix": "The last draft did not pass the check. Fix each of these and output the "
                  "whole body again, not a patch. Go back and research more if you need "
                  "another source:"},
    "cn": {"topic": "要写的主题：", "filed": "归类：", "seed": "起点材料：",
           "not_a_boundary": "这些只是起点，不是边界：还需要什么就自己去查。",
           "no_seed": "没有给你起点材料，自己去查。",
           "linkable": "可以链接到的本库笔记文件名（只能用这些）：",
           "fix": "上一稿没有通过校验。请逐条修好下面的问题，然后重新输出完整的正文，"
                  "不要只给补丁。需要补充来源就再去查："},
}


_FILING = {
    "en": ("You must also choose where this note is filed. Reuse an existing branch where "
           "one fits — a near-miss of a branch already in use is worse than a new one — and "
           "only add a leaf under an existing parent when nothing fits. Answer with the path "
           "on a line of its own before the body, exactly as `CLASSIFICATION: a/b/c`, and "
           "nothing else on that line.\n\nThe branches already in use:\n{paths}"),
    "cn": ("你还要决定这篇笔记归在哪里。能用已有的分支就用已有的——归到一个和现有分支只差一点的"
           "路径上，比新开一个更糟——实在没有合适的，才在已有的父节点下加一个叶子。把路径单独写成"
           "一行放在正文之前，格式就是 `CLASSIFICATION: a/b/c`，那一行不要写别的。\n\n"
           "已经在用的分支：\n{paths}"),
}
_CLASSIFICATION_RE = re.compile(r"(?im)^\s*CLASSIFICATION\s*[:：]\s*([^\n<]+)$")


def existing_classifications() -> list[str]:
    """Every branch the store already uses, deepest paths included."""
    paths: set[str] = set()
    for path in note_check.STORE.glob("*.html"):
        match = re.search(r'classification" content="([^"]*)"',
                          path.read_text(encoding="utf-8", errors="replace"))
        if match and match.group(1).strip():
            parts = [p for p in match.group(1).split("/") if p]
            for depth in range(1, len(parts) + 1):
                paths.add("/".join(parts[:depth]))
    return sorted(paths)


MAX_DEPTH = 6                      # the deepest branch the store uses today


def new_branch(path: str, existing: set[str] | None = None) -> str:
    """The part of a filing that no note uses yet, or "" if it is all familiar.

    A new branch is allowed — the alternative is refusing to file a note about
    something genuinely new — but it is a decision, and this is what makes it
    visible instead of silent.
    """
    if not path:
        return ""
    known = existing if existing is not None else set(existing_classifications())
    parts = path.split("/")
    for depth in range(len(parts), 0, -1):
        if "/".join(parts[:depth]) in known:
            return "" if depth == len(parts) else "/".join(parts[:depth + 1])
    return parts[0]


def _take_classification(reply: str) -> tuple[str, str, list[str]]:
    """Split a proposed filing off the front of a reply.

    Returns (path, reply, notes). `notes` records anything that had to be done
    to the path — a depth cap used to truncate silently, which could file a note
    under a parent the model never chose.
    """
    match = _CLASSIFICATION_RE.search(reply)
    if not match:
        return "", reply, []
    raw = match.group(1).strip().strip("/").strip("`")
    parts = [re.sub(r"[^\w \-.]", "", p).strip().replace(" ", "-").lower()
             for p in raw.split("/")]
    parts = [p for p in parts if p]
    notes: list[str] = []
    if len(parts) > MAX_DEPTH:
        notes.append(f"路径有 {len(parts)} 层，截到 {MAX_DEPTH} 层："
                     f"{'/'.join(parts)} → {'/'.join(parts[:MAX_DEPTH])}")
        parts = parts[:MAX_DEPTH]
    return "/".join(parts), reply[:match.start()] + reply[match.end():], notes


class NoMaterial(Exception):
    """There is nothing to write from, so nothing may be written."""


def _fetch(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "knowledge-manager/1.0"})
    with urllib.request.urlopen(request, timeout=60) as response:
        raw = response.read(4_000_000)
    text = raw.decode("utf-8", "replace")
    if "<html" in text[:2000].lower() or "<body" in text.lower():
        text = re.sub(r"(?is)<(script|style|nav|header|footer)\b.*?</\1>", " ", text)
        text = htmllib.unescape(re.sub(r"(?s)<[^>]+>", " ", text))
    return re.sub(r"[ \t]*\n\s*\n\s*", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


def gather(sources: list[str]) -> list[tuple[str, str]]:
    """Read every source into (label, text). The harness fetches, not the model.

    That split is the whole point: what the note was written from is a list of
    things this program read, in this repo, rather than wherever an agent
    wandered. It is also what makes the refusal below mean something.
    """
    out: list[tuple[str, str]] = []
    for source in sources:
        if source.startswith("note:"):
            path = note_check.STORE / source[len("note:"):]
            if not path.is_file():
                raise NoMaterial(f"找不到笔记 {path.name}")
            out.append((f"已有笔记 {path.name}", note_check.text_of(path.read_text("utf-8"))))
        elif source.startswith(("http://", "https://")):
            try:
                out.append((source, _fetch(source)))
            except (urllib.error.URLError, TimeoutError, OSError) as error:
                raise NoMaterial(f"取不到 {source}：{error}")
        else:
            path = Path(source)
            if not path.is_file():
                raise NoMaterial(f"找不到文件 {source}")
            body = path.read_text(encoding="utf-8", errors="replace")
            out.append((path.name, note_check.text_of(body) if "<body" in body else body))
    total = sum(len(text) for _, text in out)
    if total < MIN_SOURCE_CHARS:
        raise NoMaterial(
            f"材料只有 {total} 字，写不出一篇笔记。没有材料的话，写出来的是流畅的猜测——"
            "隔壁 paper-notes 用 258 篇笔记验证过这件事。")
    return out


def clean(reply: str) -> str:
    """Strip what the model wraps around the answer, and fix what code can fix."""
    body = re.sub(r"(?s)^\s*```(?:html)?\s*|\s*```\s*$", "", reply.strip())
    body = re.sub(r"(?is)^.*?<body[^>]*>|</body>.*$", "", body)
    body = re.sub(r"(?is)^\s*<!DOCTYPE[^>]*>\s*", "", body)
    # A `<` the model left unescaped — `\(n<d\)` is the usual one — would parse as
    # a tag and swallow the rest of the sentence.
    body = re.sub(r"<(?!/?(?:" + "|".join(sorted(note_check.TAGS)) + r")[\s/>])", "&lt;", body)
    # Punctuation is a substitution, so it is done here rather than asked for:
    # a revise round spent turning ，。 into , . is a round not spent on the note.
    return note_normalize.normalize(body)


def _source_metas(seeds: list[tuple[str, str]], observed: list[dict]) -> str:
    """The `drafted-from` block, built from what was handed over plus what the
    agent went and opened. Deduplicated, order preserved, tool names kept for
    calls that name no target (a search is a source of leads, not of facts)."""
    entries: list[str] = [f"seed:{label}" for label, _ in seeds]
    for call in observed:
        target, tool = call.get("target") or "", call.get("tool") or "?"
        entries.append(f"{tool.lower()}:{target}" if target else f"{tool.lower()}:")
    seen, lines = set(), []
    for entry in entries:
        if entry in seen:
            continue
        seen.add(entry)
        lines.append(f'  <meta name="drafted-from" content="{htmllib.escape(entry)}" />\n')
    return "".join(lines)


def draft(title: str, classification: str, lang: str, sources: list[str],
          brief_extra: str = "") -> tuple[Path, list[str]]:
    """Draft one note. Returns (path written, faults that survived the rounds).

    `sources` are seeds, not a boundary — the agent researches freely from
    there. What is recorded is the union of the seeds and every source the CLI
    reports it opening, across all rounds.
    """
    material = gather(sources) if sources else []
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60] or "note"
    # Every note in the store, not the first 400: an alphabetical cap silently
    # made everything from `rocksdb-…` onward unlinkable, which is every
    # Chinese-titled note there is.
    linkable = sorted(p.name for p in note_check.STORE.glob("*.html"))

    brief = _BRIEF[lang].format(slug=slug, title=htmllib.escape(title),
                                sourcing=_SOURCING[lang])
    # No filing given: the agent picks one. It has just read the material, and
    # the alternative — landing the note at the root of the tree — is the one
    # place in this store where nothing has ever been filed.
    choosing = not classification.strip()
    if choosing:
        brief += "\n\n" + _FILING[lang].format(
            paths="\n".join(existing_classifications()))
    if brief_extra:
        brief += "\n\n" + brief_extra
    # The opening turn has to be in the note's language too. It was Chinese for
    # every language once, and the first free-research draft came back in 中文
    # with an English brief sitting above it: the turn the model is answering
    # sets the language, whatever the system prompt says.
    words = _OPENING[lang]
    opening = f"{words['topic']}{title}\n"
    if not choosing:
        opening += f"{words['filed']}{classification}\n"
    if material:
        opening += "\n" + "\n\n".join(
            f"── {words['seed']}{label} ──\n{text[:SOURCE_CHARS // len(material)]}"
            for label, text in material)
        opening += "\n\n" + words["not_a_boundary"]
    else:
        opening += "\n" + words["no_seed"]
    opening += "\n\n" + words["linkable"] + "\n" + ", ".join(linkable)

    DRAFTS.mkdir(parents=True, exist_ok=True)
    path = DRAFTS / f"{slug}-{lang}.html"
    print(f"「{title}」→ {lang_label(lang)}，起点材料 {len(material)} 份，"
          f"自由检索，用 {note_llm.LABEL}")

    session, note, faults, observed = "", "", [], []
    for attempt in range(1, ROUNDS + 1):
        if attempt == 1:
            messages = [{"role": "system", "content": brief},
                        {"role": "user", "content": opening}]
        else:
            fix = words["fix"] + "\n- " + "\n- ".join(faults)
            messages = [{"role": "user", "content": fix}] if session else [
                {"role": "system", "content": brief},
                {"role": "user", "content": f"{opening}\n\n{fix}"}]
        print(f"  第 {attempt} 稿…")
        reply, session, used = note_llm.agent(messages, resume=session)
        observed += used
        fetched = [c for c in used if c.get("tool") == "WebFetch"]
        print(f"    {len(used)} 次工具调用，其中 {len(fetched)} 次抓取")
        if reply.strip().startswith("NO-SOURCE"):
            raise NoMaterial(reply.strip()[:400])
        if choosing:
            proposed, reply, notes = _take_classification(reply)
            for line in notes:
                print(f"    {line}")
            if proposed:
                classification = proposed
                fresh = new_branch(classification)
                where = ("（已有分支）" if not fresh else
                         "（新叶子）" if fresh == classification else
                         f"（新开分支 {fresh}）")
                print(f"    归类：{classification}{where}")
        note = _HEAD.format(classification=htmllib.escape(classification),
                            title=htmllib.escape(title),
                            sources=_source_metas(material, observed)) + clean(reply) + _TAIL
        faults = [m for severity, m in
                  note_check.check_note(path.name, note, note_check.STORE, drafted=True)
                  if severity == "error"]
        if not faults:
            note_versions.archive(path, "replaced by a new draft")
            path.write_text(note, encoding="utf-8")
            return path, []
        print(f"    校验没过：{'；'.join(faults)}")

    # An expensive draft that misses the floor is still worth keeping — but it is
    # handed over with its defects named, never passed off as finished.
    note_versions.archive(path, "replaced by a new draft")
    path.write_text(note, encoding="utf-8")
    return path, faults


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="根据你给的材料起草一篇笔记")
    parser.add_argument("--title", required=True)
    parser.add_argument("--classification", required=True, help="例如 engineering/computer-science/…")
    parser.add_argument("--lang", default="en", help="en 或 cn，默认 en")
    parser.add_argument("--source", action="append", default=[], metavar="材料",
                        help="起点材料：文件路径、http(s) 链接，或 note:<文件名>。"
                             "可以给多个，也可以一个都不给——agent 会自己去查")
    parser.add_argument("--note", default="", help="额外交代给模型的话")
    options = parser.parse_args()

    try:
        path, faults = draft(options.title, options.classification, options.lang,
                             options.source, options.note)
    except NoMaterial as error:
        raise SystemExit(f"没有写：{error}")

    print(f"\n写入 {path}")
    if faults:
        print(f"跑满 {ROUNDS} 稿仍未通过校验，采用前请先处理：")
        for fault in faults:
            print(f"  ✗ {fault}")
    else:
        print("校验通过。")
    print(f"\n读一遍：http://127.0.0.1:8024/notes-html/_drafts/{path.name}")
    print(f"满意后收进笔记库：mv '{path}' '{note_check.STORE / path.name}'")
    print(f"另一半：python3 note_translate.py _drafts/{path.name} "
          f"--to {'cn' if options.lang == 'en' else 'en'}")
