import test from 'node:test';
import assert from 'node:assert/strict';
import { buildFragments, dayDelta, escapeHtml, mask, when } from '../src/render.js';
import { avatarIds, brokerCount, nextHistory, REDUCE } from '../src/github.js';

const NOW = Date.parse('2026-12-19T20:00:00Z');
const HOUR = 3600 * 1000;
const AVATARS = new Map([[69698024, '/gh/avatar/69698024.png'], [61893883, '/gh/avatar/61893883.png']]);

const snapshot = {
  refreshedAt: NOW - 5 * 60 * 1000,
  brokers: { count: 1019, at: '2026-12-19T15:00:00Z' },
  sources: {
    repo: { data: { stars: 10830, forks: 797, openIssuesAndPulls: 12 } },
    pulls: { data: { open: 2 } },
    list: { data: { at: '2026-12-19T15:00:00Z' } },
    pypi: { data: { version: '1.0.0.post202612191548', at: '2026-12-19T15:49:10Z' } },
    tests: { data: { conclusion: 'success', url: 'https://github.com/x/actions/runs/1', at: '2026-12-19T15:50:00Z' } },
    contributors: { data: [
      { login: 'gary23w', id: 61893883, contributions: 209 },
      { login: 'SaintAsFuck', id: 5, contributions: 1 },
      { anonymous: true, contributions: 2 },
    ] },
    commits: { data: [
      { sha: 'abcdef1234567', message: 'Fix <script>alert(1)</script>', login: 'gary23w', id: 61893883, at: '2026-12-19T19:00:00Z' },
      { sha: '1234567abcdef', message: 'Broker list: 1019 brokers, 13 new, 1 gone', login: 'github-actions[bot]', id: 41898282, at: '2026-12-19T15:00:00Z' },
    ] },
    issues: { data: [
      { number: 240, kind: 'pull', state: 'merged', title: 'A shitty title & more', login: 'Gnavling', id: 69698024, comments: 1, at: '2026-12-19T15:47:35Z' },
    ] },
  },
};

test('escapes markup and masks crude words', () => {
  assert.equal(escapeHtml('<a href="x">'), '&lt;a href=&quot;x&quot;&gt;');
  assert.equal(mask('SaintAsFuck'), 'SaintAsF***');
  assert.equal(mask('shitty'), 's***ty');
  assert.equal(mask('f-ck_data_brokers'), 'f-ck_data_brokers');
  assert.equal(mask('Scrape the docs'), 'Scrape the docs');
});

test('the page says dates, so it stays true however old it is', () => {
  assert.equal(when('2026-12-19T19:15:00Z'), '<time data-ago datetime="2026-12-19T19:15:00.000Z">Dec 19, 2026</time>');
  assert.equal(when('2026-12-19T19:15:00Z', true), '<time data-ago datetime="2026-12-19T19:15:00.000Z">Dec 19, 2026, 19:15 UTC</time>');
  assert.equal(when('no date'), '');
  const { updated } = buildFragments(snapshot, [], new Map(), NOW);
  assert.ok(updated.includes('Dec 19, 2026, 19:55 UTC'), updated);
});

test('fragments never carry raw GitHub markup or crude words', () => {
  const html = Object.values(buildFragments(snapshot, [], AVATARS, NOW)).join('\n');
  assert.ok(!html.includes('<script>'));
  assert.ok(html.includes('&lt;script&gt;'));
  assert.ok(!/fuck|shit/i.test(html));
  assert.ok(html.includes('SaintAsF***'));
});

test('the maintainer is drawn with the black mark, never a photo', () => {
  const fragments = buildFragments(snapshot, [], AVATARS, NOW);
  assert.ok(fragments.contributors.includes('/apple-touch-icon.png'));
  assert.ok(!Object.values(fragments).join('').includes('/gh/avatar/61893883'));
  assert.ok(fragments.issues.includes('src="/gh/avatar/69698024.png"'));
  assert.ok(fragments.contributors.includes('avatar-empty'), 'a person whose avatar could not be copied');
  assert.ok(!avatarIds(snapshot).has(61893883));
  assert.ok(avatarIds(snapshot).has(69698024));
});

test('stats show counts, split issues from pull requests, and name the broker list size', () => {
  const { stats, 'hero-live': hero } = buildFragments(snapshot, [], AVATARS, NOW);
  assert.ok(stats.includes('10,830'));
  assert.ok(stats.includes('<dd>10</dd>'), 'open issues = 12 - 2 pull requests');
  assert.ok(stats.includes('1,019'));
  assert.ok(stats.includes('Passing'));
  assert.ok(hero.includes('3 contributors'));
});

test('24 hour change needs a day of samples', () => {
  assert.equal(dayDelta([[NOW - 2 * HOUR, 100, 10], [NOW, 120, 11]], NOW, 1), null);
  const day = [[NOW - 25 * HOUR, 90, 9], [NOW - 23 * HOUR, 100, 10], [NOW, 130, 12]];
  assert.equal(dayDelta(day, NOW, 1), 30);
  assert.equal(dayDelta(day, NOW, 2), 2);
});

test('the broker count is the one the tool gives', () => {
  const list = { brokers: { 'ca-1': {}, 'or-1': { same_as: 'ca-1' }, 'ca-2': {}, 'tx-2': {}, 'eu-1': {} } };
  assert.equal(brokerCount(list, { left_out: { 'ca-2': { also: ['tx-2'] } } }), 2);
  assert.equal(brokerCount(list, { left_out: {} }), 4);
});

test('star counts are kept for 8 days, one every half hour, and bad entries are dropped', () => {
  const repo = { stars: 130, forks: 12 };
  const day = 24 * HOUR;
  const before = [[NOW - 9 * day, 1, 1], [NOW - 2 * day, 100, 10], ['x', 1, 2], [NOW - day, '<b>', 1], [NOW - day, 1], null, [NOW + day, 1, 1]];
  assert.deepEqual(nextHistory(before, repo, NOW), [[NOW - 2 * day, 100, 10], [NOW, 130, 12]]);
  assert.deepEqual(nextHistory([[NOW - 60000, 129, 12]], repo, NOW), [[NOW - 60000, 129, 12]]);
  for (const bad of [null, {}, 'x', []]) assert.deepEqual(nextHistory(bad, repo, NOW), [[NOW, 130, 12]]);
});

test('reducers keep people, drop bots from contributors, and mark merged pull requests', () => {
  const people = REDUCE.contributors([{ login: 'a', id: 1, type: 'User', contributions: 3 }, { login: 'b[bot]', id: 2, type: 'Bot', contributions: 9 }, { type: 'Anonymous', name: 'Some Name', email: 'x@example.com', contributions: 2 }]);
  assert.deepEqual(people, [{ login: 'a', id: 1, contributions: 3 }, { anonymous: true, contributions: 2 }]);
  const [pr] = REDUCE.issues([{ number: 7, title: 't', state: 'closed', pull_request: { merged_at: '2026-12-01T00:00:00Z' }, user: { login: 'a', id: 1 }, comments: 0, updated_at: 'x' }]);
  assert.equal(pr.state, 'merged');
  assert.equal(pr.kind, 'pull');
});

test('authors with no GitHub account are counted, shown once, never named', () => {
  const fragments = buildFragments(snapshot, [], AVATARS, NOW);
  assert.equal(fragments['contributor-count'], '3 people');
  assert.ok(fragments.contributors.includes('+1'));
  assert.ok(fragments.contributors.includes('no GitHub profile'));
  assert.equal((fragments.contributors.match(/<li>/g) || []).length, 3);
});
