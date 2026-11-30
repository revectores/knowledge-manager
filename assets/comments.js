// Passage comments on a note page. Injected into every stored note by
// server.py's inject_toc(); the palette and layout live in the <style> block
// beside that injection, and the storage is one JSON sidecar per note under
// _comments/ in the store. See AGENTS.md, "Comments on a passage".
//
// This used to be a Python string inside server.py. It was moved out in
// August 2026 after the backslash doubling between the two languages caused
// four separate bugs: a form feed where \frac was meant, a real newline
// inside a JS string literal, and two invalid-escape SyntaxWarnings. A regex
// is hard enough to read once.

(function(){
  var T = function(k, v){ return window.kbT ? window.kbT(k, v) : k; };
  // Anchoring is paper-notes' (8035): the note's text with whitespace collapsed
  // plus a map back into the DOM, the recorded offset preferred over a plain
  // search because a short quote occurs many times, and one <mark> per
  // intersecting text node because a selection routinely spans elements.
  //
  // What is different here: a note in this store is edited in place, constantly.
  // So a comment whose passage can no longer be found is NOT dropped quietly —
  // it is listed under the note as orphaned, with what it was written about.
  var note = decodeURIComponent(location.pathname.split('/').pop());
  var comments = [], tip, pop, pending = null;

  function api(path, options){
    return fetch(path, options).then(function(r){ return r.json(); });
  }
  function esc(s){ return (s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;')
    .replace(/>/g,'&gt;'); }
  // U+FFFC stands for a formula inside a stored quote; on its own it would
  // render as an empty box.
  // Display math is a block of its own. Left inside white-space:pre-wrap, the
  // newlines that fence it in the source are *kept* as line breaks and then
  // stack on top of the block's own margins — which is why a comment with two
  // $$…$$ blocks and no blank lines still read as double-spaced. So each block
  // is lifted into its own div, and the newline on either side of it, which the
  // block itself now stands in for, is dropped.
  //
  // Scanned by index rather than by regex: a hand-written scan says plainly
  // what it is looking for, where the equivalent pattern needs three kinds of
  // escaping to match a backslash-bracket.
  // Single `$…$` is math **in a comment**, and only there. The note bodies keep
  // the stricter rule — most single-$ spans in this store are $PATH and $HOME —
  // so rather than reconfigure MathJax's delimiters, which are global to the
  // page and may already be loaded and running for the note, the comment text
  // is rewritten to the unambiguous form before it is typeset. A pair has to
  // close on the same line and hold something; a backslash before a dollar
  // makes it literal.
  function inlineDollar(text){
    var out = '', i = 0;
    while (i < text.length){
      if (text[i] === BS && text[i + 1] === '$'){ out += '$'; i += 2; continue; }
      if (text[i] !== '$'){ out += text[i]; i++; continue; }
      var close = -1;
      for (var j = i + 1; j < text.length; j++){
        if (text[j] === '\n') break;
        if (text[j] === BS){ j++; continue; }
        if (text[j] === '$'){ close = j; break; }
      }
      var inner = close < 0 ? '' : text.slice(i + 1, close);
      // The pair must hug its content. Without that, `export $PATH and $HOME`
      // reads as one math span from the first dollar to the second — the exact
      // failure that keeps single-$ switched off for the note bodies. `$x$` and
      // `$a + b$` are unaffected; a stray dollar with a space beside it is left
      // as a dollar.
      if (close < 0 || !inner.trim() || /^\s|\s$/.test(inner)){
        out += '$'; i++; continue;
      }
      out += BS + '(' + inner + BS + ')';
      i = close + 1;
    }
    return out;
  }
  function needsMath(s){ return hasMath(s) || inlineDollar(s || '') !== s; }
  function bodyHtml(text){
    text = text || '';
    var out = '', i = 0;
    while (i < text.length){
      var dollar = text.indexOf('$$', i);
      var bracket = text.indexOf(BS + '[', i);
      var start = dollar < 0 ? bracket : (bracket < 0 ? dollar : Math.min(dollar, bracket));
      if (start < 0) break;
      var closing = (start === dollar) ? '$$' : BS + ']';
      var close = text.indexOf(closing, start + 2);
      if (close < 0) break;                       // unbalanced: leave it as source
      var end = close + closing.length;
      out += esc(inlineDollar(text.slice(i, start).replace(/\s+$/, '')))
           + '<div class="kb-display">' + esc(text.slice(start, end)) + '</div>';
      i = end;
      while (i < text.length && (text[i] === '\n' || text[i] === '\r')) i++;
    }
    return out + esc(inlineDollar(text.slice(i)));
  }
  function quoteHtml(s){
    return esc(s).split(ATOM).join('<span class="kb-formula">' + T('comment.formula') + '</span>');
  }

  // Formulas in a comment. Two rules, both borrowed rather than invented:
  //
  // - Only the backslash-paren and backslash-bracket forms and $$…$$ count.
  //   A single $ is deliberately not a delimiter here,
  //   because most single-$ spans in this store are $PATH and $HOME — the lesson
  //   llm-chat-manager (8065) measured on its own corpus and review-manager
  //   (8067) took as its default.
  // - MathJax is fetched only when something needs typesetting. 290 of the 501
  //   notes never load it, and a comment must not make every one of them pull a
  //   megabyte from a CDN. If the fetch fails, the LaTeX simply stays readable
  //   as source, which is what review-manager does too.
  //
  var BS = '\\', mathReady = null;          // a single backslash
  function hasMath(s){
    s = s || '';
    return s.indexOf(BS + '(') >= 0 || s.indexOf(BS + '[') >= 0 || s.indexOf('$$') >= 0;
  }
  function mathjax(){
    if (window.MathJax && window.MathJax.typesetPromise)
      return Promise.resolve(window.MathJax);
    if (mathReady) return mathReady;
    mathReady = new Promise(function(resolve){
      var s = document.createElement('script');
      s.src = 'https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-chtml-full.js';
      s.async = true;
      s.onload = function(){
        var startup = window.MathJax && window.MathJax.startup;
        var ready = (startup && startup.promise) || Promise.resolve();
        ready.then(function(){ resolve(window.MathJax); });
      };
      s.onerror = function(){ resolve(null); };
      document.head.appendChild(s);
    });
    return mathReady;
  }
  function typeset(el){
    if (!el || !hasMath(el.textContent)) return;
    mathjax().then(function(mj){
      if (mj && mj.typesetPromise) mj.typesetPromise([el]).catch(function(){});
    });
  }
  function root(){ return document.body; }
  // An event target is not always an Element — a mouseup can land on the
  // document itself, and Document has no closest(), so calling it there throws
  // and takes the whole handler with it.
  function within(target, selector){
    var el = target && target.nodeType === 1 ? target
           : (target && target.parentElement) || null;
    return !!(el && el.closest(selector));
  }
  function closestMark(target){
    var el = target && target.nodeType === 1 ? target
           : (target && target.parentElement) || null;
    return el ? el.closest('mark.kb-note-mark,.kb-math-mark') : null;
  }

  var FURNITURE = '#kb-rail,#kb-lang,#kb-backlinks,#kb-comment-pop,#kb-comment-tip,'
                + '#kb-orphans,script,style';
  // A rendered formula is not text. MathJax replaces the source with an
  // <mjx-container> whose descendants are glyph elements plus a hidden MathML
  // copy, so its textContent has nothing to do with what was written and
  // everything to do with whether MathJax has run yet. A quote taken across one
  // could never be found again — which is the bug this fixes.
  //
  // So a formula counts as ONE character in the index: U+FFFC, the object
  // replacement character. The pandoc wrapper <span class="math"> survives
  // typesetting and is matched either way, so a comment saved before the
  // library loads still anchors after it does.
  var ATOM = '\uFFFC';
  function isFormula(el){
    return el.nodeName === 'MJX-CONTAINER'
        || (el.classList && el.classList.contains('math'));
  }
  function textIndex(){
    var map = [], norm = '';
    (function walk(node){
      if (node.nodeType === 3){
        var v = node.nodeValue;
        for (var i = 0; i < v.length; i++){
          if (/\s/.test(v[i])){ if (norm.endsWith(' ')) continue; norm += ' '; }
          else norm += v[i];
          map.push([node, i]);
        }
        return;
      }
      if (node.nodeType !== 1) return;
      if (node.closest(FURNITURE)) return;
      if (isFormula(node)){ norm += ATOM; map.push([node, -1]); return; }
      for (var c = node.firstChild; c; c = c.nextSibling) walk(c);
    })(root());
    return {norm: norm, map: map};
  }
  // A quote saved before a formula counted as one character has a plain space
  // where the formula was; one saved after has U+FFFC. Rather than migrate the
  // stored files, let either stand in for the other on the second attempt —
  // which is also the right answer if a note is edited around a formula.
  function lenient(norm, needle){
    var escaped = needle.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    var pattern = escaped.split(/[\s￼]+/).filter(Boolean)
                         .join('[\\s\\uFFFC]+');
    if (!pattern) return -1;
    try {
      var found = norm.match(new RegExp(pattern));
      return found ? found.index : -1;
    } catch (e) { return -1; }
  }
  function lenientLength(norm, needle, at){
    var escaped = needle.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    var pattern = escaped.split(/[\s￼]+/).filter(Boolean).join('[\\s\\uFFFC]+');
    try {
      var found = norm.slice(at).match(new RegExp('^(?:' + pattern + ')'));
      return found ? found[0].length : 0;
    } catch (e) { return 0; }
  }
  function inRange(range, node, off){
    try {
      return off === -1 ? range.intersectsNode(node)
                        : range.comparePoint(node, off) === 0;
    } catch (e) { return false; }
  }
  function clearMarks(){
    document.querySelectorAll('mark.kb-note-mark').forEach(function(m){
      var parent = m.parentNode;
      while (m.firstChild) parent.insertBefore(m.firstChild, m);
      parent.removeChild(m);
      parent.normalize();
    });
    document.querySelectorAll('.kb-math-mark').forEach(function(el){
      el.classList.remove('kb-math-mark');
      el.removeAttribute('data-id');
    });
  }
  function paint(){
    clearMarks();
    var orphans = [];
    comments.forEach(function(c){
      // The index is rebuilt for every comment on purpose. Wrapping a match
      // calls splitText, which invalidates every later entry of a map computed
      // once up front: the second comment's setStart then throws on a node that
      // no longer holds that offset, the exception escapes forEach, and every
      // comment after the first silently fails to appear — including the one
      // just saved. A note is a few thousand characters, so walking it once per
      // comment costs nothing worth measuring.
      var index = textIndex();
      var needle = (c.quote || '').replace(/\s+/g, ' ').trim();
      if (!needle) { orphans.push(c); return; }
      try {
      var at = (c.quotePos >= 0 && index.norm.startsWith(needle, c.quotePos))
        ? c.quotePos : index.norm.indexOf(needle);
      if (at < 0) at = lenient(index.norm, needle);
      if (at < 0){ orphans.push(c); return; }
      var span = index.norm.startsWith(needle, at) ? needle.length
               : (lenientLength(index.norm, needle, at) || needle.length);
      var s = index.map[at], e = index.map[Math.min(at + span, index.map.length) - 1];
      var range = document.createRange();
      if (s[1] === -1) range.setStartBefore(s[0]); else range.setStart(s[0], s[1]);
      if (e[1] === -1) range.setEndAfter(e[0]); else range.setEnd(e[0], e[1] + 1);
      // Collect first: wrapping splits text nodes and would disturb a live walk.
      var inside = [], scan = document.createTreeWalker(root(), NodeFilter.SHOW_TEXT);
      for (var n = scan.nextNode(); n; n = scan.nextNode()){
        var host = n.parentElement;
        if (!host || host.closest(FURNITURE)) continue;
        if (host.closest('.math,mjx-container')) continue;  // the atom is marked whole
        if (range.intersectsNode(n)) inside.push(n);
      }
      inside.forEach(function(n){
        var from = n === s[0] ? s[1] : 0;
        var to = n === e[0] ? e[1] + 1 : n.nodeValue.length;
        if (to <= from) return;
        var target = n;
        if (to < target.nodeValue.length) target.splitText(to);
        if (from > 0) target = target.splitText(from);
        var mark = document.createElement('mark');
        mark.className = 'kb-note-mark';
        mark.dataset.id = c.id;
        mark.title = c.text.slice(0, 120);
        target.parentNode.insertBefore(mark, target);
        mark.appendChild(target);
      });
      // A formula cannot be wrapped without breaking MathJax's own markup, so
      // it is underlined in place instead.
      index.map.slice(at, at + span).forEach(function(entry){
        if (entry[1] !== -1) return;
        entry[0].classList.add('kb-math-mark');
        entry[0].dataset.id = c.id;
      });
      } catch (error) {
        // One unpaintable comment must not cost the others their marks.
        orphans.push(c);
      }
    });
    showCount(orphans);
  }
  function showCount(orphans){
    var rail = document.getElementById('kb-rail');
    var el = document.getElementById('kb-comments-count');
    if (comments.length && rail){
      if (!el){
        el = document.createElement('div');
        el.id = 'kb-comments-count';
        rail.appendChild(el);
      }
      el.textContent = T('rail.comments', {n: comments.length})
        + (orphans.length ? T('rail.orphaned', {n: orphans.length}) : '');
    } else if (el) el.remove();

    var box = document.getElementById('kb-orphans');
    if (box) box.remove();
    if (!orphans.length) return;
    // The note was edited and these passages are gone. Losing the remark with
    // the sentence it was about would be the worst outcome, so they are shown.
    box = document.createElement('div');
    box.id = 'kb-orphans';
    box.innerHTML = '<div id="kb-orphans-title">' + T('comment.orphans') + '</div><ul>'
      + orphans.map(function(c){
          return '<li><blockquote>' + quoteHtml(c.quote) + '</blockquote>' + bodyHtml(c.text)
            + ' <button data-del="' + c.id + '" class="kb-del-orphan">' + T('comment.delete') + '</button></li>';
        }).join('') + '</ul>';
    document.body.appendChild(box);
    typeset(box);
    box.querySelectorAll('[data-del]').forEach(function(b){
      b.addEventListener('click', function(){ remove(b.dataset.del); });
    });
  }
  function place(el, rect){
    el.style.display = 'block';
    var top = window.scrollY + rect.bottom + 8;
    var left = Math.min(window.scrollX + rect.left,
                        window.scrollX + document.documentElement.clientWidth
                          - el.offsetWidth - 12);
    el.style.top = top + 'px';
    el.style.left = Math.max(8, left) + 'px';
  }
  function hideTip(){
    if (tip) tip.style.display = 'none';
    pending = null;
  }
  function hide(){
    hideTip();
    if (pop) pop.style.display = 'none';
  }
  // One form for writing a comment and for editing one: same layout, same
  // formula preview, same keys. They differ only in what `onSave` does.
  function editor(rect, quote, initial, onSave){
    pop.innerHTML = '<blockquote>' + quoteHtml(quote) + '</blockquote>'
      + '<textarea placeholder="' + T('comment.write') + '"></textarea>'
      + '<div class="kb-preview"></div>'
      + '<div class="kb-row"><button class="kb-primary" data-save>' + T('comment.save')
      + '</button><button data-cancel>' + T('comment.cancel') + '</button></div>';
    place(pop, rect);
    var area = pop.querySelector('textarea');
    var preview = pop.querySelector('.kb-preview');
    area.value = initial || '';
    // The box stays raw LaTeX — a textarea is in MathJax's skip list — with the
    // rendering underneath, and only once a delimiter is typed: an unbalanced
    // \frac reads fine as source and renders as nothing, so you want to see
    // which of the two you have before saving. review-manager (8067) again.
    var timer;
    function refresh(){
      if (!needsMath(area.value)) { preview.classList.remove('on'); return; }
      preview.innerHTML = bodyHtml(area.value);
      preview.classList.add('on');
      typeset(preview);
    }
    area.addEventListener('input', function(){
      clearTimeout(timer);
      timer = setTimeout(refresh, 250);
    });
    refresh();                       // an edit opens with its formulas already shown
    area.focus();
    area.setSelectionRange(area.value.length, area.value.length);
    pop.querySelector('[data-cancel]').onclick = hide;
    pop.querySelector('[data-save]').onclick = function(){
      var text = area.value.trim();
      if (text) onSave(text);
    };
    // ⌘/Ctrl+Enter saves, since the textarea swallows plain Enter.
    area.addEventListener('keydown', function(e){
      if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) pop.querySelector('[data-save]').click();
      if (e.key === 'Escape') hide();
    });
  }
  function compose(rect){
    editor(rect, pending.quote, '', function(text){
      api('/api/comments', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({note: note, quote: pending.quote,
                              quotePos: pending.pos, text: text})})
        .then(function(r){
          if (!r.ok) return;
          comments.push(r.comment);
          hide();
          window.getSelection().removeAllRanges();
          paint();
        });
    });
  }
  function remove(id){
    api('/api/comments/' + encodeURIComponent(id) + '?note=' + encodeURIComponent(note),
        {method:'DELETE'}).then(function(r){
      if (!r.ok) return;
      comments = comments.filter(function(c){ return c.id !== id; });
      hide();
      paint();
    });
  }
  function open(id, rect){
    var c = comments.filter(function(x){ return x.id === id; })[0];
    if (!c) return;
    var when = c.edited ? T('comment.edited', {t: c.edited.replace('T', ' ')})
                        : (c.created || '').replace('T', ' ');
    pop.innerHTML = '<blockquote>' + quoteHtml(c.quote) + '</blockquote>'
      + '<div class="kb-body">' + bodyHtml(c.text) + '</div>'
      + '<div class="kb-row"><button data-edit>' + T('comment.edit') + '</button>'
      + '<button class="kb-danger" data-del>' + T('comment.delete') + '</button>'
      + '<span class="kb-when">' + esc(when) + '</span></div>';
    place(pop, rect);
    typeset(pop.querySelector('.kb-body'));
    pop.querySelector('[data-del]').onclick = function(){ remove(c.id); };
    pop.querySelector('[data-edit]').onclick = function(){
      editor(rect, c.quote, c.text, function(text){
        api('/api/comments/' + encodeURIComponent(c.id),
            {method:'PUT', headers:{'Content-Type':'application/json'},
             body: JSON.stringify({note: note, text: text})})
          .then(function(r){
            if (!r.ok) return;
            c.text = r.comment.text;
            c.edited = r.comment.edited;
            paint();          // the marks carry the text as their tooltip
            open(c.id, rect);  // and you are left looking at what you wrote
          });
      });
    };
  }

  function init(){
    tip = document.createElement('div');
    tip.id = 'kb-comment-tip';
    tip.innerHTML = '<button type="button">' + T('comment.add') + '</button>';
    pop = document.createElement('div');
    pop.id = 'kb-comment-pop';
    document.body.appendChild(tip);
    document.body.appendChild(pop);
    // A click inside the popup is the popup's own business and must not reach
    // the document handler below. An action that re-renders the popup — 编辑 is
    // the one — detaches the very button that was clicked, so by the time the
    // document sees the event `target.closest('#kb-comment-pop')` is null, the
    // handler concludes the click landed outside, and hides the editor it had
    // just opened. Testing for the textarea is not enough to catch this: the
    // element is there, the popup is simply display:none.
    pop.addEventListener('click', function(e){ e.stopPropagation(); });

    document.addEventListener('mouseup', function(e){
      // A *click* on a mark belongs to the click handler below, which opens
      // that comment; left to run, this one would defer past it and — the click
      // having collapsed the selection — close the popup it just opened. But a
      // drag that merely *ends* over a mark is a new selection, and bailing on
      // it meant that once a passage was highlighted, commenting on anything
      // overlapping it silently did nothing.
      var live = window.getSelection();
      if (closestMark(e.target) && (!live || live.isCollapsed)) return;
      if (within(e.target, '#kb-comment-pop,#kb-comment-tip')) return;
      setTimeout(function(){
        var sel = window.getSelection();
        // Only the tip: whether an open comment should close is the click
        // handler's decision, and it runs after this one.
        if (!sel || sel.isCollapsed || !sel.rangeCount) { hideTip(); return; }
        var range = sel.getRangeAt(0);
        // Read the quote out of the index rather than out of the selection
        // string, so both ends of the anchor speak the same alphabet — a
        // formula is one U+FFFC either way. sel.toString() over rendered math
        // returns MathJax's glyph text, which matches nothing afterwards.
        var index = textIndex(), from = -1, to = -1;
        for (var k = 0; k < index.map.length; k++){
          if (!inRange(range, index.map[k][0], index.map[k][1])) continue;
          if (from < 0) from = k;
          to = k + 1;
        }
        var quote = from < 0 ? '' : index.norm.slice(from, to).trim();
        var plain = quote.split(ATOM).join('').trim();
        if (!quote || (plain.length < 2 && quote.indexOf(ATOM) < 0)) { hideTip(); return; }
        pending = {quote: quote, pos: from};
        pop.style.display = 'none';
        place(tip, range.getBoundingClientRect());
      }, 0);
    });
    tip.querySelector('button').addEventListener('click', function(e){
      e.preventDefault();
      var sel = window.getSelection();
      var rect = sel.rangeCount ? sel.getRangeAt(0).getBoundingClientRect()
                                : tip.getBoundingClientRect();
      tip.style.display = 'none';
      compose(rect);
    });
    document.addEventListener('click', function(e){
      var mark = closestMark(e.target);
      if (mark){ tip.style.display='none'; open(mark.dataset.id, mark.getBoundingClientRect()); return; }
      if (!within(e.target, '#kb-comment-pop,#kb-comment-tip,.kb-del-orphan')) hide();
    });
    document.addEventListener('keydown', function(e){ if (e.key === 'Escape') hide(); });

    api('/api/comments?note=' + encodeURIComponent(note)).then(function(data){
      comments = data.comments || [];
      if (comments.length) paint();
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
