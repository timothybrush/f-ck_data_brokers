import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ogCard, ogFacts, ogKey } from '../src/og-card.js';

const snapshot = (stars = 10835) => ({
  refreshedAt: Date.UTC(2026, 11, 19, 20, 0),
  brokers: { count: 1019 },
  sources: {
    repo: { data: { stars, forks: 798 } },
    contributors: { data: Array.from({ length: 36 }, (_, i) => ({ id: i })) },
    pypi: { data: { version: '1.0.0.post202612191548' } },
    tests: { data: { conclusion: 'success' } },
  },
});

const text = (node) => (typeof node === 'string' ? node : [].concat(node?.props?.children ?? []).map(text).join(' '));

test('the card prints the live numbers', () => {
  const card = text(ogCard(snapshot(), 'data:image/png;base64,'));
  for (const part of ['10,835', '798', '36', '1,019', 'Release 1.0.0.post202612191548', 'Tests passing', '19 Dec 2026', 'f*ck data brokers.']) {
    assert.ok(card.includes(part), part);
  }
  assert.doesNotMatch(card, /fuck(?!\.databrokers\.dev)/i);
});

test('missing sources are left out, not guessed', () => {
  const { stats, footer } = ogFacts({ refreshedAt: 0, sources: {} });
  assert.deepEqual(stats, []);
  assert.doesNotMatch(footer, /Release|Tests/);
  assert.deepEqual(ogFacts(null), { stats: [], footer: '' });
});

test('the version key follows what the card prints', () => {
  assert.equal(ogKey(snapshot()), ogKey(snapshot()));
  assert.notEqual(ogKey(snapshot()), ogKey(snapshot(10836)));
  assert.match(ogKey(snapshot()), /^[0-9a-f]{8}$/);
});
