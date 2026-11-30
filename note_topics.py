#!/usr/bin/env python3
"""What the store keeps talking about but has never written down.

Three signals, in the order they are worth trusting:

1. **Asked for.** A `/notes-html/…` link whose target does not exist is a note
   someone already decided should exist. Links whose target *does* exist under
   another name are broken links rather than wanted topics, and are left to
   `note_check`.
2. **Talked about.** A concept named in many notes with no note of its own —
   ANN, LID, QPS. Document frequency, not raw count: a term used forty times in
   one note is that note's subject, not a gap.
3. **Newly arrived.** A concept the most recent notes introduced and nothing
   older mentions. Fewer mentions by construction, so it is ranked separately
   rather than drowned by the second list.

Two filters do most of the work, and both were added after reading the output:

- A term is **covered** when it appears inside an existing title or filename,
  not only when it equals one — `IVF` is covered by *IVF Index*, `Cardinality
  Estimation` by `fanns-cardinality-estimation`. Without this the top of the
  list is things already written.
- A term that is mostly a **section heading** across the notes that use it is a
  section name, not a concept: Proof, Example, Basic Concepts. Structural words
  are also listed outright, because `TODO` is nobody's topic.

    python3 note_topics.py            # all three lists
    python3 note_topics.py --json     # the same, for the page
"""

from __future__ import annotations

import collections
import html as htmllib
import json
import re
import sys
import unicodedata
import urllib.parse
from pathlib import Path

from note_check import STORE
from note_lang import split_lang_suffix

STOP = {w.lower() for w in """
TODO Proof Example Examples Note Notes Summary Reference References Definition Definitions
Theorem Lemma Corollary Introduction Overview Background Conclusion Appendix Problem
Solution Question Answer Remark Remarks Property Properties Method Methods Result Results
Case Cases Step Steps Figure Table Section Chapter Part Basic Concept Basic Concepts
One Two Three The This That There These Those When What Which While Where With From For
And But Not NULL AND OR IF ELSE WHILE RETURN TRUE FALSE
""".split() if w.strip()}

# An acronym, a CamelCase name, or a Title Case phrase. Anything else is prose.
TERM = re.compile(r"\b([A-Z][A-Za-z0-9]*(?:[A-Z][A-Za-z0-9]*)+|[A-Z]{2,8}|"
                  r"[A-Z][a-z]{2,}(?:[ -][A-Z][a-z]{2,}){1,3})\b")
RECENT_NOTES = 25          # what counts as "the newest notes"
MIN_MENTIONS = 3           # a concept named in one or two notes is not yet a pattern


def _split(note: str) -> tuple[str, str, list[str]]:
    body = re.search(r"(?is)<body[^>]*>(.*)</body>", note)
    inner = body.group(1) if body else note
    inner = re.sub(r"(?is)<(script|style|svg)\b.*?</\1>", " ", inner)
    heads = " ".join(re.findall(r"(?is)<h[1-6][^>]*>(.*?)</h[1-6]>", inner))
    marked = [htmllib.unescape(re.sub(r"<[^>]+>", "", m)).strip()
              for m in re.findall(r"(?is)<(?:code|strong)[^>]*>(.*?)</(?:code|strong)>", inner)]
    plain = htmllib.unescape(re.sub(r"(?s)<[^>]+>", " ", inner))
    return plain, htmllib.unescape(re.sub(r"<[^>]+>", " ", heads)), marked


def _read(store: Path) -> dict[str, tuple[str, float]]:
    return {p.name: (p.read_text(encoding="utf-8", errors="replace"), p.stat().st_mtime)
            for p in sorted(store.glob("*.html"))}


def suggest(store: Path = STORE, limit: int = 12) -> dict:
    notes = _read(store)
    titles, slugs = [], []
    for name, (note, _) in notes.items():
        match = re.search(r"(?is)<title>(.*?)</title>", note)
        if match:
            titles.append(htmllib.unescape(match.group(1)).strip().lower())
        slugs.append(split_lang_suffix(Path(name).stem)[0].lower().replace("-", " "))
    covered_in = titles + slugs

    def normal(text: str) -> str:
        return re.sub(r"[\s_-]+", " ", text.strip().lower())

    covered_in = [normal(c) for c in covered_in]

    def covered(term: str) -> bool:
        low = normal(term)
        return any(low == c or f" {low} " in f" {c} " for c in covered_in)

    frequency = collections.Counter()
    heading_use = collections.Counter()
    latest: dict[str, float] = {}
    seen_in: dict[str, list[str]] = {}
    for name, (note, mtime) in notes.items():
        plain, heads, marked = _split(note)
        terms = {t.strip() for t in TERM.findall(plain)}
        terms |= {m for m in marked if TERM.fullmatch(m or "")}
        head_terms = {t.strip() for t in TERM.findall(heads)}
        for term in terms:
            if len(term) < 3 or term.lower() in STOP or covered(term):
                continue
            frequency[term] += 1
            if term in head_terms:
                heading_use[term] += 1
            latest[term] = max(latest.get(term, 0.0), mtime)
            seen_in.setdefault(term, []).append(name)

    concepts = {t: n for t, n in frequency.items() if heading_use[t] * 2 <= n}
    # `API` and `APIs` are one topic, and `Neighbor Search` is a fragment of
    # `Approximate Nearest Neighbor Search` — keep the longer, which is the one
    # someone would actually write a note about.
    for term in list(concepts):
        if term.endswith("s") and term[:-1] in concepts:
            concepts[term[:-1]] = max(concepts[term[:-1]], concepts.pop(term))
    for term in sorted(concepts, key=len):
        longer = [o for o in concepts
                  if o != term and len(o) > len(term) and f" {term} " in f" {o} "]
        if longer and all(concepts.get(o, 0) >= concepts[term] * 0.6 for o in longer):
            concepts.pop(term, None)

    # 1. asked for
    present = {unicodedata.normalize("NFC", n) for n in notes}
    asked = collections.Counter()
    for name, (note, _) in notes.items():
        for raw in set(re.findall(r'href="/notes-html/([^"#]+)', note)):
            target = unicodedata.normalize("NFC", urllib.parse.unquote(raw))
            if target in present:
                continue
            stem = split_lang_suffix(Path(target).stem)[0]
            # A Markdown-era link says `document_object_model.html`; the note is
            # `document-object-model-en.html`. That is a stale link for
            # `note_check` to report, not a topic nobody has written — so the
            # comparison has to run over the same normalised form the concept
            # list uses, underscores and hyphens alike.
            if covered(stem):
                continue
            asked[stem] += 1

    # 3. newly arrived
    cutoff = sorted((m for _, m in notes.values()), reverse=True)[:RECENT_NOTES][-1]
    fresh = {t: n for t, n in concepts.items()
             if latest[t] >= cutoff and n < MIN_MENTIONS + 3}

    def rows(source, kind, key=lambda kv: -kv[1]):
        out = []
        for term, count in sorted(source.items(), key=key)[:limit]:
            out.append({"topic": term.replace("_", " "), "kind": kind, "count": count,
                        "where": sorted(seen_in.get(term, []))[:3]})
        return out

    return {
        "asked": [{"topic": t.replace("_", " ").replace("-", " "), "kind": "asked",
                   "count": n, "where": []} for t, n in asked.most_common(limit)],
        "frequent": rows({t: n for t, n in concepts.items() if n >= MIN_MENTIONS}, "frequent"),
        "new": rows(fresh, "new", key=lambda kv: (-kv[1], kv[0])),
    }


if __name__ == "__main__":
    result = suggest(limit=15)
    if "--json" in sys.argv:
        print(json.dumps(result, ensure_ascii=False, indent=1))
        raise SystemExit(0)
    for key, heading in (("asked", "有人链过, 但一直没写"),
                         ("frequent", "反复提到, 但没有自己的笔记"),
                         ("new", "最近的笔记刚引入的概念")):
        print(f"\n── {heading} ──")
        for row in result[key]:
            where = f"   ({', '.join(row['where'])})" if row["where"] else ""
            unit = "处链接" if key == "asked" else "篇笔记"
            print(f"   {row['count']:>3} {unit}   {row['topic']}{where}")
