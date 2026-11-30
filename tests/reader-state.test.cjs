/* State/DOM tests, not browser screenshots or layout measurements. */
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {JSDOM, VirtualConsole} = require('jsdom');
const root = path.join(__dirname, '..');
const script = fs.readFileSync(path.join(root, 'public/app.js'), 'utf8');
const articleCount = JSON.parse(fs.readFileSync(path.join(root, 'public/articles.json'), 'utf8')).length;
const html = name => fs.readFileSync(path.join(root, 'public', name), 'utf8');
const responseHTML = url => html(url.slice(1) + (url.endsWith('.html') ? '' : '.html'));
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
async function until(predicate, message) {
  const end = Date.now() + 1400;
  while (!predicate()) { if (Date.now() > end) throw new Error('Timed out: ' + message); await pause(10); }
}
async function frames() { await pause(45); }
function setup({page = 'index.html', url = 'https://xnews.qiaomu.ai/', fetcher, blockedStorage = false, nativeDialog = true, storage = null} = {}) {
  const errors = [], requests = [], pauses = [];
  const virtualConsole = new VirtualConsole();
  virtualConsole.on('jsdomError', error => errors.push(error.message));
  const dom = new JSDOM(html(page), {url, runScripts: 'outside-only', pretendToBeVisual: true, virtualConsole});
  const w = dom.window, d = w.document;
  w.scrollTo = (x, y) => Object.defineProperty(w, 'scrollY', {configurable: true, value: y});
  w.matchMedia = () => ({matches: false});
  w.HTMLMediaElement.prototype.pause = function () { pauses.push(this); };
  w.HTMLDialogElement.prototype.showModal = nativeDialog ? function () { this.setAttribute('open', ''); } : undefined;
  w.HTMLDialogElement.prototype.close = function () { this.removeAttribute('open'); };
  if (blockedStorage) Object.defineProperty(w, 'localStorage', {get() { throw new Error('Storage blocked'); }});
  if (storage) Object.entries(storage).forEach(([key, value]) => w.localStorage.setItem(key, value));
  w.fetch = async (url, options) => {
    requests.push({url, options});
    if (fetcher) return fetcher(url, options, requests.length);
    return {ok: true, text: async () => responseHTML(url)};
  };
  w.eval(script);
  const $ = selector => d.querySelector(selector);
  const click = (element, options = {}) => {
    const e = new w.MouseEvent('click', {bubbles: true, cancelable: true, button: 0, detail: 1, ...options});
    element.dispatchEvent(e); return e;
  };
  return {dom, w, d, $, click, requests, pauses, errors};
}

test('card opens a real clean deep link; only rewrite is initially shown', async t => {
  const s = setup(); t.after(() => s.dom.window.close());
  const anchor = s.$('[data-open-reader]'); const event = s.click(anchor);
  assert.equal(event.defaultPrevented, true);
  assert.equal(s.w.location.pathname, anchor.getAttribute('href'));
  assert.equal(s.$('#reader-sheet').open, true);
  await until(() => s.$('#reader-sheet [data-article-id]'), 'article');
  assert.equal(s.requests.length, 1);
  assert.equal(s.$('#rewrite').hidden, false);
  assert.equal(s.$('#original').hidden, true);
  assert.equal(s.$('[data-tabs]').getAttribute('role'), 'tablist');
  assert.equal(s.$('[data-view="rewrite"]').getAttribute('aria-selected'), 'true');
  assert.equal(s.$('.site-main').inert, true);
  assert.deepEqual(s.errors, []);
});

test('tabs retain independent positions and original has a shareable fragment', async t => {
  const s = setup(); t.after(() => s.dom.window.close()); s.click(s.$('#read-deepseek-super-agent-harness'));
  await until(() => s.$('#reader-sheet [data-article-id]'), 'article'); await frames();
  const scroller = s.$('.sheet-scroll'); scroller.scrollTop = 311;
  s.click(s.$('[data-view="original"]')); await frames(); scroller.scrollTop = 81;
  assert.equal(s.w.location.hash, '#original');
  assert.equal(s.$('#rewrite').hidden, true);
  assert.equal(s.$('#original').hidden, false);
  assert.match(s.$('[data-sheet-permalink]').href, /#original$/);
  s.click(s.$('[data-view="rewrite"]')); await frames(); assert.equal(scroller.scrollTop, 311);
  s.click(s.$('[data-view="original"]')); await frames(); assert.equal(scroller.scrollTop, 81);
  assert.match(s.$('#original').textContent, /非完整逐字稿/);
});

test('close/back restores list scroll and focus; Forward reopens the cached reader', async t => {
  const s = setup(); t.after(() => s.dom.window.close());
  const anchor = s.$('#read-karpathy-hackertube'); anchor.focus(); s.w.scrollTo(0, 730);
  s.click(anchor); await until(() => s.$('#reader-sheet [data-article-id]'), 'open');
  s.click(s.$('[data-view="original"]')); await frames(); s.$('.sheet-scroll').scrollTop = 117;
  s.click(s.$('[data-close-sheet]'));
  await until(() => !s.$('#reader-sheet').open, 'close'); await frames();
  assert.equal(s.w.location.pathname, '/'); assert.equal(s.w.scrollY, 730);
  assert.equal(s.d.activeElement, anchor); assert.equal(s.$('.site-main').inert, false);
  assert.equal(s.d.title, 'X News · 海外发现');
  s.w.history.forward(); await until(() => s.$('#reader-sheet [data-article-id]'), 'forward'); await frames();
  assert.equal(s.w.location.pathname, '/a/karpathy-hackertube');
  assert.equal(s.$('#original').hidden, false); assert.equal(s.$('.sheet-scroll').scrollTop, 117);
  assert.equal(s.requests.length, 1);
});

test('Escape and fallback focus loop keep the reader escapable', async t => {
  const s = setup(); t.after(() => s.dom.window.close()); s.click(s.$('[data-open-reader]'));
  await until(() => s.$('#reader-sheet [data-article-id]'), 'reader');
  const close = s.$('[data-close-sheet]'); close.focus();
  close.dispatchEvent(new s.w.KeyboardEvent('keydown', {key: 'Tab', shiftKey: true, bubbles: true, cancelable: true}));
  assert.notEqual(s.d.activeElement, close);
  close.dispatchEvent(new s.w.KeyboardEvent('keydown', {key: 'Escape', bubbles: true, cancelable: true}));
  await until(() => !s.$('#reader-sheet').open, 'escape');
});

test('modified clicks remain native links and do not fetch', t => {
  const s = setup(); t.after(() => s.dom.window.close());
  const event = s.click(s.$('[data-open-reader]'), {ctrlKey: true});
  assert.equal(event.defaultPrevented, false); assert.equal(s.requests.length, 0); assert.equal(s.$('#reader-sheet').open, false);
});

test('failed fetch offers retry, independent route and original; retry recovers', async t => {
  const s = setup({fetcher: async (url, options, n) => n === 1 ? {ok: false, status: 503} : {ok: true, text: async () => responseHTML(url)}});
  t.after(() => s.dom.window.close()); s.click(s.$('[data-open-reader]'));
  await until(() => s.$('.retry-button'), 'error');
  assert.match(s.$('.sheet-status').textContent, /独立文章页/);
  assert.match(s.$('.sheet-status').textContent, /去原文/);
  assert.equal(s.$('.sheet-scroll').hasAttribute('aria-busy'), false);
  s.click(s.$('.retry-button')); await until(() => s.$('#reader-sheet [data-article-id]'), 'retry');
  assert.equal(s.requests.length, 2);
});

test('closing aborts a pending fetch and late response cannot reopen the sheet', async t => {
  let resolve;
  const s = setup({fetcher: url => new Promise(r => { resolve = () => r({ok: true, text: async () => responseHTML(url)}); })});
  t.after(() => s.dom.window.close()); s.click(s.$('[data-open-reader]'));
  assert.match(s.$('.sheet-status').textContent, /正在打开/);
  s.click(s.$('[data-close-sheet]')); await until(() => !s.$('#reader-sheet').open, 'close pending');
  assert.equal(s.requests[0].options.signal.aborted, true); resolve(); await frames();
  assert.equal(s.$('#reader-sheet').open, false); assert.equal(s.$('#reader-sheet [data-article-id]'), null);
  assert.equal(s.w.location.pathname, '/');
});

test('media errors have source fallbacks; media is paused when changing panels', async t => {
  const s = setup(); t.after(() => s.dom.window.close());
  const cover = s.$('[data-cover] img'); cover.dispatchEvent(new s.w.Event('error'));
  assert.equal(cover.closest('.news-card').classList.contains('media-failed'), true);
  assert.ok(cover.closest('.news-card').querySelector('.cover-error-link').href.startsWith('https://'));
  s.click(s.$('#read-levelsio-bf1942-web')); await until(() => s.$('#reader-sheet video'), 'video');
  s.click(s.$('[data-view="original"]')); await frames();
  const video = s.$('#original video'); const before = s.pauses.length;
  video.dispatchEvent(new s.w.Event('error'));
  assert.equal(video.hidden, true); assert.equal(video.closest('figure').querySelector('.media-error').hidden, false);
  s.click(s.$('[data-view="rewrite"]')); assert.ok(s.pauses.length > before);
});

test('hidden original embeds are unloaded and restored without autoplay', async t => {
  const s = setup(); t.after(() => s.dom.window.close()); s.click(s.$('#read-deepseek-super-agent-harness'));
  await until(() => s.$('#reader-sheet iframe'), 'embed');
  const iframe = s.$('#original iframe'); assert.equal(iframe.hasAttribute('src'), false); assert.ok(iframe.dataset.pausedSrc);
  s.click(s.$('[data-view="original"]')); assert.match(iframe.src, /youtube-nocookie/); assert.ok(!iframe.src.includes('autoplay=1'));
  s.click(s.$('[data-view="rewrite"]')); assert.equal(iframe.hasAttribute('src'), false);
});

test('standalone deep route upgrades tabs; arrow keys only move focus', async t => {
  const s = setup({page: 'a/amasad-managed-cloud-agents.html', url: 'https://xnews.qiaomu.ai/a/amasad-managed-cloud-agents#original'});
  t.after(() => s.dom.window.close()); await frames();
  assert.equal(s.$('#original').hidden, false); assert.equal(s.$('#rewrite').hidden, true); assert.equal(s.requests.length, 0);
  const original = s.$('[data-view="original"]'); original.focus();
  original.dispatchEvent(new s.w.KeyboardEvent('keydown', {key: 'ArrowLeft', bubbles: true, cancelable: true}));
  assert.equal(s.d.activeElement, s.$('[data-view="rewrite"]')); assert.equal(s.$('#original').hidden, false);
  s.click(s.$('[data-view="rewrite"]')); await frames(); s.w.scrollTo(0, 450);
  s.click(original); await frames(); s.w.scrollTo(0, 620);
  s.click(s.$('[data-view="rewrite"]')); await frames(); assert.equal(s.w.scrollY, 450);
});

test('blocked storage does not break theme switching', t => {
  const s = setup({blockedStorage: true}); t.after(() => s.dom.window.close());
  s.click(s.$('#theme-btn')); assert.equal(s.d.documentElement.dataset.theme, 'dark');
  assert.equal(s.$('#theme-btn').getAttribute('aria-pressed'), 'true');
  assert.equal(s.$('meta[name="theme-color"]').content, '#20241e'); assert.deepEqual(s.errors, []);
});

test('unexpected HTML cannot be displayed as the requested article', async t => {
  const s = setup({fetcher: async () => ({ok: true, text: async () => html('a/karpathy-hackertube.html')})});
  t.after(() => s.dom.window.close()); s.click(s.$('#read-deepseek-super-agent-harness'));
  await until(() => s.$('.retry-button'), 'article mismatch'); assert.equal(s.$('#reader-sheet [data-article-id]'), null);
});


test('missing native dialog support has an accessible closeable fallback', async t => {
  const s = setup({nativeDialog: false}); t.after(() => s.dom.window.close()); s.click(s.$('[data-open-reader]'));
  await until(() => s.$('#reader-sheet [data-article-id]'), 'fallback');
  assert.equal(s.$('#reader-sheet').classList.contains('sheet-fallback'), true);
  assert.equal(s.$('#reader-sheet').getAttribute('aria-modal'), 'true');
  assert.equal(s.$('#reader-sheet').getAttribute('role'), 'dialog');
  s.click(s.$('[data-close-sheet]')); await until(() => !s.$('#reader-sheet').open, 'fallback close');
});

test('all generated HTML parses without HTML5 errors; CSS parses without runtime style errors', t => {
  const parse5 = require('parse5');
  const files = fs.readdirSync(path.join(root, 'public')).filter(f => f.endsWith('.html')).map(f => path.join(root, 'public', f));
  files.push(...fs.readdirSync(path.join(root, 'public/a')).filter(f => f.endsWith('.html')).map(f => path.join(root, 'public/a', f)));
  for (const file of files) { const errors = []; parse5.parse(fs.readFileSync(file, 'utf8'), {onParseError: error => errors.push(error)}); assert.deepEqual(errors, [], file); }
  const errors = []; const vc = new VirtualConsole(); vc.on('jsdomError', error => errors.push(error.message));
  const dom = new JSDOM('<!doctype html><style>' + html('app.css') + '</style>', {virtualConsole: vc});
  t.after(() => dom.window.close()); assert.deepEqual(errors, []); assert.ok(dom.window.document.styleSheets[0].cssRules.length > 100);
});


test('the same native video is in rewrite and original; both pause on hide/close', async t => {
  const s = setup(); t.after(() => s.dom.window.close()); s.click(s.$('#read-cursor-live-apps'));
  await until(() => s.$('#rewrite video'), 'rewrite video');
  const rewrite = s.$('#rewrite video'), original = s.$('#original video');
  assert.equal(rewrite.src, original.src); assert.equal(rewrite.preload, 'none'); assert.equal(rewrite.autoplay, false);
  assert.match(rewrite.poster, /\/media\//); assert.match(rewrite.dataset.originalPoster, /^https:/);
  const before = s.pauses.length; s.click(s.$('[data-view="original"]'));
  assert.ok(s.pauses.slice(before).includes(rewrite));
  const next = s.pauses.length; s.click(s.$('[data-close-sheet]'));
  await until(() => !s.$('#reader-sheet').open, 'close');
  assert.ok(s.pauses.slice(next).includes(original));
});

test('rewrite embeds unload when hidden just like original embeds', async t => {
  const s = setup(); t.after(() => s.dom.window.close()); s.click(s.$('#read-deepseek-super-agent-harness'));
  await until(() => s.$('#rewrite iframe'), 'rewrite iframe');
  const rewrite = s.$('#rewrite iframe'), original = s.$('#original iframe');
  assert.match(rewrite.src, /youtube-nocookie/); assert.equal(original.hasAttribute('src'), false);
  s.click(s.$('[data-view="original"]'));
  assert.equal(rewrite.hasAttribute('src'), false); assert.match(original.src, /youtube-nocookie/);
  s.click(s.$('[data-close-sheet]')); await until(() => !s.$('#reader-sheet').open, 'close embeds');
  assert.equal(original.hasAttribute('src'), false);
});

test('user-requested stalled media gets honest recovery and clears on playback/pause', async t => {
  const s = setup({page: 'a/cursor-live-apps.html', url: 'https://xnews.qiaomu.ai/a/cursor-live-apps'});
  t.after(() => s.dom.window.close());
  const timers = new Map(); let nextId = 1000000;
  const realSet = s.w.setTimeout.bind(s.w), realClear = s.w.clearTimeout.bind(s.w);
  s.w.setTimeout = (cb, ms, ...args) => { if (ms === 10000) { const id = ++nextId; timers.set(id, cb); return id; } return realSet(cb, ms, ...args); };
  s.w.clearTimeout = id => { if (timers.has(id)) timers.delete(id); else realClear(id); };
  const video = s.$('#rewrite video'), figure = video.closest('figure'), notice = figure.querySelector('.media-error');
  assert.equal(notice.hidden, true); video.dispatchEvent(new s.w.Event('waiting')); assert.equal(timers.size, 0);
  video.dispatchEvent(new s.w.Event('play')); video.dispatchEvent(new s.w.Event('waiting')); assert.equal(timers.size, 1);
  const [id, callback] = [...timers][0]; timers.delete(id); callback();
  assert.equal(notice.hidden, false); assert.equal(notice.dataset.mediaState, 'buffering'); assert.equal(video.hidden, false);
  assert.match(notice.textContent, /暂未能继续播放/);
  video.dispatchEvent(new s.w.Event('playing')); assert.equal(notice.hidden, true);
  video.dispatchEvent(new s.w.Event('waiting')); assert.equal(timers.size, 1);
  video.dispatchEvent(new s.w.Event('pause')); assert.equal(timers.size, 0);
  video.dispatchEvent(new s.w.Event('error')); assert.equal(video.hidden, true);
  assert.equal(figure.querySelector('[data-video-fallback]').hidden, false);
  assert.equal(notice.dataset.mediaState, 'failed'); assert.match(notice.textContent, /暂时无法播放/);
  assert.ok(figure.querySelector('figcaption a').href.startsWith('https://x.com/'));
});

test('discovery combines case-insensitive search and type, with a recoverable empty state', t => {
  const s = setup(); t.after(() => s.dom.window.close());
  const search = s.$('#story-search');
  search.value = 'CURSOR'; search.dispatchEvent(new s.w.Event('input', {bubbles: true}));
  assert.equal(s.d.querySelectorAll('.news-card:not([hidden])').length, 1);
  assert.match(s.$('.news-card:not([hidden])').textContent, /Cursor/);
  s.click(s.$('[data-filter="text"]'));
  assert.equal(s.d.querySelectorAll('.news-card:not([hidden])').length, 0);
  assert.equal(s.$('[data-search-empty]').hidden, false);
  assert.match(s.$('[data-empty-description]').textContent, /CURSOR/);
  s.click(s.$('[data-reset-filters]'));
  assert.equal(s.d.querySelectorAll('.news-card:not([hidden])').length, articleCount);
  assert.equal(s.$('[data-search-empty]').hidden, true);
  assert.equal(s.d.activeElement, search);
  assert.equal(s.w.location.search, '');
});

test('query and layout deep links survive a reader round trip and Forward', async t => {
  const s = setup({url: 'https://xnews.qiaomu.ai/?q=Amjad&type=text&view=list'});
  t.after(() => s.dom.window.close());
  assert.equal(s.$('#story-search').value, 'Amjad');
  assert.equal(s.$('[data-news-grid]').dataset.layout, 'list');
  const card = s.$('.news-card:not([hidden]) [data-open-reader]');
  assert.ok(card.href.endsWith('/a/amasad-managed-cloud-agents'));
  s.click(card); await until(() => s.$('#reader-sheet [data-article-id]'), 'article');
  s.click(s.$('[data-close-sheet]')); await until(() => !s.$('#reader-sheet').open, 'close');
  await frames();
  assert.equal(s.w.location.search, '?q=Amjad&type=text&view=list');
  assert.equal(s.$('#story-search').value, 'Amjad');
  assert.equal(s.d.querySelectorAll('.news-card:not([hidden])').length, 1);
  assert.equal(s.d.activeElement, card);
  s.w.history.forward(); await until(() => s.$('#reader-sheet [data-article-id]'), 'forward');
  assert.equal(s.$('#reader-sheet [data-article-id]').dataset.articleId, 'amasad-managed-cloud-agents');
});

test('archive defaults to a readable list; invalid URL controls fall back safely', t => {
  const s = setup({page: 'archive.html', url: 'https://xnews.qiaomu.ai/archive?type=unknown&view=unknown&q=%3Csvg%3E'});
  t.after(() => s.dom.window.close());
  assert.equal(s.$('[data-news-grid]').dataset.layout, 'list');
  assert.equal(s.$('[data-filter="all"]').getAttribute('aria-pressed'), 'true');
  assert.equal(s.$('[data-empty-description]').querySelector('svg'), null);
  assert.match(s.$('[data-empty-description]').textContent, /<svg>/);
  s.click(s.$('[data-clear-search]'));
  assert.equal(s.w.location.search, '');
  assert.equal(s.d.activeElement, s.$('#story-search'));
});

test('Space activates the focused article version without scrolling the page', async t => {
  const s = setup(); t.after(() => s.dom.window.close());
  s.click(s.$('[data-open-reader]')); await until(() => s.$('#reader-sheet [data-article-id]'), 'article');
  const tab = s.$('[data-view="original"]'); tab.focus();
  const event = new s.w.KeyboardEvent('keydown', {key: ' ', bubbles: true, cancelable: true});
  tab.dispatchEvent(event);
  assert.equal(event.defaultPrevented, true);
  assert.equal(s.$('#original').hidden, false);
  assert.equal(s.w.location.hash, '#original');
});

test('intent prefetch is shared with click and never preloads every story', async t => {
  let finish;
  const s = setup({fetcher: url => new Promise(resolve => { finish = () => resolve({ok: true, text: async () => responseHTML(url)}); })});
  t.after(() => s.dom.window.close());
  assert.equal(s.requests.length, 0);
  const link = s.$('#read-cursor-live-apps');
  link.dispatchEvent(new s.w.Event('pointerover', {bubbles: true}));
  link.dispatchEvent(new s.w.Event('pointerover', {bubbles: true}));
  s.click(link);
  assert.equal(s.requests.length, 1);
  finish();
  await until(() => s.$('#reader-sheet [data-article-id]'), 'prefetched reader');
  assert.equal(s.requests.length, 1);
  assert.equal(s.requests[0].options.priority, 'low');
});

test('failed or mismatched prefetch does not poison a later article open', async t => {
  const s = setup({fetcher: async (url, options, n) => ({ok: true, text: async () => n === 1 ? html('a/karpathy-hackertube.html') : responseHTML(url)})});
  t.after(() => s.dom.window.close());
  const link = s.$('#read-cursor-live-apps');
  link.dispatchEvent(new s.w.Event('pointerover', {bubbles: true}));
  await frames(); s.click(link);
  await until(() => s.$('#reader-sheet [data-article-id]'), 'correct article');
  assert.equal(s.$('#reader-sheet [data-article-id]').dataset.articleId, 'cursor-live-apps');
  assert.equal(s.requests.length, 2);
});

test('data saver disables speculative fetch but permits explicit reading', async t => {
  const s = setup(); t.after(() => s.dom.window.close());
  Object.defineProperty(s.w.navigator, 'connection', {value: {saveData: true}});
  const link = s.$('#read-cursor-live-apps');
  link.dispatchEvent(new s.w.Event('pointerover', {bubbles: true}));
  link.focus(); assert.equal(s.requests.length, 0);
  s.click(link); await until(() => s.$('#reader-sheet [data-article-id]'), 'explicit reader');
  assert.equal(s.requests.length, 1);
});

test('click escapes a stalled low-priority prefetch and requests the reader at high priority', async t => {
  const s = setup({fetcher: (url, options) => options.priority === 'low'
    ? new Promise(() => {})
    : Promise.resolve({ok: true, text: async () => responseHTML(url)})});
  t.after(() => s.dom.window.close());
  const link = s.$('#read-cursor-live-apps');
  link.dispatchEvent(new s.w.Event('pointerover', {bubbles: true}));
  const start = Date.now();
  s.click(link);
  await until(() => s.$('#reader-sheet [data-article-id]'), 'foreground reader despite stalled prefetch');
  assert.ok(Date.now() - start < 1000);
  assert.equal(s.requests.length, 2);
  assert.equal(s.requests[0].options.signal.aborted, true);
  assert.equal(s.requests[1].options.priority, 'high');
  assert.match(s.requests[1].url, /^\/read\/cursor-live-apps\.[a-f0-9]{12}\.html$/);
  assert.equal(s.w.location.pathname, '/a/cursor-live-apps');
});


test('reading typography prefs apply, persist, and restore after reload', t => {
  const page = 'zh/zh-circle-2026-11-30.html';
  const url = 'https://xnews.qiaomu.ai/zh/zh-circle-2026-11-30';
  const first = setup({page, url});
  t.after(() => first.dom.window.close());
  assert.equal(first.d.documentElement.style.getPropertyValue('--reader-measure').trim(), '39em');
  first.click(first.$('[data-reader-prefs-toggle]'));
  assert.equal(first.$('#reader-preferences').hidden, false);
  first.click(first.$('[data-pref="measure"][data-value="60"]'));
  first.click(first.$('[data-pref="lineHeight"][data-value="2.1"]'));
  first.click(first.$('[data-pref="font"][data-value="serif"]'));
  first.click(first.$('[data-pref="paper"][data-value="sepia"]'));
  first.click(first.$('[data-reader-font-step="1"]'));
  assert.equal(first.d.documentElement.style.getPropertyValue('--reader-measure').trim(), '36em');
  assert.equal(first.d.documentElement.style.getPropertyValue('--reader-line-height').trim(), '2.1');
  assert.equal(first.d.documentElement.style.getPropertyValue('--reader-font-size').trim(), '18px');
  assert.equal(first.d.documentElement.dataset.readerFont, 'serif');
  assert.equal(first.d.documentElement.dataset.paper, 'sepia');
  assert.equal(first.d.documentElement.dataset.theme, 'light');
  const saved = JSON.parse(first.w.localStorage.getItem('xn.reader'));
  assert.equal(saved.measure, 60);
  assert.equal(saved.lineHeight, 2.1);
  assert.equal(saved.fontSize, 18);
  assert.equal(saved.font, 'serif');
  assert.equal(saved.paper, 'sepia');
  first.click(first.$('[data-reader-reset]'));
  assert.equal(first.d.documentElement.style.getPropertyValue('--reader-measure').trim(), '39em');
  assert.equal(first.d.documentElement.dataset.readerFont, undefined);
  assert.equal(first.d.documentElement.dataset.paper, undefined);
  const restored = setup({page, url, storage: { 'xn.reader': JSON.stringify(saved) }});
  t.after(() => restored.dom.window.close());
  assert.equal(restored.d.documentElement.style.getPropertyValue('--reader-measure').trim(), '36em');
  assert.equal(restored.d.documentElement.style.getPropertyValue('--reader-font-size').trim(), '18px');
  assert.equal(restored.d.documentElement.dataset.readerFont, 'serif');
  assert.equal(restored.d.documentElement.dataset.paper, 'sepia');
  assert.deepEqual(first.errors, []);
  assert.deepEqual(restored.errors, []);
});
