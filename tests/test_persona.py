"""Personas: the files are plain data and checked, a site's refusal is final, and the browser is only ever told to
open a page and scroll."""

import contextlib
import http.client
import io
import json
import os
import random
import socket
import ssl
import sys
from pathlib import Path
from unittest import mock

from fuck_data_brokers import browser, cli, errors, persona, storage

from .support import FdbCase


GOOD = {'name': 'Lawn Bowls Fanatic', 'about': 'Rolls on Sundays.', 'sites': ['https://www.example.com/', 'https://www.example.org/clubs/', 'https://news.example.net/bowls/']}


def dns_answer(ip, scope=0):
    if ':' in ip:
        return (socket.AF_INET6, socket.SOCK_STREAM, 6, '', (ip, 443, 0, scope))
    return (socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 443))


class FakeBrowser:
    opened = []

    def __init__(self, show=False):
        self.show = show

    def __enter__(self):
        return self

    def __exit__(self, *problem):
        return False

    def visit(self, url, seconds, scrolls=()):
        FakeBrowser.opened.append((url, seconds))
        return 'broken' not in url


class PersonaTests(FdbCase):
    def test_five_personas_come_with_the_tool_and_every_one_passes_the_check(self):
        files = sorted(persona.SHIPPED.glob('*.json'))
        self.assertEqual(len(files), 5)
        for file in files:
            who = persona.read(file)
            self.assertEqual(persona.slug(who['name']), file.stem, 'a shipped file is named after its persona')
            self.assertRegex(who.get('checked', ''), r'^\d{4}-\d\d-\d\d$')
        self.assertEqual(len(persona.everyone()), 5)

    def test_a_persona_file_is_plain_data_and_anything_else_is_refused(self):
        self.assertEqual(persona.check(GOOD)['sites'][1], 'https://www.example.org/clubs/')
        bad_sites = ['http://www.example.com/', 'https://www.example.com/?ref=me', 'https://www.example.com/#x', 'https://someone:pw@www.example.com/', 'https://www.example.com:8443/',
                     'https://localhost/', 'https://router.local/', 'https://10.' + '0.0.1/', 'https://[::1]/', 'file:///etc/passwd', 'javascript:alert(1)', 'https://www.example.com/a b', 7]
        for site in bad_sites:
            with self.assertRaises(errors.Oops, msg=str(site)):
                persona.check(dict(GOOD, sites=GOOD['sites'] + [site]))
        for change in ({'name': 'x'}, {'name': '<script>'}, {'about': 'see https://www.example.com'}, {'sites': GOOD['sites'][:2]}, {'sites': GOOD['sites'][:1] * 3}, {'sites': 'https://www.example.com/'},
                       {'run': 'rm -rf'}, {'searches': ['tractors']}, {'checked': 'yesterday'}):
            with self.assertRaises(errors.Oops, msg=str(change)):
                persona.check(dict(GOOD, **change))
        with self.assertRaises(errors.Oops):
            persona.check([GOOD])

    def test_your_own_persona_is_added_listed_worn_by_name_and_removed(self):
        file = Path(self.folder.name, 'mine.json')
        file.write_text(json.dumps(GOOD), encoding='utf-8')
        self.assertEqual(persona.add(file)['key'], 'lawn-bowls-fanatic')
        self.assertTrue(persona.get('lawn bowls')['yours'])
        self.assertEqual(len(persona.everyone()), 6)
        file.write_text(json.dumps(dict(GOOD, name='Weekend Angler')), encoding='utf-8')
        with self.assertRaises(errors.Oops):
            persona.add(file)
        file.write_text('{not json', encoding='utf-8')
        with self.assertRaises(errors.Oops):
            persona.add(file)
        with self.assertRaises(errors.Oops):
            persona.remove('weekend-angler')
        persona.remove('lawn-bowls-fanatic')
        with self.assertRaises(errors.Oops):
            persona.get('lawn')

    def test_a_site_that_refuses_automated_visits_is_left_alone(self):
        answers = {'https://www.example.com': (200, 'User-agent: *\nDisallow: /private/\n'), 'https://www.example.org': (403, ''), 'https://news.example.net': (404, ''), 'https://slow.example.com': (503, '')}
        asked = []

        def fetch(site):
            asked.append(site)
            if site not in answers:
                raise OSError('unreachable')
            return answers[site]
        rules = {}
        self.assertTrue(persona.allowed('https://www.example.com/fishing/', rules, fetch))
        self.assertFalse(persona.allowed('https://www.example.com/private/x', rules, fetch))
        self.assertFalse(persona.allowed('https://www.example.org/', rules, fetch), 'a robots file that is refused refuses everything')
        self.assertTrue(persona.allowed('https://news.example.net/', rules, fetch), 'no robots file refuses nothing')
        self.assertFalse(persona.allowed('https://slow.example.com/', rules, fetch))
        self.assertFalse(persona.allowed('https://gone.example.com/', rules, fetch))
        self.assertEqual(len(asked), 5, 'each site is asked once a session')

    def test_robots_bom_and_http_client_errors_still_fail_closed(self):
        # A UTF-8 BOM on line 1 must not hide the User-agent directive from RobotFileParser.
        rules = {}
        bom_robots = lambda site: (200, '\ufeffUser-agent: *\nDisallow: /private/\n')
        self.assertTrue(persona.allowed('https://bom.example.com/public/', rules, bom_robots))
        self.assertFalse(persona.allowed('https://bom.example.com/private/x', rules, bom_robots))

        # fetch_robots itself strips a leading UTF-8 BOM when decoding the HTTP body.
        class BomResponse(io.BytesIO):
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        reader = mock.Mock(open=mock.Mock(return_value=BomResponse(b'\xef\xbb\xbfUser-agent: *\nDisallow: /\n')))
        with mock.patch.object(persona.urllib.request, 'build_opener', return_value=reader):
            status, text = persona.fetch_robots('https://bom-wire.example.com')
        self.assertEqual(status, 200)
        self.assertTrue(text.startswith('User-agent: *'))

        # Broken HTTP responses raise http.client.HTTPException (not OSError/ValueError) and must leave the page alone.
        for error in (http.client.IncompleteRead(b'part'), http.client.BadStatusLine('garbage')):
            def broken(site, err=error):
                raise err
            self.assertFalse(persona.allowed('https://broken-http.example.com/', {}, broken))

    @mock.patch.object(persona.urllib.request, 'getproxies', lambda: {})
    def test_robots_are_read_only_from_public_websites(self):
        # A redirect is followed only to an address a persona could name itself.
        asked, follow = persona.urllib.request.Request('https://www.example.com/robots.txt'), persona.StayPublic()
        for there in ('http://127.0.0.1:8080/latest/meta-data/', 'https://169.254.169.254/latest/', 'https://localhost/robots.txt',
                      'https://metadata.google.internal/', 'http://www.example.org/robots.txt'):
            self.assertIsNone(follow.redirect_request(asked, None, 302, 'Found', {}, there), there)
        self.assertEqual(follow.redirect_request(asked, None, 301, 'Moved', {}, 'https://www.example.org/robots.txt').full_url, 'https://www.example.org/robots.txt')

        # A public-looking name that points to this computer is never connected to, and its site is left alone.
        listener = socket.create_server(('127.0.0.1', 0))
        listener.setblocking(False)
        here = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', listener.getsockname()[1]))]
        with listener, mock.patch.object(persona.socket, 'getaddrinfo', return_value=here):
            with self.assertRaises(OSError):
                persona.fetch_robots('https://www.example.com')
            self.assertFalse(persona.allowed('https://www.example.com/fishing/', {}))
            with self.assertRaises(BlockingIOError, msg='nothing connected to this computer'):
                listener.accept()

        # A public answer is connected to as it was checked; one private answer among public ones refuses the name.
        public = (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.215.14', 443))
        for answers, reached in (([public], ('93.184.215.14', 443)), ([public, here[0]], None)):
            with mock.patch.object(persona.socket, 'getaddrinfo', return_value=answers), \
                    mock.patch.object(persona.socket, 'create_connection', side_effect=OSError('stopped here')) as connect:
                with self.assertRaises(OSError):
                    persona.fetch_robots('https://www.example.com')
            self.assertEqual(connect.call_args[0][0] if connect.called else None, reached)

    def test_the_first_page_is_checked_even_with_cached_rules(self):
        with mock.patch.object(persona.urllib.request, 'build_opener') as opener:
            for site in ('http://www.example.com', 'https://localhost', 'https://www.example.com:8443', 'file:///tmp'):
                self.assertFalse(persona.allowed(site, {'https://www.example.com': True}), site)
                with self.assertRaises(errors.Oops):
                    persona.fetch_robots(site)
            opener.assert_not_called()

    @mock.patch.object(persona.urllib.request, 'getproxies', lambda: {})
    def test_one_non_public_answer_stops_the_whole_lookup(self):
        public = dns_answer('93.184.215.14')
        blocked = ['224.0.0.1', '192.0.0.8', '100.64.0.1', '169.254.169.254', '::1', 'ff02::1', 'fe80::1%3',
                   '::ffff:127.0.0.1', '64:ff9b::7f00:1', '64:ff9b:1::1', '2002::1', '3fff::1', '2001:4860::1%3']
        for ip in blocked:
            with self.subTest(ip=ip), mock.patch.object(socket, 'getaddrinfo', return_value=[public, dns_answer(ip)]), \
                    mock.patch.object(socket, 'create_connection', side_effect=AssertionError('must not connect')):
                self.assertFalse(persona.allowed('https://www.example.com/', {}))
        for answers in ([], [dns_answer('2001:4860::1', scope=3)]):
            with mock.patch.object(socket, 'getaddrinfo', return_value=answers), self.assertRaises(OSError):
                persona.public_addresses('www.example.com', 443)

    @mock.patch.object(persona.urllib.request, 'getproxies', lambda: {})
    def test_robots_redirects_check_every_hop_before_connecting(self):
        # Run the real redirect, HTTP and robots handlers. Only DNS, the sockets and TLS are stand-ins.
        def redirect(path):
            return ('HTTP/1.1 302 Found\r\nLocation: ' + path + '\r\nContent-Length: 0\r\n\r\n').encode()

        def connection(address, *args):
            reached.append(address)
            sock = mock.Mock()
            sock.makefile.return_value = io.BytesIO(responses.pop(0))
            return sock

        first = '93.184.215.14'
        other = 'https://rules.example.org/robots.txt'
        public = '2001:4860:4860::8888'
        rules = b'HTTP/1.1 200 OK\r\nConnection: close\r\n\r\nUser-agent: *\nDisallow: /private/\n'
        for last, ok in ((public, True), ('64:ff9b::5db8:d70e', True), ('::ffff:93.184.215.14', True), ('::1', False)):
            responses, reached = [redirect('/rules'), redirect(other), rules], []
            answers = [[dns_answer(ip)] for ip in (first, first, last)]
            with self.subTest(last=last), mock.patch.object(socket, 'getaddrinfo', side_effect=answers) as lookup, \
                    mock.patch.object(socket, 'create_connection', side_effect=connection), \
                    mock.patch.object(ssl.SSLContext, 'wrap_socket', side_effect=lambda sock, **kw: sock) as tls:
                cache = {}
                self.assertEqual(persona.allowed('https://www.example.com/fishing/', cache), ok)
                self.assertFalse(persona.allowed('https://www.example.com/private/', cache))
                self.assertEqual([call[0][0] for call in lookup.call_args_list], ['www.example.com', 'www.example.com', 'rules.example.org'])
                self.assertEqual(reached, [(first, 443)] * 2 + ([(last, 443)] if ok else []))
                self.assertEqual([call[1]['server_hostname'] for call in tls.call_args_list], ['www.example.com'] * 2 + (['rules.example.org'] if ok else []))

        for hops in (5, 6):
            responses, reached = [redirect('/rules/' + str(i)) for i in range(hops)] + [rules], []
            with mock.patch.object(socket, 'getaddrinfo', return_value=[dns_answer(first)]), \
                    mock.patch.object(socket, 'create_connection', side_effect=connection), \
                    mock.patch.object(ssl.SSLContext, 'wrap_socket', side_effect=lambda sock, **kw: sock):
                self.assertEqual(persona.allowed('https://www.example.com/', {}), hops == 5)
                self.assertEqual(len(reached), 6)

    def test_a_session_keeps_to_its_minutes_and_reads_only_the_persona_pages(self):
        who = dict(persona.check(GOOD), key='lawn-bowls-fanatic')
        for minutes in (1, 3, 10):
            pages = persona.plan(who, minutes, random.Random(4))
            self.assertTrue(pages)
            self.assertLessEqual(sum(seconds for url, seconds in pages), minutes * 60)
            self.assertTrue(all(url in who['sites'] and seconds >= 20 for url, seconds in pages))
        self.assertEqual(persona.plan(who, 5, random.Random(9)), persona.plan(who, 5, random.Random(9)))

    def test_a_session_visits_what_is_allowed_and_records_counts_only(self):
        who = dict(persona.check(dict(GOOD, sites=GOOD['sites'] + ['https://broken.example.com/'])), key='lawn-bowls-fanatic')
        FakeBrowser.opened = []
        said = []
        with mock.patch.object(persona, 'plan', lambda who, minutes, rng: [(url, 30) for url in who['sites']]):  # every page, so each outcome is seen
            done = persona.session(who, 10, say=said.append, rng=random.Random(1), open_browser=FakeBrowser,
                                   fetch=lambda site: (403, '') if 'example.org' in site else (404, ''))
        self.assertEqual(done['left_alone'], ['https://www.example.org/clubs/'])
        self.assertEqual(done['failed'], ['https://broken.example.com/'])
        self.assertEqual(sorted(done['read']), ['https://news.example.net/bowls/', 'https://www.example.com/'])
        self.assertNotIn('https://www.example.org/clubs/', [url for url, seconds in FakeBrowser.opened])
        persona.record(self.state, done)
        self.assertEqual(self.state['persona']['runs'][0]['read'], 2)
        self.assertNotIn('example', json.dumps(self.state['persona']), 'the record holds counts, not addresses')
        self.assertEqual(persona.history(self.state)[0]['pages_read'], 2)
        with self.assertRaises(errors.Oops):
            persona.session(who, 0, open_browser=FakeBrowser)

    def test_the_command_line_lists_shows_and_explains(self):
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(cli.main(['persona']), 0)
            self.assertEqual(cli.main(['persona', 'show', 'tractor']), 0)
            self.assertEqual(cli.main(['persona', 'template']), 0)
            self.assertEqual(cli.main(['persona', 'status']), 0)
            self.assertEqual(cli.main(['persona', 'run']), 1, 'nothing worn yet and no name given')
            self.assertEqual(cli.main(['persona', 'add']), 1)
            self.assertEqual(cli.main(['persona', 'run', 'tractor', '--minutes', '0']), 1)
        text = shown.getvalue()
        self.assertIn('Vintage Tractor Collector', text)
        self.assertIn('never touched', text)
        self.assertIn('No persona worn yet', text)
        persona.check(json.loads(text[text.index('{'):text.index('}') + 1]))


class BrowserTests(FdbCase):
    """The tool's side of the browser's remote control, against a stand-in that speaks the same protocol."""

    STAND_IN = r'''
import json, os, sys
heard = open(sys.argv[1], 'a', encoding='utf-8')
def note(*what):
    heard.write(json.dumps(what) + '\n')
    heard.flush()
note('started with', sys.argv[2:])
pipes = [flag.split('=')[1].split(',') for flag in sys.argv if flag.startswith('--remote-debugging-io-pipes=')]
if pipes:
    import msvcrt
    ask, answer = msvcrt.open_osfhandle(int(pipes[0][0]), os.O_RDONLY), msvcrt.open_osfhandle(int(pipes[0][1]), 0)
else:
    ask, answer = 3, 4
def say(message):
    os.write(answer, json.dumps(message).encode() + b'\0')
rest = b''
while True:
    more = os.read(ask, 65536)
    if not more:
        note('hung up on')
        break
    *whole, rest = (rest + more).split(b'\0')
    for text in whole:
        asked = json.loads(text)
        note(asked['method'], asked.get('params'))
        result = {'Target.getTargets': {'targetInfos': [{'type': 'page', 'targetId': 'T1'}]}, 'Target.attachToTarget': {'sessionId': 'S1'},
                  'Browser.getWindowForTarget': {'windowId': 3}}.get(asked['method'], {})
        if asked['method'] == 'Browser.close':
            sys.exit(0)
        if asked['method'] == 'Page.navigate':
            if 'nowhere' in asked['params']['url']:
                result = {'errorText': 'net::ERR_NAME_NOT_RESOLVED'}
            say({'method': 'Page.javascriptDialogOpening', 'params': {'type': 'alert'}, 'sessionId': 'S1'})
        whole_answer = json.dumps({'id': asked['id'], 'result': result}).encode() + b' ' * 300 + b'\0'
        os.write(answer, whole_answer[:10])  # an answer arriving in two pieces is still one answer
        os.write(answer, whole_answer[10:])
        if asked['method'] == 'Page.navigate':
            say({'method': 'Page.loadEventFired', 'sessionId': 'S1'})
'''

    def stand_in(self):
        """A program that answers as a browser does, over the pipes it is handed, and writes down what it was told.
        Returns the command that starts it, a profile folder, and a way to read what it wrote."""
        script, log, profile = Path(self.folder.name, 'stand_in.py'), Path(self.folder.name, 'heard.txt'), Path(self.folder.name, 'profile')
        script.write_text(self.STAND_IN, encoding='utf-8')
        return [sys.executable, '-I', str(script), str(log)], profile, lambda: [tuple(json.loads(line)) for line in log.read_text(encoding='utf-8').splitlines()]

    def test_a_visit_opens_the_page_scrolls_and_declines_what_the_page_asks(self):
        command, profile, heard = self.stand_in()
        with browser.Browser(profile=profile, program=command) as window:
            self.assertTrue(window.visit('https://www.example.com/', 0.2, [0.5]))
            self.assertFalse(window.visit('https://nowhere.example.com/', 0.2, [0.5]))
            process = window.process
        self.assertIsNotNone(process.poll(), 'the browser is gone when the visit is over')
        heard = heard()
        methods = [what[0] for what in heard[1:]]
        self.assertIn(('Browser.setDownloadBehavior', {'behavior': 'deny'}), heard)
        self.assertIn(('Page.navigate', {'url': 'https://www.example.com/'}), heard)
        self.assertIn(('Page.handleJavaScriptDialog', {'accept': False}), heard)
        self.assertIn(('Browser.setWindowBounds', {'windowId': 3, 'bounds': {'windowState': 'minimized'}}), heard)
        self.assertEqual(methods[-1], 'Browser.close')
        allowed = {'Browser.getVersion', 'Browser.setDownloadBehavior', 'Target.getTargets', 'Target.attachToTarget', 'Page.enable', 'Browser.getWindowForTarget', 'Browser.setWindowBounds',
                   'Emulation.setFocusEmulationEnabled', 'Page.navigate', 'Page.handleJavaScriptDialog', 'Runtime.evaluate', 'Browser.close'}
        self.assertEqual(set(methods) - allowed, set(), 'the browser is never told to click, type or submit')
        scripts = [params['expression'] for what, params in heard[1:] if what == 'Runtime.evaluate']
        self.assertTrue(scripts and all(script.startswith('window.scrollBy(') for script in scripts))

    def test_the_browser_is_driven_over_a_pipe_of_its_own_and_never_over_a_port(self):
        """A port on this computer answers any program and any account on it: whoever finds it drives the browser,
        which can open the files of the person running the tool. A pipe is held by the tool and the browser only."""
        command, profile, heard = self.stand_in()
        with browser.Browser(profile=profile, program=command) as window:
            process = window.process
            window.wire.hang_up()  # as when the tool is cut short: nothing says goodbye
            self.assertEqual(process.wait(10), 0, 'a browser whose tool is gone leaves by itself')
        flags = heard()[0][1]
        self.assertIn('--remote-debugging-pipe', flags)
        self.assertFalse([flag for flag in flags if 'remote-debugging-port' in flag or 'remote-debugging-address' in flag])
        self.assertEqual(heard()[-1], ('hung up on',))
        self.assertFalse((profile / 'DevToolsActivePort').exists())

    def test_a_program_that_never_answers_is_said_in_plain_words(self):
        script = Path(self.folder.name, 'mute.py')
        script.write_text('import sys\n', encoding='utf-8')
        with self.assertRaises(errors.Oops):
            with browser.Browser(profile=Path(self.folder.name, 'profile'), program=[sys.executable, '-I', str(script)]):
                pass

    def test_no_browser_on_the_computer_is_said_in_plain_words(self):
        with mock.patch.dict(os.environ, {'FDB_BROWSER': str(Path(self.folder.name, 'nothing-here'))}):
            with self.assertRaises(errors.Oops):
                browser.find()
        self.assertTrue(storage.home().exists())

    def test_browser_override_must_be_a_full_executable_path(self):
        folder = Path(self.folder.name, 'Browser With Spaces')
        folder.mkdir()
        program = folder / ('chrome.exe' if os.name == 'nt' else 'google-chrome')
        program.touch(mode=0o700)
        with mock.patch.dict(os.environ, {'FDB_BROWSER': str(program), 'PATH': str(folder)}):
            self.assertEqual(Path(browser.find()[1]), program)
            (folder / 'nested').mkdir()
            os.environ['FDB_BROWSER'] = str(folder / 'nested' / '..' / program.name)
            with self.assertRaisesRegex(errors.Oops, 'FDB_BROWSER'):
                browser.find()
            previous = os.getcwd()
            try:
                os.chdir(folder)
                os.environ['FDB_BROWSER'] = program.name
                with self.assertRaisesRegex(errors.Oops, 'FDB_BROWSER'):
                    browser.find()
            finally:
                os.chdir(previous)
            other = folder / 'browser.cmd'
            other.touch(mode=0o700 if os.name == 'nt' else 0o600)
            os.environ['FDB_BROWSER'] = str(other)
            with self.assertRaisesRegex(errors.Oops, 'FDB_BROWSER'):
                browser.find()

    def test_browser_choice_only_selects_an_installed_browser(self):
        root = Path(self.folder.name)
        first, second = root / 'first', root / 'second'
        name = 'chromium.exe' if os.name == 'nt' else 'chromium'
        for folder in (first, second):
            folder.mkdir()
            (folder / name).touch(mode=0o700)
        unrelated = first / ('other.exe' if os.name == 'nt' else 'other')
        unrelated.touch(mode=0o700)
        (root / name).touch(mode=0o700)
        with mock.patch.dict(os.environ, {'PATH': os.pathsep.join([str(first), str(second)])}):
            for path in (unrelated, root / name):
                with self.subTest(path=path), self.assertRaisesRegex(errors.Oops, 'FDB_BROWSER'):
                    os.environ['FDB_BROWSER'] = str(path)
                    browser.find()
            os.environ['FDB_BROWSER'] = str(second / name)
            self.assertEqual(Path(browser.find()[1]), second / name)

    def test_browser_lookup_skips_the_working_directory(self):
        folder = Path(self.folder.name)
        install = folder / 'installed'
        install.mkdir()
        name = 'test-browser' + ('.exe' if os.name == 'nt' else '')
        for parent in (folder, install):
            (parent / name).touch(mode=0o700)
        browsers = {'Test': ('missing.exe', 'missing.app', ('test-browser',))}
        previous = os.getcwd()
        try:
            os.chdir(folder)
            with mock.patch.object(browser, 'NAMES', browsers), mock.patch.dict(os.environ, {
                    'FDB_BROWSER': '', 'PATH': os.pathsep.join(['.', '', str(install)])}):
                self.assertEqual(browser.find(), ('Test', str(install / name)))
        finally:
            os.chdir(previous)
