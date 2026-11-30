# Repository Guidelines

## What this is

`knowledge-manager` serves a personal knowledge base of HTML notes as a searchable, browsable site. **The notes are HTML and nothing else.** There is no Markdown, no pandoc, no conversion pipeline and no build step: the store is read, indexed and served.

Everything in this repo is the reader — `server.py` (stdlib `ThreadingHTTPServer`), `note_index.py` (builds the search index by reading the store), `note_lang.py` (multi-language grouping), `index.html` and `assets/`.

It was called `notes-manager` until August 2026 — GitHub remote included, which is where it differs from paper-notes, still served by `paper-manager.git`. The name was taken at the time by a browser-authored wiki on port 8054; that app was removed, this one kept port 8024, and 8054 is now unassigned. Anything still saying `notes-manager` or `NOTES_*` is stale: the env vars are `KNOWLEDGE_HTML_PATH`, `KNOWLEDGE_WATCH_INTERVAL` and `KNOWLEDGE_AUTO_WATCH`.

## The note store

The notes live outside this repo, in iCloud like every other app's data:

```
~/Library/Mobile Documents/com~apple~CloudDocs/database/knowledge-manager/notes/
```

`KNOWLEDGE_HTML_PATH` overrides it. The store is flat: one `<name>.html` per note at the top level, with images and any other files beside them at whatever relative path the notes reference. Only top-level `*.html` files are indexed; everything else is served as a static file.

A note is added by putting an HTML file in the store, and edited by editing it. Nothing regenerates it and nothing regenerates from it.

Three subdirectories have a meaning, and both get it for free from the rule above — a file under them is **served at its real URL and is not a note**, because the index reads only the top level. `_drafts/` holds what the harness wrote: it can be read in the app exactly as it will look, the watcher does not churn on it, and accepting one is a `mv`. `_comments/` holds one JSON sidecar per note, described below. `_versions/` keeps every previous version of a note under a random name, with `index.json` recording what each one was — see "Versions".

## A note describes itself

The store is the only source of truth, so everything the index needs is read out of each file:

| Read from | Becomes |
|---|---|
| `<title>` | the entry's title |
| `<body>`, tags stripped | the searchable body and result snippets |
| `<meta name="classification" content="a/b/c">` | the crumb, i.e. where the directory tree files it |
| `href="/notes-html/<name>.html"` | outlinks, which invert into the backlinks shown on a page |
| a `-<lang>` filename suffix | grouping into one multi-language entry (see `note_lang.py`) |

**A note is re-filed by editing its own `classification` meta tag** — there is no directory to move it between, and no index to edit. A note with no classification tag sits at the root of the tree.

**Every note carries a language suffix.** In August 2026 the remaining 479 unsuffixed files were renamed — 352 to `-en`, 127 to `-cn` — so the store is now 363 `-en` and 138 `-cn`, and `note_lang` can speak for every file rather than most of them. The language was detected, not guessed: a note with **no CJK at all** is English (342 of them), one above 5% is Chinese (126), and the 11 in between were decided by their opening prose, which is in the note's own language even when the body is full of English terms — `gram-schmidt-orthogonalization` opens in Chinese and went to `-cn`, `database-lock` and `blade-introduction` have Chinese asides in English prose and went to `-en`. The rule agrees with all 22 notes that already declared a language in their filename.

Two traps, both real:

- The rename **rewrites inbound links first**, while the old names still resolve, and matches only where the reference ends (`"` or `#`) so `foo.html` never matches inside `foo-bar.html`. 53 links across 16 files.
- macOS stores filenames **decomposed** (`o` + combining circumflex) while the HTML was written **composed** (`ô`), so a literal comparison renamed `L'Hôpital's rule.html` and left the link to it pointing at nothing. Link rewriting compares NFC-normalised forms. The audit went 29 → 30 errors and back to 29 once that one link was repaired, which is how it was found; the remaining 22 dead targets are Markdown-era and predate all of this.

`_versions/renames-<timestamp>.json` records every old → new pair, so the whole operation is reversible.

**A note declares its language in its filename, and only there.** `anns-en.html` and `anns-cn.html` are one note; `anns.html` beside `anns-cn.html` is two, because an unsuffixed file makes no claim about its language and the index will not guess one. Three notes written before the convention (`anns-benchmark`, `gpu-anns`, `fanns-cardinality-estimation`) were the English half of a pair with no suffix, so they listed twice and switched to nothing; they were renamed to `-en` in August 2026 and the handful of notes linking to them relinked in the same pass. Write the suffix on both halves.

## Serving and the index

Building the whole index means reading every file, which for a few hundred notes takes under 0.1s. That is cheap enough that there is no persisted index and no incremental update path: any change rebuilds the lot, so the index can never drift from the notes. `reload_index()` does the rebuild; a background thread compares a stat-only snapshot of the store every `KNOWLEDGE_WATCH_INTERVAL` seconds (default 5, `KNOWLEDGE_AUTO_WATCH=0` disables) and rebuilds when it differs, which is how an edit made on another device and carried over by iCloud shows up.

Routes: `/` and `/index.html` for the vanilla-JS search UI, `GET /api/search?q=&cls=&lang=&limit=` for token and phrase search, `GET /api/tree` for the category tree, `GET /api/reload` to force a rebuild, `GET /notes-html/*` for a stored note (with TOC, back-link, crumb, language switcher and backlinks injected) or any file beside it, `DELETE /api/notes/<filename>` to delete a note from the store, `GET /api/drafts` / `POST` / `DELETE /api/drafts/<filename>` to list, accept and discard what is parked in `_drafts/`, `GET /api/comments?note=` / `POST /api/comments` / `PUT` / `DELETE /api/comments/<id>?note=` for passage comments, and `GET /api/block?note=&index=` / `PUT /api/block` to read and rewrite one block of a note's source.

## One language, chosen once

The language is a property of the reader, not of each row, so it is chosen once for the whole knowledge base — a switch in the index header, not a pair of chips on every bilingual result. Everything follows from `?lang=` on the search API:

- **A note is presented in that language when it has a version in it, and as filed when it doesn't.** `_result()` takes title, path, crumb and snippet from the *same* file, so the line you read and the file the link opens can never disagree. A note that exists in one language only is never hidden by a preference for another — a preference is not a filter.
- **Search reads every language at once.** `_score()` is the maximum over an entry's variants, so a 中文 query finds a bilingual note whichever language you are reading it in: the match decides that the note is a hit, the preference decides which of its files opens. Before this, only the preferred half of a pair was searchable at all, so half the corpus's 中文 text was dark.
- **`build_index` keeps `variants`**, each language's own title/body/path/crumb, beside the top-level copy of the preferred one. Nothing else had to change: the tree, backlinks, mtimes and `_BY_PATH` all still read the top-level fields.
- **The switcher on a note page writes the same preference** (`localStorage['kb-lang']`, and the notes are served from this same origin), so switching language while reading is also how you set it. It stays on the note page because that is where you want it — what went away is the per-row chips in the index.
- `GET /api/search`, `/api/reload` and the delete route all return `languages`: the codes the store actually holds, most preferred first, with a count each. The index page hides the switch entirely when there are fewer than two, so a single-language store never grows a control that does nothing.

**The switch changes the interface too.** A 中文 reader looking at 中文 notes through an English interface is reading two languages at once for no reason, so `assets/i18n.js` holds every string a reader sees — the index page, the write dialog, the drafts strip, and the furniture injected into a note (`← 知识库`, 目录, 引用此页, 批注, 编辑模式) — keyed off the same `kb-lang`. Static markup carries `data-i18n` / `-ph` / `-title`; anything built in code goes through `kbT('key', {n: 3})`. `<html lang>` follows, so the browser knows too.

Only `en` and `cn` have an interface: a note in a third language still opens, and the app around it stays as it was. The switch **writes back the language it resolved** even when nothing was stored — without that, a fresh browser showed EN as the active chip over a 中文 interface, because the chip falls back to the store's first language while i18n fell back to Chinese.

The `/notes-html/` prefix is named after the build directory it replaced, and it stays that way because every stored note links to its siblings with it.

The crumb and the table of contents share one fixed rail (`#kb-rail`) in the left gutter, and the injected script appends the contents *into* the rail rather than onto `<body>`. That is what keeps a deep path like `engineering / computer-science / tools / shell / tmux` from covering 目录 — the two stack in normal flow, so the crumb's height is whatever it needs. The rail is emitted even for an unfiled note, because it is what positions the contents. Below 1440px there is no gutter: the contents is dropped and the crumb becomes a single truncated badge in the corner.

## It looks like paper-notes

Both apps are places you read long-form notes, so they share one visual language: the palette, the Georgia / Noto Serif SC face and the measured column are copied from `../paper-notes/app.css` rather than reinvented. **`:root` in `assets/style.css` is the canonical copy here — `index.html` repeats it and `_TOC_INJECT` inherits it, so a palette change means editing both files, and ideally paper-notes too.** Everything supports `prefers-color-scheme: dark`, which is exactly why nothing in the injected CSS names a colour of its own.

Two things do not carry over, and both are structural rather than cosmetic:

- **The index keeps its two panes.** paper-notes lists one line per paper with nothing to browse by; this app is browsed by a classification tree, so the tree panel stays and only its dress changes. The tree is a real `role="tree"` widget: `#tree-scroll` is focusable and takes ↑↓ to move, →← to open/close a branch or step in and out of it, Home/End, and Enter/Space to toggle. ↓ from the 筛选 box walks into whatever the filter left behind, and a printable key typed while the tree has focus is handed to the search box, because clicking a row focuses the panel and the keystroke would otherwise vanish. `selectRow()` is the single place selection moves, so a click and an arrow key do the same thing; it debounces the search, since holding ↓ would otherwise fire one request per row passed over. Everything keys off `offsetParent`, which is null both for a collapsed branch and for a row the filter hid — and for every row when the panel itself is hidden below 900px, so the keys go quiet there on their own.
- **The note stylesheet styles bare tags, not a `.paper-note` wrapper.** A note here *is* the document — pandoc output loaded whole — so `h2`, `table` and `code` are styled directly. Pandoc's own `<style>` sits above the link to this file and sets no colours, so these rules win.

`<caption>` is styled alongside `figcaption` and is the way a table carries a title — above the table, where a book prints one and where the element renders by default. It borrows the caption convention minus the italic, since a numbered title (`表 3-0-1`) is a label rather than a remark. `dry-eye-epidemiology-cn.html`, transcribed out of a scanned textbook chapter, is the first note with titled tables.

The heading scale is deliberately flat and nothing is muted, because a note's heading levels are whatever its source used — the tmux note runs `h1`/`h3`/`h5`, so an `h5` is a real section here, not an aside. paper-notes greys out `h4`–`h6`; copying that would grey out half this corpus.

Two notes carry furniture of their own, in their own `<style>` block rather than in `assets/style.css`, because nothing else needs it. `llm-memory-benchmark.html` has a 46-row comparison table with colour-coded cells; those classes are kept and given dark-mode values, and the table scrolls inside its `.table-wrapper` so the page never scrolls sideways. `hnsw-en.html` / `hnsw-cn.html` carry three diagrams as **inline SVG** — the stacked isometric planes the HNSW paper itself draws, with a search descending them; the neighbor-selection heuristic against naive top-M; and a filter disconnecting a navigable graph — drawn with `var(--accent)` and friends rather than as image files, which is what makes them follow the palette into dark mode; `img` gets a white plate under a dark scheme precisely because a raster figure cannot. They sit in `<figure>`/`<figcaption>`, which `style.css` already styles. The one place they go beyond the palette is `--path` and `--hit`, declared in the note's own `<style>` with a dark-mode pair, because the route a search takes and the element it lands on both need to read *against* the accent and the palette has only one. The geometry was generated by running the algorithm rather than drawn by hand, but the SVG in the note is the artifact now — same rule as the note itself, nothing behind it.

## Exporting to Markdown

`↓ Markdown` in the rail downloads the note as a `.md` file (`GET /api/export?note=`, `Content-Disposition: attachment` — a browser would otherwise render Markdown as a wall of plain text). `note_markdown.py` does the same for one note or the whole store from the command line.

This is not the Markdown pipeline coming back. Nothing here writes into the store and nothing is generated *from* the Markdown; the HTML is still the note. What the converter refuses to do is lose things quietly, so the three kinds of content Markdown cannot spell are passed through as HTML rather than dropped: **formulas** keep their own `\(…\)` and `\[…\]` exactly as written (re-spelling them as `$…$` would be a guess about the reader's renderer, and this store has notes where `$` is a shell variable), **inline SVG figures** go through verbatim since GFM allows inline HTML and the three diagrams in the HNSW note *are* the note, and **`<sup>` citations** stay as tags because Markdown has no superscript. Filing and provenance become YAML front matter.

Checked against the note that exercises everything: 628 distinct words in `hnsw-en.html`, **0 missing** from its Markdown; three `<svg>` blocks in and three out; tables as pipe tables, headings, nested lists and inline code all converted. One bug worth not reintroducing — `_inline` collapses runs of whitespace, which is right for prose and put an entire pseudo-code listing on one line, so `<pre>` goes through `_verbatim` instead.

## Comments on a passage

Select text in a note and 批注 appears; the remark is stored, the passage is marked, and clicking the mark shows it again. paper-notes (8035) has the same gesture for asking a model about a passage — here it is a note to yourself.

**A comment is never merged into the note.** A note is an HTML file and nothing else, and a remark about a paragraph is not part of the paragraph: merging it in would put it into the search index, into the classification tree, and into the diff between the two language halves. So comments live in `_comments/<note>.json`, one sidecar per note, in a directory the index does not read — no database, and iCloud syncs them the way it syncs the notes. The sidecar is written through a temporary file in the same directory, because iCloud is watching this tree and would sync a half-written one; an empty sidecar is deleted rather than left as `{"comments": []}`.

**The behaviour lives in `assets/comments.js`**, served as a real file rather than injected as a Python string. It was a string until August 2026, and the doubling of every backslash between the two languages caused four separate bugs — a form feed where `\frac` was meant, a literal newline inside a JS string literal, and two invalid-escape `SyntaxWarning`s — before the file was pulled out. `String.fromCharCode(92)` and `String.fromCharCode(0xFFFC)`, which existed only to dodge that doubling, are now just `'\\'` and `'\uFFFC'`. What stays inline beside the injection is the `<style>` block, which has no escaping to get wrong. The tag carries `?v=<mtime>`: a note page is built per request but the script is now cached like any asset, and during a week of fixing this feature a stale copy would have looked exactly like the bug not being fixed.

**Anchoring is paper-notes' algorithm**, and it has to be: the note's text with whitespace collapsed plus a map back into the DOM, the recorded offset preferred over a plain search (a short quote occurs many times and the first is rarely the one you read), and one `<mark>` per intersecting text node, because a selection routinely spans elements and a single wrapper is impossible. Wrapping splits text nodes, so the nodes are collected before any of them is touched.

**A formula is one character in that index**, U+FFFC. It has to be: MathJax replaces the source with an `<mjx-container>` whose descendants are glyph elements plus a hidden MathML copy, so its `textContent` has nothing to do with what was written and everything to do with whether MathJax has run yet — a quote taken across one was never found again, and the comment landed in the orphan list with no mark drawn. The pandoc wrapper `<span class="math">` survives typesetting and is matched either way, so the atom is stable before and after the library loads. Two consequences: the **quote is read out of the index, not out of `sel.toString()`**, so both ends of the anchor speak the same alphabet (the selection string over rendered math is MathJax's glyph text, which matches nothing later); and a formula is underlined by a class on the element rather than by a wrapper, since wrapping one would break MathJax's own markup. Selecting a formula on its own works and stores a quote of exactly one atom — disambiguated by the recorded offset, which is the one case where an edit that shifts offsets could re-anchor it to a different formula.

Where it differs is what happens when the passage is gone. paper-notes skips such a quote quietly; a note here is edited in place constantly, so a comment whose text can no longer be found is **listed under the note as orphaned**, with the passage it was written about. Losing the remark *and* the sentence it was about is the one outcome worth engineering against.

**A comment can be edited** from the same popup that shows it — 编辑 turns it back into the writing box, prefilled, and the row then reads 编辑于 rather than the creation time. Writing and editing share one `editor()`: the same layout, the same formula preview, the same ⌘↵. **The quote is never touched by an edit.** Changing what you said about a passage is not the same as changing which passage it is about, and re-anchoring on save would silently move the mark out from under you.

**A comment can carry formulas**, in `\(…\)`, `\[…\]`, `$$…$$` — and, in a comment only, single `$…$`. The note bodies keep the stricter rule, because most single-`$` spans *in this store* are `$PATH` and `$HOME` (llm-chat-manager's measurement on its own corpus, adopted by review-manager); a comment is prose you are writing now, and `$x$` there means what it looks like. That is done by rewriting the comment text to `\(…\)` before typesetting rather than by reconfiguring MathJax's delimiters, which are global to the page and may already be running for the note. A pair must close on the same line and **hug its content**: without that, `export $PATH and $HOME` reads as one math span from the first dollar to the second, which is the whole reason the strict rule exists. `\$` is a literal dollar. Ten cases are checked in `inlineDollar` — `$x$`, `$a + b$`, `$PATH`/`$HOME`, prices, escapes, a pair spanning a newline. **MathJax is fetched only when something actually needs typesetting**: 290 of the 501 notes never load it, and a comment feature must not make every one of them pull a megabyte from a CDN — so the library loads on the first formula and, if the fetch fails, the LaTeX simply stays readable as source. The composer keeps the raw LaTeX (a textarea is in MathJax's skip list) with a preview underneath that appears only once a delimiter is typed, because an unbalanced `\frac` reads fine as source and renders as nothing, and you want to know which you have before saving.

**Display math is lifted out of the `white-space: pre-wrap` flow.** A comment body preserves newlines, so the ones fencing a `$$…$$` block were kept as line breaks *and* the block added MathJax's own ~1em margins on top: two comments with two formulas and no blank line between them read as double-spaced. `bodyHtml()` puts each block in its own `div` and drops the newline on either side, which the block now stands in for, and the container's default margin is trimmed to match. It scans by index rather than by regex, because matching the bracket delimiters here would mean four levels of backslash between the Python string and the RegExp.

Two bugs found while building this, both worth not reintroducing:

- `e.target.closest(...)` **throws when the event target is not an Element** — a mouseup can land on the document itself — and it takes the whole handler with it, so the 批注 button silently never appears. `within()` and `closestMark()` walk to an element first.
- Clicking a mark showed the comment and then **immediately hid it again**. `mouseup` defers its work with `setTimeout(…, 0)` so the browser has finished updating the selection; a click fires mouseup *then* click, so the deferred callback ran after the popup had opened, saw that clicking had collapsed the selection, and closed it. `mouseup` now returns early on a mark, and a collapsed selection closes only the 批注 tip — whether an open comment closes is the click handler's decision, and it runs later.
- That early return then ate the *next* comment: a drag which merely **ends** over an existing highlight is a new selection, not a click, and bailing on it meant that once a passage was marked, commenting on anything overlapping it silently did nothing — no 批注 button, no feedback. It is now gated on the selection being collapsed. This is the one to remember, because it only appears on the *second* comment in a region and so survives any test that makes one.

Quotes saved before a formula counted as one character carry a plain space where the formula was, so they can never match the index again. Rather than migrate the stored files, `lenient()` gives a second attempt in which whitespace and U+FFFC stand in for each other — which is also the right answer when a note is edited around a formula. Ten real comments on `product-quantization-cn`, spanning both eras, anchor with zero orphans.

And the one that actually made the feature look dead: **the text index is rebuilt for every comment, not once per paint.** Wrapping a match calls `splitText`, which invalidates every later entry of a map computed up front — so the second comment's `setStart` threw on a node that no longer held that offset, the exception escaped `forEach`, and every comment after the first silently failed to appear, including the one just saved. Measured on ten real comments: 1 of 10 painted before, 10 of 10 after. Each comment is also painted inside its own `try`, so one unpaintable comment costs the others nothing but its own place in the orphan list. A note is a few thousand characters, so walking it once per comment costs nothing worth measuring.

**Printing.** The rail is `position: fixed`, and a fixed box takes no part in print flow — it is painted once over whatever sits beneath it. At paper widths (~816px) the narrow branch applies, so the crumb collapsed into the top-left corner and printed across the first paragraphs. The rail, the language switcher and the comment popup are all hidden under `@media print`, `body`'s padding-top is reset, and figures, tables and code blocks get `break-inside: avoid`. One trap: **a printer drops background colours**, so a comment highlight never reaches paper on its own — removing its `box-shadow` too left a commented passage with no mark at all. Marks print as a solid `border-bottom` instead, which is drawn as content; links in these notes are dotted, so the two stay apart.

Known limitation: overlapping comments nest their marks, since a later range can cover words already wrapped. Clicking where several overlap opens the innermost.

## Versions

The store holds one version of a note and nothing behind it, so an in-place edit used to be the end of whatever was there. `note_versions.archive()` copies the old file into `_versions/` before every overwrite — the block editor and the drafter both call it — and `index.json` records the note it came from, its title, a hash, its size and why it was replaced. Identical text is never filed twice.

**The names are random for a second reason.** A drafting agent researches with `Read`, `Glob` and `Grep` over anything it can reach, which is what lets it cross-reference the rest of the store and is worth keeping. But a run asked to draft *X* will find the existing *X* and quietly write a revision of it instead of researching: measured once at **2 tool calls against 30**, producing a note that opened by explaining what it had changed since the last draft. A version filed as `7f3a…c1.html` is still readable and still greppable — nothing is hidden — but its name and its place in the tree no longer offer it up as "the note about this topic".

```bash
python3 note_versions.py                              # everything kept, oldest first
python3 note_versions.py hnsw-en.html                 # one note's history
python3 note_versions.py --retire <note>              # archive it and take it out of the store
```

## Editing a block in place

Editing is behind **编辑模式**, a toggle in the rail, and it starts off. With it off a note behaves exactly as it did before — a double-click selects a word, which is what a double-click means. With it on, the page carries a rule along its top edge, blocks show a mark in the margin on hover, and double-clicking any paragraph, heading, list item, table cell or code block turns it into a text box holding **that block's source**; ⌘↵ or 保存 writes it back into the file, Esc or 取消 puts it back. The gesture is double-click because single-click and a drag already belong to the comment layer, and the affordance is a quiet rule in the margin on hover, because a note is for reading.

The mode persists across notes (`localStorage['kb-edit']`), because editing is usually more than one paragraph in one file, and switching it off cancels an edit in progress rather than leaving a textarea stranded in the page.

**A real double-click selects the word under the cursor.** The handler shipped with a guard that bailed when anything was selected — meant to keep an editor from opening over a selection someone was about to comment on — and it therefore never fired for a human, only for the synthetic events in the test, which create no selection. It now clears that selection and dismisses the 批注 tip the comment layer raises over it, because the deferred mouseup that shows the tip runs before the dblclick handler. The cost is that double-clicking a word no longer selects it for a comment; drag over it instead.

**What is edited is the source, read back from the file — never what is on screen.** Once MathJax has run, the DOM under a paragraph is `mjx-container` elements that bear no resemblance to the `\(x\)` that was written; editing the rendering would mean saving MathJax's output over the author's markup. So `GET /api/block?note=&index=` returns the block's own bytes and `PUT /api/block` replaces exactly that span, leaving every other byte of the file untouched — an identity rewrite is byte-identical, which is the property the whole design turns on.

`_BlockFinder` (stdlib `HTMLParser`, positions from `getpos()`) records the inner span of every block element in document order; the browser numbers the same tags in the same order, skipping anything this app injected — a block counted inside the rail or the backlinks would shift every index after it.

**Two preconditions, because this store syncs from other devices and is edited by hand:**

- the file's hash must match the one the page was built from, so an edit made here cannot silently overwrite one that arrived over iCloud;
- the block the browser counted must be the block the server found, checked by comparing the opening 60 characters. The browser fixes up malformed markup and the parser does not, so the numbering *can* drift — and a drifted index would write into the wrong paragraph, which is the one failure worth refusing rather than risking.

Both refuse with 409 and change nothing. Saving reindexes, so search reflects the edit immediately; comments whose passage the edit destroyed become orphans and say so, rather than moving.

## The note harness

`server.py` is still only the reader. Beside it sit four modules that *write* — and every rule they follow was borrowed from a sibling that learned it the hard way.

**`note_check.py` is the floor, and it has no model in it.** It returns a **list of specific faults rather than a verdict**, because `note_draft.py` hands them to the model verbatim and asks it to fix exactly those; a draft told only that it failed rewrites the parts that were fine. It is the same check a note already in the store is held to, which is the point — paper-notes' `check_draft` carries the reason in its docstring: *a model asked to grade its own output grades it generously*, so the judge has to live outside the model. Every threshold was measured against the 501 stored notes rather than picked: `<title>`, `classification`, the stylesheet link and MathJax-wherever-math-is-used hold for all 501, so they are errors; external images hold for all but 6, and heading *ids* line up in only 2 of 11 pairs, so those are warnings or absent. Pair rules — equal `<h2>` count, equal filing, an en/cn length ratio inside 0.7–3.0, formula counts within 20% — come from the same measurement: healthy pairs sit at 1.23–2.41, and the one broken pair (`hopkins-statistic`, whose 中文 half is a fragment with 0 headings against 5) is 3.86. Running it over the store today reports **29 errors and 7 warnings**, nearly all of them dead `/notes-html/` links inherited from the Markdown era.

**`note_llm.py`** is paper-notes' two backends, trimmed: an OpenAI-compatible endpoint over stdlib `urllib`, or the local Claude Code CLI headless (`--output-format json`, so an error is distinguishable from a reply; `--resume`, so a revise round does not resend the source). `agent()` adds the mode drafting actually runs in, and it **inverts** what paper-notes does. Over there the drafter may fetch only from an allow-list of preprint hosts, because a paper lives at known addresses. A topic note's sources are wherever they are, so **research is open here** — search and fetch as it likes, nothing curates the reading — and the control moved to the far end: `--output-format stream-json --verbose` emits every `tool_use` with its input, so what a note was written from is **observed rather than self-reported**. A model can forget to declare a page it read, or cite one it never opened; it cannot fetch without the fetch appearing in that stream.

Two tools stay off, and the second was measured rather than assumed. **Write/Edit/NotebookEdit**, because a draft becomes a note by being moved into the store by hand and an agent that can write files can skip that. And **Bash** — with `WebFetch` denied `127.0.0.1`, the agent's very next move was `Bash curl -s http://127.0.0.1:8024/…`; it walked straight around the deny and was stopped only by Bash being unavailable. Every other manager on this machine is an unauthenticated localhost service, so that deny has to hold, and it does not hold without this. `KNOWLEDGE_AGENT_BLOCK` overrides the list. Both spellings of the loopback are denied, `127.0.0.1` and `*.localhost`, because Caddy serves every app under both.

**Provenance is a gate rule, not a prompt.** `check_sourcing` requires that a drafted note record what it was written from (`<meta name="drafted-from">`, stamped by the harness from the tool stream, and it survives the move into the store), that every reference be cited in the body — an uncited reference did not contribute — and that **every URL in the reference list be one the agent actually opened**. That last one is what a prompt cannot do: a model will produce a plausible reference for a page it never read, and only comparing the citations against the observed fetches catches it. URLs are matched with scheme, `www.`, query and trailing slash normalised away, so the two spellings of one page do not read as two.

**`note_translate.py` keeps the two halves from drifting**, which is the failure research-domain-manager designed against when it made its languages one document. Same machinery: **shield → rewrite → polish blind → guard**. Formulas, code, inline SVG, `id=` attributes and `/notes-html/` targets become `[[K7]]` tokens before the model sees them — shielding the ids is what makes both halves keep the *same* anchors. The prompt asks for 重写, not 对译, and names the tics, because 「翻译」 produced English sentences wearing Chinese words over there and would here. The polish pass never sees the source, since a translator holding the original cannot get out from under its syntax — and it is **discarded rather than trusted** if a token is lost or invented or the length leaves 0.7–1.3×. A section-at-a-time split on `<h2>` is not just for context size: it is what keeps the heading counts equal, which is the invariant `note_check` then enforces.

**What the gate measures is what the drafts optimise, so it measures legibility too.** The first drafted note came in at **8.3 citations per 1000 characters** against ≤0.6 in every hand-written note here — one citation per 120 characters, a citation on nearly every sentence — and it read as a pile of sourced facts with nothing joining its sections. Nothing in the harness ever asked for that: the sourcing rules require provenance and honest citation, not per-sentence anchoring. But citation was the only thing checked, and the sentences that carry an argument ("this is why the next section matters", "the two disagree about…") come from understanding rather than from any one page, so a model told to write from the material *and nothing else* leaves them out. Three changes followed, all measured against the store rather than guessed:

- the brief now says **cite claims, not sentences** — a number, a result, an attribution, a contested point — and says explicitly that the uncited connective sentences must still be written;
- the brief requires the note to open with what the thing is and what question it answers, in the author's own voice and uncited, and every section to say what it is for and how it follows from the one before;
- `check_style` holds the **register**: a reference someone rereads in three years, not an essay. No authorial announcements ("值得记住", "关键在于", "the key point is"), no first person or personal ranking, no reader-directed commentary, and **a trade-off written as a trade-off rather than as a battle** — not "攻击"/"死掉"/"撞上一堵墙" but "在什么条件下代价变得不可接受". The brief carries the same rules at length, plus: match the strength of a claim to its evidence and say which kind it is (a cited measurement, the source's own conclusion, common practice, your inference); where sources disagree or use different configurations, say the evidence does not settle it rather than smoothing it into one clean statement; and prefer observation → mechanism → implication over claim → evidence → restatement.
- The narrative instruction that produced this was **mine and it was wrong**. "Every section opens by saying how it follows from the one before" and "end where the argument ends" pushed the drafts into an essay register — measured, the store's own notes (`anns-cn`, `ivf-index`, `gpu-anns-cn`) carry **0** such markers, while the draft written under that brief carried 11, and so does `hnsw-cn`, which the same hand wrote. A gate that measured only citations could not see it. The brief now says logical organisation is the goal and literary cohesion is not, and that a paragraph may simply state a definition, a measurement or an unresolved discrepancy without a closing line.
- `check_prose` enforces both conventions the structural checks could not see: **citation density above 3.0 per 1000 characters is an error** (hand-written notes: 0.0–0.6, the drafted one 7.0), and a `-cn` note using full-width `，。` is an error (measured: 0 full-width across every hand-written 中文 note, 322 in the drafted one). Both apply to drafted notes only, so the store's existing notes are untouched, and both are errors rather than warnings because only errors are fed back into the revise loop.

**`note_draft.py`** is paper-notes' loop — draft → clean → check → hand the named faults back, three rounds — over the free agentic turn. `--source` is optional and gives *seeds*, not a boundary; with none at all the agent researches from nothing but the title. Measured on "Product Quantization" with no seeds: 43 tool calls, 24 fetches, 10 references, 63 inline citations, gate passed on the first round, and every cited URL was one the tool stream shows it opening. A draft that never passes is still kept, with its faults named, never passed off as finished.

The language of the note is set by **the turn the model answers, not by the system prompt**: the first free-research draft came back in 中文 under an English brief, because the user turn the harness builds was Chinese for every language. `_OPENING` now carries both.

Nothing here publishes. Everything lands in `_drafts/`, and accepting one is the only step that makes it a note — by hand with `mv`, or from the strip described below.

**Drafts are shown in the index but never merged into it.** `_drafts/` is served and unindexed, so a draft appears in no search result and no tree row — which also means it would sit there forgotten, so the index page carries a strip above the results listing what is parked, each row with the verdict `note_check` gives it and how many sources it recorded. A row that failed the gate says so, and lists the faults, *before* you open it. 丢弃 arms on the first click and acts on the second, the same idiom as the delete button in a result row: it throws away an hour of an agent's research and there is no getting it back. 收进笔记库 does **not** confirm — moving a file into the store is undone by deleting it from the store, so a second click there is a tax on the action you take every time. **Drafting a topic that already exists** does not overwrite anything. The draft lands in `_drafts/` beside the note, the dialog says so *before* the run starts (`GET /api/topic` on the topic field, debounced), and the strip repeats it. Three cases, and the middle one is why filename equality is not enough:

| what is there | what happens |
|---|---|
| `hnsw-cn.html`, same name | draft parks beside it; accept refused |
| `ivf-index.html`, **no language suffix** | no filename collision — but accepting `ivf-index-en.html` beside it makes **two index entries**, not two halves of one note, so accept is refused with the fix (rename the old one to `-<lang>.html`) |
| the other half, `hnsw-en.html` for a `-cn` draft | fine, and said so: the two will pair |
| a draft of the same name already parked | replaced, with the old one archived to `_versions/` first |

`accept_draft` **refuses to land on an existing filename** rather than overwrite: the store holds 490 hand-written notes, and a draft sharing a name is a coincidence, not a new version.

**The dialog suggests what to write.** `note_topics.py` reads the store for concepts it keeps naming but has never written down, in three lists the write dialog offers as chips — click one and it fills the topic:

- **asked for** — a `/notes-html/…` link whose target does not exist is a note someone already decided should exist. Links whose target *does* exist under another name are stale links rather than wanted topics, and the comparison has to run on a normalised form to tell them apart: a Markdown-era link reads `document_object_model.html` while the note is `document-object-model-en.html`, so underscores, hyphens and case are folded, and titles are checked as well as filenames. Getting that wrong put *document object model* — a note that exists — at the top of the suggestions. Nine such links were repaired in August 2026, which is how the store went from 22 dead targets to 15; a stale link is now resolved to the half matching the linking note's own language where both exist.
- **talked about** — a concept named across many notes with none of its own: CPU (19), ANN (11), LID (9), SSD (9), QPS (7), DiskANN (5). Document frequency, not raw count, because a term used forty times in one note is that note's subject rather than a gap.
- **newly arrived** — what the most recent 25 notes introduced and nothing older mentions: BigVectorBench, PCA, SVD. Fewer mentions by construction, so ranked separately rather than drowned by the second list.

Every filter was added after reading the output, which is the only way to tell a concept from a section heading. A term is **covered** when it appears *inside* an existing title or filename rather than only when it equals one — `IVF` is covered by *IVF Index*, `Cardinality Estimation` by `fanns-cardinality-estimation`; without that the top of the list was things already written. A term that is mostly a heading in the notes using it is a section name (Proof, Example, Basic Concepts), structural words are listed outright because `TODO` is nobody's topic, `APIs` folds into `API`, and a fragment like `Neighbor Search` yields to `Approximate Nearest Neighbor Search`.

**The same pipeline runs from the page.** `＋ 写一篇` in the header opens a dialog — topic, language, classification — **optional**: offered from the tree so a new note does not land under a near-miss of an existing branch, and left empty the agent files it itself, optional seed sources one per line, and a line of extra instruction. `POST /api/draft` queues it and returns; the page polls `GET /api/draft` while a job is queued or running and stops when nothing is. A drafting run is minutes of an agent, so there is **one worker**: two agentic runs at once contend for the same machine and neither the note nor the timing is better for it. The job list is in memory only — a finished draft is already a file in `_drafts/` and appears in the strip below, so a restart losing the queue loses nothing anyone was waiting on. Seeds are a starting point and not a boundary, which is why that field can be left empty too. **Filing left blank is answered by the agent**, which has just read the material: it is given every branch the store uses (581 of them, every depth), told to reuse one where it fits because a near-miss of an existing branch is worse than a new one, and told to answer with `CLASSIFICATION: a/b/c` on its own line before the body. `_take_classification` lifts that line out, lowercases it, strips anything that is not a path character and caps the depth at six; if the model does not answer with one, the note files at the root rather than the run failing. **A new branch is allowed** — refusing one would mean never writing about anything the store has not covered — but the prompt asks for a leaf under an existing parent, and until now that was the only thing holding: the code accepted any path at all, including `biology/genomics/pangenome` with no parent in the store, and silently truncated a nine-segment path to six. Now `new_branch()` reports the shallowest prefix nobody uses yet, the run prints （已有分支）/（新叶子）/（新开分支 …）, the depth cap says when it truncated instead of doing it quietly, and the drafts strip carries `新分支 …` on any draft that filed somewhere no note lives. Nothing is blocked; nothing is silent. Measured: asked for *Reservoir Sampling* with no filing, it chose `engineering/computer-science/data-structures-and-algorithms/algorithm` — a branch that already existed — and the line did not leak into the body. It is a modal rather than a strip in the column because the form is a detour from reading and the page underneath should stay where it was; it closes on ✕, on the backdrop and on Esc, and that Esc listener is registered in the capture phase so it does not also disarm a delete button or shut a comment popup on its way past.

```bash
python3 note_check.py                                    # audit the store
python3 note_check.py hnsw-en.html                       # one note, and its pair
python3 note_translate.py hnsw-en.html --to cn           # write the other half
python3 note_draft.py --title "…" --classification a/b/c --lang en \
    --source paper.txt --source https://… --source note:ivf-index.html
```

## Development

```bash
PORT=8024 python3 server.py
KNOWLEDGE_HTML_PATH=/tmp/some-notes PORT=8924 python3 server.py   # against a scratch store
```

Stdlib only, no pip dependencies, no build. There is no test suite; validate by starting the server and checking `/api/tree`, `/api/search?q=...` and a note page with `curl`, and run `python3 note_check.py` after touching anything that writes a note. When changing multilingual behaviour, test a pair such as `hybrid-retrieval-en.html` / `hybrid-retrieval-cn.html`.

## The Markdown era, and what it left behind

Until August 2026 a note was Markdown in `~/…/CloudDocs/workspace/knowledge/notes/`, pandoc built it into a flat `notes-html/` directory in this repo, and `assets/search-index.json` held the index. `migrate_from_markdown.py` moved that build output into the store, and folded back the one thing the index held that the notes did not — 15 notes had been re-filed by hand after generation, so their `classification` said `chats` while the index knew better. Rebuilding the index from the migrated store reproduces the old one exactly: same 542 entries, crumbs, titles, languages, outlinks and bodies.

The Markdown tree still exists in iCloud and is still its own git repo; it is simply no longer read. `notes-html/` and `assets/search-index.json` are also still on disk, gitignored, as a way back. Deleting all three is safe once the store has proven itself.

Gone with the pipeline: `notes_to_html.py`, `notes_watch.py`, `search_index.py`, `update_chat_index.py`, the `launchd/` watcher and daily-summary agents, and the ingestion scripts that wrote Markdown (`arxiv_to_note.py`, `rewrite_chat_to_note.py`, `gpt_export_to_markdown.py`, `gemini_export_to_markdown.py`, `gpt_export_to_notes.py`, `daily_notes_summary.py`). Also gone is the `category` (paper/note) distinction: it was read from Markdown front matter, and the paper notes it marked moved to `../paper-notes/` in August 2026.

## Chat transcripts live in llm-chat-manager

The Markdown-era ingestion scripts turned exported ChatGPT conversations into notes, so the store carried a `chats` branch and, after hand re-filing, a scatter of transcripts under real topics. All of it was removed in August 2026: 17 notes that were conversations rather than notes — dialogue turns (`class="msg-user"` / `<p>You:</p>`), an `Exported:` header, a `chatgpt.com/c/` source link or the ChatGPT Exporter footer. llm-chat-manager (8065) holds every conversation you have had, so a transcript here was a second, worse copy.

What survived that pass is the line to hold: a note *written* from a chat answer is a note, and stays. What comes back through iCloud with `You:` and `ChatGPT:` in it does not belong here.

## Paper notes live in paper-notes

A note whose subject is one specific paper is not a knowledge-base note — it belongs on that paper's record in `../paper-notes/` (port 8035), beside the paper's metadata and PDF. Notes *about a topic* that happen to cite papers stay here.

## Coding Style

Python 3 stdlib-first, matching what is already here: 4-space indent, `Path` for filesystem paths, type hints on public helpers, concise docstrings for non-obvious behaviour. UI strings and server-side messages are Chinese, as they already are; code comments are English.
