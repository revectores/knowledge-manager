// The interface language, which follows the note language.
//
// The switch in the header picks which half of a bilingual note opens; it now
// also picks the language of the app around it, because a 中文 reader looking at
// 中文 notes through an English interface — or the reverse — is reading two
// languages at once for no reason. One preference, one key: `kb-lang`, the same
// one the switcher on a note page writes, so a language chosen while reading
// carries back to the index and to every note after it.
//
// Anything a reader sees goes in this table. A string built in code (a count, a
// filename) takes {placeholders}; `kbT('drafts.head', {n: 3})` fills them.

(function () {
  var STRINGS = {
    // ── the index page ──
    'app.title':        {cn: '笔记知识库',        en: 'Knowledge Base'},
    'app.reload':       {cn: '↻ 重载',            en: '↻ Reload'},
    'app.reloadBusy':   {cn: '↻ …',               en: '↻ …'},
    'app.reloadTitle':  {cn: '重新加载索引',       en: 'Rebuild the index'},
    'app.write':        {cn: '＋ 写一篇',          en: '＋ Write one'},
    'app.writeTitle':   {cn: '用当前 pipeline 起草一篇笔记',
                         en: 'Draft a note with the current pipeline'},
    'app.search':       {cn: '搜索笔记…',          en: 'Search notes…'},
    'app.loadFailed':   {cn: '加载失败',           en: 'Failed to load'},
    'tree.head':        {cn: '目录',               en: 'Contents'},
    'tree.filter':      {cn: '筛选分类…',          en: 'Filter categories…'},
    'tree.all':         {cn: '全部笔记',           en: 'All notes'},
    'tree.label':       {cn: '分类目录',           en: 'Category tree'},

    'status.notes':     {cn: '{n} 篇笔记',         en: '{n} notes'},
    'status.reloaded':  {cn: '{n} 篇笔记（已重载）', en: '{n} notes (reloaded)'},
    'status.results':   {cn: '{n} 条结果',         en: '{n} results'},
    'status.inCategory':{cn: '{n} 篇',             en: '{n} notes'},
    'status.searchFor': {cn: ' · 搜索“{q}”',       en: ' · search “{q}”'},
    'status.capped':    {cn: '（显示前 {n} 条）',   en: ' (first {n} shown)'},
    'status.none':      {cn: '无结果',             en: 'No results'},
    'status.emptyCat':  {cn: '此分类下无笔记',      en: 'No notes in this category'},

    // ── drafts strip ──
    'drafts.head':      {cn: '草稿 {n} 篇 · 读过再收进笔记库',
                         en: '{n} drafts · read one before accepting it'},
    'drafts.accept':    {cn: '收进笔记库',          en: 'Accept'},
    'drafts.acceptTitle':{cn: '把草稿移进笔记库',   en: 'Move the draft into the store'},
    'drafts.acceptBad': {cn: '这篇草稿没有通过校验', en: 'This draft did not pass the check'},
    'drafts.drop':      {cn: '丢弃',               en: 'Discard'},
    'drafts.dropConfirm':{cn: '确定丢弃？',         en: 'Discard it?'},
    'drafts.clean':     {cn: '校验通过',            en: 'passes'},
    'drafts.problems':  {cn: '{n} 个问题',          en: '{n} problems'},
    'drafts.sources':   {cn: ' · {n} 个来源',       en: ' · {n} sources'},
    'drafts.noSources': {cn: ' · 没有来源记录',     en: ' · no sources recorded'},
    'drafts.newBranch': {cn: ' · 新分支 {p}',       en: ' · new branch {p}'},
    'drafts.collides':  {cn: '同名笔记已存在，收不进去',
                         en: 'a note of that name already exists'},
    'drafts.failed':    {cn: '失败',               en: 'failed'},

    // ── writing a note ──
    'write.head':       {cn: '写一篇笔记',          en: 'Write a note'},
    'write.close':      {cn: '关闭',               en: 'Close'},
    'write.topic':      {cn: '主题',               en: 'Topic'},
    'write.topicPh':    {cn: '例如 Product Quantization', en: 'e.g. Product Quantization'},
    'write.lang':       {cn: '语言',               en: 'Language'},
    'write.cls':        {cn: '归类（可空，留空则由 agent 按现有目录树决定）',
                         en: 'Filing (optional — left empty, the agent chooses from the tree)'},
    'write.clsPh':      {cn: '留空 → agent 归类',   en: 'empty → the agent files it'},
    'write.src':        {cn: '起点材料（可空，一行一个：链接、文件路径，或 note:文件名）',
                         en: 'Seed material (optional, one per line: a URL, a path, or note:filename)'},
    'write.note':       {cn: '额外交代（可空）',     en: 'Anything else to tell it (optional)'},
    'write.notePh':     {cn: '例如 侧重工程实现',    en: 'e.g. lean on the engineering side'},
    'write.go':         {cn: '开始写',             en: 'Start'},
    'write.queued':     {cn: '排队中…',            en: 'queued…'},
    'write.needTopic':  {cn: '要写什么主题',        en: 'A topic is required'},
    'write.failed':     {cn: '开始失败',           en: 'Could not start'},
    'write.noLLM':      {cn: '没有配置 LLM',        en: 'no model configured'},
    'topic.same':       {cn: '⚠ {f} 已经在笔记库里，写完也收不进去（先删掉或改名）',
                         en: '⚠ {f} is already in the store — the draft cannot be accepted over it'},
    'topic.unsuffixed': {cn: '⚠ 已有 {b}.html，没有语言后缀：收进去会变成两条，不是一篇的两半',
                         en: '⚠ {b}.html exists without a language suffix — accepting this would make '
                             + 'two entries, not two halves of one note'},
    'topic.otherHalf':  {cn: '已有另一半 {f}，这一篇会和它配成一对',
                         en: 'the other half {f} exists — this one will pair with it'},
    'topic.draft':      {cn: '草稿区已经有 {f}，会被替换（旧稿存进版本库）',
                         en: 'a draft {f} is already parked — it will be replaced (the old one is kept '
                             + 'in _versions)'},

    'topic.suggest':    {cn: '还没写过的题目',       en: 'Not written yet'},
    'topic.asked':      {cn: '有人链过', en: 'linked to'},
    'topic.frequent':   {cn: '{n} 篇提到', en: 'in {n} notes'},
    'topic.new':        {cn: '最近才出现', en: 'newly introduced'},
    'topic.none':       {cn: '暂时没有建议',           en: 'nothing to suggest'},

    'job.queued':       {cn: '排队中',             en: 'queued'},
    'job.running':      {cn: '正在写…',            en: 'writing…'},
    'job.done':         {cn: '写好了',             en: 'done'},
    'job.refused':      {cn: '没有写',             en: 'refused'},
    'job.failed':       {cn: '失败',               en: 'failed'},
    'job.seeds':        {cn: ' · {n} 份起点材料',   en: ' · {n} seed sources'},
    'job.problems':     {cn: ' · {n} 个问题',       en: ' · {n} problems'},

    'note.delete':      {cn: '删除笔记',            en: 'Delete note'},
    'note.deleteArm':   {cn: '删除？',             en: 'Delete?'},
    'note.deleteAgain': {cn: '再次点击删除，按 Esc 取消',
                         en: 'Click again to delete, Esc to cancel'},
    'note.deleteFailed':{cn: '删除失败',            en: 'Delete failed'},

    // ── the furniture injected into a note page ──
    'rail.back':        {cn: '← 知识库',            en: '← Knowledge base'},
    'rail.markdown':    {cn: '↓ Markdown',         en: '↓ Markdown'},
    'rail.markdownTitle':{cn: '导出为 Markdown',    en: 'Export as Markdown'},
    'rail.toc':         {cn: '目录',               en: 'Contents'},
    'rail.backlinks':   {cn: '引用此页',            en: 'Links here'},
    'rail.comments':    {cn: '批注 {n} 条',         en: '{n} comments'},
    'rail.orphaned':    {cn: '（{n} 条找不到原文）', en: ' ({n} unanchored)'},

    'comment.add':      {cn: '批注',               en: 'Comment'},
    'comment.write':    {cn: '写点什么…',           en: 'Write something…'},
    'comment.save':     {cn: '保存',               en: 'Save'},
    'comment.cancel':   {cn: '取消',               en: 'Cancel'},
    'comment.delete':   {cn: '删除',               en: 'Delete'},
    'comment.edit':     {cn: '编辑',               en: 'Edit'},
    'comment.edited':   {cn: '编辑于 {t}',          en: 'edited {t}'},
    'comment.orphans':  {cn: '找不到原文的批注',     en: 'Comments whose passage is gone'},
    'comment.formula':  {cn: '公式',               en: 'formula'},
    'comment.keys':     {cn: '⌘↵ 保存 · Esc 取消',  en: '⌘↵ save · Esc cancel'},

    'edit.modeOn':      {cn: '✎ 编辑模式：开',      en: '✎ Edit mode: on'},
    'edit.modeOff':     {cn: '✎ 编辑模式：关',      en: '✎ Edit mode: off'},
    'edit.modeTitle':   {cn: '打开后双击段落可以就地改它的源码',
                         en: 'When on, double-click a block to edit its source'},
    'edit.save':        {cn: '保存',               en: 'Save'},
    'edit.cancel':      {cn: '取消',               en: 'Cancel'},
    'edit.failed':      {cn: '保存失败',            en: 'Save failed'},
  };

  function current() {
    var stored = '';
    try { stored = localStorage.getItem('kb-lang') || ''; } catch (e) {}
    // Only en and cn have an interface. A note in a third language still opens;
    // the app around it stays in the language it was in.
    return stored === 'en' ? 'en' : (stored === 'cn' ? 'cn' : 'cn');
  }

  function translate(key, values) {
    var entry = STRINGS[key];
    var text = entry ? (entry[current()] || entry.cn) : key;
    if (values) {
      Object.keys(values).forEach(function (name) {
        text = text.split('{' + name + '}').join(values[name]);
      });
    }
    return text;
  }

  // Static markup carries the key; this fills it in. `data-i18n` sets the text,
  // `-ph` the placeholder, `-title` the tooltip, so one attribute set covers
  // every place a string surfaces.
  function apply(root) {
    (root || document).querySelectorAll('[data-i18n]').forEach(function (el) {
      el.textContent = translate(el.getAttribute('data-i18n'));
    });
    (root || document).querySelectorAll('[data-i18n-ph]').forEach(function (el) {
      el.placeholder = translate(el.getAttribute('data-i18n-ph'));
    });
    (root || document).querySelectorAll('[data-i18n-title]').forEach(function (el) {
      el.title = translate(el.getAttribute('data-i18n-title'));
    });
    document.documentElement.lang = current() === 'en' ? 'en' : 'zh-CN';
  }

  window.kbT = translate;
  window.kbLang = current;
  window.kbApplyI18n = apply;
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { apply(); });
  } else {
    apply();
  }
})();
