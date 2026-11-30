from __future__ import annotations

import hashlib
import html
import json
import os
import queue
import re
import threading
import time
import urllib.parse
import uuid
from datetime import datetime
from http import HTTPStatus
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import note_check
import note_draft
import note_llm
import note_markdown
import note_topics
import note_versions
from note_index import (URL_PREFIX, build_index, entry_in_lang, entry_variants,
                        read_note, snapshot)
from note_lang import LANG_PRIORITY, lang_label, split_lang_suffix

BASE_DIR   = Path(__file__).resolve().parent
ASSETS_DIR = BASE_DIR / "assets"

# The notes themselves are HTML files in a store outside this repo, synced by
# iCloud like every other app's data. They are the source of truth: nothing is
# generated from them and nothing generates them.
_DEFAULT_STORE = (
    Path.home()
    / "Library/Mobile Documents/com~apple~CloudDocs/database/knowledge-manager/notes"
)
NOTES_DIR = Path(os.environ.get("KNOWLEDGE_HTML_PATH") or _DEFAULT_STORE).expanduser()

# Drafts written by the harness (note_draft.py / note_translate.py). They live
# inside the store but out of the index, which only reads the top level — so a
# draft is served at its real URL, and is still not a note until it is accepted.
DRAFTS_DIR = NOTES_DIR / "_drafts"

# Comments on a passage. They live *beside* the notes, never inside them: a note
# is an HTML file and nothing else, and a remark about a paragraph is not part of
# the paragraph — merging it in would put it in the search index, in the
# classification tree and in the other language's half. paper-notes keeps its
# passage Q&A beside the note for the same reason. One JSON file per note, in a
# subdirectory the index does not read, syncing through iCloud like the notes.
COMMENTS_DIR = NOTES_DIR / "_comments"

HOST = "127.0.0.1"
DEFAULT_PORT = int(os.environ.get("PORT", "8024"))
# The store syncs from other devices, so poll it for edits made elsewhere.
WATCH_INTERVAL = float(os.environ.get("KNOWLEDGE_WATCH_INTERVAL", "5"))
AUTO_WATCH = os.environ.get("KNOWLEDGE_AUTO_WATCH", "1") != "0"


# ── Search engine ──────────────────────────────────────────────────────────────────

INDEX: list[dict] = []
_TREE: dict = {}
_BY_PATH: dict[str, dict] = {}
_MTIMES: dict[str, float] = {}
_BACKLINKS: dict[str, list[str]] = {}
_LANGS: list[dict] = []
_SNAPSHOT: dict[str, float] = {}
_WRITE_LOCK = threading.Lock()


def build_by_path(entries: list[dict]) -> dict[str, dict]:
    """Map every served path (including each language variant) to its index entry."""
    by_path: dict[str, dict] = {}
    for entry in entries:
        langs = entry.get("langs")
        if langs:
            for p in langs.values():
                by_path[p] = entry
        else:
            by_path[entry["path"]] = entry
    return by_path


def build_backlinks(entries: list[dict]) -> dict[str, list[str]]:
    """Map each note path to the list of paths that link to it."""
    bl: dict[str, list[str]] = {}
    for entry in entries:
        src = entry["path"]
        for target in entry.get("outlinks", []):
            if target != src:
                bl.setdefault(target, []).append(src)
    return bl


def build_langs(entries: list[dict]) -> list[dict]:
    """The languages the store actually holds, most preferred first, with the
    number of notes available in each. This is what the index page offers as a
    global choice — an empty list means no note has a language variant, so
    there is nothing to switch between."""
    counts: dict[str, int] = {}
    for entry in entries:
        for lang in entry.get("langs") or {}:
            counts[lang] = counts.get(lang, 0) + 1
    return [
        {"code": code, "label": lang_label(code), "count": counts[code]}
        for code in sorted(counts, key=_lang_sort_key)
    ]


def _entry_mtime(entry: dict, snap: dict[str, float]) -> float:
    """Newest mtime among an entry's stored file(s), used to sort the browse
    view (no search query) by last-updated."""
    paths = entry["langs"].values() if entry.get("langs") else [entry["path"]]
    return max((snap.get(Path(p).name, 0.0) for p in paths), default=0.0)


def reload_index() -> None:
    """Re-read every note in the store. Cheap enough (a few hundred files) that
    any edit anywhere just rebuilds the lot."""
    global INDEX, _TREE, _BY_PATH, _MTIMES, _BACKLINKS, _LANGS, _SNAPSHOT
    with _WRITE_LOCK:
        snap = snapshot(NOTES_DIR)
        entries = build_index(NOTES_DIR)
        INDEX = entries
        _TREE = build_tree(entries)
        _BY_PATH = build_by_path(entries)
        _MTIMES = {e["path"]: _entry_mtime(e, snap) for e in entries}
        _BACKLINKS = build_backlinks(entries)
        _LANGS = build_langs(entries)
        _SNAPSHOT = snap


def watch_store() -> None:
    """Poll the store and reindex when a note is added, edited or removed —
    by hand here, or by iCloud carrying an edit over from another device."""
    while True:
        time.sleep(WATCH_INTERVAL)
        try:
            if snapshot(NOTES_DIR) != _SNAPSHOT:
                reload_index()
                print(f"笔记有变动，已重新索引 {len(INDEX)} 篇", flush=True)
        except OSError as e:
            print(f"扫描笔记目录失败: {e}", flush=True)


def tokenize(text: str) -> list[str]:
    return re.findall(r"[\w一-鿿぀-ヿ＀-￯]+", text.lower())


def _score_text(variant: dict, tokens: list[str], phrase: str = "") -> int:
    title_low = variant["title"].lower()
    body_low  = variant.get("body", "").lower()
    s = 0
    for t in tokens:
        if t in title_low: s += 10
        if t in body_low:  s += 1
    if phrase:
        if phrase in title_low: s += 1000
        elif phrase in body_low: s += 500
    return s


def _score(entry: dict, tokens: list[str], phrase: str = "") -> int:
    """Score a note by its best-matching language. A bilingual note is one note,
    so a 中文 query finds it whichever language you are reading it in — the
    match decides that the note is a hit, the preference decides which of its
    files opens."""
    return max(_score_text(v, tokens, phrase) for v in entry_variants(entry))


def _snippet(body: str, tokens: list[str], length: int = 160) -> str:
    if not tokens:
        return body[:length]
    low = body.lower()
    pos = len(body)
    for t in tokens:
        i = low.find(t)
        if i != -1 and i < pos:
            pos = i
    start  = max(0, pos - 40)
    prefix = "…" if start > 0 else ""
    chunk  = body[start : start + length]
    suffix = "…" if start + length < len(body) else ""
    return prefix + chunk + suffix


def _result(entry: dict, lang: str, tokens: list[str] | None = None) -> dict:
    """One search result, presented in the reader's language where the note has
    it. Title, path and snippet all come from the same file, so the line you
    read and the file the link opens can never disagree."""
    shown = entry_in_lang(entry, lang)
    return {
        "title":   shown["title"],
        "path":    shown["path"],
        "crumb":   shown.get("crumb", []),
        "snippet": _snippet(shown.get("body", ""), tokens) if tokens else "",
        "langs":   entry.get("langs"),
    }


def do_search(
    query: str, limit: int = 50, pool: list[dict] | None = None, lang: str = ""
) -> tuple[list[dict], int]:
    if pool is None:
        pool = INDEX
    tokens = tokenize(query)
    if not tokens:
        return [], 0
    phrase = query.lower().strip() if len(tokens) > 1 else ""
    scored = [(s, e) for e in pool if (s := _score(e, tokens, phrase)) > 0]
    scored.sort(key=lambda x: -x[0])
    results = [_result(e, lang, tokens) for _, e in scored[:limit]]
    return results, len(scored)


# ── Drafting from the page ────────────────────────────────────────────────────
#
# A drafting run is minutes of an agent, so the request queues a job and returns;
# the page polls. One worker, not several: two agentic runs at once contend for
# the same machine and neither the note nor the timing is better for it.
#
# The job list is in memory only. A draft that finished is already a file in
# _drafts/ and shows up in the strip; a restart just means the queue is empty
# again, which is the right state for work nobody is waiting on.

_JOBS: list[dict] = []
_JOB_QUEUE: "queue.Queue[str]" = queue.Queue()
_JOB_LOCK = threading.Lock()
_WORKER_UP = False


def _job(job_id: str) -> dict | None:
    with _JOB_LOCK:
        return next((j for j in _JOBS if j["id"] == job_id), None)


def _draft_worker() -> None:
    while True:
        job_id = _JOB_QUEUE.get()
        job = _job(job_id)
        if job is None:
            _JOB_QUEUE.task_done()
            continue
        job.update(state="running", started=datetime.now().isoformat(timespec="seconds"))
        try:
            path, faults = note_draft.draft(job["title"], job["classification"],
                                            job["lang"], job["sources"], job["note"])
            job.update(state="done", file=path.name, faults=faults)
        except note_draft.NoMaterial as error:
            job.update(state="refused", detail=str(error))
        except Exception as error:                      # a worker must never die
            job.update(state="failed", detail=str(error))
        finally:
            job["finished"] = datetime.now().isoformat(timespec="seconds")
            _JOB_QUEUE.task_done()


def start_draft(title: str, classification: str, lang: str,
                sources: list[str], extra: str) -> dict:
    global _WORKER_UP
    with _JOB_LOCK:
        if not _WORKER_UP:
            _WORKER_UP = True
            threading.Thread(target=_draft_worker, daemon=True).start()
        job = {"id": uuid.uuid4().hex[:8], "title": title.strip(),
               "classification": classification.strip(), "lang": lang or "en",
               "sources": [s for s in sources if s.strip()], "note": extra.strip(),
               "state": "queued", "faults": [], "detail": "", "file": "",
               "queued": datetime.now().isoformat(timespec="seconds"),
               "started": "", "finished": ""}
        _JOBS.append(job)
        del _JOBS[:-20]
    _JOB_QUEUE.put(job["id"])
    return job


def jobs() -> list[dict]:
    with _JOB_LOCK:
        return [{k: v for k, v in j.items() if k != "sources"} | {"sources": len(j["sources"])}
                for j in reversed(_JOBS)]


# ── Drafts ────────────────────────────────────────────────────────────────────
#
# Listed here, never merged into the index: a draft has not been read by anyone
# yet, and the whole point of the parking area is that it cannot be mistaken for
# a note. So it gets its own endpoint, its own strip in the UI, and it carries
# the verdict `note_check` gives it — including, for anything the harness wrote,
# whether its citations point at pages the agent actually opened.


def list_drafts() -> list[dict]:
    """Every file in _drafts/, with the gate's verdict on it."""
    if not DRAFTS_DIR.is_dir():
        return []
    branches = {"/".join(e.get("crumb", [])[:d])
                for e in INDEX for d in range(1, len(e.get("crumb", [])) + 1)}
    out = []
    for path in sorted(DRAFTS_DIR.glob("*.html")):
        try:
            note = path.read_text(encoding="utf-8", errors="replace")
            title, _, crumb, _ = read_note(path)
        except OSError:
            continue
        faults = note_check.check_note(path.name, note, NOTES_DIR, drafted=True)
        _, lang = split_lang_suffix(path.stem)
        # Filing a note somewhere no other note lives is allowed — refusing it
        # would mean never writing about anything new — but it is a decision,
        # and this is where it stops being a silent one.
        fresh = note_draft.new_branch("/".join(crumb), branches)
        out.append({
            "filename": path.name,
            "title": title,
            "lang": lang or "",
            "langLabel": lang_label(lang) if lang else "",
            "crumb": crumb,
            "url": URL_PREFIX + "_drafts/" + path.name,
            "errors": [m for severity, m in faults if severity == "error"],
            "warnings": [m for severity, m in faults if severity != "error"],
            "sources": len(note_check.recorded_sources(note)),
            "collides": bool(topic_clash(path.name)),
            "clash": topic_clash(path.name),
            "newBranch": fresh,
            "mtime": path.stat().st_mtime,
        })
    return sorted(out, key=lambda d: -d["mtime"])


def topic_clash(filename: str) -> str:
    """What a draft of this name would run into in the store.

    Filename equality is not the whole question. `ivf-index-en.html` does not
    collide with `ivf-index.html`, but accepting it beside one produces **two
    index entries for one note** — an unsuffixed file makes no language claim,
    so the two never pair. That is the trap three notes in this store already
    fell into, and it is worth catching before a draft is accepted rather than
    after.
    """
    base, lang = split_lang_suffix(Path(filename).stem)
    if (NOTES_DIR / filename).exists():
        return "same"
    if lang and (NOTES_DIR / f"{base}.html").exists():
        return "unsuffixed"
    return ""


def accept_draft(filename: str) -> tuple[dict, int]:
    """Move a draft into the store. Refuses to land on an existing note.

    Overwriting is the one thing this must never do: the store holds 490 notes
    written by hand, and a draft carrying the same name is a coincidence, not a
    new version. Delete the note first if that is really what you meant.
    """
    source = DRAFTS_DIR / filename
    if not source.is_file():
        return {"ok": False, "error": "草稿不存在"}, 404
    target = NOTES_DIR / filename
    clash = topic_clash(filename)
    if clash == "same":
        return {"ok": False, "error": f"{filename} 已经在笔记库里了，先删掉它再收"}, 409
    if clash == "unsuffixed":
        base, lang = split_lang_suffix(Path(filename).stem)
        return {"ok": False, "error": f"笔记库里已经有 {base}.html。它没有语言后缀，"
                                      f"所以收进去会变成两条而不是一篇的两半——"
                                      f"先把它改名成 {base}-<语言>.html"}, 409
    source.replace(target)
    reload_index()
    return {"ok": True, "count": len(INDEX), "languages": _LANGS}, 200


# ── Comments on a passage ─────────────────────────────────────────────────────

def _comments_file(note: str) -> Path | None:
    """The sidecar for one note, keyed by filename. None if the name is unsafe."""
    if not note or "/" in note or "\\" in note or note.startswith(".") or not note.endswith(".html"):
        return None
    return COMMENTS_DIR / (note[: -len(".html")] + ".json")


def load_comments(note: str) -> list[dict]:
    path = _comments_file(note)
    if path is None or not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return data.get("comments", []) if isinstance(data, dict) else []


def save_comments(note: str, comments: list[dict]) -> None:
    path = _comments_file(note)
    if path is None:
        return
    COMMENTS_DIR.mkdir(parents=True, exist_ok=True)
    if not comments:
        path.unlink(missing_ok=True)
        return
    payload = json.dumps({"note": note, "comments": comments}, ensure_ascii=False, indent=1)
    # Written through a temporary file in the same directory: iCloud is watching
    # this tree, and a half-written sidecar would be synced as-is.
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(payload, encoding="utf-8")
    temporary.replace(path)


def add_comment(note: str, quote: str, quote_pos: int, text: str) -> dict | None:
    if _comments_file(note) is None or not text.strip():
        return None
    comment = {
        "id": uuid.uuid4().hex[:12],
        "quote": quote[:2000],
        "quotePos": quote_pos,
        "text": text.strip()[:4000],
        "created": datetime.now().isoformat(timespec="seconds"),
    }
    with _WRITE_LOCK:
        comments = load_comments(note)
        comments.append(comment)
        save_comments(note, comments)
    return comment


def update_comment(note: str, comment_id: str, text: str) -> dict | None:
    """Rewrite a comment's text. The quote is never touched — editing what you
    said about a passage is not the same as moving which passage it is about,
    and re-anchoring on an edit would silently move the mark."""
    text = text.strip()
    if _comments_file(note) is None or not text:
        return None
    with _WRITE_LOCK:
        comments = load_comments(note)
        for comment in comments:
            if comment.get("id") == comment_id:
                comment["text"] = text[:4000]
                comment["edited"] = datetime.now().isoformat(timespec="seconds")
                save_comments(note, comments)
                return comment
    return None


def delete_comment(note: str, comment_id: str) -> bool:
    with _WRITE_LOCK:
        comments = load_comments(note)
        kept = [c for c in comments if c.get("id") != comment_id]
        if len(kept) == len(comments):
            return False
        save_comments(note, kept)
    return True


# ── Editing one block of a note ───────────────────────────────────────────────
#
# A note is edited by editing its file, and this edits the file — one block at a
# time, in place, leaving every other byte alone. What is edited is the block's
# **source**, not what is on screen: once MathJax has run, the DOM under a
# paragraph is mjx-containers and bears no resemblance to the `\(x\)` that was
# written, so the text to edit is read back out of the file rather than off the
# page.
#
# Two integrity checks, because this store syncs from other devices and is also
# edited by hand:
#
#   - the file's hash must be the one the page was built from, so an edit made
#     here cannot silently overwrite one that arrived from another device;
#   - the block the browser counted must be the block the server found, checked
#     by comparing the opening text, so a numbering that drifted (the browser
#     fixes up malformed markup, the parser does not) refuses instead of writing
#     into the wrong paragraph.

BLOCK_TAGS = ("p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote",
              "pre", "figcaption", "dd", "dt", "td", "th")


class _BlockFinder(HTMLParser):
    """Record (tag, inner start, inner end) for every block element, in order."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.blocks: list[tuple[str, int, int]] = []
        self._stack: list[tuple[str, int, int]] = []   # tag, inner start, slot
        self._lines: list[int] = []

    def feed(self, data: str) -> None:                 # type: ignore[override]
        offset, self._lines = 0, []
        for line in data.splitlines(keepends=True):
            self._lines.append(offset)
            offset += len(line)
        super().feed(data)

    def _offset(self) -> int:
        line, col = self.getpos()
        return self._lines[line - 1] + col if line - 1 < len(self._lines) else 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag not in BLOCK_TAGS:
            return
        start = self._offset() + len(self.get_starttag_text() or "")
        self.blocks.append((tag, start, -1))
        self._stack.append((tag, start, len(self.blocks) - 1))

    def handle_endtag(self, tag: str) -> None:
        for i in range(len(self._stack) - 1, -1, -1):
            if self._stack[i][0] != tag:
                continue
            _, start, slot = self._stack.pop(i)
            self.blocks[slot] = (tag, start, self._offset())
            del self._stack[i:]
            return


def find_blocks(source: str) -> list[tuple[str, int, int]]:
    body = re.search(r"(?is)<body[^>]*>", source)
    finder = _BlockFinder()
    finder.feed(source)
    start = body.end() if body else 0
    return [b for b in finder.blocks if b[1] >= start and b[2] > b[1]]


def _note_path(note: str) -> Path | None:
    """A note in the store, or a draft. Anything else is refused."""
    if not note or "\\" in note or note.startswith(".") or not note.endswith(".html"):
        return None
    if note.startswith("_drafts/"):
        name = note[len("_drafts/"):]
        return DRAFTS_DIR / name if "/" not in name else None
    return NOTES_DIR / note if "/" not in note else None


def note_digest(source: str) -> str:
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]


def get_block(note: str, index: int) -> dict | None:
    path = _note_path(note)
    if path is None or not path.is_file():
        return None
    source = path.read_text(encoding="utf-8")
    blocks = find_blocks(source)
    if not 0 <= index < len(blocks):
        return None
    tag, start, end = blocks[index]
    return {"tag": tag, "html": source[start:end], "hash": note_digest(source),
            "count": len(blocks)}


def set_block(note: str, index: int, html: str, probe: str, digest: str) -> tuple[dict, int]:
    path = _note_path(note)
    if path is None or not path.is_file():
        return {"ok": False, "error": "找不到这篇笔记"}, 404
    with _WRITE_LOCK:
        source = path.read_text(encoding="utf-8")
        if digest and note_digest(source) != digest:
            return {"ok": False, "error": "这篇笔记在别处改过了，先刷新页面再编辑"}, 409
        blocks = find_blocks(source)
        if not 0 <= index < len(blocks):
            return {"ok": False, "error": "段落编号对不上，刷新页面再试"}, 409
        tag, start, end = blocks[index]
        # Every in-place edit keeps what it replaced. The store holds one version
        # of a note and nothing behind it, so without this the previous text is
        # simply gone the moment 保存 is pressed.
        note_versions.archive(path, "block edit")
        if probe:
            found = note_check.text_of(source[start:end])[:len(probe)]
            if found != probe:
                return {"ok": False, "error": "这一段和页面上的对不上，刷新页面再试"}, 409
        updated = source[:start] + html + source[end:]
        temporary = path.with_suffix(".html.tmp")
        temporary.write_text(updated, encoding="utf-8")
        temporary.replace(path)
    reload_index()
    return {"ok": True, "html": html, "hash": note_digest(updated)}, 200


# ── Directory tree ────────────────────────────────────────────────────────────────────

def build_tree(entries: list[dict]) -> dict:
    """Build a category tree from index entries (counts only, no note lists)."""
    root: dict = {"name": "", "path": "", "count": 0, "children": {}}

    for entry in entries:
        crumb = entry.get("crumb", [])
        node = root
        node["count"] += 1
        for segment in crumb:
            if segment not in node["children"]:
                parent = node["path"]
                node["children"][segment] = {
                    "name":     segment,
                    "path":     (parent + "/" + segment).lstrip("/"),
                    "count":    0,
                    "children": {},
                }
            node = node["children"][segment]
            node["count"] += 1

    def _sort(node: dict) -> dict:
        node["children"] = sorted(
            [_sort(c) for c in node["children"].values()],
            key=lambda x: x["name"],
        )
        return node

    return _sort(root)


# ── TOC injection ──────────────────────────────────────────────────────────────────

_TOC_INJECT = """
<style>
/* Injected into a stored note, which has already loaded /assets/style.css, so
   the palette variables are in scope — including under a dark colour scheme,
   which is the whole reason nothing here names a colour of its own. */
#kb-back{display:block;font-size:.78rem;color:var(--muted);
  text-decoration:none;border:none;margin-bottom:1.4rem}
#kb-back:hover{color:var(--accent)}
#kb-md{display:block;font-size:.72rem;color:var(--muted);text-decoration:none;
  border:none;margin:-1.1rem 0 1.4rem}
#kb-md:hover{color:var(--accent)}
@media print{ #kb-md{display:none !important} }
#kb-backlinks{margin-top:2.5rem;padding-top:1rem;border-top:1px solid var(--border)}
#kb-backlinks-title{font-size:.68rem;font-weight:700;color:var(--muted);
  text-transform:uppercase;letter-spacing:.08em;margin-bottom:.5rem}
#kb-backlinks ul{list-style:none;padding:0;margin:0}
#kb-backlinks li{margin:.2rem 0}
#kb-backlinks a{font-size:.86rem;color:var(--accent);
  text-decoration:none;border-bottom:1px dotted var(--accent)}
#kb-backlinks a:hover{border-bottom-style:solid}
/* The crumb and the table of contents share one fixed rail in the left
   gutter and stack inside it, so a deep classification path pushes the
   contents down instead of covering it. The rail's offset is the note
   column's own half-width plus the gap, both declared in style.css. */
#kb-rail{position:fixed;top:1.5rem;width:var(--rail);
  right:calc(50% + var(--column) / 2 + var(--rail-gap));
  max-height:calc(100vh - 3rem);overflow-y:auto;z-index:150}
#kb-crumb{font-size:.72rem;line-height:1.5;color:var(--muted);
  margin-bottom:1.4rem;word-break:break-word}
#kb-toc{font-size:.76rem;line-height:1.5}
#kb-toc-title{font-size:.68rem;font-weight:700;color:var(--muted);
  text-transform:uppercase;letter-spacing:.08em;margin-bottom:.5rem}
#kb-toc a{display:block;color:var(--muted);text-decoration:none;
  border:none;padding:.1rem 0;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#kb-toc a:hover{color:var(--fg)}
#kb-toc a.active{color:var(--accent);font-weight:700}
#kb-lang{position:fixed;top:1.5rem;right:1.5rem;z-index:200;
  display:flex;gap:.3rem;font-size:.75rem}
#kb-lang a{color:var(--muted);text-decoration:none;background:var(--card-bg);
  border:1px solid var(--border);border-radius:6px;padding:.2rem .6rem}
#kb-lang a:hover{color:var(--accent);border-color:var(--accent)}
#kb-lang a.active{color:#fff;background:var(--accent);border-color:var(--accent)}
/* 46rem of column, 13rem of rail and 2.5rem between them need ~1264px of
   viewport. Below that there is no gutter to hold the rail, so it collapses
   into one strip along the top: the way back and where you are, side by side,
   with the contents dropped. The note gets extra head room to sit under. */
/* Print. The rail is position:fixed, and a fixed box does not take part in
   print flow — it is painted once over whatever happens to be under it, which
   at paper widths (~816px, so the narrow branch below is what applies) means
   the crumb lands on top of the first paragraphs. None of this furniture is
   any use on paper anyway: the back link, the contents and the language
   switcher are all things you click. */
@media print{
  #kb-rail,#kb-lang{display:none !important}
  body{padding-top:0 !important}
  figure,table,pre{break-inside:avoid}
  h1,h2,h3{break-after:avoid}
}
@media(max-width:1264px){
  body{padding-top:4.2rem}
  #kb-rail{top:1.5rem;left:1.5rem;right:auto;width:auto;
    max-width:calc(100vw - 9rem);max-height:none;overflow:visible;
    display:flex;align-items:center;gap:.4rem}
  #kb-toc{display:none}
  #kb-back,#kb-crumb{margin:0;flex-shrink:0;background:var(--card-bg);
    border:1px solid var(--border);border-radius:6px;padding:.2rem .6rem}
  #kb-crumb{min-width:0;flex-shrink:1;
    white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
}
</style>
<script>
document.querySelectorAll('a:not(#kb-back)').forEach(function(a){
  var h=a.getAttribute('href')||'';
  if(!h.startsWith('#')&&!h.startsWith('/notes-html/'))a.target='_blank';
});
</script>
<script>
(function(){
  var hs=Array.from(document.querySelectorAll('h2,h3,h4,h5'));
  if(hs.length<2)return;
  hs.forEach(function(h,i){if(!h.id)h.id='toc'+i;});
  var nav=document.createElement('nav');
  nav.id='kb-toc';
  nav.innerHTML='<div id="kb-toc-title" data-i18n="rail.toc">目录</div>'+hs.map(function(h){
    var lvl=parseInt(h.tagName[1]);
    var indent=(lvl-2)*10;
    return '<a href="#'+h.id+'" style="padding-left:'+indent+'px" title="'+
      h.textContent.trim()+'">'+h.textContent.trim()+'</a>';
  }).join('');
  (document.getElementById('kb-rail')||document.body).appendChild(nav);
  if (window.kbApplyI18n) window.kbApplyI18n(nav);
  window.kbTocReady = true;
  var io=new IntersectionObserver(function(es){
    es.forEach(function(e){
      var a=nav.querySelector('a[href="#'+e.target.id+'"]');
      if(a)a.classList.toggle('active',e.isIntersecting);
    });
  },{rootMargin:'-10% 0px -75% 0px'});
  hs.forEach(function(h){io.observe(h);});
})();
</script>
"""


_COMMENT_INJECT = """
<style>
/* Comments live beside the note, so nothing here touches the note's own markup
   except the <mark> that shows where a comment is anchored. */
mark.kb-note-mark{background:var(--mark);color:inherit;border-radius:2px;
  padding:0 1px;cursor:pointer;box-shadow:inset 0 -1px 0 var(--accent)}
.kb-math-mark{background:var(--mark);border-radius:2px;cursor:pointer;
  box-shadow:inset 0 -1px 0 var(--accent)}
.kb-formula{font-size:.72rem;color:var(--accent);border:1px solid var(--border);
  border-radius:4px;padding:0 .3rem;margin:0 .15rem}
#kb-comment-tip{position:absolute;z-index:400;display:none}
#kb-comment-tip button{font:inherit;font-size:.76rem;color:#fff;
  background:var(--accent);border:none;border-radius:6px;padding:.25rem .7rem;
  cursor:pointer;box-shadow:0 1px 4px rgba(0,0,0,.25)}
#kb-comment-pop{position:absolute;z-index:401;display:none;width:min(22rem,86vw);
  background:var(--card-bg);border:1px solid var(--border);border-radius:8px;
  padding:.7rem;box-shadow:0 2px 12px rgba(0,0,0,.18)}
#kb-comment-pop blockquote{margin:0 0 .5rem;padding:0 0 0 .6rem;
  border-left:2px solid var(--border);color:var(--muted);font-size:.78rem;
  line-height:1.5;max-height:5.4em;overflow:hidden}
#kb-comment-pop textarea{width:100%;min-height:4.5rem;font:inherit;font-size:.84rem;
  color:var(--fg);background:var(--bg);border:1px solid var(--border);
  border-radius:6px;padding:.4rem .5rem;resize:vertical}
#kb-comment-pop textarea:focus{outline:none;border-color:var(--accent)}
#kb-comment-pop .kb-preview{display:none;margin-top:.45rem;padding:.4rem .5rem;
  border:1px dashed var(--border);border-radius:6px;font-size:.84rem;
  line-height:1.6;color:var(--fg);overflow-x:auto;white-space:pre-wrap}
#kb-comment-pop .kb-preview.on{display:block}
#kb-comment-pop .kb-row{display:flex;gap:.4rem;align-items:center;margin-top:.5rem}
#kb-comment-pop button{font:inherit;font-size:.76rem;border-radius:6px;
  padding:.2rem .7rem;cursor:pointer;border:1px solid var(--border);
  background:none;color:var(--muted)}
#kb-comment-pop button.kb-primary{color:#fff;background:var(--accent);
  border-color:var(--accent)}
#kb-comment-pop button.kb-danger:hover{color:var(--danger);border-color:var(--danger)}
#kb-comment-pop .kb-when{font-size:.7rem;color:var(--muted);margin-left:auto}
#kb-comment-pop .kb-body{font-size:.86rem;line-height:1.6;white-space:pre-wrap}
#kb-comment-pop .kb-display{white-space:normal;margin:.2rem 0;overflow-x:auto}
#kb-comment-pop mjx-container[display="true"]{margin:.2rem 0 !important}
#kb-comments-count{font-size:.72rem;color:var(--muted);margin-top:1rem;
  padding-top:.6rem;border-top:1px solid var(--border);cursor:pointer}
#kb-comments-count:hover{color:var(--accent)}
#kb-orphans{margin-top:2.5rem;padding-top:1rem;border-top:1px solid var(--border)}
#kb-orphans-title{font-size:.68rem;font-weight:700;color:var(--muted);
  text-transform:uppercase;letter-spacing:.08em;margin-bottom:.5rem}
#kb-orphans li{list-style:none;margin:.5rem 0;font-size:.84rem;line-height:1.6}
#kb-orphans blockquote{margin:.1rem 0;padding-left:.6rem;
  border-left:2px solid var(--border);color:var(--muted);font-size:.78rem}
@media print{
  #kb-comment-tip,#kb-comment-pop{display:none !important}
  /* A printer drops background colours, so the highlight itself never reaches
     the paper — and removing the box-shadow as well left a commented passage
     with no mark at all. A border is drawn as content and does print. Solid,
     where a link in these notes is dotted, so the two stay apart. */
  mark.kb-note-mark,.kb-math-mark{background:none;box-shadow:none;
    border-bottom:1px solid currentColor}
}
</style>
<style>
/* Editing a block in place. The affordance is deliberately quiet — a rule in
   the margin on hover — because a note is for reading, and double-click is the
   gesture so that selecting text (which is how a comment starts) never opens an
   editor by accident. */
.kb-editable{position:relative}
/* The affordance and the gesture both live behind 编辑模式: a note is for
   reading, and a double-click on a word should select the word. */
body.kb-editing .kb-editable:hover{box-shadow:-0.6rem 0 0 -0.55rem var(--border)}
#kb-edit-toggle{display:block;font-size:.72rem;color:var(--muted);
  background:none;border:none;padding:0;margin:-1.1rem 0 1.4rem;cursor:pointer;
  font-family:inherit;text-align:left}
#kb-edit-toggle:hover{color:var(--accent)}
#kb-edit-toggle.on{color:var(--accent);font-weight:700}
body.kb-editing{box-shadow:inset 0 3px 0 -1px var(--accent)}
@media print{ #kb-edit-toggle{display:none !important} }
.kb-edit textarea{display:block;width:100%;font:inherit;font-size:.86rem;
  font-family:ui-monospace,SFMono-Regular,Menlo,monospace;line-height:1.6;
  color:var(--fg);background:var(--card-bg);border:1px solid var(--accent);
  border-radius:6px;padding:.5rem .6rem;resize:vertical}
.kb-edit textarea:focus{outline:none}
.kb-edit-row{display:flex;align-items:center;gap:.4rem;margin-top:.4rem}
.kb-edit-row button{font:inherit;font-size:.76rem;border-radius:6px;
  padding:.15rem .7rem;cursor:pointer;border:1px solid var(--border);
  background:none;color:var(--muted)}
.kb-edit-save{color:#fff !important;background:var(--accent) !important;
  border-color:var(--accent) !important}
.kb-edit-hint{font-size:.7rem;color:var(--muted)}
.kb-edit-error{font-size:.72rem;color:var(--danger,#c0392b);margin-left:auto}
@media print{ .kb-edit{display:none !important} }
</style>
<script src="/assets/i18n.js?v=__IV__" defer></script>
<script src="/assets/comments.js?v=__V__" defer></script>
<script src="/assets/edit.js?v=__EV__" defer></script>
"""


def _lang_sort_key(lang: str) -> tuple[int, str]:
    return (LANG_PRIORITY.index(lang) if lang in LANG_PRIORITY else len(LANG_PRIORITY), lang)


def render_lang_switcher(langs: dict[str, str], current_path: str) -> str:
    """The switcher on a note page. It also *writes* the choice, under the same
    key the index page reads (both are served from this one origin), so
    switching language while reading is what sets the language everything else
    opens in — there is one preference, not one per page."""
    links = []
    for lang in sorted(langs, key=_lang_sort_key):
        target = langs[lang]
        cls = ' class="active"' if target == current_path else ""
        links.append(
            f'<a href="{html.escape(target)}" data-lang="{html.escape(lang)}"{cls}>'
            f"{html.escape(lang_label(lang))}</a>"
        )
    return (
        f'<div id="kb-lang">{"".join(links)}</div>\n'
        "<script>\n"
        "document.querySelectorAll('#kb-lang a').forEach(function(a){\n"
        "  a.addEventListener('click', function(){\n"
        "    try{ localStorage.setItem('kb-lang', a.dataset.lang); }catch(e){}\n"
        "  });\n"
        "});\n"
        "</script>\n"
    )


def render_rail(crumb: list[str], current: str = "") -> str:
    """The fixed left rail: the way back, where the note is filed, and the
    table of contents the injected script appends below them.

    The back link lives in the rail rather than floating in the corner on its
    own, because near the breakpoint the corner is where the rail itself is.
    Always emitted, even unfiled and even for a note too short to have
    contents, because the rail is what positions the contents.
    """
    parts = ['<a id="kb-back" href="/" data-i18n="rail.back">← 知识库</a>']
    if current:
        parts.append(f'<a id="kb-md" href="/api/export?note={urllib.parse.quote(current)}"'
                     f' data-i18n="rail.markdown" data-i18n-title="rail.markdownTitle"'
                     f' title="导出为 Markdown">↓ Markdown</a>')
    if crumb:
        path = html.escape(" / ".join(crumb))
        parts.append(f'<div id="kb-crumb" title="{path}">{path}</div>')
    return f'<div id="kb-rail">{"".join(parts)}</div>\n'


def render_backlinks_html(srcs: list[str]) -> str:
    items = []
    for src in srcs:
        entry = _BY_PATH.get(src)
        if not entry:
            continue
        items.append(
            f'<li><a href="{html.escape(src)}">{html.escape(entry["title"])}</a></li>'
        )
    if not items:
        return ""
    return (
        '<div id="kb-backlinks">'
        '<div id="kb-backlinks-title" data-i18n="rail.backlinks">引用此页</div>'
        f'<ul>{"".join(items)}</ul>'
        '</div>\n'
    )


def comments_script_version() -> str:
    """Cache-buster for /assets/comments.js.

    A note page is built per request, but the script is now a static asset the
    browser will cache — and during a week of fixing this feature a stale copy
    would have looked exactly like the bug not being fixed. The file's mtime is
    enough, costs one stat, and changes precisely when the file does.
    """
    return _asset_version("comments.js")


def _asset_version(name: str) -> str:
    try:
        return str(int((ASSETS_DIR / name).stat().st_mtime))
    except OSError:
        return "0"


def inject_toc(
    page_html: str,
    langs: dict[str, str] | None = None,
    current_path: str = "",
    crumb: list[str] | None = None,
    backlinks: list[str] | None = None,
) -> str:
    extra = (render_rail(crumb or [], current_path[len(URL_PREFIX):]) + _TOC_INJECT
             + _COMMENT_INJECT.replace("__V__", comments_script_version())
                               .replace("__EV__", _asset_version("edit.js"))
                               .replace("__IV__", _asset_version("i18n.js")))
    if langs and len(langs) > 1:
        extra = render_lang_switcher(langs, current_path) + extra
    if backlinks:
        extra = render_backlinks_html(backlinks) + extra
    return page_html.replace("</body>", extra + "</body>", 1)


# ── HTTP server ───────────────────────────────────────────────────────────────

_MIME: dict[str, str] = {
    ".html":  "text/html; charset=utf-8",
    ".css":   "text/css; charset=utf-8",
    ".js":    "application/javascript; charset=utf-8",
    ".json":  "application/json; charset=utf-8",
    ".png":   "image/png",
    ".jpg":   "image/jpeg",
    ".jpeg":  "image/jpeg",
    ".gif":   "image/gif",
    ".svg":   "image/svg+xml",
    ".ico":   "image/x-icon",
    ".pdf":   "application/pdf",
    ".woff2": "font/woff2",
    ".woff":  "font/woff",
}


def _mime(path: str | Path) -> str:
    return _MIME.get(Path(path).suffix.lower(), "application/octet-stream")


def resolve_in(root: Path, relative: str) -> Path | None:
    """Resolve a request path inside root, or None if it escapes it. The store
    sits outside this repo, so traversal has to be refused explicitly."""
    try:
        target = (root / relative).resolve()
        target.relative_to(root.resolve())
    except (OSError, ValueError):
        return None
    return target


class Handler(BaseHTTPRequestHandler):

    def log_message(self, fmt, *args) -> None:
        pass

    def send_json(self, data: object, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_bytes(self, data: bytes, content_type: str) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_missing(self) -> None:
        self.send_response(HTTPStatus.NOT_FOUND)
        self.end_headers()

    def send_file(self, path: Path | str | None) -> None:
        if path is None or not Path(path).is_file():
            self.send_missing()
            return
        path = Path(path)
        self.send_bytes(path.read_bytes(), _mime(path))

    def _filename(self, path: str, prefix: str) -> str | None:
        """The filename part of an /api/… path, or None if it tries to escape."""
        filename = path[len(prefix):]
        if not filename or "/" in filename or "\\" in filename or filename.startswith("."):
            self.send_json({"ok": False, "error": "invalid filename"}, 400)
            return None
        return filename

    def parse_json_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
            return {}

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path   = urllib.parse.unquote(parsed.path)

        if path == "/api/draft":
            body = self.parse_json_body()
            title = str(body.get("title") or "").strip()
            # Filing is optional: left empty, the drafting agent chooses it from
            # the branches the store already uses.
            classification = str(body.get("classification") or "").strip()
            if not title:
                self.send_json({"ok": False, "error": "要写什么主题"}, 400)
                return
            if not note_llm.ENABLED:
                self.send_json({"ok": False, "error": "没有配置 LLM，写不了"}, 400)
                return
            job = start_draft(title, classification, str(body.get("lang") or "en"),
                              list(body.get("sources") or []),
                              str(body.get("note") or ""))
            self.send_json({"ok": True, "job": {k: v for k, v in job.items()
                                                if k != "sources"}})
            return

        if path == "/api/comments":
            body = self.parse_json_body()
            comment = add_comment(str(body.get("note") or ""),
                                  str(body.get("quote") or ""),
                                  int(body.get("quotePos") if isinstance(body.get("quotePos"), int) else -1),
                                  str(body.get("text") or ""))
            if comment is None:
                self.send_json({"ok": False, "error": "批注内容为空或笔记名不对"}, 400)
                return
            self.send_json({"ok": True, "comment": comment})
            return

        if not path.startswith("/api/drafts/"):
            self.send_missing()
            return
        filename = self._filename(path, "/api/drafts/")
        if filename is None:
            return
        payload, status = accept_draft(filename)
        self.send_json(payload, status)

    def do_PUT(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path   = urllib.parse.unquote(parsed.path)

        if path == "/api/block":
            body = self.parse_json_body()
            payload, status = set_block(
                str(body.get("note") or ""),
                int(body.get("index") if isinstance(body.get("index"), int) else -1),
                str(body.get("html") or ""),
                str(body.get("probe") or ""),
                str(body.get("hash") or ""))
            self.send_json(payload, status)
            return

        if not path.startswith("/api/comments/"):
            self.send_missing()
            return
        comment_id = self._filename(path, "/api/comments/")
        if comment_id is None:
            return
        body = self.parse_json_body()
        note = str(body.get("note")
                   or urllib.parse.parse_qs(parsed.query).get("note", [""])[0])
        updated = update_comment(note, comment_id, str(body.get("text") or ""))
        if updated is None:
            self.send_json({"ok": False, "error": "内容为空，或找不到这条批注"}, 400)
            return
        self.send_json({"ok": True, "comment": updated})

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path   = urllib.parse.unquote(parsed.path)

        if path.startswith("/api/comments/"):
            comment_id = self._filename(path, "/api/comments/")
            if comment_id is None:
                return
            note = urllib.parse.parse_qs(parsed.query).get("note", [""])[0]
            if not delete_comment(note, comment_id):
                self.send_json({"ok": False, "error": "not found"}, 404)
                return
            self.send_json({"ok": True})
            return

        if path.startswith("/api/drafts/"):
            filename = self._filename(path, "/api/drafts/")
            if filename is None:
                return
            draft = DRAFTS_DIR / filename
            if not draft.is_file():
                self.send_json({"ok": False, "error": "not found"}, 404)
                return
            draft.unlink()
            self.send_json({"ok": True})
            return

        if not path.startswith("/api/notes/"):
            self.send_missing()
            return

        filename = self._filename(path, "/api/notes/")
        if filename is None:
            return

        filepath = NOTES_DIR / filename
        if not filepath.is_file():
            self.send_json({"ok": False, "error": "not found"}, 404)
            return

        filepath.unlink()
        reload_index()
        self.send_json({"ok": True, "count": len(INDEX), "languages": _LANGS})

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path   = urllib.parse.unquote(parsed.path)
        qs     = urllib.parse.parse_qs(parsed.query)

        # ── Home page ──────────────────────────────────────────────────────────────
        if path in ("/", "/index.html"):
            self.send_file(BASE_DIR / "index.html")

        # ── Search API ──────────────────────────────────────────────────────────
        elif path == "/api/search":
            q     = qs.get("q",    [""])[0].strip()
            cls   = qs.get("cls",  [""])[0].strip()
            lang  = qs.get("lang", [""])[0].strip()
            limit = int(qs.get("limit", ["50"])[0])

            pool = INDEX
            if cls:
                pool = [e for e in pool if "/".join(e.get("crumb", [])).startswith(cls)]

            if q:
                results, total = do_search(q, limit, pool, lang)
            else:
                pool = sorted(pool, key=lambda e: _MTIMES.get(e["path"], 0.0), reverse=True)
                results = [_result(e, lang) for e in pool[:limit]]
                total = len(pool)

            self.send_json({
                "results":   results,
                "total":     total,
                "count":     len(INDEX),
                "languages": _LANGS,
            })

        # ── Directory tree API ────────────────────────────────────────────────────────
        elif path == "/api/tree":
            self.send_json(_TREE)

        # ── What is worth writing next ────────────────────────────────────────────
        elif path == "/api/topics":
            try:
                self.send_json(note_topics.suggest(NOTES_DIR, int(qs.get("limit", ["8"])[0])))
            except (OSError, ValueError) as error:
                self.send_json({"asked": [], "frequent": [], "new": [],
                                "error": str(error)}, 200)

        # ── Does this topic already exist? ────────────────────────────────────────
        elif path == "/api/topic":
            title = qs.get("title", [""])[0].strip()
            lang = qs.get("lang", ["en"])[0].strip() or "en"
            slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60]
            name = f"{slug}-{lang}.html" if slug else ""
            base = slug
            self.send_json({
                "file": name,
                "clash": topic_clash(name) if name else "",
                "otherHalf": bool(base) and (NOTES_DIR / f"{base}-"
                                             f"{'cn' if lang == 'en' else 'en'}.html").exists(),
                "draft": bool(name) and (DRAFTS_DIR / name).exists(),
            })

        # ── Drafting jobs ─────────────────────────────────────────────────────────
        elif path == "/api/draft":
            self.send_json({"jobs": jobs(), "enabled": note_llm.ENABLED,
                            "model": note_llm.LABEL})

        # ── Drafts waiting to be read ─────────────────────────────────────────────
        elif path == "/api/drafts":
            self.send_json({"drafts": list_drafts()})

        # ── One block's source, for editing ───────────────────────────────────────
        elif path == "/api/block":
            block = get_block(qs.get("note", [""])[0],
                              int(qs.get("index", ["-1"])[0] or -1))
            if block is None:
                self.send_json({"ok": False, "error": "找不到这一段"}, 404)
                return
            self.send_json(dict(block, ok=True))

        # ── Export one note as Markdown ───────────────────────────────────────────
        elif path == "/api/export":
            source = _note_path(qs.get("note", [""])[0])
            if source is None or not source.is_file():
                self.send_json({"ok": False, "error": "找不到这篇笔记"}, 404)
                return
            markdown = note_markdown.to_markdown(
                source.read_text(encoding="utf-8", errors="replace"))
            body = markdown.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/markdown; charset=utf-8")
            # A download rather than a page: the browser would render Markdown as
            # a wall of plain text, and what you want is the file.
            self.send_header("Content-Disposition",
                             f'attachment; filename="{source.stem}.md"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        # ── Comments on a passage ─────────────────────────────────────────────────
        elif path == "/api/comments":
            note = qs.get("note", [""])[0]
            self.send_json({"comments": load_comments(note)})

        # ── Reload index ──────────────────────────────────────────────────────────
        elif path == "/api/reload":
            reload_index()
            self.send_json({"ok": True, "count": len(INDEX), "languages": _LANGS})

        # ── Stored notes (inject TOC) ─────────────────────────────────────────────
        elif path.startswith(URL_PREFIX):
            filepath = resolve_in(NOTES_DIR, path[len(URL_PREFIX):])
            if filepath is None or not filepath.is_file():
                self.send_missing()
                return
            if filepath.suffix == ".html":
                entry = _BY_PATH.get(path)
                langs = entry.get("langs") if entry else None
                crumb = entry.get("crumb") if entry else None
                backlinks = _BACKLINKS.get(path)
                page_html = inject_toc(
                    filepath.read_text(encoding="utf-8"), langs, path, crumb, backlinks
                )
                self.send_bytes(page_html.encode("utf-8"), "text/html; charset=utf-8")
            else:
                self.send_file(filepath)

        # ── Static assets ──────────────────────────────────────────────────────────
        elif path.startswith("/assets/"):
            self.send_file(resolve_in(ASSETS_DIR, path[len("/assets/"):]))

        else:
            self.send_missing()


if __name__ == "__main__":
    if not NOTES_DIR.is_dir():
        raise SystemExit(
            f"笔记目录不存在: {NOTES_DIR}\n"
            "请设置 KNOWLEDGE_HTML_PATH 指向存放笔记 HTML 的目录。"
        )
    reload_index()
    print(f"已从 {NOTES_DIR} 加载 {len(INDEX)} 篇笔记")
    if AUTO_WATCH:
        threading.Thread(target=watch_store, daemon=True).start()
    server = ThreadingHTTPServer((HOST, DEFAULT_PORT), Handler)
    print(f"知识库运行在 http://{HOST}:{DEFAULT_PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
