// Edit one block of a note in place. Injected into every stored note by
// server.py's inject_toc(); the server side is get_block/set_block, which
// rewrite that block's span of the file and leave every other byte alone.
//
// What is edited is the block's SOURCE, fetched from the file — not what is on
// screen. Once MathJax has run, the DOM under a paragraph is mjx-containers and
// bears no resemblance to the \(x\) that was written, so editing the rendered
// text would mean saving MathJax's output back over the author's markup.

(function(){
  var T = function(k, v){ return window.kbT ? window.kbT(k, v) : k; };
  var TAGS = 'p,h1,h2,h3,h4,h5,h6,li,blockquote,pre,figcaption,dd,dt,td,th';
  // Everything this app injects. A block inside it is not part of the note and
  // must not be counted, or every index after it points at the wrong paragraph.
  var FURNITURE = '#kb-rail,#kb-lang,#kb-backlinks,#kb-orphans,#kb-comment-pop,'
                + '#kb-comment-tip,.kb-edit,script,style';
  var note = decodeURIComponent(location.pathname.split('/notes-html/')[1] || '');
  var editing = null, hash = '', mode = false;

  // Edit mode is a deliberate state, not a hidden gesture. It persists across
  // notes (localStorage, same key everywhere) because editing is usually more
  // than one paragraph in one file, and it starts off: double-click has a
  // meaning of its own — selecting a word — and taking that over unasked is
  // what made the editor feel like a trap.
  function setMode(on) {
    mode = !!on;
    document.body.classList.toggle('kb-editing', mode);
    var button = document.getElementById('kb-edit-toggle');
    if (button) {
      button.classList.toggle('on', mode);
      button.textContent = T(mode ? 'edit.modeOn' : 'edit.modeOff');
      button.setAttribute('aria-pressed', mode ? 'true' : 'false');
    }
    try { localStorage.setItem('kb-edit', mode ? '1' : ''); } catch (e) {}
    if (!mode && editing) close(editing.el, editing.original);
  }

  function blocks(){
    return Array.prototype.filter.call(
      document.querySelectorAll(TAGS), function(el){ return !el.closest(FURNITURE); });
  }
  function probeOf(el){
    return (el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 60);
  }
  function api(path, options){
    return fetch(path, options).then(function(r){ return r.json(); });
  }

  function open(el, index){
    if (editing) close(editing.el, editing.original);
    api('/api/block?note=' + encodeURIComponent(note) + '&index=' + index)
      .then(function(data){
        if (!data.ok) return;
        hash = data.hash;
        var original = el.innerHTML;
        // Taken before the textarea replaces the content: it is what the server
        // compares against the block it found, so it has to describe the
        // paragraph as it was, not the editor now standing in for it.
        var probe = probeOf(el);
        var box = document.createElement('div');
        box.className = 'kb-edit';
        box.innerHTML = '<textarea spellcheck="false"></textarea>'
          + '<div class="kb-edit-row"><button class="kb-edit-save">' + T('edit.save')
          + '</button><button class="kb-edit-cancel">' + T('edit.cancel') + '</button>'
          + '<span class="kb-edit-hint">' + T('comment.keys') + '</span>'
          + '<span class="kb-edit-error"></span></div>';
        el.innerHTML = '';
        el.appendChild(box);
        editing = {el: el, index: index, original: original, probe: probe};

        var area = box.querySelector('textarea');
        area.value = data.html;
        // Tall enough for what is in it, so a long paragraph does not open as a
        // two-line slot you have to scroll inside.
        area.style.height = Math.min(60, Math.max(4, area.value.split('\n').length + 3)) + 'em';
        area.focus();
        area.setSelectionRange(area.value.length, area.value.length);

        box.querySelector('.kb-edit-cancel').onclick = function(){
          close(el, original);
        };
        box.querySelector('.kb-edit-save').onclick = function(){ save(el, index, area, box); };
        area.addEventListener('keydown', function(e){
          if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) save(el, index, area, box);
          if (e.key === 'Escape') close(el, original);
        });
      });
  }

  function close(el, html){
    el.innerHTML = html;
    editing = null;
    typeset(el);
  }

  function save(el, index, area, box){
    var error = box.querySelector('.kb-edit-error');
    error.textContent = '';
    api('/api/block', {method: 'PUT', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({note: note, index: index, html: area.value,
                            probe: editing ? editing.probe : '', hash: hash})})
      .then(function(r){
        if (!r.ok){ error.textContent = r.error || T('edit.failed'); return; }
        hash = r.hash;
        close(el, r.html);
      })
      .catch(function(){ error.textContent = T('edit.failed'); });
  }

  // MathJax is already on the page for any note that uses it; a block that
  // gained a formula on a note that had none is left as source rather than
  // pulling the library in mid-edit.
  function typeset(el){
    if (window.MathJax && window.MathJax.typesetPromise)
      window.MathJax.typesetPromise([el]).catch(function(){});
  }

  function init(){
    if (!note) return;
    var rail = document.getElementById('kb-rail');
    if (rail) {
      var button = document.createElement('button');
      button.id = 'kb-edit-toggle';
      button.type = 'button';
      button.title = T('edit.modeTitle');
      button.addEventListener('click', function(){ setMode(!mode); });
      var markdown = document.getElementById('kb-md');
      rail.insertBefore(button, markdown ? markdown.nextSibling : rail.firstChild);
    }
    var stored = '';
    try { stored = localStorage.getItem('kb-edit') || ''; } catch (e) {}
    setMode(!!stored);

    var list = blocks();
    list.forEach(function(el, index){
      el.classList.add('kb-editable');
      el.addEventListener('dblclick', function(e){
        if (!mode) return;                    // reading: let the word be selected
        if (editing && editing.el === el) return;
        e.preventDefault();
        // A real double-click selects the word under the cursor, so a guard on
        // "nothing is selected" never passes outside a synthetic test — which is
        // exactly how this shipped broken. Clear that selection instead, and
        // dismiss the 批注 tip the comment layer has just raised over it: the
        // deferred mouseup that shows it runs before this handler.
        var sel = window.getSelection && window.getSelection();
        if (sel) sel.removeAllRanges();
        var tip = document.getElementById('kb-comment-tip');
        if (tip) tip.style.display = 'none';
        var fresh = blocks().indexOf(el);          // recount: an edit may have changed the shape
        editing = null;
        open(el, fresh < 0 ? index : fresh);
      });
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
