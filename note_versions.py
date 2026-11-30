#!/usr/bin/env python3
"""Keep every previous version of a note, under a name that says nothing.

Two jobs in one directory, and the second one is why the names are random.

**History.** The store holds one version of a note and nothing behind it, so an
in-place edit — by hand, through the block editor, or by a drafting run — used
to be the end of what was there before. Every overwrite now copies the old file
into `_versions/` first, and `index.json` records what it was.

**Invisibility to a drafting agent.** The agent researches with `Read`, `Glob`
and `Grep` over anything it can reach, which is what makes it able to
cross-reference the rest of the store — and that is worth keeping. But a run
asked to draft *X* will find the existing *X* and quietly write a revision of it
instead of researching: measured once, 2 tool calls against 30, and a note that
opened by explaining what it had changed since the last draft. A version filed
as `7f3a…c1.html` is still readable and still greppable, but nothing about its
name or its place in the tree offers it up as "the note about this topic".

Neither the index nor the watcher reads this directory: only top-level `*.html`
is a note.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import shutil
from datetime import datetime
from pathlib import Path

from note_check import STORE

VERSIONS = STORE / "_versions"
MANIFEST = VERSIONS / "index.json"


def _load() -> list[dict]:
    try:
        data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return data.get("versions", []) if isinstance(data, dict) else []


def _save(versions: list[dict]) -> None:
    VERSIONS.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"versions": versions}, ensure_ascii=False, indent=1)
    temporary = MANIFEST.with_suffix(".json.tmp")
    temporary.write_text(payload, encoding="utf-8")
    temporary.replace(MANIFEST)


def archive(path: Path, reason: str = "") -> str:
    """Copy a note into the version store. Returns the id it was filed under."""
    if not path.is_file():
        return ""
    source = path.read_text(encoding="utf-8", errors="replace")
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    versions = _load()
    for entry in versions:
        if entry.get("sha") == digest[:16] and entry.get("note") == path.name:
            return str(entry["id"])          # this exact text is already kept
    VERSIONS.mkdir(parents=True, exist_ok=True)
    identifier = secrets.token_hex(8)
    shutil.copyfile(path, VERSIONS / f"{identifier}.html")
    title = ""
    start = source.find("<title>")
    if start >= 0:
        title = source[start + 7: source.find("</title>", start)].strip()
    versions.append({
        "id": identifier,
        "note": path.name,
        "title": title,
        "sha": digest[:16],
        "bytes": len(source.encode("utf-8")),
        "archived": datetime.now().isoformat(timespec="seconds"),
        "reason": reason,
    })
    _save(versions)
    return identifier


def dedupe() -> int:
    """Drop entries that repeat a (note, text) pair, keeping the earliest.

    Needed once because the comparison in `archive` read the full digest while
    the entry stored its first 16 characters, so nothing ever matched and every
    archive of unchanged text filed another copy.
    """
    seen: set[tuple[str, str]] = set()
    kept, dropped = [], 0
    for entry in sorted(_load(), key=lambda v: v.get("archived", "")):
        key = (entry.get("note", ""), entry.get("sha", ""))
        if key in seen:
            (VERSIONS / f"{entry['id']}.html").unlink(missing_ok=True)
            dropped += 1
            continue
        seen.add(key)
        kept.append(entry)
    if dropped:
        _save(kept)
    return dropped


def history(note: str = "") -> list[dict]:
    versions = _load()
    if note:
        versions = [v for v in versions if v.get("note") == note]
    return sorted(versions, key=lambda v: v.get("archived", ""))


def retire(path: Path, reason: str = "") -> str:
    """Archive a note and remove it from the store — the note stops existing as
    a note, and every byte of it is still here."""
    identifier = archive(path, reason)
    if identifier:
        path.unlink()
    return identifier


if __name__ == "__main__":
    import sys

    args = sys.argv[1:]
    if args and args[0] == "--retire":
        for name in args[1:]:
            target = Path(name) if Path(name).is_file() else STORE / name
            print(f"{target.name} → _versions/{retire(target, 'retired by hand')}.html")
        raise SystemExit(0)
    if args and args[0] == "--dedupe":
        print(f"删掉 {dedupe()} 条重复版本。")
        raise SystemExit(0)
    if args and args[0] == "--archive":
        for name in args[1:]:
            target = Path(name) if Path(name).is_file() else STORE / name
            print(f"{target.name} → _versions/{archive(target, 'archived by hand')}.html")
        raise SystemExit(0)
    rows = history(args[0] if args else "")
    if not rows:
        print("版本库是空的。")
    for v in rows:
        print(f"{v['archived']}  {v['id']}  {v['bytes']:>7}B  {v['note']:<34}{v.get('reason','')}")
