#!/usr/bin/env python3
"""Convert full-width punctuation to the store's half-width convention.

Every hand-written 中文 note here uses `, ` and `. ` rather than `，` and `。`.
A drafting model does not, reliably, and it is not worth a revise round to make
it: this is a substitution, so `note_draft` runs it over every draft before the
gate ever sees one, and the check that used to fail a draft for it is gone.

What it must not touch is anything that is not prose:

  - the inside of a tag, where a full-width character could be part of an
    attribute value;
  - `<pre>`, `<code>`, `<script>`, `<style>` and `<svg>`, where the punctuation
    is content;
  - `\\(…\\)` and `\\[…\\]`, where it is TeX.

    python3 note_normalize.py hnsw-cn.html          # print the converted note
    python3 note_normalize.py --write <files…>      # convert in place
    python3 note_normalize.py --all --write         # the whole store
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from note_check import STORE

# Full-width to half-width. Split by how they space: a mark takes a space after
# it, an opening bracket takes one before, a closing one after.
MARKS = {"，": ",", "。": ".", "；": ";", "：": ":", "！": "!", "？": "?", "、": ","}
OPENERS = {"（": "("}
CLOSERS = {"）": ")"}
PAIRS = {**MARKS, **OPENERS, **CLOSERS}
# One pattern, because an inline flag group is only legal at the start of a
# regex and these three have to be alternated.
VERBATIM = re.compile(
    r"(?is)"
    r"<(pre|code|script|style|svg)\b.*?</\1>"      # content, not prose
    r"|\\\(.*?\\\)|\\\[.*?\\\]"                  # TeX
    r"|<[^>]*>")                                   # any tag, attributes included


def _convert(text: str) -> str:
    """Replace full-width marks and nothing else.

    An earlier version tidied whitespace globally — collapsing runs of spaces,
    stripping a space before punctuation — and run over the store it reindented
    the `<head>` of all 501 notes, which had nothing to do with punctuation. A
    converter that rewrites files it has no business rewriting is worse than the
    inconsistency it fixes, so every rule here is anchored to a character it is
    actually converting: a file with no full-width marks comes back byte for
    byte identical, and `--write` then has nothing to write.
    """
    if not any(mark in text for mark in PAIRS):
        return text
    out: list[str] = []
    for index, char in enumerate(text):
        following = text[index + 1] if index + 1 < len(text) else ""
        if char in MARKS:
            out.append(MARKS[char])
            if following and not following.isspace() and following != "<":
                out.append(" ")
        elif char in OPENERS:
            if out and not out[-1][-1:].isspace():
                out.append(" ")
            out.append(OPENERS[char])
        elif char in CLOSERS:
            out.append(CLOSERS[char])
            if following and not following.isspace() and following != "<":
                out.append(" ")
        else:
            out.append(char)
    return "".join(out)


def normalize(note: str) -> str:
    """Convert the prose of a note, leaving markup, code and formulas alone."""
    out, index = [], 0
    for match in VERBATIM.finditer(note):
        out.append(_convert(note[index:match.start()]))
        out.append(match.group(0))                   # verbatim
        index = match.end()
    out.append(_convert(note[index:]))               # the tail after the last tag
    joined = "".join(out)
    if joined == note:
        return note                                  # nothing was converted
    # A mark at the end of a segment leaves its space against the closing tag in
    # the next one, which can only be seen once the pieces are back together.
    # Anchored to the marks this pass inserted, so it cannot touch other spacing.
    return re.sub(r"([,.;:!?)]) +(</)", r"\1\2", joined)


def count_fullwidth(note: str) -> int:
    """How many full-width marks survive in prose — what the conversion targets."""
    plain, index = [], 0
    for match in VERBATIM.finditer(note):
        plain.append(note[index:match.start()])
        index = match.end()
    plain.append(note[index:])
    return sum("".join(plain).count(c) for c in PAIRS)


if __name__ == "__main__":
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    names = [a for a in sys.argv[1:] if not a.startswith("--")]
    targets = sorted(STORE.glob("*.html")) if "--all" in flags else [
        Path(n) if Path(n).is_file() else STORE / n for n in names]
    if not targets:
        raise SystemExit("用法：python3 note_normalize.py [--all] [--write] <笔记文件…>")

    changed = 0
    for path in targets:
        if not path.is_file():
            print(f"找不到 {path}")
            continue
        note = path.read_text(encoding="utf-8", errors="replace")
        before = count_fullwidth(note)
        converted = normalize(note)
        if "--write" in flags:
            if converted != note:
                path.write_text(converted, encoding="utf-8")
                changed += 1
                print(f"{path.name}: {before} 处全角 → {count_fullwidth(converted)} 处")
        else:
            sys.stdout.write(converted)
    if "--write" in flags:
        print(f"改了 {changed} 篇。")
