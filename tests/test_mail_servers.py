"""Filing broker mail, driven against servers that behave like real ones.

These exercise the whole mail path through the real ``imaplib`` client and stateful Gmail/Graph fakes, and after each run
check the invariants that matter: every message still exists exactly once and unchanged, every reply that was read is
returned to the caller, only accepted answers move, and filing never copies, flags deleted or expunges. The fault cases the
maintainer asked for are added in the commits that fix them; this file holds what already holds true.
"""

import copy
import email.message
import imaplib
import json
import os
from unittest import mock

from fuck_data_brokers import cloudmail, errors, inbound, mailapi, mailsettings, mcp_server, records, storage, tracker

from .mail_servers import BAD, DROP, NO, GmailFake, GraphFake, ImapServer
from .support import FdbCase


def raw_mail(sender, subject, body, message_id, headers=None):
    message = email.message.EmailMessage()
    message['From'] = sender
    message['Subject'] = subject
    if message_id:
        message['Message-ID'] = message_id
    for name, value in (headers or {}).items():
        message[name] = value
    message.set_content(body)
    return bytes(message)


class MailServerChecks(FdbCase):
    def enable(self, parent='Data brokers'):
        mailsettings.save({'email': 'avery@example.com', 'transport': 'smtp', 'sort': {'enabled': True, 'parent': parent}})

    def assert_each_message_intact(self, before, after):
        """Every message that went in is still somewhere, exactly once, with its body byte-for-byte unchanged."""
        self.assertEqual(set(before), set(after), 'a message was lost or invented')
        for digest, places in after.items():
            self.assertEqual(len(places), 1, 'a message is in more than one place: ' + str(places))


def imap_broker_mail(case):
    request = case.sent_request()
    sender = case.state['brokers'][request['broker']]['email']
    return request, sender


class ImapServerTests(MailServerChecks):
    def test_an_accepted_answer_is_moved_and_everything_else_is_left_untouched(self):
        request, sender = imap_broker_mail(self)
        self.enable()
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        with ImapServer({
            'INBOX': [raw_mail(sender, 'Re: ' + request['ref'], 'We have deleted your data.', '<done@x>'),
                      raw_mail('stranger@elsewhere.example', 'Re: ' + request['ref'], 'Who are you?', '<str@x>'),
                      raw_mail(sender, 'Your invoice', 'Amount due.', '<inv@x>')],
            'Junk': [],
        }) as server:
            before = server.fingerprints()
            report = {}
            found = inbound.inbox(self.state, 'app-password-for-test', server.connect, report=report)
            self.assertEqual(sorted(item['kind'] for item in found), ['done', 'stranger', 'unconfirmed'])
            self.assertEqual(report['filed'], 1)
            self.assertIn(b'<done@x>', server.contents('Data brokers/done')[0])
            self.assertEqual(len(server.boxes['Data brokers/done']), 1)
            self.assertEqual(len(server.boxes['INBOX']), 2)
            self.assertTrue(server.never_destructive(), server.log)
            self.assert_each_message_intact(before, server.fingerprints())

    def test_with_sort_off_the_run_sends_no_write_and_still_reads_the_reply(self):
        request, sender = imap_broker_mail(self)
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        with ImapServer({
            'INBOX': [raw_mail(sender, 'Re: ' + request['ref'], 'We have deleted your data.', '<off@x>')],
            'Junk': [],
        }) as server:
            found = inbound.inbox(self.state, 'app-password-for-test', server.connect)
            self.assertEqual([item['kind'] for item in found], ['done'])
            self.assertEqual(server.writes(), [], 'sort off must change nothing on the server')
            self.assertNotIn('SELECT', server.verbs(), 'every folder is opened read-only')
            self.assertNotIn('CREATE', server.verbs())
            self.assertEqual(len(server.boxes['INBOX']), 1)
            # What the tool sent before sorting existed. imaplib itself asks for CAPABILITY, once or twice by Python version.
            sent = [' '.join(entry) for entry in server.log if entry[0] != 'CAPABILITY']
            self.assertEqual(sent, [
                'LOGIN avery@example.com "app-password-for-test"',
                'LIST "" *',
                'EXAMINE INBOX',
                'SEARCH SINCE ' + inbound.imap_day(request['sent_at']),
                'FETCH 1 (INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID IN-REPLY-TO REFERENCES)])',
                'FETCH 1 (BODY.PEEK[])',
                'EXAMINE Junk',
                'SEARCH SINCE ' + inbound.imap_day(request['sent_at']),
                'LOGOUT',
            ])

    def test_a_second_run_moves_nothing_more_and_downloads_no_message_again(self):
        request, sender = imap_broker_mail(self)
        self.enable()
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        with ImapServer({
            'INBOX': [raw_mail(sender, 'Re: ' + request['ref'], 'We have deleted your data.', '<twice@x>')],
            'Junk': [],
        }) as server:
            inbound.inbox(self.state, 'app-password-for-test', server.connect)
            self.assertEqual(server.body_fetches(), 1)
            moved = list(server.boxes['Data brokers/done'])
            report = {}
            self.assertEqual(inbound.inbox(self.state, 'app-password-for-test', server.connect, report=report), [])
            self.assertEqual(report['filed'], 0)
            self.assertEqual(server.body_fetches(), 1, 'the body is not downloaded a second time')
            self.assertEqual(list(server.boxes['Data brokers/done']), moved)

    def test_a_reply_in_the_junk_folder_is_read_and_filed(self):
        request, sender = imap_broker_mail(self)
        self.enable()
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        with ImapServer({
            'INBOX': [],
            'Junk': [raw_mail(sender, 'Re: ' + request['ref'], 'We have deleted your data.', '<spam@x>')],
        }) as server:
            before = server.fingerprints()
            report = {}
            found = inbound.inbox(self.state, 'app-password-for-test', server.connect, report=report)
            self.assertEqual([item['kind'] for item in found], ['done'])
            self.assertEqual(report['filed'], 1)
            self.assertTrue(server.never_destructive())
            self.assert_each_message_intact(before, server.fingerprints())


class MoveOnlyTests(MailServerChecks):
    def setUp(self):
        super().setUp()
        self.request, self.sender = imap_broker_mail(self)
        self.enable()
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        self.done = raw_mail(self.sender, 'Re: ' + self.request['ref'], 'We have deleted your data.', '<done@x>')
        self.other = raw_mail('news@example.org', 'Unrelated', 'Hello.', '<other@x>')

    def run_inbox(self, server):
        report = {}
        found = inbound.inbox(self.state, 'app-password-for-test', server.connect, report=report)
        self.assertTrue(server.never_destructive(), server.log)
        return [item['kind'] for item in found], report

    def test_a_server_without_move_keeps_its_mail_and_gets_no_folders(self):
        # UIDPLUS alone would allow copying and expunging, which lost mail. X-MOVE-ISH is not MOVE.
        with ImapServer({'INBOX': [self.done, raw_mail(self.sender, 'Re: ' + self.request['ref'], 'We received your request.', '<ack@x>')]},
                        capabilities=('IMAP4REV1', 'UIDPLUS', 'X-MOVE-ISH')) as server:
            kinds, report = self.run_inbox(server)
            self.assertEqual(len(kinds), 2)
            self.assertEqual(report['filed'], 0)
            self.assertEqual(len(report['sort_notes']), 1, report['sort_notes'])
            self.assertIn('MOVE', report['sort_notes'][0])
            self.assertEqual(server.writes(), [])
            self.assertEqual(len(server.boxes['INBOX']), 2)

    def test_move_named_only_after_sign_in_or_as_part_of_imap4rev2_is_used(self):
        for capabilities in (('IMAP4REV1', 'move'), ('IMAP4REV2',)):
            with self.subTest(capabilities=capabilities), ImapServer({'INBOX': [self.done]}, capabilities=capabilities) as server:
                self.state.pop('read', None)
                self.assertEqual(self.run_inbox(server)[1]['filed'], 1)
                self.assertEqual(server.contents('Data brokers/done'), [self.done])

    def test_a_refused_move_leaves_the_mail_and_never_copies_or_expunges(self):
        for refusal in (NO, BAD):
            with self.subTest(refusal=refusal), ImapServer({'INBOX': [self.done]}) as server:
                self.state.pop('read', None)
                server.faults = {'MOVE': refusal, 'EXPUNGE': NO}
                kinds, report = self.run_inbox(server)
                self.assertEqual(kinds, ['done'])
                self.assertEqual(report['filed'], 0)
                self.assertEqual(len(report['sort_notes']), 1, report['sort_notes'])
                self.assertEqual(server.contents('INBOX'), [self.done])
                self.assertEqual(server.contents('Data brokers/done'), [])
                server.faults = {}
                self.assertEqual(self.run_inbox(server)[1]['filed'], 1, 'the next run tries again')
                self.assertEqual(server.contents('Data brokers/done'), [self.done])

    def test_mail_stays_when_the_server_gives_no_uidvalidity(self):
        with ImapServer({'INBOX': [self.done]}, validity=0) as server:
            kinds, report = self.run_inbox(server)
            self.assertEqual(kinds, ['done'])
            self.assertEqual(report['filed'], 0)
            self.assertEqual(len(report['sort_notes']), 1, report['sort_notes'])
            self.assertEqual(server.writes(), [])

    def test_a_uid_sent_after_the_headers_is_found(self):
        with ImapServer({'INBOX': [self.other, self.done]}, uid_last=True) as server:
            kinds, report = self.run_inbox(server)
            self.assertEqual((kinds, report['filed'], report['sort_notes']), (['done'], 1, []))
            self.assertEqual(server.contents('Data brokers/done'), [self.done])

    def test_mail_without_a_uid_is_read_and_left_in_place(self):
        with ImapServer({'INBOX': [self.done]}, no_uid=True) as server:
            kinds, report = self.run_inbox(server)
            self.assertEqual((kinds, report['filed']), (['done'], 0))
            self.assertEqual(len(report['sort_notes']), 1, report['sort_notes'])
            self.assertEqual(server.contents('INBOX'), [self.done])

    def test_the_text_read_is_that_of_the_message_moved_when_numbers_shift(self):
        twin = raw_mail(self.sender, 'Re: ' + self.request['ref'], 'We received your request.', '<twin@x>')
        with ImapServer({'INBOX': [self.other, self.done, twin]}) as server:
            def shift(server):  # another app deletes the first message between the headers and the text
                server.boxes['INBOX'].pop(0)
            fetched = server._fetch

            def fetch(conn, messages, att, by_uid):
                fetched(conn, messages, att, by_uid)
                if 'HEADER' in att:
                    shift(server)
            server._fetch = fetch
            kinds, report = self.run_inbox(server)
            self.assertEqual((kinds, report['filed']), (['done', 'received'], 2))
            self.assertEqual(server.contents('INBOX'), [])
            self.assertFalse([entry for entry in server.log if entry[0] == 'FETCH' and '[]' in entry[-1]], 'text is fetched by UID')

    def test_the_same_uid_in_two_folders_moves_only_the_reply(self):
        with ImapServer({'INBOX': [self.other], 'Junk': [self.done]}) as server:
            self.assertEqual(self.run_inbox(server)[1]['filed'], 1)
            self.assertEqual(server.contents('INBOX'), [self.other])
            self.assertEqual(server.contents('Data brokers/done'), [self.done])

    def test_mail_deleted_before_filing_is_not_counted_as_filed(self):
        with ImapServer({'INBOX': [self.done]}) as server:
            server.hooks['SELECT'] = lambda server: server.boxes['INBOX'].clear()
            kinds, report = self.run_inbox(server)
            self.assertEqual((kinds, report['filed']), (['done'], 0))

    def test_a_run_with_nothing_to_move_writes_nothing(self):
        with ImapServer({'INBOX': [self.done]}) as server:
            self.run_inbox(server)
            server.log.clear()
            self.run_inbox(server)
            self.assertEqual(server.writes(), [])


LINK = 'Please click the link below to verify your email address and confirm your request.'


class KeepRepliesTests(MailServerChecks):
    def setUp(self):
        super().setUp()
        self.request, self.sender = imap_broker_mail(self)
        self.enable()
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        self.link = self.mail(LINK, '<link@x>')
        self.done = self.mail('We have deleted your data.', '<done@x>')
        self.ack = self.mail('We received your request.', '<ack@x>')

    def mail(self, body, ident):
        return raw_mail(self.sender, 'Re: ' + self.request['ref'], body, ident)

    def run_inbox(self, server, state=None):
        report = {}
        found = inbound.inbox(self.state if state is None else state, 'app-password-for-test', server.connect, report=report)
        return [item['kind'] for item in found], report

    def test_a_connection_dropped_while_filing_still_returns_every_reply(self):
        for command in ('SELECT', 'CREATE', 'MOVE'):
            with self.subTest(command=command), ImapServer({'INBOX': [self.link, self.done, self.ack]}) as server:
                server.faults[command] = DROP
                kinds, report = self.run_inbox(server, copy.deepcopy(self.state))
                self.assertEqual(kinds[:2], ['click_link', 'done'])
                self.assertEqual(len(report['sort_notes']), 1, report['sort_notes'])
                self.assertIn('filing stopped', report['sort_notes'][0])
                self.assertEqual(server.verbs()[-1], command, 'nothing more is tried on a dead connection')

    def test_a_fault_at_any_command_after_reading_keeps_the_replies(self):
        self.state['read'] = ['<ack@x>']  # read before sorting was on, so it is downloaded only to file it
        folders = {'INBOX': [self.ack, self.link], 'Junk': [self.done], 'Data brokers': [], 'Data brokers/acknowledged': [self.mail('We received your request.', '<old@x>')]}
        self.state['read'].append('<old@x>')
        with ImapServer(folders) as server:
            kinds, report = self.run_inbox(server, copy.deepcopy(self.state))
            self.assertEqual((kinds, report['filed']), (['click_link', 'done'], 3))
            log = list(server.log)
        # Everything after the text of the last new reply is fetched is there only for sorting.
        last_read = next(i for i, entry in enumerate(log) if entry[:3] == ('UID', 'FETCH', '101') and ('EXAMINE', 'Junk') in log[:i])
        tried = set()
        for index in range(last_read + 1, len(log)):
            kind = log[index][:2] if log[index][0] == 'UID' else log[index][:1]
            for action in (DROP,) if kind in tried else (DROP, NO, BAD):  # a drop everywhere, a refusal once per command
                tried.add(kind)
                with self.subTest(command=log[index], action=action), ImapServer(folders) as server:
                    before = server.fingerprints()
                    server.fault_at = (index, action)
                    kinds, report = self.run_inbox(server, copy.deepcopy(self.state))
                    self.assertEqual(kinds, ['click_link', 'done'])
                    self.assertTrue(server.never_destructive())
                    self.assert_each_message_intact(before, server.fingerprints())
                    self.assertIn(self.link, server.contents('INBOX'))
                    self.assertLessEqual(len(report['sort_notes']), 1, report['sort_notes'])
                    if action == DROP:
                        self.assertEqual(len(report['sort_notes']), 1)

    def test_ctrl_c_while_filing_keeps_the_replies_that_need_you(self):
        stranger = raw_mail('someone@elsewhere.example', 'Re: ' + self.request['ref'], 'Who are you?', '<str@x>')
        with ImapServer({'INBOX': [self.link, stranger, self.ack]}) as server:
            with mock.patch.object(inbound, 'imap_move', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                self.run_inbox(server)
            waiting = '\n'.join(self.state['to_read'])
            self.assertEqual(len(self.state['to_read']), 2, waiting)
            self.assertIn('confirm', waiting.lower())
            self.assertIn("not the broker's own address", waiting)
            self.assertEqual(self.request['state'], 'acknowledged', 'what was read stays recorded')
            kinds, report = self.run_inbox(server)
            self.assertEqual((kinds, report['filed']), ([], 1), 'and it is filed on the next run')

    def test_ctrl_c_while_filing_keeps_a_refusal_left_to_you(self):
        self.request.update(state='refused', answers=['refused', 'final_notice'])
        with ImapServer({'INBOX': [self.ack, self.mail('We cannot process your request.', '<no@x>')]}) as server:
            with mock.patch.object(inbound, 'imap_move', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                self.run_inbox(server)
        self.assertEqual(len(self.state['to_read']), 1, self.state['to_read'])
        self.assertIn('final notice', self.state['to_read'][0])

    def test_ctrl_c_in_the_middle_of_a_download_stops_the_run(self):
        real = imaplib.IMAP4.readline
        for sorting_on in (True, False):
            mailsettings.save({'email': 'avery@example.com', 'transport': 'smtp', 'sort': {'enabled': sorting_on}})
            with self.subTest(sorting=sorting_on), ImapServer({'INBOX': [self.link]}) as server:
                def readline(box):
                    line = real(box)
                    if b'BODY[] ' in line:  # the size has come, the text has not
                        raise KeyboardInterrupt
                    return line
                with mock.patch.object(imaplib.IMAP4, 'readline', readline), self.assertRaises(KeyboardInterrupt):
                    self.run_inbox(server, copy.deepcopy(self.state))
                self.assertNotIn('LOGOUT', server.verbs())

    def test_a_drop_while_still_reading_fails_as_before(self):
        with ImapServer({'INBOX': [self.done]}) as server:
            server.faults['SEARCH'] = DROP
            box = server.connect('')
            self.addCleanup(box.shutdown)
            with self.assertRaises(errors.Oops):
                inbound.inbox(self.state, 'app-password-for-test', lambda host, ssl_context=None: box)

    def test_one_read_only_folder_does_not_stop_the_others(self):
        with ImapServer({'INBOX': [self.ack], 'Junk': [self.done]}, readonly_boxes=('INBOX',)) as server:
            kinds, report = self.run_inbox(server)
            self.assertEqual((kinds, report['filed']), (['received', 'done'], 1), report)
            self.assertEqual(server.contents('Data brokers/done'), [self.done])
            self.assertEqual(len(report['sort_notes']), 1, report['sort_notes'])
            self.assertIn('INBOX', report['sort_notes'][0])

    def test_one_status_folder_that_cannot_be_read_does_not_stop_filing(self):
        with ImapServer({'INBOX': [self.done], 'Data brokers/acknowledged': [self.ack]}) as server:
            server.fault_on = lambda entry: BAD if entry[:2] == ('EXAMINE', '"Data brokers/acknowledged"') else None
            kinds, report = self.run_inbox(server)
            self.assertEqual((kinds, report['filed']), (['done'], 1))
            self.assertEqual(len(report['sort_notes']), 1, report['sort_notes'])

    def test_an_assistant_is_told_when_filing_failed(self):
        storage.save(self.state)
        with ImapServer({'INBOX': [self.done]}, capabilities=('IMAP4REV1',)) as server, \
                mock.patch.object(inbound, 'reach', lambda connect, host, options=None: server.connect(host)), \
                mock.patch.dict(os.environ, {'FDB_SMTP_PASS': 'app-password-for-test'}):
            result = mcp_server.mcp_reply({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'fdb_check_inbox', 'arguments': {}}})['result']
        self.assertFalse(result['isError'])
        answer = json.loads(result['content'][0]['text'])
        self.assertEqual(answer['new_replies'], 1)
        self.assertIn('MOVE', answer['filing_problems'][0])


DONE = 'We have deleted your data.'
ACK = 'We received your request.'


class ExactMessageTests(MailServerChecks):
    def setUp(self):
        super().setUp()
        self.request, self.sender = imap_broker_mail(self)
        self.enable()
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        self.subject = 'Re: ' + self.request['ref']

    def mail(self, body=DONE, ident='<one@x>', sender=None, subject=None, headers=None):
        return raw_mail(sender or self.sender, subject or self.subject, body, ident, headers)

    def server(self, folders, **options):
        server = ImapServer(folders, **options).__enter__()
        self.addCleanup(server.__exit__)
        return server

    def run_inbox(self, server):
        report = {}
        server.log.clear()
        found = inbound.inbox(self.state, 'app-password-for-test', server.connect, report=report)
        self.assertEqual(report['sort_notes'], [])
        return [item['kind'] for item in found], report['filed']

    def test_a_reused_message_id_does_not_move_other_mail(self):
        server = self.server({'INBOX': [self.mail(ACK)]})
        self.assertEqual(self.run_inbox(server), (['received'], 1))
        stranger = self.mail(DONE, sender='stranger@elsewhere.example')
        invoice = self.mail('Amount due.', subject='Your invoice')
        server._add('INBOX', stranger)
        server._add('INBOX', invoice)
        self.assertEqual(self.run_inbox(server), ([], 0))
        self.assertEqual(server.contents('INBOX'), [stranger, invoice])
        for raw in (stranger, invoice):  # with nothing remembered, the sender and the text are checked
            self.state.pop('sort_seen')
            self.assertEqual(self.run_inbox(self.server({'INBOX': [raw]})), ([], 0))

    def test_a_second_mail_with_the_same_message_id_is_never_filed(self):
        first, second, third = self.mail(ACK), self.mail(DONE), self.mail('Your data has been deleted.')
        server = self.server({'INBOX': [first, second]})
        self.assertEqual(self.run_inbox(server), (['received'], 1))
        self.assertEqual(server.contents('INBOX'), [second])
        server._add('INBOX', third)  # arrives on a later run
        self.assertEqual(self.run_inbox(server), ([], 0))
        self.assertEqual(server.contents('INBOX'), [second, third])
        self.assertEqual(server.contents('Data brokers/acknowledged'), [first])

    def test_copies_read_before_sorting_was_on_are_left_alone(self):
        first, second = self.mail(ACK), self.mail(DONE)
        self.state['read'] = ['<one@x>']
        server = self.server({'INBOX': [first], 'Junk': [second]})
        self.assertEqual(self.run_inbox(server), ([], 0))
        self.assertEqual(self.run_inbox(server), ([], 0))
        self.assertEqual(server.body_fetches(), 0)

    def test_what_an_earlier_version_remembered_by_message_id_is_not_trusted(self):
        self.state['read'] = ['<one@x>']
        server = self.server({'INBOX': [self.mail(sender='stranger@elsewhere.example')]})
        self.assertEqual(self.run_inbox(server), ([], 0))

    def test_other_mail_under_a_known_uid_is_checked_again(self):
        server = self.server({'INBOX': [self.mail()]}, capabilities=('IMAP4REV1',))
        inbound.inbox(self.state, 'app-password-for-test', server.connect)
        server.capabilities = ('IMAP4REV1', 'MOVE')
        server.boxes['INBOX'][0].raw = self.mail(sender='stranger@elsewhere.example')
        self.assertEqual(self.run_inbox(server), ([], 0))

    def test_mail_that_matches_no_request_is_downloaded_once(self):
        server = self.server({'INBOX': [
            self.mail('Delivery failed for someone@example.net', '<bounce@x>', 'mailer-daemon@example.com', 'Undelivered Mail'),
            self.mail('Your ticket is closed.', '<ticket@x>', 'help@' + 'shop.zendesk.com', 'Ticket closed'),
            self.mail(DONE, None),
        ]})
        self.run_inbox(server)
        self.assertEqual(server.body_fetches(), 3)
        self.assertEqual(self.run_inbox(server), ([], 0))
        self.assertEqual((server.body_fetches(), server.writes()), (0, []))

    def test_mail_without_an_id_is_left_unread_unless_it_is_about_a_request(self):
        server = self.server({'INBOX': [self.mail(ACK, None)]})
        self.assertEqual(self.run_inbox(server)[1], 1, 'a reply without a Message-ID is filed')
        server._add('INBOX', self.mail('See you on Sunday.', None, 'aunt@family.example', 'Sunday'))
        self.assertEqual(self.run_inbox(server), ([], 0))
        self.assertEqual(server.body_fetches(), 0, 'mail about nothing here is never downloaded')

    def test_a_message_that_cannot_be_downloaded_does_not_stop_filing(self):
        server = self.server({'INBOX': [self.mail(ACK)]})
        self.assertEqual(self.run_inbox(server), (['received'], 1))
        moved_back = server.boxes['Data brokers/acknowledged'].pop().raw
        server._add('INBOX', self.mail(DONE, '<big@x>'))
        server._add('INBOX', moved_back)
        server.fault_on = lambda entry: NO if entry[:3] == ('UID', 'FETCH', '102') and 'BODY.PEEK[]' in ' '.join(entry) else None  # not handed over
        report = {}
        inbound.inbox(self.state, 'app-password-for-test', server.connect, report=report)
        self.assertEqual((report['sort_notes'], report['filed']), ([], 0))
        self.assertEqual(server.contents('INBOX')[1], moved_back, 'what the person moved back stays there')

    def test_mail_no_longer_listed_is_forgotten(self):
        server = self.server({'INBOX': [self.mail(LINK), self.mail(DONE, '<two@x>')]})
        self.run_inbox(server)
        self.assertEqual(len(self.state['sort_seen']['mail']), 2)
        server.boxes['INBOX'].clear()
        server.faults['SEARCH'] = NO  # a listing that failed proves nothing is gone
        self.run_inbox(server)
        self.assertEqual(len(self.state['sort_seen']['mail']), 2)
        server.faults = {}
        self.run_inbox(server)
        self.assertEqual(len(self.state['sort_seen']['mail']), 1)
        server.boxes['Data brokers/done'].clear()
        self.run_inbox(server)
        self.assertEqual((self.state['sort_seen']['mail'], self.state['sort_seen']['filed']), ({}, {}))

    def test_mail_moved_back_to_the_inbox_by_hand_stays_there(self):
        for copyuid in (True, False):
            with self.subTest(copyuid=copyuid):
                self.state.pop('read', None)
                self.state.pop('sort_seen', None)
                raw = self.mail()
                server = self.server({'INBOX': [raw]}, copyuid=copyuid)
                self.assertEqual(self.run_inbox(server), (['done'], 1))
                server.by_hand('Data brokers/done', 'INBOX', raw)
                self.assertEqual(self.run_inbox(server), ([], 0))
                self.assertEqual(self.run_inbox(server), ([], 0))
                self.assertEqual(server.body_fetches(), 0)
                self.assertEqual(server.contents('INBOX'), [raw])

    def test_mail_matched_by_case_number_follows_its_request_after_it_closes(self):
        home = self.sender.split('@')[1]
        for copyuid in (True, False):
            with self.subTest(copyuid=copyuid):
                self.state.pop('read', None)
                self.state.pop('sort_seen', None)
                self.request['state'] = 'sent'
                self.request['numbers'] = [{'number': 'PRV-7QK2M9XTBD', 'from': self.sender.lower()}]
                raw = self.mail(ACK, subject='Update (Ref PRV-7QK2M9XTBD)', headers={'Authentication-Results': 'mx.example.net; dmarc=pass header.from=' + home})
                server = self.server({'INBOX': [raw]}, copyuid=copyuid)
                self.assertEqual(self.run_inbox(server), (['received'], 1))
                self.request['state'] = 'done'
                self.assertEqual(self.run_inbox(server), ([], 1))
                self.assertEqual(server.contents('Data brokers/done'), [raw])
                if copyuid:
                    self.assertEqual(server.body_fetches(), 0)


class WaitingAnswerTests(MailServerChecks):
    def setUp(self):
        super().setUp()
        self.request, self.sender = imap_broker_mail(self)
        self.enable()
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        self.server = ImapServer({'INBOX': []}).__enter__()
        self.addCleanup(self.server.__exit__)

    def refuse(self, ident):
        raw = raw_mail(self.sender, 'Re: ' + self.request['ref'], 'We cannot process your request.', ident)
        self.server._add('INBOX', raw)
        return raw

    def run_inbox(self):
        report = {}
        inbound.inbox(self.state, 'app-password-for-test', self.server.connect, report=report)
        return report['filed']

    def test_a_refusal_stays_in_the_inbox_until_its_answer_is_sent(self):
        first = self.refuse('<first@x>')
        self.assertEqual(self.run_inbox(), 0)
        self.assertEqual([item['label'] for item in self.state['mail']], ['answer-refused'])
        self.assertEqual(self.run_inbox(), 0, 'it waits on later runs too')
        self.assertEqual(self.server.contents('INBOX'), [first])
        records.clear_mail(self.state, lambda item: True)
        self.assertEqual(self.run_inbox(), 1)
        self.assertEqual(self.server.contents('Data brokers/answered'), [first])

        second = self.refuse('<second@x>')
        self.assertEqual(self.run_inbox(), 0, 'the final notice is waiting too')
        self.assertEqual([item['label'] for item in self.state['mail']], ['final-notice'])
        records.clear_mail(self.state, lambda item: True)
        self.assertEqual(self.run_inbox(), 2)
        self.assertCountEqual(self.server.contents('Data brokers/refused'), [first, second])

    def test_a_refusal_no_answer_is_written_to_stays_in_the_inbox(self):
        broker = self.state['brokers'][self.request['broker']]
        cases = {'off the list': lambda: broker.update(left_out='checked'), 'already done': lambda: self.request.update(state='done')}
        for name, change in cases.items():
            for sorting_first in (True, False):
                with self.subTest(case=name, sorting_first=sorting_first):
                    broker.pop('left_out', None)
                    self.request.update(state='sent', answers=[])
                    self.server.boxes['INBOX'].clear()
                    change()
                    mailsettings.save({'email': 'avery@example.com', 'transport': 'smtp', 'sort': {'enabled': sorting_first}})
                    raw = self.refuse('<' + name.replace(' ', '-') + str(sorting_first) + '@x>')
                    self.run_inbox()
                    self.enable()
                    self.assertEqual((self.run_inbox(), self.run_inbox()), (0, 0))
                    self.assertEqual(self.server.contents('INBOX'), [raw])
                    self.assertFalse(self.state.get('mail'))

    def test_a_refusal_from_a_company_with_no_address_stays_in_the_inbox(self):
        broker = self.state['brokers'][self.request['broker']]
        broker.pop('email')
        raw = raw_mail('no-reply@' + 'onetrust.com', 'Re: ' + self.request['ref'], 'We cannot process your request.', '<form@x>')
        self.server._add('INBOX', raw)
        self.assertEqual((self.run_inbox(), self.run_inbox()), (0, 0))
        self.assertEqual(self.request['answers'], ['refused'])
        self.assertEqual(self.server.contents('INBOX'), [raw])

    def test_a_refusal_after_the_final_notice_is_sent_stays_in_the_inbox(self):
        # Walk the real path to a sent final notice, then a further refusal: the tool writes nothing and the next move
        # (a complaint) is yours, so it is left in the inbox rather than filed.
        for ident in ('<first@x>', '<second@x>'):
            self.refuse(ident)
            self.run_inbox()
            records.clear_mail(self.state, lambda item: True)
        self.run_inbox()
        self.assertIn('final_notice', self.state['requests'][self.request['ref']]['answers'])
        third = self.refuse('<third@x>')
        self.assertEqual(self.run_inbox(), 0, 'no answer is written, so nothing new is filed')
        self.assertEqual([item['label'] for item in self.state['mail']], [])
        self.assertIn(third, self.server.contents('INBOX'))
        self.assertEqual(self.run_inbox(), 0, 'it keeps sitting there on later runs')
        self.assertIn(third, self.server.contents('INBOX'))

    def test_mail_waiting_for_another_request_holds_nothing_back(self):
        other = tracker.prepare(self.state, 1)[0]
        tracker.mark_sent(self.state, [other['ref']])
        records.queue(self.state, self.state['profile'], self.state['brokers'][other['broker']], other['ref'], 'reminder', 'A reminder', 'Please answer.')
        self.server._add('INBOX', raw_mail(self.sender, 'Re: ' + self.request['ref'], ACK, '<ack@x>'))
        self.assertEqual(self.run_inbox(), 1)


class LeftInTheInboxTests(MailServerChecks):
    """A bounce, and a refusal the tool cannot answer, leave the next move to the person, so sorting keeps them where
    they are instead of filing them out of sight."""

    def start(self, place='california'):
        self.request = self.sent_request(place)
        self.sender = self.state['brokers'][self.request['broker']]['email']
        self.enable()
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        self.server = ImapServer({'INBOX': []}).__enter__()
        self.addCleanup(self.server.__exit__)

    def refuse(self, ident):
        raw = raw_mail(self.sender, 'Re: ' + self.request['ref'], 'We cannot process your request.', ident)
        self.server._add('INBOX', raw)
        return raw

    def run_inbox(self):
        report = {}
        inbound.inbox(self.state, 'app-password-for-test', self.server.connect, report=report)
        self.assertTrue(self.server.never_destructive(), self.server.log)
        return report['filed']

    def test_a_bounce_with_no_form_stays_in_the_inbox(self):
        self.start()
        body = ('Your message to ' + self.sender + ' could not be delivered. The address was not found. '
                'Request ' + self.request['ref'] + '.')
        bounce = raw_mail('mailer-daemon@example.com', 'Undelivered Mail Returned to Sender', body, '<bnc@x>',
                          {'Authentication-Results': 'mx.example.com; dmarc=pass header.from=example.com'})
        self.server._add('INBOX', bounce)
        self.assertEqual(self.run_inbox(), 0)
        self.assertEqual(self.server.contents('INBOX'), [bounce])
        self.assertNotIn('Data brokers/bounced', self.server.boxes)
        self.assertEqual(self.run_inbox(), 0, 'and it keeps sitting there on later runs')
        self.assertEqual(self.server.contents('INBOX'), [bounce])

    def test_a_refusal_that_starts_the_complaint_clock_stays_after_the_answer_is_sent(self):
        self.start('netherlands')  # nl_gdpr is in laws.ROUTE_WITH_REFUSAL
        refusal = self.refuse('<r1@x>')
        self.assertEqual(self.run_inbox(), 0)
        self.assertEqual([item['label'] for item in self.state['mail']], ['answer-refused'])
        records.clear_mail(self.state, lambda item: True)
        self.assertEqual(self.run_inbox(), 0, 'it stays even once the answer has gone out')
        self.assertEqual(self.server.contents('INBOX'), [refusal])

    def test_a_second_refusal_with_no_complaint_route_stays_in_the_inbox(self):
        self.start('nepal')  # a place laws.REGULATOR has no route for
        self.refuse('<r1@x>')
        self.assertEqual(self.run_inbox(), 0)
        records.clear_mail(self.state, lambda item: True)
        self.assertEqual(self.run_inbox(), 1, 'the first refusal is answered and filed')
        second = self.refuse('<r2@x>')
        self.run_inbox()
        self.assertEqual(self.server.contents('INBOX'), [second])
        self.assertEqual(self.run_inbox(), 0, 'nothing new moves on later runs')
        self.assertEqual(self.server.contents('INBOX'), [second])

    def test_a_refusal_read_before_sorting_was_on_is_left_in_place(self):
        self.start('nepal')
        request = self.state['requests'][self.request['ref']]
        request.update(state='refused', answers=['refused'])
        self.state['read'] = ['<old@x>']
        refusal = self.refuse('<old@x>')
        self.assertEqual(self.run_inbox(), 0)
        self.assertEqual(self.server.contents('INBOX'), [refusal])

    def read_before_sorting(self, place, steps):
        self.start(place)
        self.enable_later = True
        mailsettings.save({'email': 'avery@example.com', 'transport': 'smtp', 'sort': {'enabled': False}})
        for ident in steps:
            self.refuse(ident)
            self.run_inbox()
            records.clear_mail(self.state, lambda item: True) if self.state.get('mail') else None
        mailsettings.save({'email': 'avery@example.com', 'transport': 'smtp', 'sort': {'enabled': True, 'parent': 'Data brokers'}})

    def test_a_refusal_after_the_final_notice_read_before_sorting_stays_in_place(self):
        self.read_before_sorting('california', ('<r1@x>', '<r2@x>', '<r3@x>'))
        self.assertIn('final_notice', self.state['requests'][self.request['ref']]['answers'])
        # Which of the three is the one left to you cannot be told apart now, so all stay.
        self.assertEqual(self.run_inbox(), 0)
        self.assertEqual(len(self.server.boxes['INBOX']), 3)
        self.assertEqual(self.run_inbox(), 0)

    def test_a_refusal_that_starts_the_complaint_clock_read_before_sorting_stays_in_place(self):
        self.read_before_sorting('netherlands', ('<r1@x>',))
        self.assertEqual(self.run_inbox(), 0)
        self.assertEqual(len(self.server.boxes['INBOX']), 1)

    def test_a_bounce_read_before_sorting_stays_in_place(self):
        self.start()
        body = 'Your message to ' + self.sender + ' could not be delivered. The address was not found. Request ' + self.request['ref'] + '.'
        bounce = raw_mail('mailer-daemon@example.com', 'Undelivered Mail Returned to Sender', body, '<bnc@x>',
                          {'Authentication-Results': 'mx.example.com; dmarc=pass header.from=example.com'})
        self.server._add('INBOX', bounce)
        mailsettings.save({'email': 'avery@example.com', 'transport': 'smtp', 'sort': {'enabled': False}})
        found = inbound.inbox(self.state, 'app-password-for-test', self.server.connect)
        self.assertEqual([item['kind'] for item in found], ['bounced'])
        mailsettings.save({'email': 'avery@example.com', 'transport': 'smtp', 'sort': {'enabled': True, 'parent': 'Data brokers'}})
        self.assertEqual(self.run_inbox(), 0)
        self.assertEqual(self.server.contents('INBOX'), [bounce])


class GmailServerTests(MailServerChecks):
    def setup_gmail(self):
        self.person()
        mailsettings.save({'transport': 'gmail', 'client_id': 'desktop', 'email': 'avery@example.com',
                           'sort': {'enabled': True, 'parent': 'Data brokers'}})
        letter = tracker.prepare(self.state, 1)[0]
        tracker.mark_sent(self.state, [letter['ref']])
        return letter, self.state['brokers'][letter['broker']]['email']

    def test_an_accepted_answer_is_labelled_and_a_second_run_is_idle(self):
        letter, sender = self.setup_gmail()
        fake = GmailFake()
        fake.add('one', sender, 'Re: ' + letter['ref'], 'We have deleted your data.', '<g@x>')
        fake.add('two', 'stranger@elsewhere.example', 'Re: ' + letter['ref'], 'Who?', '<s@x>')
        with mock.patch.dict(os.environ, {'FDB_GMAIL_ACCESS_TOKEN': 'fake'}), mock.patch.object(mailapi, 'request', side_effect=fake.request):
            found = inbound.inbox(self.state)
            self.assertEqual(sorted(item['kind'] for item in found), ['done', 'stranger'])
            self.assertEqual(fake.fingerprints()['<g@x>'], {'Data brokers/done'})
            downloads = sum(1 for path in fake.calls if 'format=raw' in path)
            self.assertEqual(inbound.inbox(self.state), [])
            self.assertEqual(sum(1 for path in fake.calls if 'format=raw' in path), downloads,
                             'nothing is downloaded again on the second run')


    def test_a_fault_listing_or_reading_status_labels_keeps_the_replies(self):
        letter, sender = self.setup_gmail()
        self.state['read'] = ['<old@x>']
        for needle in ('/labels', 'labelIds=Label_', '/messages/old?format=metadata', '/messages/old?format=raw', '/messages/seen?format=raw'):
            with self.subTest(needle=needle):
                fake = GmailFake()
                fake.label_id('Data brokers')
                label = fake.label_id('Data brokers/acknowledged')
                fake.add('seen', sender, 'Re: ' + letter['ref'], 'We received your request.', '<old@x>')
                fake.add('new', sender, 'Re: ' + letter['ref'], 'We have deleted your data.', '<new@x>')
                fake.add('old', sender, 'Re: ' + letter['ref'], 'We received your request.', '<older@x>', labels=(label,))
                fake.faults[needle] = mailapi.Rejected(fake.host, 503, b'')
                report = {}
                with mock.patch.dict(os.environ, {'FDB_GMAIL_ACCESS_TOKEN': 'fake'}), mock.patch.object(mailapi, 'request', side_effect=fake.request):
                    found = inbound.inbox(copy.deepcopy(self.state), report=report)
                self.assertEqual(found[0]['kind'], 'done')
                self.assertEqual(len(report['sort_notes']), 1, report['sort_notes'])


    def test_gmail_follows_the_exact_message(self):
        letter, sender = self.setup_gmail()
        subject = 'Re: ' + letter['ref']
        fake = GmailFake()
        fake.add('one', sender, subject, ACK, '<g@x>')
        fake.add('two', sender, subject, DONE, '<g@x>')
        fake.add('three', 'help@' + 'shop.zendesk.com', 'Ticket closed', 'Nothing to do with you.', '<z@x>')

        def run():
            report = {}
            fake.calls.clear()
            with mock.patch.dict(os.environ, {'FDB_GMAIL_ACCESS_TOKEN': 'fake'}), mock.patch.object(mailapi, 'request', side_effect=fake.request):
                inbound.inbox(self.state, report=report)
            return report['filed'], sum('format=raw' in path for path in fake.calls)

        self.assertEqual(run(), (1, 3))
        self.assertEqual(run(), (0, 0))
        fake.messages['one']['labelIds'].add('INBOX')  # moved back by hand; Gmail keeps the label
        self.assertEqual(run(), (0, 0))
        letter['state'] = 'done'
        self.assertEqual(run(), (0, 0))
        self.assertIn('INBOX', fake.messages['one']['labelIds'])
        self.assertEqual(fake.messages['two']['labelIds'], {'INBOX'})


class GraphServerTests(MailServerChecks):
    def setup_graph(self):
        self.person()
        mailsettings.save({'transport': 'graph', 'tenant': 'common', 'client_id': 'fake-app', 'email': 'avery@example.com',
                           'sort': {'enabled': True, 'parent': 'Data brokers'}})
        letter = tracker.prepare(self.state, 1)[0]
        tracker.mark_sent(self.state, [letter['ref']])
        return letter, self.state['brokers'][letter['broker']]['email']

    def test_an_accepted_answer_is_moved_and_a_second_run_is_idle(self):
        letter, sender = self.setup_graph()
        fake = GraphFake()
        fake.add('msg1', sender, 'Re: ' + letter['ref'], 'We have deleted your data.', '<m1>')
        with mock.patch.dict(os.environ, {'FDB_GRAPH_ACCESS_TOKEN': 'tok'}), mock.patch.object(mailapi, 'request', side_effect=fake.request):
            found = inbound.inbox(self.state)
            self.assertEqual([item['kind'] for item in found], ['done'])
            self.assertEqual(fake.fingerprints()['<m1>'], 'done')
            downloads = sum(1 for path in fake.calls if path.endswith('/$value'))
            self.assertEqual(inbound.inbox(self.state), [])
            self.assertEqual(sum(1 for path in fake.calls if path.endswith('/$value')), downloads,
                             'nothing is downloaded again on the second run')

    def test_a_fault_listing_or_reading_status_folders_keeps_the_replies(self):
        letter, sender = self.setup_graph()
        self.state['read'] = ['<old@x>']
        for needle in ('/mailFolders?', '/childFolders', '/mailFolders/folder_2/messages', '/messages/old/$value', '/messages/seen/$value'):
            with self.subTest(needle=needle):
                fake = GraphFake()
                child = fake._make_folder('acknowledged', fake._make_folder('Data brokers', None)['id'])['id']
                fake.add('seen', sender, 'Re: ' + letter['ref'], 'We received your request.', '<old@x>')
                fake.add('new', sender, 'Re: ' + letter['ref'], 'We have deleted your data.', '<new@x>')
                fake.add('old', sender, 'Re: ' + letter['ref'], 'We received your request.', '<older@x>', folder=child)
                fake.faults[needle] = mailapi.Rejected(fake.host, 503, b'')
                report = {}
                with mock.patch.dict(os.environ, {'FDB_GRAPH_ACCESS_TOKEN': 'tok'}), mock.patch.object(mailapi, 'request', side_effect=fake.request):
                    found = inbound.inbox(copy.deepcopy(self.state), report=report)
                self.assertEqual(found[0]['kind'], 'done')
                self.assertEqual(len(report['sort_notes']), 1, report['sort_notes'])

    def test_graph_follows_the_exact_message_across_moves(self):
        letter, sender = self.setup_graph()
        subject = 'Re: ' + letter['ref']
        fake = GraphFake()
        fake.add('one', sender, subject, ACK, '<m1>')

        def run():
            report = {}
            fake.calls.clear()
            with mock.patch.dict(os.environ, {'FDB_GRAPH_ACCESS_TOKEN': 'tok'}), mock.patch.object(mailapi, 'request', side_effect=fake.request):
                inbound.inbox(self.state, report=report)
            return report['filed'], sum(path.endswith('/$value') for path in fake.calls)

        self.assertEqual(run(), (1, 1))
        fake.add('two', 'stranger@elsewhere.example', subject, DONE, '<m1>')
        letter['state'] = 'done'
        self.assertEqual(run(), (1, 1), 'only the unknown message is downloaded')
        self.assertEqual(fake.messages['two']['folder'], 'inbox')
        self.assertEqual(run(), (0, 0))
        moved = fake.messages.pop(next(ident for ident in fake.messages if ident != 'two'))
        moved.update(id='back', folder='inbox')
        fake.messages['back'] = moved
        self.assertEqual(run(), (0, 1))
        self.assertEqual(fake.messages['back']['folder'], 'inbox')


class CloudFilingTests(MailServerChecks):
    def setUp(self):
        super().setUp()
        self.request, self.sender = imap_broker_mail(self)
        self.subject = 'Re: ' + self.request['ref']

    def run_inbox(self, fake):
        transport = 'gmail' if isinstance(fake, GmailFake) else 'graph'
        mailsettings.save({'transport': transport, 'tenant': 'common', 'client_id': 'fake', 'email': 'avery@example.com',
                           'sort': {'enabled': True, 'parent': 'Data brokers'}})
        report = {}
        fake.calls.clear()
        with mock.patch.dict(os.environ, {'FDB_' + transport.upper() + '_ACCESS_TOKEN': 'tok'}), mock.patch.object(mailapi, 'request', side_effect=fake.request):
            found = inbound.inbox(self.state, report=report)
        self.kinds = [item['kind'] for item in found]
        return report

    def test_graph_follows_both_forms_of_page_link(self):
        for form in ('key', 'plain'):
            with self.subTest(form=form):
                self.state.pop('read', None)
                self.state.pop('sort_seen', None)
                self.request['state'] = 'sent'
                fake = GraphFake()
                fake.page_size, fake.link_form, fake.id_end = 1, form, 'AAA='
                root = fake._make_folder('Data brokers', None)['id']
                fake._make_folder('Receipts', root)
                child = fake._make_folder('acknowledged', root)['id']
                for n in range(2):
                    fake.add('in%d' % n, self.sender, self.subject, ACK, '<in%d>' % n)
                    fake.add('old%d' % n, self.sender, self.subject, ACK, '<old%d>' % n, folder=child)
                self.state['read'] = ['<old0>', '<old1>']
                report = self.run_inbox(fake)
                self.assertEqual((self.kinds, report['filed'], report['sort_notes']), (['received', 'received'], 2, []))
                self.request['state'] = 'done'
                report = self.run_inbox(fake)
                self.assertEqual((report['filed'], report['sort_notes']), (4, []))
                self.assertEqual(set(fake.fingerprints().values()), {'done'})

    def test_a_graph_page_link_must_stay_on_microsoft_and_in_the_same_folder(self):
        base = '/v1.0/me/mailFolders/AbC%3D/messages'
        good = 'https://graph.microsoft.com'
        for path in ('/v1.0/me/mailFolders/AbC=/messages', '/v1.0/me/mailFolders/AbC%3d/messages', "/v1.0/me/mailfolders('AbC=')/messages",
                     '/v1.0/me/mailfolders(%27AbC%3D%27)/messages'):
            self.assertEqual(cloudmail.next_page(good + path + '?$skip=1', base), path + '?$skip=1')
        for link in ('http://graph.microsoft.com' + base, 'https://graph.microsoft.com.example.net' + base, 'https://graph.microsoft.com@example.net' + base,
                     good + '/v1.0/me/mailFolders/Other=/messages', good + "/v1.0/me/mailfolders('Other=')/messages",
                     good + '/v1.0/me/mailFolders/abc=/messages',  # ids differ by case
                     good + '/v1.0/me/mailFolders/AbC=/childFolders', good + '/v1.0/users/someone/mailFolders/AbC=/messages',
                     good + '/v1.0/me/mailFolders/AbC=%2F..%2FOther/messages', good + "/v1.0/me/mailfolders('AbC=')/../Other/messages", 7):
            with self.subTest(link=link), self.assertRaises(errors.Oops):
                cloudmail.next_page(link, base)

    def test_folders_and_labels_named_in_other_capitals_are_used(self):
        fake = GraphFake()
        child = fake._make_folder('Acknowledged', fake._make_folder('DATA BROKERS', None)['id'])['id']
        fake.add('one', self.sender, self.subject, ACK, '<one>')
        report = self.run_inbox(fake)
        self.assertEqual((report['filed'], report['sort_notes']), (1, []))
        self.assertEqual([m['folder'] for m in fake.messages.values()], [child])
        self.assertFalse([path for path in fake.calls if '+' in path], 'spaces are written %20')
        self.request['state'] = 'done'
        self.assertEqual(self.run_inbox(fake)['filed'], 1, 'the folder is read again on the next run')

        self.state.pop('read')
        self.request['state'] = 'sent'
        fake = GmailFake()
        fake.label_id('data brokers')
        label = fake.label_id('data brokers/Acknowledged')
        fake.add('one', self.sender, self.subject, ACK, '<one>')
        report = self.run_inbox(fake)
        self.assertEqual((report['filed'], report['sort_notes']), (1, []))
        self.assertEqual(fake.messages['one']['labelIds'], {label})
        self.request['state'] = 'done'
        self.assertEqual(self.run_inbox(fake)['filed'], 1)
        self.assertEqual(fake.fingerprints()['<one>'], {'Data brokers/done'})

    def test_filing_stops_with_one_note_when_every_message_would_fail(self):
        limit = b'{"error": {"errors": [{"reason": "userRateLimitExceeded"}]}}'
        for make, needle in ((GmailFake, '/modify'), (GraphFake, '/move')):
            for problem, said in ((mailapi.Rejected('host', 403, b''), 'setup --mail'), (mailapi.Rejected('host', 401, b''), 'setup --mail'),
                                  (mailapi.Rejected('host', 429, b''), 'too many requests'), (mailapi.Rejected('host', 403, limit), 'too many requests'),
                                  (mailapi.Rejected('host', 503, b''), '503'), (errors.Oops('Could not complete the request.'), 'Could not complete')):
                with self.subTest(needle=needle, problem=str(problem)):
                    self.state.pop('read', None)
                    self.state.pop('sort_seen', None)
                    fake = make()
                    for n in range(3):
                        fake.add('m%d' % n, self.sender, self.subject, DONE, '<%d>' % n)
                    fake.faults[needle] = problem
                    report = self.run_inbox(fake)
                    self.assertEqual(len(self.kinds), 3)
                    self.assertEqual(sum(path.endswith(needle) for path in fake.calls), 1)
                    self.assertEqual(len(report['sort_notes']), 1)
                    self.assertIn(said, report['sort_notes'][0])
                    fake.faults = {}
                    self.assertEqual(self.run_inbox(fake)['filed'], 3, 'the next run files them')

    def test_one_message_that_is_gone_does_not_stop_the_others(self):
        fake = GmailFake()
        for n in range(2):
            fake.add('m%d' % n, self.sender, self.subject, DONE, '<%d>' % n)
        fake.faults['/m0/modify'] = mailapi.Rejected('host', 404, b'')
        report = self.run_inbox(fake)
        self.assertEqual((report['filed'], len(report['sort_notes'])), (1, 1))


class ImapFolderTests(MailServerChecks):
    def setUp(self):
        super().setUp()
        self.request, self.sender = imap_broker_mail(self)
        self.enable()
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        self.ack = raw_mail(self.sender, 'Re: ' + self.request['ref'], ACK, '<ack@x>')

    def fresh(self):
        self.state.pop('read', None)
        self.state.pop('sort_seen', None)
        self.request['state'] = 'sent'

    def run_inbox(self, server):
        report = {}
        inbound.inbox(self.state, 'app-password-for-test', server.connect, report=report)
        self.assertTrue(server.never_destructive(), server.log)
        return report

    def assert_files_and_refiles(self, server, root):
        report = self.run_inbox(server)
        self.assertEqual((report['filed'], report['sort_notes']), (1, []))
        self.assertEqual(server.contents(root + server.delimiter + 'acknowledged'), [self.ack])
        self.request['state'] = 'done'
        report = self.run_inbox(server)
        self.assertEqual((report['filed'], report['sort_notes']), (1, []))
        self.assertEqual(server.contents(root + server.delimiter + 'done'), [self.ack])
        return report

    def test_folders_go_under_inbox_where_the_server_keeps_them_there(self):
        with ImapServer({'INBOX': [self.ack]}, delimiter='.', under='INBOX.', capabilities=('IMAP4REV1', 'MOVE', 'NAMESPACE')) as server:
            self.assertEqual(self.assert_files_and_refiles(server, 'INBOX.Data brokers')['parent'], 'INBOX.Data brokers')

    def test_folders_made_before_are_found_again_when_the_server_will_not_say_where(self):
        for refusal in (NO, BAD):
            self.fresh()
            with self.subTest(refusal=refusal), ImapServer({'INBOX': [self.ack], 'Shared.Team': []}, delimiter='.', under='INBOX.',
                                                           capabilities=('IMAP4REV1', 'MOVE', 'NAMESPACE')) as server:
                self.assertEqual(self.run_inbox(server)['filed'], 1)
                server.faults['NAMESPACE'] = refusal
                self.request['state'] = 'done'
                report = self.run_inbox(server)
                self.assertEqual((report['filed'], report['sort_notes']), (1, []))
                self.assertEqual(server.contents('INBOX.Data brokers.done'), [self.ack])

    def test_inbox_is_guessed_from_the_other_folders_when_the_server_does_not_say(self):
        with ImapServer({'INBOX': [self.ack], 'INBOX.Sent': [], 'INBOX.Trash': []}, delimiter='.', under='INBOX.') as server:
            self.assert_files_and_refiles(server, 'INBOX.Data brokers')

    def test_an_empty_namespace_keeps_folders_at_the_top(self):
        with ImapServer({'INBOX': [self.ack], 'INBOX/Work': []}, capabilities=('IMAP4REV1', 'MOVE', 'NAMESPACE')) as server:
            self.assert_files_and_refiles(server, 'Data brokers')

    def test_names_with_special_characters_are_quoted(self):
        for name in ('Brokers(old)', '50%off', 'Star*', 'Brace{'):
            for literal in (False, True):
                with self.subTest(name=name, literal=literal), ImapServer({'INBOX': [self.ack]}, literal_names=literal) as server:
                    self.fresh()
                    self.enable(name)
                    self.assert_files_and_refiles(server, name)

    def test_a_backslash_between_folder_levels_is_understood(self):
        with ImapServer({'INBOX': [self.ack]}, delimiter='\\') as server:
            self.assert_files_and_refiles(server, 'Data brokers')

    def test_new_folders_are_subscribed_and_a_refusal_is_ignored(self):
        with ImapServer({'INBOX': [self.ack]}) as server:
            self.run_inbox(server)
            self.assertEqual(server.subscribed, {'Data brokers', 'Data brokers/acknowledged'})
        for refusal in (NO, BAD):
            self.fresh()
            with self.subTest(refusal=refusal), ImapServer({'INBOX': [self.ack]}) as server:
                server.faults['SUBSCRIBE'] = refusal
                report = self.run_inbox(server)
                self.assertEqual((report['filed'], report['sort_notes']), (1, []))

    def test_a_folder_the_server_will_not_create_gives_one_clear_note(self):
        other = raw_mail(self.sender, 'Re: ' + self.request['ref'], ACK, '<other@x>')
        for refusal in (NO, BAD):
            self.fresh()
            with self.subTest(refusal=refusal), ImapServer({'INBOX': [self.ack, other]}) as server:
                server.faults['CREATE'] = refusal
                report = self.run_inbox(server)
                self.assertEqual(report['filed'], 0)
                self.assertEqual(len(report['sort_notes']), 1, report['sort_notes'])
                self.assertIn('would not create', report['sort_notes'][0])
                self.assertNotIn('MOVE', server.verbs())
                server.faults = {}
                self.assertEqual(self.run_inbox(server)['filed'], 2, 'the next run tries again')

    def test_a_folder_made_meanwhile_or_only_along_with_its_subfolder_is_used(self):
        with ImapServer({'INBOX': [self.ack]}) as server:
            server.hooks['CREATE'] = lambda server: server.boxes.update({'Data brokers': [], 'Data brokers/acknowledged': []})
            report = self.run_inbox(server)
            self.assertEqual((report['filed'], report['sort_notes']), (1, []))
        self.fresh()
        with ImapServer({'INBOX': [self.ack]}) as server:
            server.faults['CREATE'] = (NO, 1)
            report = self.run_inbox(server)
            self.assertEqual((report['filed'], report['sort_notes']), (1, []))

    def test_a_server_without_subfolders_is_explained(self):
        with ImapServer({'INBOX': [self.ack]}, delimiter='') as server:
            report = self.run_inbox(server)
            self.assertEqual(report['filed'], 0)
            self.assertEqual(len(report['sort_notes']), 1, report['sort_notes'])
            self.assertIn('subfolders', report['sort_notes'][0])
            self.assertEqual(server.writes(), [])


class AlreadyInPlaceTests(CloudFilingTests):
    """On Gmail and Graph a run that has nothing to move makes no call about any single message."""

    def filing_calls(self, fake):
        return [path for path in fake.calls if 'format=minimal' in path or 'parentFolderId' in path or path.endswith(('/modify', '/move'))]

    def test_a_second_run_with_nothing_to_move_checks_no_single_message(self):
        for make in (GmailFake, GraphFake):
            with self.subTest(provider=make.__name__):
                self.state.pop('read', None)
                self.state.pop('sort_seen', None)
                self.request['state'] = 'sent'
                fake = make()
                for n in range(3):
                    fake.add('m%d' % n, self.sender, self.subject, DONE, '<%d>' % n)
                self.assertEqual(self.run_inbox(fake)['filed'], 3)
                self.run_inbox(fake)
                self.assertEqual((self.filing_calls(fake), self.kinds), ([], []))

    def test_a_message_whose_request_moved_on_still_moves(self):
        for make in (GmailFake, GraphFake):
            with self.subTest(provider=make.__name__):
                self.state.pop('read', None)
                self.state.pop('sort_seen', None)
                self.request['state'] = 'sent'
                fake = make()
                fake.add('one', self.sender, self.subject, ACK, '<one>')
                fake.add('two', self.sender, self.subject, ACK, '<two>')
                self.assertEqual(self.run_inbox(fake)['filed'], 2)
                self.request['state'] = 'done'
                self.assertEqual(self.run_inbox(fake)['filed'], 2)
                for ident in ('<one>', '<two>'):
                    self.assertEqual(set(fake.fingerprints()[ident]) if make is GmailFake else {fake.fingerprints()[ident]}, {'Data brokers/done'} if make is GmailFake else {'done'})
                self.run_inbox(fake)
                self.assertEqual(self.filing_calls(fake), [])

    def test_a_gmail_message_under_two_status_labels_ends_up_under_one(self):
        fake = GmailFake()
        fake.add('one', self.sender, self.subject, ACK, '<one>')
        self.assertEqual(self.run_inbox(fake)['filed'], 1)
        fake.messages['one']['labelIds'].add(fake.label_id('Data brokers/done'))
        self.assertEqual(self.run_inbox(fake)['filed'], 1)
        self.assertEqual(fake.fingerprints()['<one>'], {'Data brokers/acknowledged'})
        self.run_inbox(fake)
        self.assertEqual(self.filing_calls(fake), [])


class OneDownloadTests(CloudFilingTests):
    """A message that cannot be downloaded only for filing is passed over; the others are still filed."""

    def downloads(self, fake, needle):
        return sum(1 for path in fake.calls if needle in path)

    def test_a_message_too_large_to_download_does_not_stop_the_others(self):
        for make, big, other in ((GmailFake, '/big?format=raw', '/ok?format=raw'), (GraphFake, '/messages/big/$value', '/messages/ok/$value')):
            with self.subTest(provider=make.__name__):
                self.state.pop('read', None)
                self.state.pop('sort_seen', None)
                self.request['state'] = 'sent'
                fake = make()
                fake.add('big', self.sender, self.subject, DONE, '<big>')
                fake.add('ok', self.sender, self.subject, DONE, '<ok>')
                self.state['read'] = ['<big>', '<ok>']  # read before sorting was on, so both are downloaded only to file them
                fake.faults[big] = mailapi.Unreadable(fake.host)
                report = self.run_inbox(fake)
                self.assertEqual((report['filed'], report['sort_notes']), (1, []))
                self.assertEqual(fake.fingerprints()['<big>'], {'INBOX'} if make is GmailFake else 'Inbox')
                self.run_inbox(fake)
                self.assertEqual(self.downloads(fake, big), 0, 'a message too large once is not tried again')
                self.assertEqual(self.downloads(fake, other), 0)

    def test_a_new_message_too_large_inside_a_status_folder_does_not_stop_filing(self):
        for make in (GmailFake, GraphFake):
            with self.subTest(provider=make.__name__):
                self.state.pop('read', None)
                self.state.pop('sort_seen', None)
                self.request['state'] = 'sent'
                fake = make()
                if make is GmailFake:
                    where = {'labels': (fake.label_id('Data brokers/acknowledged'),)}
                    big = '/big?format=raw'
                else:
                    where = {'folder': fake._make_folder('acknowledged', fake._make_folder('Data brokers', None)['id'])['id']}
                    big = '/messages/big/$value'
                fake.add('big', self.sender, self.subject, ACK, '<big>', **where)
                fake.add('new', self.sender, self.subject, DONE, '<new>')
                fake.faults[big] = mailapi.Unreadable(fake.host)
                report = self.run_inbox(fake)
                self.assertEqual((self.kinds, report['filed'], report['sort_notes']), (['done'], 1, []))

    def test_a_message_deleted_before_its_download_does_not_stop_the_others(self):
        for make, big in ((GmailFake, '/gone?format=raw'), (GraphFake, '/messages/gone/$value')):
            with self.subTest(provider=make.__name__):
                self.state.pop('read', None)
                self.state.pop('sort_seen', None)
                self.request['state'] = 'sent'
                fake = make()
                fake.add('gone', self.sender, self.subject, DONE, '<gone>')
                fake.add('ok', self.sender, self.subject, DONE, '<ok>')
                self.state['read'] = ['<gone>', '<ok>']
                fake.faults[big] = mailapi.Rejected(fake.host, 404, b'')
                report = self.run_inbox(fake)
                self.assertEqual((report['filed'], report['sort_notes']), (1, []))
                fake.faults = {}
                self.run_inbox(fake)
                self.assertEqual(self.downloads(fake, big), 1, 'it is tried again, in case it comes back')


class GoneMessageIdTests(ExactMessageTests):
    """A Message-ID whose message is gone stays known, so a later message that reuses it is never filed."""

    def test_a_reused_id_after_the_filed_message_is_gone_is_not_filed(self):
        server = self.server({'INBOX': [self.mail(ACK)]})
        self.assertEqual(self.run_inbox(server), (['received'], 1))
        server.boxes['Data brokers/acknowledged'].clear()  # the person deletes it
        self.assertEqual(self.run_inbox(server), ([], 0))
        later = self.mail(DONE)
        server._add('INBOX', later)
        self.request['state'] = 'acknowledged'
        self.assertEqual(self.run_inbox(server), ([], 0))
        self.assertEqual(server.contents('INBOX'), [later])

    def test_a_reused_id_after_an_unfiled_message_is_gone_is_not_filed(self):
        server = self.server({'INBOX': [self.mail(LINK)]})
        self.assertEqual(self.run_inbox(server), (['click_link'], 0))
        server.boxes['INBOX'].clear()
        self.assertEqual(self.run_inbox(server), ([], 0))
        later = self.mail(DONE)
        server._add('INBOX', later)
        self.assertEqual(self.run_inbox(server), ([], 0))
        self.assertEqual(server.contents('INBOX'), [later])

    def test_an_id_read_before_sorting_whose_message_is_gone_is_not_reused(self):
        server = self.server({'INBOX': []})
        self.state['read'] = ['<one@x>']
        self.assertEqual(self.run_inbox(server), ([], 0))
        later = self.mail(DONE)
        server._add('INBOX', later)
        self.assertEqual(self.run_inbox(server), ([], 0))
        self.assertEqual(server.contents('INBOX'), [later])

    def test_the_same_message_under_a_new_number_is_still_recognized(self):
        raw = self.mail(ACK)
        server = self.server({'INBOX': [raw]})
        self.assertEqual(self.run_inbox(server), (['received'], 1))
        server.boxes['Data brokers/acknowledged'].clear()
        server._add('Data brokers/acknowledged', raw)  # the server renumbered the folder
        self.request['state'] = 'done'
        self.run_inbox(server)
        self.run_inbox(server)
        self.assertEqual(server.contents('Data brokers/done'), [raw])

    def test_ids_no_longer_read_are_forgotten(self):
        server = self.server({'INBOX': [self.mail(ACK)]})
        self.run_inbox(server)
        self.assertEqual(len(self.state['sort_seen']['ids']), 1)
        server.boxes['Data brokers/acknowledged'].clear()
        self.state['read'] = []
        self.run_inbox(server)
        self.assertEqual(self.state['sort_seen']['ids'], {})

    def test_gmail_and_graph_keep_the_ids_of_messages_that_are_gone(self):
        for make in (GmailFake, GraphFake):
            with self.subTest(provider=make.__name__):
                self.state.pop('read', None)
                self.state.pop('sort_seen', None)
                self.request['state'] = 'sent'
                transport = 'gmail' if make is GmailFake else 'graph'
                mailsettings.save({'transport': transport, 'tenant': 'common', 'client_id': 'fake', 'email': 'avery@example.com',
                                   'sort': {'enabled': True, 'parent': 'Data brokers'}})
                fake = make()
                fake.add('one', self.sender, self.subject, ACK, '<one>')

                def run():
                    report = {}
                    with mock.patch.dict(os.environ, {'FDB_' + transport.upper() + '_ACCESS_TOKEN': 'tok'}), mock.patch.object(mailapi, 'request', side_effect=fake.request):
                        inbound.inbox(self.state, report=report)
                    return report['filed']
                self.assertEqual(run(), 1)
                fake.messages.clear()
                self.assertEqual(run(), 0)
                fake.add('two', self.sender, self.subject, DONE, '<one>')
                self.assertEqual(run(), 0)
                self.assertEqual(list(fake.fingerprints().values()), [{'INBOX'}] if make is GmailFake else ['Inbox'])
