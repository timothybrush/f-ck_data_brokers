// Builds the site into web/dist: the files in public/, with this repository's live numbers, the
// contributors' avatars and the share image put in. Run: npm run build
// GITHUB_TOKEN is optional and only raises GitHub's rate limit.
import { appendFileSync, cpSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { avatarIds, brokerCount, fetchOk, fetchSnapshot, nextHistory } from '../src/github.js';
import { ogKey } from '../src/og-card.js';
import { renderOg } from '../src/og.js';
import { fillLive, versionShareImage } from '../src/page.js';
import { buildFragments } from '../src/render.js';

const SITE = 'https://databrokers.dev';
const PUBLIC = new URL('../public/', import.meta.url);
const DIST = new URL('../dist/', import.meta.url);
const AVATAR_TYPES = { 'image/png': 'png', 'image/jpeg': 'jpg', 'image/gif': 'gif', 'image/webp': 'webp' };
const AT_ONCE = 8;

const data = (name) => JSON.parse(readFileSync(new URL(`../../src/fuck_data_brokers/data/${name}.json`, import.meta.url), 'utf8'));

// A site that has no history yet, or does not answer, starts a new one: the "in 24 h" notes come
// back after a day.
async function readHistory() {
  try {
    return await (await fetchOk(`${SITE}/history.json?at=${Date.now()}`)).json();
  } catch (error) {
    console.log(`No earlier star counts: ${error.message}`);
    return [];
  }
}

// Copies each avatar into the site, so a visitor's browser never contacts GitHub. One that cannot
// be read is left out, and the page shows an empty circle in its place.
async function copyAvatars(ids) {
  const found = new Map();
  const left = [...ids].filter(Number.isSafeInteger);
  mkdirSync(new URL('gh/avatar/', DIST), { recursive: true });
  await Promise.all(Array.from({ length: AT_ONCE }, async () => {
    for (let id = left.pop(); id !== undefined; id = left.pop()) {
      try {
        const response = await fetchOk(`https://avatars.githubusercontent.com/u/${id}?s=96&v=4`);
        const ending = AVATAR_TYPES[response.headers.get('Content-Type')];
        if (!ending) continue;
        writeFileSync(new URL(`gh/avatar/${id}.${ending}`, DIST), Buffer.from(await response.arrayBuffer()));
        found.set(id, `/gh/avatar/${id}.${ending}`);
      } catch (error) {
        console.log(`No avatar: ${error.message}`);
      }
    }
  }));
  return found;
}

async function build() {
  const now = Date.now();
  const snapshot = await fetchSnapshot(brokerCount(data('brokers'), data('more_brokers')), process.env.GITHUB_TOKEN, now);
  const history = nextHistory(await readHistory(), snapshot.sources.repo.data, now);

  rmSync(DIST, { recursive: true, force: true });
  cpSync(PUBLIC, DIST, { recursive: true });
  const avatars = await copyAvatars(avatarIds(snapshot));
  writeFileSync(new URL('history.json', DIST), JSON.stringify(history));
  writeFileSync(new URL('og.png', DIST), await renderOg(snapshot, readFileSync(new URL('apple-touch-icon.png', PUBLIC))));

  const key = ogKey(snapshot);
  const edit = (name, change) => writeFileSync(new URL(name, DIST), change(readFileSync(new URL(name, PUBLIC), 'utf8')));
  edit('index.html', (html) => versionShareImage(fillLive(html, buildFragments(snapshot, history, avatars, now)), key));
  edit('data-brokers-debunked.html', (html) => versionShareImage(html, key));
  console.log(`Built: ${snapshot.sources.repo.data.stars} stars, ${snapshot.brokers.count} brokers, ${avatars.size} avatars, ${history.length} star counts.`);
}

// On GitHub, ready=true tells the workflow there is something to publish. The hourly run stays
// green when GitHub or PyPI does not answer: the site keeps its last numbers and the next run
// tries again. Any other run fails loudly.
try {
  await build();
  if (process.env.GITHUB_OUTPUT) appendFileSync(process.env.GITHUB_OUTPUT, 'ready=true\n');
} catch (error) {
  console.log(`${process.env.GITHUB_ACTIONS ? '::warning::' : ''}Nothing built: ${String(error.message).split('\n')[0]}`);
  if (process.env.GITHUB_EVENT_NAME !== 'schedule') throw error;
}
