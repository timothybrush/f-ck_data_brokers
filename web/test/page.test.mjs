import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { toMarkdown } from '../src/markdown.js';
import { fillLive, versionShareImage } from '../src/page.js';

const read = (name) => readFileSync(new URL(`../public/${name}`, import.meta.url), 'utf8');
const text = (html) => html.replace(/<[^>]+>/g, '').replace(/&quot;/g, '"').replace(/&#x27;/g, "'").replace(/&amp;/g, '&').trim();
const home = read('index.html');

test('the FAQ data for search engines says what the page says', () => {
  const graph = JSON.parse(home.match(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/)[1])['@graph'];
  const visible = text(home.slice(home.indexOf('<body>')));
  const questions = graph.find((item) => item['@type'] === 'FAQPage').mainEntity;
  assert.equal(questions.length, 6);
  for (const question of questions) {
    assert.ok(visible.includes(question.name), question.name);
    assert.ok(visible.includes(question.acceptedAnswer.text), question.name);
  }
});

test('links inside the site lead somewhere', () => {
  for (const name of ['index.html', 'data-brokers-debunked.html', '404.html']) {
    for (const [, id] of read(name).matchAll(/href="\/?#([\w-]+)"/g)) {
      const target = name !== 'index.html' && id === 'main' ? read(name) : home;
      assert.ok(target.includes(`id="${id}"`), `${name} #${id}`);
    }
  }
});

test('every page in the sitemap exists, is indexable and names itself as canonical', () => {
  const urls = [...read('sitemap.xml').matchAll(/<loc>([^<]+)<\/loc>/g)].map(([, url]) => url);
  assert.equal(urls.length, 2);
  for (const url of urls) {
    const { pathname } = new URL(url);
    const html = read(pathname === '/' ? 'index.html' : `${pathname.slice(1)}.html`);
    assert.ok(html.includes(`<link rel="canonical" href="${url}">`), url);
    assert.doesNotMatch(html, /noindex/);
    for (const [, json] of html.matchAll(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/g)) JSON.parse(json);
  }
});

test('llms.txt repeats the FAQ word for word and links only to real pages', () => {
  const llms = read('llms.txt');
  const graph = JSON.parse(home.match(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/)[1])['@graph'];
  for (const question of graph.find((item) => item['@type'] === 'FAQPage').mainEntity) {
    assert.ok(llms.includes(question.name) && llms.includes(question.acceptedAnswer.text), question.name);
  }
  for (const [, id] of llms.matchAll(/databrokers\.dev\/#([\w-]+)/g)) assert.ok(home.includes(`id="${id}"`), id);
});

test('the Markdown copies match the pages (run npm run markdown after an edit)', () => {
  assert.equal(read('index.md'), toMarkdown(home, 'https://databrokers.dev/'));
  assert.equal(read('data-brokers-debunked.md'), toMarkdown(read('data-brokers-debunked.html'), 'https://databrokers.dev/data-brokers-debunked'));
  for (const name of ['index.md', 'data-brokers-debunked.md']) assert.doesNotMatch(read(name), /<\/?[a-z]+[ >]|@@\d/);
});

test('every slot for live numbers is filled, and nothing else changes', () => {
  const names = [...home.matchAll(/ data-live="([\w-]+)"/g)].map(([, name]) => name);
  assert.ok(names.length >= 7);
  const filled = fillLive(home, Object.fromEntries(names.map((name) => [name, `<b>${name} $& $1</b>`])));
  for (const name of names) assert.ok(filled.includes(`><b>${name} $& $1</b></`), name);
  assert.doesNotMatch(filled, /data-live/);
  assert.equal(filled.match(/<section/g).length, home.match(/<section/g).length);
  assert.ok(fillLive(home, {}).includes('<li>Open source on GitHub</li>'));
  assert.throws(() => fillLive(home, { nowhere: 'x' }), /nowhere/);
});

test('the share image address carries the version', () => {
  for (const name of ['index.html', 'data-brokers-debunked.html']) {
    assert.equal(versionShareImage(read(name), 'abc').match(/content="https:\/\/databrokers\.dev\/og\.png\?v=abc"/g).length, 2, name);
  }
});

test('every page allows only its own files, before anything loads', () => {
  for (const name of ['index.html', 'data-brokers-debunked.html', '404.html']) {
    const html = read(name);
    const policy = html.indexOf('http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'self\'');
    assert.ok(policy > 0 && policy < html.indexOf('<link') && policy < html.indexOf('<script'), name);
  }
});

test('/myth leads to the myth section', () => {
  assert.ok(read('myth.html').includes('content="0; url=/#myth"') && home.includes('id="myth"'));
});

test('dates become ages in the browser, and old ones stay dates', () => {
  const now = Date.now();
  const at = (minutes) => ({ dateTime: new Date(now - minutes * 60000).toISOString(), textContent: 'the date' });
  const times = [0, 45, 300, 1440, 2880, 60 * 24 * 40].map(at);
  const ready = [];
  const document = {
    documentElement: { removeAttribute() {}, setAttribute() {} },
    addEventListener: (name, run) => name === 'readystatechange' && ready.push(run),
    querySelectorAll: () => times,
  };
  vm.runInNewContext(read('ready.js'), { document, addEventListener() {}, setTimeout() {} });
  for (const run of ready) run();
  assert.deepEqual(times.map((time) => time.textContent), ['just now', '45 min ago', '5 h ago', '1 day ago', '2 days ago', 'the date']);
});

test('every page is drawn once: fonts, hold, logo and background are in place before the first paint', () => {
  for (const name of ['index.html', 'data-brokers-debunked.html', '404.html']) {
    const html = read(name);
    const order = ['href="/fonts.css?v=', 'href="/site.css?v=', 'src="/ready.js?v=', '<body>', 'id="digital-storm"', 'class="site-header"'].map((part) => html.indexOf(part));
    assert.ok(order.every((at, index) => at > (order[index - 1] ?? 0)), `${name} ${order}`);
  }
  const fonts = read('fonts.css');
  assert.equal(fonts.match(/@font-face/g).length, 4);
  for (const family of ['GarrettGeistPage', 'GarrettMonoPage']) {
    for (const file of ['fonts.css', 'site.css', 'ready.js']) assert.ok(read(file).includes(family), `${file} ${family}`);
  }
});
