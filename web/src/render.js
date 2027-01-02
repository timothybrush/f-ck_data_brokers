// Turns the GitHub snapshot into HTML fragments for the [data-live] slots in
// public/index.html. Everything that came from GitHub is escaped, and crude
// words in names and titles are masked so other people's text cannot get the
// page filed under profanity.
import { MAINTAINER, MAINTAINER_ID, REPO } from './github.js';

const GITHUB = 'https://github.com';
const HOUR = 60 * 60 * 1000;
const DAY = 24 * HOUR;

export function escapeHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

const CRUDE = /(motherf|f+u+c+k|s+h+i+t|c+u+n+t|b+i+t+c+h|a+s+s+h+o+l+e|n+i+g+g|f+a+g+g+o+t)/gi;

export function mask(value) {
  return String(value ?? '').replace(CRUDE, (word) => word[0] + '*'.repeat(word.length - 1));
}

const safe = (value) => escapeHtml(mask(value));
const number = (value) => Number(value || 0).toLocaleString('en-US');

const dateText = (at) => new Date(at).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' });

// The built page says the date, which stays true however old the page is. ready.js turns it into
// "5 min ago" in the browser before the page is first drawn.
export function when(iso, withTime = false) {
  const at = Date.parse(iso);
  if (!Number.isFinite(at)) return '';
  const stamp = new Date(at).toISOString();
  return `<time data-ago datetime="${stamp}">${dateText(at)}${withTime ? `, ${stamp.slice(11, 16)} UTC` : ''}</time>`;
}

function truncate(text, max) {
  const value = String(text ?? '');
  return value.length > max ? `${value.slice(0, max - 1).trimEnd()}…` : value;
}

// The maintainer is shown with the black agent mark, never a photo.
function avatar(avatars, login, id, size) {
  const src = login === MAINTAINER || id === MAINTAINER_ID ? '/apple-touch-icon.png' : avatars.get(id);
  if (!src) return `<span class="avatar avatar-empty" aria-hidden="true"></span>`;
  return `<img class="avatar" src="${src}" alt="GitHub avatar" width="${size}" height="${size}" loading="lazy" decoding="async">`;
}

// A name that needs masking is shown without a link: the address would carry the word.
const linkable = (login) => login && mask(login) === login;

function profile(login) {
  if (!login) return '<span>someone</span>';
  if (login.endsWith('[bot]')) return `<span>${safe(login.replace('[bot]', ''))} (bot)</span>`;
  if (!linkable(login)) return `<span>${safe(login)}</span>`;
  return `<a href="${GITHUB}/${encodeURIComponent(login)}">${safe(login)}</a>`;
}

// Change over the last 24 hours, once there is a day of samples to compare with.
export function dayDelta(history, now, index) {
  if (!history.length || now - history[0][0] < 20 * HOUR) return null;
  const then = history.find(([at]) => at >= now - DAY) || history[0];
  const latest = history[history.length - 1];
  return latest[index] - then[index];
}

function stat(label, value, note = '') {
  return `<div><dt>${label}</dt><dd>${value}</dd>${note ? `<dd class="stat-note">${note}</dd>` : ''}</div>`;
}

// avatars: GitHub id to the address of the copy of that avatar in the built site.
export function buildFragments(snapshot, history = [], avatars = new Map(), now = Date.now()) {
  const data = (name) => snapshot?.sources?.[name]?.data ?? null;
  const repo = data('repo');
  const contributors = data('contributors') || [];
  const commits = data('commits') || [];
  const issues = data('issues') || [];
  const pulls = data('pulls');
  const tests = data('tests');
  const pypi = data('pypi');
  const fragments = {};
  if (!snapshot) return fragments;

  if (repo) {
    const parts = [`${number(repo.stars)} stars`, `${number(repo.forks)} forks`];
    if (contributors.length) parts.push(`${number(contributors.length)} contributors`);
    if (snapshot.brokers) parts.push(`${number(snapshot.brokers.count)} brokers on the list`);
    fragments['hero-live'] = parts.map((part) => `<li>${part}</li>`).join('');
  }

  fragments.updated = `Read from GitHub ${when(new Date(snapshot.refreshedAt).toISOString(), true)}. Refreshes about every hour.`;

  const stats = [];
  if (repo) {
    const stars = dayDelta(history, now, 1);
    const forks = dayDelta(history, now, 2);
    stats.push(stat('Stars', number(repo.stars), stars === null ? '' : `+${number(stars)} in 24 h`));
    stats.push(stat('Forks', number(repo.forks), forks === null ? '' : `+${number(forks)} in 24 h`));
  }
  if (contributors.length) stats.push(stat('Contributors', number(contributors.length)));
  if (repo && pulls) {
    stats.push(stat('Open issues', number(Math.max(0, repo.openIssuesAndPulls - pulls.open))));
    stats.push(stat('Open pull requests', number(pulls.open)));
  }
  if (snapshot.brokers) stats.push(stat('Brokers in the list', number(snapshot.brokers.count), `as of ${when(snapshot.brokers.at)}`));
  if (pypi?.version) stats.push(stat('Latest release', `<span class="mono">${escapeHtml(pypi.version)}</span>`, when(pypi.at)));
  if (tests) {
    const label = tests.conclusion === 'success' ? 'Passing' : tests.conclusion === 'failure' ? 'Failing' : escapeHtml(tests.conclusion || 'Unknown');
    stats.push(stat('Tests on main', `<a href="${escapeHtml(tests.url)}">${label}</a>`, when(tests.at)));
  }
  if (stats.length) fragments.stats = stats.join('');

  if (commits.length) {
    fragments.commits = commits.slice(0, 6).map((commit) => `<li>
      ${avatar(avatars, commit.login, commit.id, 32)}
      <div><a class="feed-title" href="${GITHUB}/${REPO}/commit/${escapeHtml(commit.sha)}">${safe(truncate(commit.message, 110))}</a>
      <p class="feed-meta">${profile(commit.login)} · ${when(commit.at)} · <span class="mono">${escapeHtml(String(commit.sha).slice(0, 7))}</span></p></div>
    </li>`).join('');
  }

  if (issues.length) {
    fragments.issues = issues.slice(0, 8).map((item) => {
      const kind = item.kind === 'pull' ? 'Pull request' : 'Issue';
      const path = item.kind === 'pull' ? 'pull' : 'issues';
      const comments = item.comments ? ` · ${number(item.comments)} comment${item.comments === 1 ? '' : 's'}` : '';
      return `<li>
      ${avatar(avatars, item.login, item.id, 32)}
      <div><p class="feed-kind"><span>${kind}</span><span class="state state-${escapeHtml(item.state)}">${escapeHtml(item.state)}</span></p>
      <a class="feed-title" href="${GITHUB}/${REPO}/${path}/${Number(item.number)}">#${Number(item.number)} ${safe(truncate(item.title, 110))}</a>
      <p class="feed-meta">${profile(item.login)} · updated ${when(item.at)}${comments}</p></div>
    </li>`;
    }).join('');
  }

  if (contributors.length) {
    fragments['contributor-count'] = `${number(contributors.length)} people`;
    // Commit authors with no GitHub account are counted, as GitHub counts them, and shown
    // as one "+N more" entry: their names exist only in raw git metadata.
    const unnamed = contributors.filter((person) => person.anonymous).length;
    fragments.contributors = contributors.filter((person) => !person.anonymous).map((person) => {
      const inner = `${avatar(avatars, person.login, person.id, 48)}<span class="contributor-name">${safe(person.login)}</span>
      <span class="contributor-count">${number(person.contributions)} commit${person.contributions === 1 ? '' : 's'}</span>`;
      return linkable(person.login)
        ? `<li><a href="${GITHUB}/${encodeURIComponent(person.login)}">${inner}</a></li>`
        : `<li><span class="contributor">${inner}</span></li>`;
    }).join('') + (unnamed
      ? `<li><span class="contributor"><span class="avatar avatar-more" aria-hidden="true">+${number(unnamed)}</span><span class="contributor-name">${number(unnamed)} more</span>
      <span class="contributor-count">no GitHub profile</span></span></li>`
      : '');
  }

  return fragments;
}
