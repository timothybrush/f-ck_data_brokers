// The share card: the repository's numbers on a 1200 by 630 card. This file only builds the
// layout tree and its version key; og.js paints it to PNG.

export const OG_WIDTH = 1200;
export const OG_HEIGHT = 630;

const INK = '#111111';
const MUTED = '#555555';
const RULE = '#e3e3e3';
const SANS = 'Geist';
const MONO = 'JetBrains Mono';

// Bump when the card's look changes, so its address changes too.
const CARD_LAYOUT = 2;

const number = (value) => new Intl.NumberFormat('en-US').format(value);

// The numbers the card shows. Missing sources are left out, never guessed.
export function ogFacts(snapshot) {
  const data = (name) => snapshot?.sources?.[name]?.data ?? null;
  const repo = data('repo');
  const contributors = data('contributors');
  const pypi = data('pypi');
  const tests = data('tests');
  const stats = [];
  if (repo) {
    stats.push(['Stars', number(repo.stars)]);
    stats.push(['Forks', number(repo.forks)]);
  }
  if (contributors?.length) stats.push(['Contributors', number(contributors.length)]);
  if (snapshot?.brokers?.count) stats.push(['Brokers', number(snapshot.brokers.count)]);
  const day = snapshot?.refreshedAt
    ? new Date(snapshot.refreshedAt).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' })
    : null;
  const footer = [];
  if (pypi?.version) footer.push(`Release ${pypi.version}`);
  if (tests?.conclusion === 'success') footer.push('Tests passing');
  else if (tests?.conclusion === 'failure') footer.push('Tests failing');
  if (day) footer.push(`Read from GitHub ${day}`);
  return { stats, footer: footer.join('  ·  ') };
}

// Changes whenever anything printed on the card changes, so share caches that
// key on the image URL fetch the new card. FNV-1a, 32 bit, as hex.
export function ogKey(snapshot) {
  const { stats, footer } = ogFacts(snapshot);
  const text = JSON.stringify([CARD_LAYOUT, stats, footer]);
  let hash = 0x811c9dc5;
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193) >>> 0;
  }
  return hash.toString(16).padStart(8, '0');
}

const el = (type, style, ...children) => ({
  type,
  props: { style: { display: 'flex', ...style }, children: children.length === 1 ? children[0] : children },
});

export function ogCard(snapshot, markDataUrl) {
  const { stats, footer } = ogFacts(snapshot);
  const header = el('div', { alignItems: 'center', justifyContent: 'space-between', height: 84, padding: '0 48px', borderBottom: `1px solid ${RULE}` },
    el('div', { alignItems: 'center', gap: 18 },
      { type: 'img', props: { src: markDataUrl, width: 42, height: 42, style: { width: 42, height: 42 } } },
      el('span', { fontFamily: MONO, fontWeight: 700, fontSize: 25, color: INK }, 'f*ck_data_brokers'),
    ),
    el('span', { fontFamily: MONO, fontWeight: 500, fontSize: 20, color: MUTED }, 'databrokers.dev'),
  );
  const statRow = el('div', { marginTop: 'auto', width: '100%' },
    ...stats.map(([label, value], index) => el('div', {
      flexDirection: 'column',
      flexGrow: 1,
      flexBasis: 0,
      paddingLeft: index ? 28 : 0,
      borderLeft: index ? `1px solid ${RULE}` : 'none',
    },
    el('span', { fontFamily: MONO, fontWeight: 500, fontSize: 17, letterSpacing: 1.5, color: MUTED }, label.toUpperCase()),
    el('span', { fontFamily: SANS, fontWeight: 700, fontSize: 56, letterSpacing: -1.5, color: INK, marginTop: 8 }, value))),
  );
  const body = el('div', { flexDirection: 'column', flexGrow: 1, padding: '38px 48px 34px' },
    el('span', { fontFamily: MONO, fontWeight: 500, fontSize: 20, letterSpacing: 1.5, color: MUTED }, 'FREE AND OPEN SOURCE  ·  LIVE FROM GITHUB'),
    el('span', { fontFamily: SANS, fontWeight: 900, fontSize: 96, lineHeight: 1, letterSpacing: -3.5, color: INK, marginTop: 18 }, 'f*ck data brokers.'),
    statRow,
    el('span', { fontFamily: MONO, fontWeight: 500, fontSize: 17, color: MUTED, marginTop: 26 }, footer || 'Open source on GitHub'),
  );
  return el('div', { width: OG_WIDTH, height: OG_HEIGHT, alignItems: 'center', justifyContent: 'center', background: '#f3f3f3', fontFamily: SANS },
    el('div', { flexDirection: 'column', width: OG_WIDTH - 96, height: OG_HEIGHT - 88, background: '#ffffff', border: '1px solid #d4d4d4', borderRadius: 16, overflow: 'hidden' },
      header,
      body,
    ),
  );
}
