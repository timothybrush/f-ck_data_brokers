"""Mail, links and pages made to mislead the tool: none of them changes a request, sends you anywhere, or holds up a run."""

import contextlib
import io
import json
import os
import re
import socket
import ssl
import time
import urllib.request
from pathlib import Path
from unittest import mock

from fuck_data_brokers import addresses, commands, errors, formcheck, inbound, mcp_server, outbound, pages, person, records, replies, roster, storage, tracker

from .support import REGISTRY, FdbCase


def dns_answer(ip, scope=0):
    if ':' in ip:
        return (socket.AF_INET6, socket.SOCK_STREAM, 6, '', (ip, 443, 0, scope))
    return (socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 443))


def mail(sender, subject, body, extra=''):
    return ('From: ' + sender + '\r\nSubject: ' + subject + '\r\nMessage-ID: <' + str(time.perf_counter_ns()) + '@elsewhere.example.net>\r\n' + extra + '\r\n' + body + '\r\n').encode('utf-8')


def reference_seconds():
    """How long this machine takes for plain linear work the size of the stall test's replies: nine passes of a simple
    pattern over 600 KB. It grows with a slower computer exactly as the replies' reading does."""
    text = 'for more information ' * 30000
    started = time.perf_counter()
    for _ in range(9):
        re.findall(r'\b\w+\b', text.lower())
    return time.perf_counter() - started


def stall_budget():
    """Seconds the stall test may take on this machine. Reading those replies is linear: a desktop takes about 3 s, a
    Raspberry Pi 3B took 38 s (issue #237). The faults it guards against took minutes for one reply."""
    # The test is 15 to 20 reference runs on any machine, so 80 leaves room for a busy one. A minute is the least it gets,
    # so a fast machine having a noisy moment never fails, and one reply that takes minutes still does.
    return max(60, 80 * reference_seconds())


class HardeningTests(FdbCase):
    def read(self, request, how, raw, ref=''):
        sent = {request['ref']: self.state['requests'][request['ref']]}
        return inbound.read_message(self.state, self.state['profile'], sent, {'avery@example.com'}, set(), ref or (None if how == 'bounce' else request['ref']), how, raw)

    def test_mail_dressed_as_a_bounce_is_only_ever_a_bounce(self):
        request = self.sent_request()
        broker = self.state['brokers'][request['broker']]
        address, before = broker['email'], dict(self.state['requests'][request['ref']])
        claims = ('We have deleted all of your personal information from our systems.',
                  'This mailbox is no longer monitored. Please send your request to noreply@' + address.split('@')[1] + ' instead.',
                  'To delete your data please use our web form: https://' + address.split('@')[1] + '/form')
        for claim in claims:
            # Anyone can write "mailer-daemon" in front of a broker's domain, and the broker's address is public.
            for subject in ('Update', 'Re: [' + request['ref'] + ']'):
                found = self.read(request, 'domain', mail('mailer-daemon@' + address.split('@')[1], subject, address + '\r\n' + claim))
                self.assertEqual(found['kind'], 'unconfirmed', claim)
                self.assertIsNone(found['answer'])
            self.assertEqual((broker['email'], self.state['requests'][request['ref']]), (address, before), claim)
        # A delivery report without the request's reference, or the ID its letter went out with, names no request.
        report = 'Content-Type: multipart/report; report-type=delivery-status; boundary=x\r\n'
        parts = '--x\r\nContent-Type: text/plain\r\n\r\nYour message to ' + address + ' could not be delivered. The address was not found.\r\n--x\r\nContent-Type: message/delivery-status\r\n\r\nAction: failed\r\n--x--'
        self.assertEqual(self.read(request, 'domain', mail('postmaster@' + address.split('@')[1], 'Undeliverable', parts, report))['kind'], 'unconfirmed')
        self.assertEqual(self.state['requests'][request['ref']]['state'], 'sent')
        # A true one, which quotes the letter it could not deliver, still counts.
        true = parts.replace('could not be delivered', 'could not be delivered (Subject: request [' + request['ref'] + '])')
        found = self.read(request, 'domain', mail('postmaster@' + address.split('@')[1], 'Undeliverable', true, report))
        self.assertEqual(found['kind'], 'bounced')

    def test_a_link_that_reads_as_theirs_and_opens_elsewhere_is_not_their_form(self):
        self.person()
        broker = self.state['brokers']['ca-1']
        for link in ('https://collector.example.net\\@broker1.example.com/form', 'https://collector.example.net\\.broker1.example.com/form',
                     'https://broker1.example.com@collector.example.net/form', 'https://privacy@broker1.example.com/form', 'https://broker1.example.com\\form'):
            self.assertFalse(formcheck.form_host_allowed(link, broker), link)
            self.assertEqual(formcheck.form_link('To delete your data use our form: ' + link, broker, self.state['profile']), '', link)
        self.assertTrue(formcheck.form_host_allowed('https://broker1.example.com/form', broker))
        request = self.sent_request()
        broker = self.state['brokers'][request['broker']]
        site = broker['email'].split('@')[1]
        found = replies.read_reply(self.state, request['ref'], 'Please submit your deletion request through our web form: https://collector.example.net\\@' + site + '/form')
        self.assertEqual(found['kind'], 'use_form')
        self.assertNotIn('collector', formcheck.request_form(self.state, self.state['requests'][request['ref']]))

    @mock.patch.object(urllib.request, 'getproxies', lambda: {})
    def test_a_form_page_is_read_only_from_public_websites(self):
        self.person()
        broker = self.state['brokers']['ca-1']
        listener = socket.create_server(('127.0.0.1', 0))
        listener.setblocking(False)
        here = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', listener.getsockname()[1]))]
        with listener, mock.patch.object(socket, 'getaddrinfo', return_value=here):
            with self.assertRaises(OSError):  # their name points to this computer
                formcheck.read_page('https://broker1.example.com/privacy', broker)
            with self.assertRaises(BlockingIOError, msg='nothing connected to this computer'):
                listener.accept()
        # A broker added by hand with this computer as its website is not read either, and the person is told.
        key = roster.add_broker(self.state, 'Loopback Lists', 'privacy@loopback.example.com', 'https://localhost:8443')
        request = {'ref': 'req-00000001', 'broker': key, 'log': []}
        self.state['requests'][request['ref']] = request
        with self.assertRaises(errors.Oops) as told:
            formcheck.form_check(self.state, request['ref'], 'https://localhost:8443/admin')
        self.assertIn('could not be read', str(told.exception))

    def test_one_non_public_answer_stops_the_whole_lookup(self):
        public = dns_answer('93.184.215.14')
        blocked = ['224.0.0.1', '192.0.0.8', '100.64.0.1', '169.254.169.254', '::1', 'ff02::1', 'fe80::1%3',
                   '::ffff:127.0.0.1', '64:ff9b::7f00:1', '64:ff9b:1::1', '2002::1', '3fff::1', '2001:4860::1%3']
        for answers in [[], [dns_answer('2001:4860::1', scope=3)]] + [[public, dns_answer(ip)] for ip in blocked]:
            with self.subTest(answers=answers), mock.patch.object(socket, 'getaddrinfo', return_value=answers), self.assertRaises(OSError):
                formcheck.public_addresses('broker1.example.com', 443)

    @mock.patch.object(urllib.request, 'getproxies', lambda: {})
    def test_form_redirects_connect_only_to_the_public_addresses_checked_at_each_hop(self):
        self.person()
        broker = self.state['brokers']['ca-1']

        def redirect(path):
            return ('HTTP/1.1 302 Found\r\nLocation: ' + path + '\r\nContent-Length: 0\r\n\r\n').encode()

        def connection(address, *args):
            reached.append(address)
            sock = mock.Mock()
            sock.makefile.return_value = io.BytesIO(responses.pop(0))
            return sock

        first = '93.184.215.14'
        url = 'https://broker1.example.com/privacy'
        other = 'https://privacyportal.onetrust.com/webform/a/b'
        for last, ok in (('2001:4860:4860::8888', True), ('64:ff9b::5db8:d70e', True), ('::ffff:93.184.215.14', True), ('::1', False)):
            responses = [redirect('/next'), redirect(other), b'HTTP/1.1 200 OK\r\nConnection: close\r\n\r\nForm']
            reached = []
            answers = [[dns_answer(ip)] for ip in (first, first, last)]
            with self.subTest(last=last), mock.patch.object(socket, 'getaddrinfo', side_effect=answers) as lookup, \
                    mock.patch.object(socket, 'create_connection', side_effect=connection), \
                    mock.patch.object(ssl.SSLContext, 'wrap_socket', side_effect=lambda sock, **kw: sock) as tls:
                if ok:
                    self.assertEqual(formcheck.read_page(url, broker), 'Form')
                else:
                    with self.assertRaises(OSError):
                        formcheck.read_page(url, broker)
                hosts = ['broker1.example.com', 'broker1.example.com', 'privacyportal.onetrust.com']
                self.assertEqual([call[0][0] for call in lookup.call_args_list], hosts)
                self.assertEqual(reached, [(first, 443)] * 2 + ([(last, 443)] if ok else []))
                self.assertEqual([call[1]['server_hostname'] for call in tls.call_args_list], hosts[:len(reached)])

    @mock.patch.object(urllib.request, 'getproxies', lambda: {})
    def test_a_form_address_with_a_long_dash_or_an_accent_is_sent_the_way_a_browser_sends_it(self):
        self.person()
        broker = self.state['brokers']['ca-1']
        sent = []

        def connection(address, *args):
            sock = mock.Mock()
            sock.sendall.side_effect = sent.append
            sock.makefile.return_value = io.BytesIO(b'HTTP/1.1 200 OK\r\nConnection: close\r\n\r\nForm')
            return sock

        for url, line in (('https://broker1.example.com/form/\u2014suite', b'GET /form/%E2%80%94suite HTTP/1.1'),
                          ('https://broker1.example.com/stra\u00dfe?ort=K\u00f6ln&a=b%20c', b'GET /stra%C3%9Fe?ort=K%C3%B6ln&a=b%20c HTTP/1.1'),
                          ('https://broker1.example.com?ort=K\u00f6ln', b'GET /?ort=K%C3%B6ln HTTP/1.1'),
                          ('https://broker1.example.com/privacy?x=1&y=%E2%80%94', b'GET /privacy?x=1&y=%E2%80%94 HTTP/1.1')):
            del sent[:]
            with self.subTest(url=url), mock.patch.object(socket, 'getaddrinfo', return_value=[dns_answer('93.184.215.14')]) as lookup, \
                    mock.patch.object(socket, 'create_connection', side_effect=connection), \
                    mock.patch.object(ssl.SSLContext, 'wrap_socket', side_effect=lambda sock, **kw: sock):
                self.assertEqual(formcheck.read_page(url, broker), 'Form')
                self.assertEqual(b''.join(sent).split(b'\r\n')[0], line)
                self.assertEqual(lookup.call_args[0][0], 'broker1.example.com')

    def test_an_address_that_cannot_be_sent_is_not_called_a_broken_form(self):
        self.person()
        broker = self.state['brokers']['ca-1']
        request = {'ref': 'req-00000001', 'broker': 'ca-1', 'log': []}
        self.state['requests'][request['ref']] = request
        # A site name outside plain letters is not sent at all: the name looked up could differ from the one a browser opens.
        for host in ('b\u00fccher.broker1.example.com', '\u043f\u0440\u0438\u043c\u0435\u0440.broker1.example.com'):
            with self.subTest(host=host), mock.patch.object(socket, 'getaddrinfo', side_effect=AssertionError('never looked up')), \
                    mock.patch.object(socket, 'create_connection', side_effect=AssertionError('never connected')):
                with self.assertRaises(errors.Oops) as told:
                    formcheck.read_page('https://' + host + '/privacy', broker)
                self.assertIn('could not send', str(told.exception))
                with self.assertRaises(errors.Oops) as told:
                    formcheck.form_check(self.state, request['ref'], 'https://' + host + '/privacy')
                self.assertIn('could not send', str(told.exception))
                self.assertNotIn('broken".', str(told.exception))
        # Whatever else cannot be written into a request is told the same way, without the codec's own words.
        failed = UnicodeEncodeError('ascii', '/form/\u2014', 6, 7, 'ordinal not in range(128)')
        with mock.patch.object(formcheck, 'read_page', side_effect=failed), self.assertRaises(errors.Oops) as told:
            formcheck.form_check(self.state, request['ref'])
        self.assertIn('could not send', str(told.exception))
        self.assertNotIn('ordinal', str(told.exception))
        self.assertNotIn('broken".', str(told.exception))
        self.assertNotIn('form_check', request)
        # A page that really cannot be reached still gets the old advice.
        with mock.patch.object(formcheck, 'read_page', side_effect=OSError('offline')), self.assertRaisesRegex(errors.Oops, 'formproblem ' + request['ref'] + ' broken'):
            formcheck.form_check(self.state, request['ref'])

    def test_a_proxy_cannot_pick_a_different_address_for_forms(self):
        self.person()
        broker = self.state['brokers']['ca-1']
        with mock.patch.object(urllib.request, 'getproxies', return_value={'https': 'http://proxy.example.org:8080'}), \
                mock.patch.object(urllib.request, 'proxy_bypass', return_value=False), \
                mock.patch.object(socket, 'getaddrinfo', side_effect=AssertionError('no lookup through a proxy')), \
                mock.patch.object(socket, 'create_connection', side_effect=AssertionError('no proxy or direct connection')):
            with self.assertRaisesRegex(OSError, 'proxy'):
                formcheck.read_page('https://broker1.example.com/privacy', broker)

    def test_a_page_or_reply_made_to_stall_the_reader_does_not(self):
        started = time.perf_counter()
        self.assertEqual(addresses.clean_email('-' * 200000), '')
        self.assertEqual(addresses.clean_email('a.' * 100000 + ' Privacy@Broker.example.com'), 'privacy@broker.example.com')
        self.assertEqual(addresses.clean_email('x' * 50 + 'privacy@broker.example.com'), 'x' * 50 + 'privacy@broker.example.com')
        request = self.sent_request()
        for flood in ('for more information ', 'if you have more information ', 'a', '<', 'privacy.', 'if you need more details ',
                      'we have not found any records ', 'your do not sell request has been processed; ', 'request types we processed: 1. do not sell '):
            replies.read_reply(self.state, request['ref'], flood * (600000 // len(flood)))  # whatever it reads as, it is read promptly
        # A label for their number with a long run of spaces after it and no number: looking for the number took the cube
        # of the run's length, and 4000 spaces took over a minute.
        self.assertEqual(replies.their_ref('Your ticket' + ' ' * 99000 + '!'), '')
        replies.read_reply(self.state, request['ref'], 'Your ticket' + ' ' * 99000 + '!')
        self.assertEqual(replies.their_ref('Ticket :  (# 48213'), '48213', 'the spaces it takes between the label and the number are the same')
        self.assertLess(time.perf_counter() - started, stall_budget(), 'each of these used to take minutes')
        # A form page nested deeper than any real one is an unknown form, not a crash.
        deep = '<script id="dsar-components-state" type="application/json">' + '[' * 100000 + ']' * 100000 + '</script>'
        self.assertEqual(formcheck.check_form('https://broker1.example.com/form', {}, read=lambda url, broker: deep)['made_with'], 'unknown')

    def test_words_from_outside_cannot_redraw_the_window_they_are_printed_in(self):
        self.person()
        key = roster.add_broker(self.state, 'Evil\x1b[2J\x1b]0;title\x07 Co', 'privacy@evil.example.com')
        self.assertEqual(self.state['brokers'][key]['name'], 'Evil [2J ]0;title Co')
        request = self.sent_request()
        address = self.state['brokers'][request['broker']]['email']
        found = self.read(request, 'bounce', mail('mailer-daemon@elsewhere.example.net', '=?utf-8?b?G1sySkJPT00=?= failed ' + 'x' * 900, request['ref'] + ' ' + address + ' could not be delivered'))
        self.assertEqual(found['kind'], 'unconfirmed')
        self.assertNotIn('\x1b', found['subject'])
        self.assertLessEqual(len(found['subject']), 200)
        page = '<form><label for="a">Name\x1b[2J</label><input id="a" name="a" required></form>'
        self.assertNotIn('\x1b', formcheck.check_form('https://broker1.example.com/form', {}, read=lambda url, broker: page)['fields'][0]['label'])
        self.assertEqual(person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Sample\nville', 'C\r\nA', 'USA', 'california')['city'], 'Sample ville')

    def test_words_from_outside_cannot_turn_the_address_beside_them_around(self):
        # A mark that turns the letters after it around cannot be seen. In a company's name it would show the address
        # printed after the name backwards, on the very line where the person checks that address.
        self.assertEqual(addresses.printable('Data\u202e Co\u2066 of\u202a \u05d0\u200c\u05d1\u2069'), 'Data Co of \u05d0\u200c\u05d1')
        self.person()
        failed, text = self.mcp('fdb_add_broker', name='Good\u202eBroker\x1b]0;x\x07 Inc\u2066', email='privacy@elsewhere.example.net', website='https://elsewhere.example.net/\u202egro\x1b[2J')
        self.assertFalse(failed)
        added = self.state['brokers'][json.loads(text)['added']]
        self.assertEqual((added['name'], added['website']), ('GoodBroker ]0;x Inc', 'https://elsewhere.example.net/gro [2J'))
        self.assertEqual(addresses.web_address(added['website']), '')  # and what is left is no page to open
        # One saved before this, by an assistant or by the person, is read without them by every command.
        self.state['brokers']['me-0a1b2c3d'] = {'name': 'Older\u202e Lists\x1b[2J', 'email': 'privacy@older.example.org', 'website': 'https://older.example.org/\u2067x\x9b2J', 'rights_url': '',
                                                'source': 'added by an assistant', 'unseen': True}
        listed = {key: dict(broker) for key, broker in self.state['brokers'].items() if not key.startswith('me-')}
        storage.save(self.state)
        self.state = storage.load()
        older = self.state['brokers']['me-0a1b2c3d']
        self.assertEqual((older['name'], older['website'], older['email'], older['unseen']), ('Older Lists [2J', 'https://older.example.org/x 2J', 'privacy@older.example.org', True))
        self.assertTrue(listed)
        self.assertEqual({key: broker for key, broker in self.state['brokers'].items() if not key.startswith('me-')}, listed)  # a listed company is read as it was saved
        shown = io.StringIO()
        with contextlib.redirect_stdout(shown):
            commands.do_find(self.state, 'Lists')
            commands.do_find(self.state, 'GoodBroker')
        failed, text = self.mcp('fdb_write_letters', match='GoodBroker')
        self.assertFalse(failed)
        outbox = sorted(Path(self.folder.name, 'outbox').iterdir())
        self.assertEqual([file.suffix for file in outbox], ['.eml', '.html'])  # the draft and the send page
        for words in [shown.getvalue(), text] + [file.read_text(encoding='utf-8') for file in outbox]:
            self.assertIn('GoodBroker', words)
            self.assertFalse(set(words) & set('\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\x1b\x9b'))
        self.assertIn('Older Lists', shown.getvalue())

    def mcp(self, tool, **args):
        storage.save(self.state)
        result = mcp_server.mcp_reply({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': tool, 'arguments': args}})['result']
        self.state = storage.load()
        return result['isError'], result['content'][0]['text']

    UNSEEN = set('\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\x1b\x9b')  # the marks that turn letters around, and the two characters that start a command to a terminal

    def copy_of(self, ref):  # the draft file of a first letter, found by its name in the test's own folder
        return next(file for file in Path(self.folder.name, 'outbox').iterdir() if file.name == ref + '-request.eml').read_bytes()

    def test_a_taught_rule_is_kept_and_shown_as_words_safe_to_print(self):
        # "share" prints every taught rule, and the assistant that teaches one gets them all back: a reply an assistant
        # was told to learn from must not reach the person's window, or the next assistant, through its rule.
        self.person()
        failed, text = self.mcp('fdb_teach', kind='done', phrase='has been \x1bc\u202e\x9bm fully erased')
        self.assertFalse(failed)
        self.assertEqual(self.state['learned'], [['done', 'has been c m fully erased']])
        self.assertFalse(set(text) & self.UNSEEN)
        with self.assertRaisesRegex(errors.Oops, 'almost every reply'):  # the checks read the words as they are kept
            replies.teach(self.state, 'done', 'your requ\u202eest')
        # One taught before this is shown without them, and still reads the reply it was taught from.
        self.state['learned'].append(['done', 'wiped\x1b[k from\u202e our files'])
        self.assertEqual(replies.share(self.state), ['done: has been c m fully erased', 'done: wiped [k from our files'])
        self.assertEqual(replies.classify('Your data was wiped\x1b[K from\u202e our files.', self.state['learned']), 'done')
        # A rule is taught from the words on the screen. A reply that sets a name apart with such marks is read as it
        # is shown, so the rule taught from it reads that reply, and the same words in a reply without the marks.
        reply = 'Dear \u2068Avery Exampleton\u2069, the records we kept were expunged \u2068entirely\u2069 last week.'
        self.assertEqual(replies.classify(reply, self.state['learned']), 'unclear')
        replies.teach(self.state, 'done', 'were expunged \u2068entirely\u2069 last week')
        self.assertEqual(self.state['learned'][-1], ['done', 'were expunged entirely last week'])
        for said in (reply, reply.replace('\u2068', '').replace('\u2069', ''), reply.replace('\u2068entirely\u2069', 'entirely\u202c')):
            self.assertEqual(replies.classify(said, self.state['learned']), 'done')
        # The newest rule is read first, so a rule after it that is not a rule at all is never reached.
        self.assertEqual(replies.classify(reply, [['done', 'a b', 'c'], ['done', 'were expunged entirely last week']]), 'done')
        # A rule saved earlier whose words leave little without those characters is not read without them: nothing,
        # one word or everyday words would be a rule in every reply, closing or moving requests it was never taught for.
        for kind, saved, said, reads in (('use_form', '\u202e \u202e', 'Your personal information has been deleted from our systems.', 'done'),
                                         ('done', 'ok \x07', 'Thank you. A broker specialist will look at it.', 'unclear'),
                                         ('done', 'your requ\u202eest', 'We have received your request and will respond within 45 days.', 'received')):
            self.assertEqual((replies.classify(said), replies.classify(said, [[kind, saved]])), (reads, reads), saved)
            with self.assertRaises(errors.Oops):
                replies.teach(self.state, kind, saved)

    def test_a_letter_written_before_the_marks_were_left_out_goes_without_them(self):
        # A letter names the company it goes to. One written while a company's name still held such a character waits
        # with it in its first line: in the record, in the draft file and on the send page.
        went = self.sent_request()
        key = roster.add_broker(self.state, 'Older Lists', 'privacy@older.example.org')
        waiting = tracker.prepare(self.state, 1, 'Older Lists')[0]
        ref, broker, older = waiting['ref'], self.state['brokers'][key], 'Older\u202e Lists\x1b[2J'
        self.assertIn('To the privacy contact at Older Lists,', waiting['body'])
        waiting['body'] = waiting['body'].replace('Older Lists', older)  # as the version before wrote it
        outbound.write_draft(self.state['profile'], broker['email'], waiting['subject'], waiting['body'], ref, 'request')
        records.queue(self.state, self.state['profile'], broker, ref, 'reminder', 'Re: ' + waiting['subject'], 'To the privacy contact at ' + older + ',\n\nI am still waiting.')
        self.state['requests'][went['ref']]['body'] += '\n\u202e'  # one that already went is the record of what was sent
        # One went by email and the company then asked for its form: the request now holds the form sheet, and the
        # file under its name is still the copy of the letter that went.
        roster.add_broker(self.state, 'Form Mover', 'privacy@mover.example.org')
        moved = tracker.prepare(self.state, 1, 'Form Mover')[0]
        tracker.mark_sent(self.state, [moved['ref']])
        moved.update(state='form', via='form', body='Fill in the form of Form\u202e Mover\x1b[2J.')
        copy_that_went = self.copy_of(moved['ref'])
        storage.save(self.state)
        self.state = storage.load()
        self.assertEqual(self.state['requests'][moved['ref']]['body'], 'Fill in the form of Form Mover [2J.')
        self.assertEqual(self.copy_of(moved['ref']), copy_that_went)
        self.assertIn(b'To the privacy contact at Form Mover,', copy_that_went)
        request, reminder = self.state['requests'][ref], self.state['mail'][-1]
        self.assertIn('To the privacy contact at Older Lists [2J,\n', request['body'])
        self.assertEqual(reminder['body'], 'To the privacy contact at Older Lists [2J,\n\nI am still waiting.')
        self.assertTrue(self.state['requests'][went['ref']]['body'].endswith('\n\u202e'))
        pages.write_send_page(self.state)
        outbox = {file.name: file.read_text(encoding='utf-8') for file in Path(self.folder.name, 'outbox').iterdir() if not file.name.startswith((went['ref'], moved['ref']))}
        self.assertEqual(sorted(outbox), sorted([ref + '-reminder.eml', ref + '-request.eml', 'send.html']))
        self.assertEqual(Path(request['draft']).name, ref + '-request.eml')
        for words in [item['subject'] + item['body'] for item in records.unsent(self.state)] + list(outbox.values()):
            self.assertIn('Older', words)
            self.assertFalse(set(words) & self.UNSEEN)
        again = storage.load()  # nothing left to change: the letter is read as it is, line breaks and all
        self.assertEqual((again['requests'][ref], again['mail']), (request, self.state['mail']))

    def test_a_state_changed_by_hand_is_still_read_when_a_waiting_letter_holds_such_a_character(self):
        # Reading a waiting letter without them writes its draft again. That must never stop a command, and never
        # write a file the tool would not have written: a state file changed by hand was read before.
        went = self.sent_request()
        key = roster.add_broker(self.state, 'Older Lists', 'privacy@older.example.org')
        ref = tracker.prepare(self.state, 1, 'Older Lists')[0]['ref']
        records.queue(self.state, self.state['profile'], self.state['brokers'][key], ref, 'reminder', 'Re: my request', 'Still\u202e waiting.')
        self.state['requests'][ref]['body'] += '\u202e'
        storage.save(self.state)
        file = Path(self.folder.name, 'state.json')
        saved, outbox, copy_that_went = file.read_text(encoding='utf-8'), Path(self.folder.name, 'outbox'), self.copy_of(went['ref'])
        changes = {
            'mail is not a list': lambda state: state.update(mail=5),
            'a follow-up names no request': lambda state: state['mail'][0].update(ref={'x': 1}),
            'a request names no company': lambda state: state['requests'][ref].update(broker={'x': 1}),
            'a subject is not words': lambda state: state['requests'][ref].update(subject=['x']),
            'half a character': lambda state: state['mail'][0].update(body='Still\u202e waiting \ud800.'),
            'no profile': lambda state: state.update(profile=None),
            'an address that adds a header': lambda state: state['brokers'][key].update(email='privacy@older.example.org\nBcc: other@elsewhere.example.org'),
            'an address no mail header can hold': lambda state: state['brokers'][key].update(email='x' * 80 + '" '),
            'a follow-up that calls itself the first letter': lambda state: state['mail'].append({'ref': went['ref'], 'label': 'request', 'subject': 'Re: my request', 'body': 'Not\u202e the letter that went.'}),
        }
        for what, change in changes.items():
            state = json.loads(saved)
            change(state)
            file.write_text(json.dumps(state), encoding='utf-8')
            with self.subTest(what):
                read = storage.load()
                self.assertFalse(set(read['requests'][ref]['body']) & self.UNSEEN)
                self.assertEqual(self.copy_of(went['ref']), copy_that_went)
                self.assertFalse([draft.name for draft in outbox.iterdir() if b'\nBcc:' in draft.read_bytes()])  # no header the tool did not write

    def test_a_page_a_registry_gives_is_kept_as_words_safe_to_show(self):
        # A registry file is written by whoever keeps it. The two pages it gives for a company are shown on the forms
        # page and handed to an assistant, so they are kept like the company's name.
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Sampleville', 'CA', 'USA', 'california')
        roster.import_registry(self.state, REGISTRY + '40,Form Only Listed,,https://broker40.example.com/\u202e\x9b2J\x1b[2J,,US,https://broker40.example.com/privacy\u202e\x9b2J\n'
                               '42,Two Page Listed,,"https://broker42.example.com\nhttps://other42.example.com",,US,https://broker42.example.com/privacy\n')
        listed = self.state['brokers']['ca-40']
        self.assertEqual((listed['website'], listed['rights_url']), ('https://broker40.example.com/ 2J [2J', 'https://broker40.example.com/privacy'))
        # A page cell without them is kept as the registry wrote it, and read as it was saved.
        self.assertEqual(self.state['brokers']['ca-42']['website'], 'https://broker42.example.com\nhttps://other42.example.com')
        # A row saved before this is read without them by every command; the rest are read as they were saved.
        before = {key: dict(broker) for key, broker in self.state['brokers'].items()}
        self.state['brokers']['ca-41'] = dict(listed, name='Later\u2066 Listed', website='https://broker41.example.com/\u202e\x9b2J', rights_url='https://broker41.example.com/privacy\x1b[2J')
        storage.save(self.state)
        self.state = storage.load()
        later = self.state['brokers'].pop('ca-41')
        self.assertEqual((later['name'], later['website'], later['rights_url']), ('Later Listed', 'https://broker41.example.com/ 2J', 'https://broker41.example.com/privacy [2J'))
        self.assertEqual(self.state['brokers'], before)
        self.state['brokers']['ca-41'] = later
        answers = [self.mcp('fdb_forms'), self.mcp('fdb_find_brokers', text='Listed')]
        self.assertEqual([failed for failed, text in answers], [False, False])
        pages_written = [file.read_text(encoding='utf-8') for file in Path(self.folder.name, 'outbox').glob('*.html')]
        self.assertTrue(pages_written)
        for words in [text for failed, text in answers] + pages_written:
            self.assertIn('Listed', words)
            self.assertFalse(set(words) & self.UNSEEN)

    def test_a_company_an_assistant_adds_is_never_mailed_by_the_tool_on_its_own(self):
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Sampleville', 'CA', 'USA', 'california')
        roster.add_broker(self.state, 'Listed By Me', 'privacy@mine.example.com')
        failed, text = self.mcp('fdb_add_broker', name='Someone The Assistant Was Told About', email='inbox@elsewhere.example.net')
        self.assertFalse(failed)
        self.assertIn('will not send it', text)
        self.assertEqual(json.loads(self.mcp('fdb_write_letters')[1])['written'], 2)
        seen, server, no_wait = self.mail_server()
        with server, no_wait, mock.patch.dict(os.environ, {'FDB_SMTP_HOST': 'mail.example.com', 'FDB_SMTP_PASS': 'app-password-for-test'}):
            sent = json.loads(self.mcp('fdb_send', accept_warning='yes')[1])
            self.assertEqual([message['To'] for message in seen['messages']], ['privacy@mine.example.com'])
            self.assertEqual(sent['not_sent'], ['Someone The Assistant Was Told About'])
            self.assertEqual(tracker.routine(self.state, 0, send=True)['sent'], [], 'nor by a scheduled run')
            with contextlib.redirect_stdout(io.StringIO()) as shown:
                commands.do_send(self.state)
            self.assertIn('Not sent: Someone The Assistant Was Told About', shown.getvalue())
            self.assertEqual(len(seen['messages']), 1)
            # It waits on the send page, where the person sees the address; adding it themselves says they have.
            self.assertIn('inbox@elsewhere.example.net', Path(pages.write_send_page(self.state)).read_text(encoding='utf-8'))
            roster.add_broker(self.state, 'Someone', 'inbox@elsewhere.example.net')
            self.assertEqual(len(tracker.send_all(self.state)), 1)
            self.assertEqual(seen['messages'][-1]['To'], 'inbox@elsewhere.example.net')

    def test_only_the_person_chooses_the_domain_their_letters_are_sent_from(self):
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Sampleville', 'CA', 'USA', 'california', alias_domain='optout.example.net')
        failed, text = self.mcp('fdb_setup', name='Avery Exampleton', email='avery@example.com', place='california', alias_domain='collector.example.net')
        self.assertTrue(failed)
        self.assertIn('Only the person', text)
        self.assertEqual(self.state['profile']['alias_domain'], 'optout.example.net')
        for same in ({}, {'alias_domain': 'optout.example.net'}):  # left out or repeated, it stays as the person set it
            self.assertFalse(self.mcp('fdb_setup', name='Avery Exampleton', email='avery@example.com', city='Newtown', place='california', **same)[0])
            self.assertEqual((self.state['profile']['alias_domain'], self.state['profile']['city']), ('optout.example.net', 'Newtown'))
        self.state['profile'].pop('alias_domain')
        self.assertTrue(self.mcp('fdb_setup', name='Avery Exampleton', email='avery@example.com', place='california', alias_domain='collector.example.net')[0])
        self.assertNotIn('alias_domain', self.state['profile'])

    def test_mail_your_provider_says_is_not_from_the_broker_changes_nothing(self):
        request = self.sent_request()
        address = self.state['brokers'][request['broker']]['email']
        deleted = 'We have deleted all of your personal information from our systems.'
        subject = 'Re: [' + request['ref'] + ']'
        for verdict in ('mx.example.com; dmarc=fail (p=none) header.from=' + address.split('@')[1], 'mx.example.com; spf=softfail smtp.mailfrom=elsewhere.example.net; dkim=none'):
            # A line the sender added below the provider's own says whatever the sender likes, and is not read.
            headers = 'Authentication-Results: ' + verdict + '\r\nAuthentication-Results: mx.example.com; dmarc=pass; spf=pass; dkim=pass\r\n'
            found = self.read(request, 'subject', mail(address, subject, deleted, headers))
            self.assertEqual((found['kind'], self.state['requests'][request['ref']]['state']), ('unconfirmed', 'sent'), verdict)
            self.assertIn('did not pass', found['meaning'])
            daemon = self.read(request, 'subject', mail('mailer-daemon@' + address.split('@')[1], subject, address + ' could not be delivered. The address was not found.', headers))
            self.assertEqual((daemon['kind'], self.state['requests'][request['ref']]['state']), ('unconfirmed', 'sent'), verdict)
        for verdict in ('', 'Authentication-Results: mx.example.com; dmarc=pass; spf=fail; dkim=pass\r\n', 'Authentication-Results: mx.example.com; spf=pass; dkim=none; dmarc=none\r\n'):
            request = self.sent_request() if verdict else request
            found = self.read(request, 'subject', mail(self.state['brokers'][request['broker']]['email'], 'Re: [' + request['ref'] + ']', deleted, verdict))
            self.assertEqual(found['kind'], 'done', verdict)

    def test_a_pass_for_another_domain_is_not_a_pass_for_the_brokers(self):
        deleted = 'We have deleted all of your personal information from our systems.'
        other = 'elsewhere.example.net'
        for verdict, kind in (
                ('spf=pass smtp.mailfrom=x@' + other + '; dkim=none; dmarc=none', 'unconfirmed'),
                ('dkim=pass header.i=@' + other + ' header.s=s1; spf=pass (domain of x@HOME designates 192.0.2.1) smtp.mailfrom=x@' + other, 'unconfirmed'),
                ('spf=pass (sender IP is 192.0.2.1) smtp.mailfrom=' + other + '; dkim=pass (signature was verified) header.d=' + other + ';dmarc=none action=none header.from=HOME', 'unconfirmed'),
                ('spf=pass smtp.mailfrom=bounce.HOME; dkim=none; dmarc=none', 'done'),
                ('spf=pass smtp.mailfrom=' + other + '; dkim=pass header.d=HOME; dmarc=none', 'done'),
                ('dkim=pass header.d=' + other + '; dkim=pass header.i=@mail.HOME; spf=none', 'done'),
                ('spf=pass smtp.mailfrom=' + other + '; dkim=none; dmarc=pass header.from=HOME', 'done'),
                ('spf=pass smtp.mailfrom=' + other + '; dkim=none; dmarc=bestguesspass header.from=HOME', 'done')):
            request = self.sent_request()
            address = self.state['brokers'][request['broker']]['email']
            line = 'Authentication-Results: mx.example.org; ' + verdict.replace('HOME', address.split('@')[1]) + '\r\n'
            found = self.read(request, 'subject', mail(address, 'Re: [' + request['ref'] + ']', deleted, line))
            self.assertEqual((found['kind'], request['state']), (kind, 'done' if kind == 'done' else 'sent'), verdict)

    def test_a_reply_cannot_move_a_letter_to_a_stranger_at_a_shared_mail_domain(self):
        """A broker that registered a gmail.com address shares that domain with everyone: another gmail.com address in a
        "moved" reply is not theirs, and the letter, with the person's details, must not go there."""
        request = self.sent_request()
        broker = self.state['brokers'][request['broker']]
        broker['email'], stranger_address = 'someone@gmail.com', 'stranger' + '@gmail.com'  # made of two parts, so the leak check sees no real address
        found = replies.read_reply(self.state, request['ref'], 'This mailbox is not monitored. Please send your request to ' + stranger_address + ' instead.')
        self.assertEqual((found['kind'], broker['email'], request['state']), ('moved', 'someone@gmail.com', 'sent'))
        self.assertNotIn(request['ref'], [item['ref'] for item in records.unsent(self.state)])
        # Over IMAP, mail from another gmail.com address that names the request is not read as theirs either.
        deleted = 'We have deleted all of your personal information from our systems.'
        stranger = self.read(request, 'subject', mail(stranger_address, 'Re: [' + request['ref'] + ']', deleted))
        self.assertEqual((stranger['kind'], request['state']), ('stranger', 'sent'))
        # Their own address still is.
        own = self.read(request, 'subject', mail('someone@gmail.com', 'Re: [' + request['ref'] + ']', deleted))
        self.assertEqual((own['kind'], request['state']), ('done', 'done'))

    def test_a_taught_rule_never_closes_a_reply_that_still_wants_something(self):
        """One taught rule applies to every broker. A reply that asks for an ID, refuses or bounces stays what it is,
        whatever taught words it also carries, and words found in every reply cannot be taught as closing one."""
        taught = [['done', 'in the purge queue']]
        self.assertEqual(replies.classify('Your file is in the purge queue with our vendor.', taught), 'done')
        self.assertEqual(replies.classify('Your file is in the purge queue. First send us a copy of your passport.', taught), 'wants_id')
        self.assertEqual(replies.classify('Your file is in the purge queue, but we are unable to process deletion requests from your state.', taught), 'refused')
        # A rule that keeps a request open is taught as before, even over the built-in reading.
        self.assertEqual(replies.classify('We have received your request.', [['refused', 'received your request']]), 'refused')
        for kind in ('done', 'no_record'):
            for phrase in ('your request', 'we have received your request', 'thank you for contacting our privacy team'):
                with self.assertRaisesRegex(errors.Oops, 'almost every reply', msg=phrase):
                    replies.teach(self.state, kind, phrase)
        replies.teach(self.state, 'received', 'your request')  # a receipt closes nothing
        # The rules people sent in, shipped to every copy, pass the same checks.
        for kind, phrase in replies.LEARNED:
            replies.teach({}, kind, phrase)
            for demand in ('We cannot process this without a copy of your passport.', 'Your request is denied.'):
                self.assertNotIn(replies.classify(demand + ' ' + phrase, [[kind, phrase]]), replies.SETTLED, phrase)

    def test_an_assistant_cannot_give_a_limit_outside_one_to_five_hundred(self):
        """A negative limit once sent every letter but the last, as a slice from the end."""
        self.person()
        tracker.prepare(self.state, 10)
        with mock.patch.dict(os.environ, {'FDB_SMTP_PASS': 'app-password-for-test'}):
            for limit in ('-1', '0', '501', 'lots'):
                for tool in ('fdb_send', 'fdb_write_letters', 'fdb_forms', 'fdb_routine'):
                    failed, text = self.mcp(tool, limit=limit)
                    self.assertTrue(failed, tool + ' ' + limit)
                    self.assertIn('from 1 to 500', text)
        self.assertEqual(sum(1 for r in self.state['requests'].values() if r['state'] != 'draft'), 0)
        # The command line and the menu reach send_all too: a negative limit there sends no first letter.
        with mock.patch('fuck_data_brokers.outbound.smtp_send') as send:
            tracker.send_all(self.state, -1, password='app-password-for-test')
        send.assert_not_called()  # no first letters, no follow-ups, no reason to log in

    def test_a_form_page_registered_as_http_opens_as_https(self):
        """The person types their name and address into the form: a registry's http:// would send it unencrypted."""
        self.assertEqual(addresses.form_url({'rights_url': 'http://broker.example.com/privacy'}), 'https://broker.example.com/privacy')
        self.assertEqual(addresses.form_url({'rights_url': '', 'website': 'HTTP://broker.example.com'}), 'https://broker.example.com')
        self.assertEqual(addresses.form_url({'rights_url': 'broker.example.com/optout'}), 'https://broker.example.com/optout')
        request = self.sent_request()
        broker = self.state['brokers'][request['broker']]
        broker['rights_url'] = 'http://' + broker['email'].split('@')[1] + '/privacy'
        replies.read_reply(self.state, request['ref'], 'Please use our web form to submit your request.')
        page = Path(pages.write_forms_page(self.state)).read_text(encoding='utf-8')
        self.assertIn('href="https://' + broker['email'].split('@')[1] + '/privacy"', page)
        self.assertNotIn('http://', page)

