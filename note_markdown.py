#!/usr/bin/env python3
"""Turn a stored note into Markdown.

The store went the other way once — Markdown in iCloud, pandoc, a generated
`notes-html/` — and that pipeline was deleted in August 2026 because the HTML
became the thing you edit. This is not that pipeline coming back: nothing here
writes into the store, and nothing is generated *from* the Markdown. It is an
export, for pasting a note somewhere that speaks Markdown.

What it will not do is lose things silently. Three kinds of content have no
Markdown spelling, and each is passed through as HTML rather than dropped:

  - **formulas**, which keep their own `\\(…\\)` and `\\[…\\]` delimiters exactly
    as the note wrote them, because re-spelling them as `$…$` would be a guess
    about the reader's renderer and this store has notes where `$` is a shell
    variable;
  - **inline SVG figures**, emitted verbatim — GFM allows inline HTML, and the
    three diagrams in the HNSW note are the note;
  - **superscript citations**, since Markdown has no superscript.

Run it over one note or the whole store:

    python3 note_markdown.py hnsw-en.html            # to stdout
    python3 note_markdown.py --all --out /tmp/md     # every note, one file each
"""

from __future__ import annotations

import html as htmllib
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

from note_check import STORE

# Tags whose content is emitted as HTML, untouched. `svg` carries its children
# with it, so the walker must not descend into them.
RAW_TAGS = {"svg", "sup", "sub"}
VOID_TAGS = {"br", "hr", "img", "col", "meta", "link", "input"}
BLOCK_TAGS = {"p", "div", "section", "figure", "figcaption", "blockquote", "pre",
              "ul", "ol", "li", "table", "thead", "tbody", "tr", "dl", "dt", "dd",
              "h1", "h2", "h3", "h4", "h5", "h6", "hr"}

_ESCAPE_RE = re.compile(r"([\\`*_\[\]<>])")


class Node:
    __slots__ = ("tag", "attrs", "children", "text", "raw")

    def __init__(self, tag: str = "", attrs: dict | None = None, text: str = ""):
        self.tag, self.attrs, self.text = tag, attrs or {}, text
        self.children: list[Node] = []
        self.raw = ""

    def cls(self) -> str:
        return self.attrs.get("class", "")


class _Tree(HTMLParser):
    """A tolerant tree builder. The store is pandoc output, so it is well-formed;
    what this still has to survive is an unclosed <li> or <p>, which pandoc does
    not emit but a hand-edited note may."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.stack = [self.root]
        self._raw_depth = 0
        self._raw_tag = ""

    def handle_starttag(self, tag: str, attrs: list) -> None:
        node = Node(tag, {k: v or "" for k, v in attrs})
        if self._raw_depth:
            self.stack[-1].raw += self.get_starttag_text() or ""
            if tag == self._raw_tag:
                self._raw_depth += 1
            return
        if tag in RAW_TAGS:
            self._raw_tag, self._raw_depth = tag, 1
            node.raw = self.get_starttag_text() or ""
            self.stack[-1].children.append(node)
            self.stack.append(node)
            return
        self.stack[-1].children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        if self._raw_depth:
            self.stack[-1].raw += f"</{tag}>"
            if tag == self._raw_tag:
                self._raw_depth -= 1
                if self._raw_depth == 0:
                    self.stack.pop()
            return
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data: str) -> None:
        if self._raw_depth:
            self.stack[-1].raw += data
        else:
            self.stack[-1].children.append(Node("", text=data))


def _escape(text: str) -> str:
    return _ESCAPE_RE.sub(r"\\\1", text)


def _verbatim(node: Node) -> str:
    """Text with its whitespace intact — what a <pre> block is made of.

    `_inline` collapses runs of whitespace, which is right for prose and wrong
    for code: it put a whole pseudo-code listing on one line.
    """
    if node.tag == "":
        return node.text
    if node.tag in RAW_TAGS:
        return node.raw
    return "".join(_verbatim(c) for c in node.children)


def _inline(node: Node, escape: bool = True) -> str:
    """Everything that can sit inside a paragraph."""
    if node.tag == "":
        text = re.sub(r"\s+", " ", node.text)
        return _escape(text) if escape else text
    if node.tag in RAW_TAGS:
        return node.raw
    if node.tag == "br":
        return "  \n"
    if node.tag == "img":
        return f"![{node.attrs.get('alt', '')}]({node.attrs.get('src', '')})"

    # A formula is its own source, verbatim: the span's text already reads
    # \(x\) or \[x\], and escaping it would spell the delimiters away.
    if "math" in node.cls():
        return "".join(_inline(c, escape=False) for c in node.children).strip()

    inner = "".join(_inline(c, escape) for c in node.children)
    if node.tag == "code":
        fence = "`" * (max((len(m) for m in re.findall(r"`+", inner)), default=0) + 1)
        plain = _verbatim(node)
        return f"{fence}{plain}{fence}"
    if node.tag in ("strong", "b"):
        return f"**{inner.strip()}**" if inner.strip() else ""
    if node.tag in ("em", "i"):
        return f"*{inner.strip()}*" if inner.strip() else ""
    if node.tag == "a":
        href = node.attrs.get("href", "")
        return f"[{inner.strip()}]({href})" if href else inner
    return inner


def _cell(node: Node) -> str:
    return "".join(_inline(c) for c in node.children).replace("\n", " ").strip()


def _table(node: Node) -> str:
    rows: list[list[str]] = []
    header: list[str] = []
    for tr in _find(node, "tr"):
        cells = [_cell(c) for c in tr.children if c.tag in ("td", "th")]
        if not cells:
            continue
        if not header and any(c.tag == "th" for c in tr.children):
            header = cells
        else:
            rows.append(cells)
    if not header and rows:
        header, rows = rows[0], rows[1:]
    if not header:
        return ""
    width = max([len(header)] + [len(r) for r in rows])
    header += [""] * (width - len(header))
    lines = ["| " + " | ".join(header) + " |",
             "| " + " | ".join(["---"] * width) + " |"]
    for row in rows:
        row += [""] * (width - len(row))
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _find(node: Node, tag: str) -> list[Node]:
    out = []
    for child in node.children:
        if child.tag == tag:
            out.append(child)
        out += _find(child, tag)
    return out


def _block(node: Node, depth: int = 0) -> str:
    """A block element and everything under it."""
    tag = node.tag

    if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
        text = "".join(_inline(c) for c in node.children).strip()
        return "#" * int(tag[1]) + " " + text

    if tag == "p":
        text = "".join(_inline(c) for c in node.children).strip()
        return text

    if tag == "pre":
        code = node.children[0] if len(node.children) == 1 and node.children[0].tag == "code" else node
        body = _verbatim(code)
        language = ""
        for candidate in (code.cls(), node.cls()):
            match = re.search(r"\b(?:language-|sourceCode\s+)?([a-z0-9+#]+)\b", candidate or "")
            if match and match.group(1) not in ("sourceCode",):
                language = match.group(1)
                break
        fence = "```"
        while fence in body:
            fence += "`"
        return f"{fence}{language}\n{body.rstrip()}\n{fence}"

    if tag in ("ul", "ol"):
        items = []
        for index, item in enumerate([c for c in node.children if c.tag == "li"], 1):
            bullet = f"{index}. " if tag == "ol" else "- "
            body = _children(item, depth + 1).strip()
            pad = " " * len(bullet)
            first, *rest = body.split("\n")
            items.append(bullet + first + "".join("\n" + (pad + r if r.strip() else "")
                                                  for r in rest))
        return "\n".join(items)

    if tag == "blockquote":
        inner = _children(node, depth).strip()
        return "\n".join("> " + line if line.strip() else ">" for line in inner.split("\n"))

    if tag == "table":
        return _table(node)

    if tag == "hr":
        return "---"

    if tag == "figcaption":
        text = "".join(_inline(c) for c in node.children).strip()
        return f"*{text}*" if text else ""

    if tag in ("dl",):
        parts = []
        for child in node.children:
            if child.tag == "dt":
                parts.append("**" + "".join(_inline(c) for c in child.children).strip() + "**")
            elif child.tag == "dd":
                parts.append("  " + "".join(_inline(c) for c in child.children).strip())
        return "\n".join(parts)

    if tag in RAW_TAGS:
        return node.raw

    if tag in ("div", "section", "figure", "body", "root", "li", "td", "th", "tr",
               "thead", "tbody", ""):
        return _children(node, depth)

    return _children(node, depth)


def _children(node: Node, depth: int = 0) -> str:
    parts: list[str] = []
    inline_run: list[Node] = []

    def flush() -> None:
        if inline_run:
            text = "".join(_inline(c) for c in inline_run).strip()
            if text:
                parts.append(text)
            inline_run.clear()

    for child in node.children:
        if child.tag in BLOCK_TAGS or child.tag == "svg":
            flush()
            rendered = _block(child, depth)
            if rendered.strip():
                parts.append(rendered)
        else:
            inline_run.append(child)
    flush()
    return "\n\n".join(parts)


def to_markdown(note: str) -> str:
    """A whole stored note as Markdown, with its filing in front matter."""
    title = ""
    match = re.search(r"(?is)<title>(.*?)</title>", note)
    if match:
        title = htmllib.unescape(match.group(1)).strip()
    classification = ""
    match = re.search(r'(?is)<meta name="classification" content="([^"]*)"', note)
    if match:
        classification = htmllib.unescape(match.group(1))
    sources = re.findall(r'(?is)<meta name="drafted-from" content="([^"]*)"', note)

    body = re.search(r"(?is)<body[^>]*>(.*)</body>", note)
    inner = body.group(1) if body else note
    # Everything this app injects into a served page, and the note's own script
    # and style blocks. An export is the note, not the reader around it.
    inner = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", inner)
    inner = re.sub(r'(?is)<div id="kb-(?:rail|backlinks|orphans)".*?</div>', " ", inner)

    tree = _Tree()
    tree.feed(inner)
    markdown = _children(tree.root).strip()

    front = ["---", f"title: {title}"]
    if classification:
        front.append(f"classification: {classification}")
    if sources:
        front.append("drafted-from:")
        front += [f"  - {htmllib.unescape(s)}" for s in sources]
    front.append("---")
    return "\n".join(front) + "\n\n" + markdown + "\n"


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    out = ""
    for flag in sys.argv[1:]:
        if flag.startswith("--out="):
            out = flag.split("=", 1)[1]
    if "--out" in sys.argv:
        out = sys.argv[sys.argv.index("--out") + 1]
        args = [a for a in args if a != out]

    if "--all" in flags:
        target = Path(out or ".")
        target.mkdir(parents=True, exist_ok=True)
        count = 0
        for path in sorted(STORE.glob("*.html")):
            (target / (path.stem + ".md")).write_text(
                to_markdown(path.read_text(encoding="utf-8", errors="replace")),
                encoding="utf-8")
            count += 1
        print(f"导出 {count} 篇到 {target}")
        raise SystemExit(0)

    if not args:
        raise SystemExit("用法：python3 note_markdown.py <笔记文件> | --all --out <目录>")
    source = Path(args[0])
    if not source.is_file():
        source = STORE / args[0]
    if not source.is_file():
        raise SystemExit(f"找不到 {args[0]}")
    text = to_markdown(source.read_text(encoding="utf-8", errors="replace"))
    if out:
        Path(out).write_text(text, encoding="utf-8")
        print(f"写入 {out}")
    else:
        sys.stdout.write(text)
