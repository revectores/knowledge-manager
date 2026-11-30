#!/usr/bin/env python3
"""Write the other language half of a note, without letting the pair drift.

The two halves of a note here are two independent files with nothing in the app
tying them together, which is exactly the failure research-domain-manager (8057)
designed against when it made its two languages one document. This is that
machinery, adapted: **shield → rewrite → polish blind → guard**.

- **Shield.** Formulas, code, inline SVG figures and `/notes-html/` link targets
  are swapped for `[[K7]]` tokens before the model sees them. A translator
  handed `\\(m_L = 1/\\ln M\\)` will eventually "improve" it, and a mangled
  formula or a link whose target no longer exists fails silently at render.
- **Rewrite, not translate.** 「翻译」 was the wrong instruction over there and
  it is the wrong instruction here: it produces English sentences wearing
  Chinese words. The prompt asks for 重写 and names the specific tics, which are
  the ones found by hand in this store's own 中文 notes.
- **Polish blind.** The second pass never sees the source, because a translator
  holding the original cannot get out from under its syntax.
- **Guard.** The polish is *discarded* rather than trusted if it loses or invents
  a token or moves the length; the translation it was meant to improve is kept.

A draft lands in `<store>/_drafts/` and never in the store proper. Only
top-level `*.html` is indexed, so a draft is readable in the app at its real URL
and is still not a note — accepting one is a `mv`, and that is the only step
that makes it real.

    python3 note_translate.py hnsw-en.html --to cn
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import note_check
import note_llm
from note_lang import lang_label, split_lang_suffix

DRAFTS = note_check.STORE / "_drafts"

# What a translator must not touch. Order matters: <pre> and <svg> before the
# narrower spans, so their contents are shielded whole rather than picked at.
_SHIELD_PATTERNS = (
    r"(?is)<svg\b.*?</svg>",
    r"(?is)<pre\b.*?</pre>",
    r'(?is)<span class="math (?:inline|display)">.*?</span>',
    r"(?is)<code\b.*?</code>",
    r'(?i)href="(?:/notes-html/|#)[^"]*"',
    # Ids are shielded so the two halves keep the *same* anchors: a rail entry
    # and a cross-reference in one language then point at the same section in
    # the other, and `note_check` can compare the halves structurally.
    r'(?i)\bid="[^"]*"',
)
_TOKEN_RE = re.compile(r"\[\[\s*K(\d+)\s*\]\]|【\s*K(\d+)\s*】|〔\s*K(\d+)\s*〕")
_MD_BOLD_RE = re.compile(r"\*\*(?!\s)([^*\n]{1,160}?)(?<!\s)\*\*")
_BODY_RE = re.compile(r"(?is)(<body[^>]*>)(.*)(</body>)")

# How far a polished fragment may move before it is assumed to have lost
# something. Same band research-domain-manager settled on.
POLISH_LEN_BAND = (0.7, 1.3)


def shield(body: str) -> tuple[str, dict[str, str]]:
    """Replace everything untranslatable with `[[K<n>]]`, keeping a map back."""
    mapping: dict[str, str] = {}

    def take(match: re.Match) -> str:
        key = str(len(mapping) + 1)
        mapping[key] = match.group(0)
        return f"[[K{key}]]"

    for pattern in _SHIELD_PATTERNS:
        body = re.sub(pattern, take, body)
    return body, mapping


def restore(text: str, mapping: dict[str, str]) -> str:
    # A model writing Chinese often converts brackets to their full-width
    # cousins; accept those rather than losing the formula behind them.
    return _TOKEN_RE.sub(
        lambda m: mapping.get(m.group(1) or m.group(2) or m.group(3), ""), text)


def demarkdown(fragment: str) -> str:
    """Emphasis the model wrote as Markdown. The prompt forbids it; the prompt is
    not enough, and `**…**` reaches the page as literal asterisks."""
    return _MD_BOLD_RE.sub(lambda m: f"<strong>{m.group(1)}</strong>", fragment or "")


_REWRITE_PROMPT = {
    "cn": (
        "你在写一篇技术笔记的中文版，读者是已经熟悉这个领域的人。给你的是英文片段。\n"
        "你的任务不是逐句对译，而是用中文把同样的内容重新写一遍：论断不增不减，"
        "结构不动，但句子怎么断、语序怎么排、逻辑怎么连，都按中文技术写作的习惯来。\n"
        "硬性要求：\n"
        "（1）保留全部 HTML 标签与结构，只改写标签之间的文字。不要输出 Markdown——"
        "强调用 <strong>，不要写 ** **。不要加代码围栏。\n"
        "（2）形如 [[K7]] 的记号是占位符，里面是公式、代码、插图或链接。必须原样留在"
        "它原来所在的那句话里，一个不能多、一个不能少，不得翻译、合并或调换顺序。\n"
        "（3）英文与中文各有各的位置：\n"
        "    · 保留英文的是专有名词、系统名、算法名、数据结构名, 以及 recall、QPS、"
        "latency、throughput 这类度量（HNSW、IVF、DiskANN、skip list、beam width）。\n"
        "    · 用中文的是本来就有通行译法的普通技术词：邻近图、剪枝、连通性、遍历、"
        "量化、分区、索引、维数、插入、删除。不要因为原文是英文就留成 pruning、"
        "traversal、dimension——那不是术语保留，是中英夹杂。\n"
        "    · 中文与英文/数字之间留一个半角空格。\n"
        "（4）写成自然的中文技术散文：\n"
        "    · 英文长句该断就断，一句话说清一件事；\n"
        "    · 不要堆「……的……的」长定语，把修饰成分拆成分句；\n"
        "    · 不要让谓语离主语太远——「后者，在某某维度上测量，基本不是」这种把状语"
        "塞在主谓之间的写法，是英文语序照搬；\n"
        "    · 避免直译腔：「做同样的事」「对 X 做类似的事」「……的做法」「值得注意的是」"
        "「这使得」「在……的情况下」，以及英文冠词留下的「一个」「一种」；\n"
        "    · 多用主动语态，不要连用「被」字句。\n"
        "（5）标点跟着这个笔记库的习惯：用半角逗号句号加一个空格，不要全角标点。\n"
        "（6）只输出改写后的 HTML 片段本身，不要任何说明。"),
    "en": (
        "You are writing the English half of a technical note for a reader who already "
        "knows the field. You are given a Chinese fragment. Do not translate it clause by "
        "clause — write the same content again in English: no claim added or dropped, no "
        "structure changed, but the sentences built the way they would be built in English.\n"
        "Hard requirements: (1) keep every HTML tag and the structure, rewrite only the text "
        "between tags, and emit no Markdown — use <strong>, never ** **, and no code fences; "
        "(2) markers of the form [[K7]] stand for formulas, code, figures and links — "
        "reproduce each exactly once, in the sentence it came from, never translated, merged "
        "or reordered; (3) keep system names, algorithm names and metric names as they are; "
        "(4) prefer short declarative sentences and the active voice, and keep a verb near "
        "its subject; (5) output the rewritten HTML fragment only, no commentary."),
}

_POLISH_PROMPT = {
    "cn": (
        "你是中文技术编辑，面前是一段中文技术笔记。**没有原文，也不需要原文**——"
        "你要判断的只有一件事：这段中文读起来像不像中文母语者写的。\n"
        "只改写法，不动内容。论断、数字、术语、HTML 结构，一个都不许变；"
        "你唯一能做的是把同样的意思用更像中文的说法重写。\n"
        "重点收拾：长定语（一句里两个以上「……的」就该拆）、长句、"
        "翻译腔的连接词（「值得注意的是」「这使得」「在……的情况下」「作为回应」）、"
        "连用的「被」字句、可以省略的「它」「它们」，以及主谓被状语隔开的句子。\n"
        "硬性要求：形如 [[K7]] 的记号必须原样保留在原来那句话里，一个不能多、一个不能少；"
        "保留全部 HTML 标签；系统名与 recall、QPS 这类度量保持英文；"
        "只输出 HTML 片段本身，不要代码围栏，不要任何说明。"),
    "en": (
        "You are an English technical editor. You are given a fragment of a technical note. "
        "You do not have the original and do not need it — judge only whether this reads as "
        "English written by someone who knows the subject. Change the wording, never the "
        "content: no claim, number, term or HTML tag may change. Fix long noun stacks, "
        "sentences whose verb is far from its subject, and translationese connectives. "
        "Markers of the form [[K7]] must survive exactly, each once, in the sentence they are "
        "in. Output the HTML fragment only, no commentary."),
}


def _tokens(text: str) -> list[str]:
    return sorted(m.group(0) for m in re.finditer(r"\[\[K\d+\]\]", text))


def _ask(prompt: str, fragment: str) -> str:
    reply, _ = note_llm.chat([{"role": "system", "content": prompt},
                              {"role": "user", "content": fragment}], temperature=0.1)
    return demarkdown(re.sub(r"^```[a-z]*\n|\n```$", "", reply.strip()))


def polish(fragment: str, lang: str) -> str:
    """Read the rewrite back with the source out of sight, and throw the result
    away unless it is provably the same content."""
    prompt = _POLISH_PROMPT.get(lang)
    if not prompt:
        return fragment
    try:
        polished = _ask(prompt, fragment)
    except (RuntimeError, OSError) as error:      # a failed polish must not lose the rewrite
        print(f"  · 润色失败，保留改写稿：{error}")
        return fragment
    if _tokens(polished) != _tokens(fragment):
        print("  · 润色动了占位符，丢弃，保留改写稿。")
        return fragment
    before, after = len(note_check.text_of(fragment)), len(note_check.text_of(polished))
    if not after or not POLISH_LEN_BAND[0] <= after / max(before, 1) <= POLISH_LEN_BAND[1]:
        print(f"  · 润色后长度 {before} → {after}，变化过大，丢弃，保留改写稿。")
        return fragment
    return polished


def chunks(body: str) -> list[str]:
    """Split a body at its top-level <h2> boundaries.

    Section by section rather than in one call, for two reasons: a long note
    does not fit comfortably in one turn, and translating a section at a time is
    what keeps the heading count of the two halves equal — which is the pair
    invariant `note_check` enforces.
    """
    parts = re.split(r"(?i)(?=<h2\b)", body)
    return [p for p in parts if p.strip()]


def translate_note(source: Path, target_lang: str) -> tuple[Path, list[str]]:
    """Write the `target_lang` half of `source` into _drafts/. Returns (path, faults)."""
    note = source.read_text(encoding="utf-8")
    match = _BODY_RE.search(note)
    if not match:
        raise SystemExit(f"{source.name} 里没有 <body>。")
    open_tag, body, close_tag = match.groups()

    pieces = chunks(body)
    print(f"{source.name} → {lang_label(target_lang)}，{len(pieces)} 段，"
          f"用 {note_llm.LABEL}")
    out = []
    for index, piece in enumerate(pieces, 1):
        shielded, mapping = shield(piece)
        if not note_check.text_of(shielded).strip():
            out.append(piece)                      # nothing but markup and formulas
            continue
        print(f"  [{index}/{len(pieces)}] {len(note_check.text_of(piece))} 字…")
        rewritten = _ask(_REWRITE_PROMPT[target_lang], shielded)
        if _tokens(rewritten) != _tokens(shielded):
            raise SystemExit(
                f"第 {index} 段改写后占位符对不上（{len(_tokens(shielded))} → "
                f"{len(_tokens(rewritten))}），公式或链接会丢，已中止。")
        out.append(restore(polish(rewritten, target_lang), mapping))

    base, _ = split_lang_suffix(source.stem)
    # The head is carried over verbatim, which is what makes the pair share a
    # classification, a stylesheet and a MathJax setup by construction rather
    # than by the model remembering to reproduce them.
    drafted = note[:match.start()] + open_tag + "".join(out) + close_tag + note[match.end():]
    DRAFTS.mkdir(parents=True, exist_ok=True)
    out_path = DRAFTS / f"{base}-{target_lang}.html"
    out_path.write_text(drafted, encoding="utf-8")

    everything = note_check.load_store()
    everything[out_path.stem] = drafted
    faults = [m for _, m in note_check.check_note(out_path.name, drafted, note_check.STORE)]
    variants = dict(note_check.group_langs(everything).get(base, {}), **{target_lang: out_path.stem})
    faults += [m for _, m in note_check.check_pair(base, variants, everything)]
    return out_path, faults


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="写出一篇笔记的另一个语言版本")
    parser.add_argument("note", help="源笔记文件名，例如 hnsw-en.html")
    parser.add_argument("--to", required=True, help="目标语言代码，例如 cn")
    options = parser.parse_args()

    source = Path(options.note)
    if not source.is_file():
        source = note_check.STORE / options.note
    if not source.is_file():
        raise SystemExit(f"找不到 {options.note}")
    base, source_lang = split_lang_suffix(source.stem)
    if source_lang == options.to:
        raise SystemExit(f"{source.name} 本来就是 {lang_label(options.to)} 版。")

    path, faults = translate_note(source, options.to)
    print(f"\n写入 {path}")
    if faults:
        print("校验没过，采用前请先处理：")
        for fault in faults:
            print(f"  ✗ {fault}")
    else:
        print("校验通过。")
    print(f"\n读一遍：http://127.0.0.1:8024/notes-html/_drafts/{path.name}")
    print(f"满意后收进笔记库：mv '{path}' '{note_check.STORE / path.name}'")
    if not source_lang:
        # An unsuffixed file beside a suffixed one is two notes, not a pair —
        # the trap three notes in this store fell into before August 2026.
        print(f"\n注意：{source.name} 没有语言后缀，两个文件不会配成一篇。"
              f"源文件也要改名，否则目录里会出现两条：\n"
              f"  mv '{source}' '{source.with_name(base)}-<源语言>.html'")
