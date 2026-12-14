"""Personas: a made-up person's favourite sites, read by a browser on your computer so the trackers on those pages
file your connection under the wrong hobbies.

A persona is a small file of plain data: a name, a line about it, and a list of pages. Five come with the tool, and
anyone can add their own. A persona file is never code and is checked before it is used."""

import http.client
import ipaddress
import json
import random
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from pathlib import Path

from . import browser, clock, errors, storage
from . import VERSION


SHIPPED = storage.DATA / 'personas'
KEEP_RUNS = 400  # how many past sessions the record keeps
NOT_A_PLACE = ('local', 'localhost', 'internal', 'lan', 'home', 'corp', 'test', 'example', 'invalid', 'onion')

WHAT_IT_IS = ('What a persona does: a browser on this computer opens the persona\'s pages at a person\'s pace, in a profile folder of the tool\'s own, and closes.\n'
              'Your everyday browser, its cookies, logins and history are never touched. Nothing is clicked, typed, signed in to or downloaded,\n'
              'and a site whose robots file refuses automated visits is left alone.\n'
              'What it cannot do: change a record a broker holds under your name, or prove what any tracker made of it. The letters delete; this is noise.\n'
              'Ads, prices and recommendations on your connection may start to follow the persona. Pick a harmless one.')

STARTER = {'name': 'Lawn Bowls Fanatic', 'about': 'One line on who this is. Keep it harmless: a hobby, never health, money, politics or religion.',
           'sites': ['https://www.example.com/', 'https://www.example.org/clubs/', 'https://news.example.net/bowls/']}


def slug(name):
    return re.sub(r'[^a-z0-9]+', '-', str(name).lower()).strip('-')


def check_site(url):
    """One page address a persona may name: https, a public website, and nothing riding along in the address."""
    parts = urllib.parse.urlsplit(url) if isinstance(url, str) and len(url) <= 200 and re.fullmatch(r'[!-~]+', url) else None
    host = (parts.netloc if parts else '').lower()
    labels = host.split('.')
    if (not parts or parts.scheme != 'https' or len(labels) < 2 or not all(re.fullmatch(r'[a-z0-9]([a-z0-9-]*[a-z0-9])?', label) for label in labels)
            or not labels[-1].isalpha() or labels[-1] in NOT_A_PLACE):
        raise errors.Oops('Not a page a persona can visit: ' + str(url)[:80] + '. Give the https address of a public website, like https://www.example.com/fishing/')
    if parts.query or parts.fragment or '@' in url or '\\' in url:
        raise errors.Oops('A persona page is a plain address, with no "?", "#" or "@" in it: ' + url[:80])
    return 'https://' + host + (parts.path or '/')


def check(data):
    """A persona as the tool will use it, or errors.Oops saying what is wrong with the file. Only the keys listed
    here are ever read: a file cannot carry instructions."""
    if not isinstance(data, dict):
        raise errors.Oops('A persona file holds one persona: {"name": ..., "about": ..., "sites": [...]}. Run "persona template" for one to fill in.')
    extra = sorted(set(data) - {'name', 'about', 'sites', 'checked'})
    if extra:
        raise errors.Oops('A persona has a name, a line about it, sites, and the day they were checked. This file also has: ' + ', '.join(map(str, extra))[:120])
    name, about = data.get('name'), data.get('about', '')
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 \'-]{1,38}[A-Za-z0-9]', name.strip()):
        raise errors.Oops('Give the persona a name of 3 to 40 letters, numbers, spaces or hyphens.')
    if not isinstance(about, str) or len(about) > 200 or re.search(r'https?:|www\.|@', about):
        raise errors.Oops('The line about the persona is plain words, 200 characters at most, with no links or addresses.')
    sites = data.get('sites')
    if not isinstance(sites, list) or not 3 <= len(sites) <= 30:
        raise errors.Oops('A persona lists 3 to 30 pages under "sites".')
    sites = list(dict.fromkeys(check_site(url) for url in sites))
    if len(sites) < 3:
        raise errors.Oops('A persona lists at least 3 different pages.')
    checked = data.get('checked', '')
    if not isinstance(checked, str) or (checked and not re.fullmatch(r'\d{4}-\d\d-\d\d', checked)):
        raise errors.Oops('"checked" is the day the pages were last looked at, like 2026-01-31.')
    return dict({'name': ' '.join(name.split()), 'about': ' '.join(about.split()), 'sites': sites}, **({'checked': checked} if checked else {}))


def own_folder():
    return storage.private_folder(storage.home() / 'personas')


def read(file):
    try:
        return check(json.loads(Path(file).read_text(encoding='utf-8-sig')))
    except (OSError, UnicodeDecodeError):
        raise errors.Oops('Cannot read ' + str(file) + '.')
    except ValueError:
        raise errors.Oops(str(file) + ' is not a persona file: it is not valid JSON. Run "persona template" to see the shape.')


def everyone():
    """Every persona that can be worn, by its short name: the ones shipped with the tool, then your own."""
    found = {}
    for yours, folder in ((False, SHIPPED), (True, own_folder())):
        for file in sorted(folder.glob('*.json')):
            try:
                found.setdefault(file.stem, dict(read(file), yours=yours, key=file.stem))
            except errors.Oops:
                pass  # a file someone edited into nonsense is not offered
    return found


def get(name):
    known = everyone()
    wanted = slug(name)
    match = [key for key in known if key == wanted] or [key for key in known if wanted and wanted in key]
    if len(match) != 1:
        raise errors.Oops(('No persona called "' + str(name) + '".' if not match else '"' + str(name) + '" fits more than one persona.') + ' You have: ' + ', '.join(known))
    return known[match[0]]


def add(file):
    """Take a persona file someone wrote or was given: check it, and keep a clean copy with your things."""
    persona = read(file)
    key = slug(persona['name'])
    if (SHIPPED / (key + '.json')).exists():
        raise errors.Oops('"' + persona['name'] + '" is the name of a persona that comes with the tool. Give yours another name.')
    with storage.private_output(own_folder() / (key + '.json')) as saved:
        saved.write((json.dumps(persona, indent=1) + '\n').encode('utf-8'))
    return dict(persona, key=key)


def remove(name):
    persona = get(name)
    if not persona['yours']:
        raise errors.Oops('"' + persona['name'] + '" comes with the tool and stays. Only personas you added can be removed.')
    (own_folder() / (persona['key'] + '.json')).unlink()
    return persona


# Some special-purpose ranges count as global on older Pythons. None is needed for a website.
SPECIAL = tuple(map(ipaddress.ip_network, ('192.0.0.0/24', '192.88.99.0/24', '2001::/23', '2002::/16', '3fff::/20')))
UNICAST_V6 = ipaddress.ip_network('2000::/3')
NAT64 = ipaddress.ip_network('64:ff9b::/96')


def public_web_address(ip):
    """For mapped addresses and the standard NAT64 prefix, check the IPv4 destination too."""
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip in NAT64:
            ip = ipaddress.IPv4Address(ip.packed[-4:])
        elif ip not in UNICAST_V6:
            return False
    return ip.is_global and not ip.is_multicast and not any(ip in block for block in SPECIAL)


def public_addresses(host, port):
    """Where a name points, if every address it gives is on the public internet. A persona's site chooses its own
    answer, and it could name this computer, your home network or a cloud's metadata address (169.254.169.254)."""
    found = []
    for _, _, _, _, address in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        # An IPv6 scope can be in the address itself or in the fourth field of the socket address.
        if '%' in address[0] or (len(address) == 4 and address[3]) or not public_web_address(ipaddress.ip_address(address[0])):
            raise OSError(host + ' points to this computer, your own network or another address that is not a public website.')
        found.append(address[0])
    if not found:
        raise OSError('No address for ' + host)
    return found


class PublicOnly(http.client.HTTPSConnection):
    """A connection made only to an address that was just checked, so a name cannot give one answer to the check
    and another to the connection."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = self.connect_public

    def connect_public(self, address, *rest):
        if self._tunnel_host:
            # The proxy would look up the name again. Never let it choose another address or bypass it.
            raise OSError('Cannot verify the website address through an HTTPS proxy.')
        problem = OSError('No address for ' + str(address[0]))
        for ip in public_addresses(*address):
            try:
                return socket.create_connection((ip, address[1]), *rest)
            except OSError as failed:
                problem = failed
        raise problem


class PublicHTTPS(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(PublicOnly, req, context=self._context)


class StayPublic(urllib.request.HTTPRedirectHandler):
    """A robots file that sends the reader on is followed only to an address a persona could name itself: https and a
    public website. Anything else is read as a file that will not load, so the site is left alone."""

    max_redirections = 5
    max_repeats = 1

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            newurl = check_site(newurl)
        except (errors.Oops, ValueError):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_robots(site):
    """A site's robots file as (status, text). Read by the tool itself, with no cookies, before any visit, and only
    from public websites: never from this computer or your own network, however the site's name or redirect points."""
    url = urllib.parse.urljoin(check_site(site), '/robots.txt')
    asked = urllib.request.Request(url, headers={'User-Agent': 'fuck_data_brokers/' + VERSION + ' (reads robots.txt before a visit)', 'Accept': 'text/plain,*/*'})
    try:
        with urllib.request.build_opener(StayPublic, PublicHTTPS).open(asked, timeout=15) as answer:
            return answer.status, answer.read(500000).decode('utf-8-sig', 'replace')
    except urllib.error.HTTPError as problem:
        problem.close()
        return problem.code, ''


def allowed(url, rules, fetch=None):
    """May an automated visitor open this page? The site says so in its robots file, and the site's word is final:
    a refusal, a file that will not load, or a site that cannot be reached all mean the page is left alone.
    `rules` remembers each site's answer for the length of a session."""
    try:
        url = check_site(url)
    except (errors.Oops, ValueError):
        return False
    site = 'https://' + urllib.parse.urlsplit(url).netloc
    if site not in rules:
        try:
            status, text = (fetch or fetch_robots)(site)
        except (OSError, ValueError, http.client.HTTPException):
            status, text = 0, ''
        if status == 200:
            rules[site] = urllib.robotparser.RobotFileParser()
            rules[site].parse(text.lstrip('\ufeff').splitlines())
        else:
            rules[site] = 400 <= status < 500 and status not in (401, 403, 429)  # no robots file: nothing is refused
    rule = rules[site]
    return rule if isinstance(rule, bool) else rule.can_fetch('fuck_data_brokers', url)


def plan(persona, minutes, rng):
    """One session: the pages to read and how long to stay on each, as a list of (address, seconds), in the order
    they are read. The whole session takes about `minutes` at most. `rng` is a random.Random, so a test can ask for
    the same session twice."""
    # A different part of the list each time, so a daily run is not the same loop every day; each page once, read
    # for 20 to 75 seconds like someone who means it; the session ends early when the pages run out.
    pages, left = [], minutes * 60
    some = rng.sample(persona['sites'], rng.randint(max(1, (len(persona['sites']) + 1) // 2), len(persona['sites'])))
    for url in some:
        seconds = min(rng.randint(20, 75), left)
        if seconds < 20:
            break
        pages.append((url, seconds))
        left -= seconds
    return pages


def session(persona, minutes=5, show=False, say=print, rng=None, fetch=None, open_browser=None):
    """Wear a persona for one session. Returns what happened: pages read, pages left alone because the site
    refuses automated visits, and pages that would not open. Stopping early keeps what was done."""
    if not 1 <= minutes <= 60:
        raise errors.Oops('A session lasts 1 to 60 minutes.')
    rng, rules = rng or random.Random(), {}
    done = {'at': clock.now(), 'persona': persona['key'], 'read': [], 'left_alone': [], 'failed': []}
    pages = [(url, seconds) for url, seconds in plan(persona, minutes, rng) if allowed(url, rules, fetch) or done['left_alone'].append(url)]
    for url in done['left_alone']:
        say('  left alone, the site refused automated visits or its rules could not be checked: ' + url)
    if not pages:
        say('Nothing to read: every page of this persona was left alone.')
        return done
    try:
        with (open_browser or browser.Browser)(show=show) as window:
            for url, seconds in pages:
                say('  reading for ' + str(seconds) + ' s: ' + url)
                done['read' if window.visit(url, seconds, [rng.uniform(0.3, 0.9) for _ in range(max(1, seconds // 9))]) else 'failed'].append(url)
    except KeyboardInterrupt:
        say('\nStopped early. The browser is closed.')
    except errors.Oops as problem:
        if not done['read']:
            raise
        say(str(problem))
    return done


def record(state, done):
    """Keep the count of a session, never the pages: what a persona read is in its file already."""
    kept = state.setdefault('persona', {}).setdefault('runs', [])
    kept.append({'at': done['at'], 'persona': done['persona'], 'read': len(done['read']), 'left_alone': len(done['left_alone']), 'failed': len(done['failed'])})
    del kept[:-KEEP_RUNS]


def history(state):
    """What has been worn, and how much: per persona, the sessions, the pages read, and the first and last day."""
    seen = {}
    for run in (state.get('persona') or {}).get('runs', []):
        row = seen.setdefault(run['persona'], {'persona': run['persona'], 'sessions': 0, 'pages_read': 0, 'first': clock.day(run['at']), 'last': ''})
        row['sessions'], row['pages_read'], row['last'] = row['sessions'] + 1, row['pages_read'] + run['read'], clock.day(run['at'])
    return list(seen.values())
