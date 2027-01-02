// Reads what the page shows about this repository from GitHub and PyPI, once per build.
// Visitors never contact either of them: the numbers and the avatars are in the built files.

export const REPO = 'gary23w/f-ck_data_brokers';
export const MAINTAINER = 'gary23w';
export const MAINTAINER_ID = 61893883;
const PYPI_PROJECT = 'fuck-data-brokers';
const API = 'https://api.github.com';
const LIST_FILE = 'src/fuck_data_brokers/data/brokers.json';

const HISTORY_STEP_MS = 30 * 60 * 1000;
const HISTORY_KEEP_MS = 8 * 24 * 60 * 60 * 1000;
const TRIES = 3;

const SOURCES = {
  repo: `${API}/repos/${REPO}`,
  // anon=1 also returns commit authors with no GitHub account, as GitHub's own count does.
  contributors: `${API}/repos/${REPO}/contributors?per_page=100&anon=1`,
  commits: `${API}/repos/${REPO}/commits?per_page=30`,
  list: `${API}/repos/${REPO}/commits?path=${LIST_FILE}&per_page=1`,
  issues: `${API}/repos/${REPO}/issues?state=all&sort=updated&direction=desc&per_page=12`,
  pulls: `${API}/repos/${REPO}/pulls?state=open&per_page=100`,
  tests: `${API}/repos/${REPO}/actions/workflows/tests.yml/runs?branch=main&status=completed&per_page=1`,
  pypi: `https://pypi.org/pypi/${PYPI_PROJECT}/json`,
};

const firstLine = (text) => String(text || '').split('\n')[0].trim();
const wait = (ms) => new Promise((done) => { setTimeout(done, ms); });

// Each source is cut down to what the page shows.
export const REDUCE = {
  repo: (d) => ({
    stars: d.stargazers_count,
    forks: d.forks_count,
    openIssuesAndPulls: d.open_issues_count,
  }),
  // People with a profile keep login and id; authors with no account are counted, never named.
  contributors: (d) => d
    .filter((c) => c.type === 'User' || c.type === 'Anonymous')
    .map((c) => (c.type === 'User'
      ? { login: c.login, id: c.id, contributions: c.contributions }
      : { anonymous: true, contributions: c.contributions })),
  commits: (d) => d.map((c) => ({
    sha: c.sha,
    message: firstLine(c.commit?.message),
    login: c.author?.login ?? null,
    id: c.author?.id ?? null,
    at: c.commit?.committer?.date ?? c.commit?.author?.date ?? null,
  })),
  list: (d) => ({ at: d[0]?.commit?.committer?.date ?? null }),
  issues: (d) => d.map((i) => ({
    number: i.number,
    kind: i.pull_request ? 'pull' : 'issue',
    state: i.pull_request?.merged_at ? 'merged' : i.state,
    title: i.title,
    login: i.user?.login ?? null,
    id: i.user?.id ?? null,
    comments: i.comments,
    at: i.updated_at,
  })),
  pulls: (d) => ({ open: d.length }),
  tests: (d) => {
    const run = d.workflow_runs?.[0];
    return run ? { conclusion: run.conclusion, url: run.html_url, at: run.updated_at } : null;
  },
  pypi: (d) => ({ version: d.info?.version ?? null, at: d.urls?.[0]?.upload_time_iso_8601 ?? null }),
};

// The size of the list as the tool counts it (usable() in registry.py): a company two registries
// name is one broker, and the entries the tool leaves out are not counted.
export function brokerCount(list, more) {
  const out = new Set(Object.entries(more.left_out).flatMap(([key, entry]) => [key, ...(entry.also || [])]));
  return Object.entries(list.brokers).filter(([key, broker]) => !broker.same_as && !out.has(key)).length;
}

function requestHeaders(url, token) {
  const headers = { 'User-Agent': 'databrokers.dev', Accept: 'application/json' };
  if (url.startsWith(`${API}/`)) {
    headers.Accept = 'application/vnd.github+json';
    headers['X-GitHub-Api-Version'] = '2022-11-28';
    if (token) headers.Authorization = `Bearer ${token}`;
  }
  return headers;
}

// Tries again after a pause, so one dropped connection does not cost a build.
export async function fetchOk(url, options = {}, pause = 2000) {
  for (let attempt = 1; ; attempt += 1) {
    try {
      const response = await fetch(url, { ...options, signal: AbortSignal.timeout(20000) });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      return response;
    } catch (error) {
      if (attempt === TRIES) throw new Error(`${url}: ${error.message}`);
      await wait(pause * attempt);
    }
  }
}

// Every source must answer. A build that cannot read one of them fails, and the site that is
// already up stays as it is.
// count: how many brokers the list holds.
export async function fetchSnapshot(count, token, now = Date.now()) {
  const entries = await Promise.all(Object.entries(SOURCES).map(async ([name, url]) => {
    const response = await fetchOk(url, { headers: requestHeaders(url, token) });
    return [name, { data: REDUCE[name](await response.json()) }];
  }));
  const sources = Object.fromEntries(entries);
  return { refreshedAt: now, sources, brokers: { count, at: sources.list.data.at } };
}

// Star and fork counts of the last 8 days, for the "in 24 h" numbers. The site keeps them in
// /history.json, and each build reads the file the last one published. Anything in it that is
// not three numbers is dropped.
export function nextHistory(previous, repo, now) {
  const history = (Array.isArray(previous) ? previous : [])
    .filter((entry) => Array.isArray(entry) && entry.length === 3 && entry.every(Number.isFinite) && entry[0] <= now && now - entry[0] <= HISTORY_KEEP_MS);
  const last = history[history.length - 1];
  if (!last || now - last[0] >= HISTORY_STEP_MS) history.push([now, repo.stars, repo.forks]);
  return history;
}

// Every avatar the page may show, except the maintainer's photo.
export function avatarIds(snapshot) {
  const ids = new Set();
  const data = (name) => snapshot?.sources?.[name]?.data || [];
  for (const item of [...data('contributors'), ...data('commits'), ...data('issues')]) {
    if (item.id) ids.add(item.id);
  }
  ids.delete(MAINTAINER_ID);
  return ids;
}
