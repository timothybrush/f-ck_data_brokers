"""Representative letters stay separate from broker mail."""

import os
from unittest import mock

from fuck_data_brokers import advocacy, inbound, prompts, storage

from . import test_inbox
from .support import FdbCase


class AdvocacyTests(FdbCase):
    def test_draft_then_sent_then_answered(self):
        self.person()
        storage.save(self.state)
        with mock.patch.object(prompts, 'ask', side_effect=['n', 'n', 'Senator Example', 'My details were sold.', 'n', 'n', '']):
            advocacy.do_advocate()
        state = storage.load()
        letter, = state['advocacy'].values()
        self.assertFalse(letter['sent'])
        self.assertFalse(state['requests'])
        self.assertFalse(state.get('mail'))
        self.assertIn('DROP', letter['body'])
        self.assertNotIn('avery@example.com', letter['body'])
        with mock.patch.object(prompts, 'ask', side_effect=['1', 'n', 'y', '1', 'yes', '']):
            advocacy.do_advocate()
        letter, = storage.load()['advocacy'].values()
        self.assertTrue(letter['answered'] >= letter['sent'] > 0)

    def test_inbox_without_broker_requests(self):
        self.person()
        letter = advocacy.draft(self.state['profile'], 'Senator Example', '')
        self.state['advocacy'] = {letter['ref']: letter}
        letter['sent'] = letter['created']
        server = test_inbox.InboxTests()
        raw = server.raw_mail('office@example.org', 'Re: ' + letter['subject'], 'Receipt', '<one@example.org>')
        mailbox, calls = server.imap_server({'none': {b'1': raw}})
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        report = {}
        for _ in range(2):
            self.assertEqual(inbound.inbox(self.state, 'app-password-for-test', mailbox, report=report), [])
        self.assertEqual(len(report['advocacy']), 1)
        self.assertFalse(letter['answered'])
        self.assertEqual(len(letter['matches']), 1)
        self.assertFalse(any(call[0] == 'fetch' and not call[1].startswith('(INTERNALDATE') for call in calls))

    def test_routes(self):
        for place, expected in [('uk', advocacy.UK), ('canada_other', advocacy.CANADA), ('us_other', advocacy.US), ('unknown', advocacy.OTHER)]:
            self.assertEqual(advocacy.route({'place': place}), expected)

    def test_directory_routes_and_local_questions(self):
        self.person()
        for place, region, route, wording in [
                ('us_other', 'DC', advocacy.DC, 'District residents'),
                ('us_other', 'AL', advocacy.US, 'public data broker registry'),
                ('texas', 'TX', advocacy.US, 'listed broker'),
                ('oregon', 'OR', advocacy.US, 'listed broker'),
                ('australia', 'Victoria', advocacy.AUSTRALIA, 'Australians'),
                ('quebec', 'QC', advocacy.CANADA, 'provinces')]:
            profile = dict(self.state['profile'], place=place, region=region)
            self.assertEqual(advocacy.route(profile), route)
            self.assertIn(wording, advocacy.draft(profile, 'Example', '')['body'])

    def test_mail_app_has_no_recipient_and_cannot_add_headers(self):
        from urllib.parse import parse_qs, urlsplit
        self.person()
        letter = advocacy.draft(self.state['profile'], 'Example', 'A &bcc=someone@example.org\nAnother line')
        with mock.patch.object(prompts, 'ask', side_effect=['y', 'n']), mock.patch.object(advocacy.webbrowser, 'open') as opened:
            advocacy.review(letter)
        link = urlsplit(opened.call_args.args[0])
        self.assertEqual((link.scheme, link.path), ('mailto', ''))
        self.assertEqual(parse_qs(link.query), {'subject': [letter['subject']], 'body': [letter['body'].replace('\n', '\r\n')]})
        self.assertFalse(letter['sent'])

    def test_late_confirmation_and_receipt_followed_by_answer(self):
        self.person()
        letter = advocacy.draft(self.state['profile'], 'Example', '')
        letter['sent'] = letter['created'] + 86400
        letters = {letter['ref']: letter}
        self.assertIsNone(advocacy.notice(letters, 'unrelated', 'a', letter['sent']))
        self.assertFalse(advocacy.notice(letters, letter['subject'], 'a', letter['created'] - 3600))
        self.assertTrue(advocacy.notice(letters, letter['subject'].upper(), 'b', letter['created']))
        with mock.patch.object(prompts, 'ask', side_effect=['', 'y']):
            advocacy.review(letter)
        self.assertNotIn('Possible reply', advocacy.status(letter))
        self.assertFalse(advocacy.notice(letters, letter['subject'], 'b', letter['sent']))
        self.assertTrue(advocacy.notice(letters, letter['subject'], 'c', letter['sent']))
        self.assertIn('Possible reply', advocacy.status(letter))
        with mock.patch.object(prompts, 'ask', side_effect=['c', 'y']):
            advocacy.review(letter)
            self.assertFalse(advocacy.waiting(letter))
            advocacy.review(letter)
            self.assertTrue(advocacy.waiting(letter))

    def test_preserve_concurrent_changes_and_reject_stale_edits(self):
        from fuck_data_brokers import errors
        self.person()
        profile = self.state['profile']
        storage.save(self.state)
        letter = advocacy.draft(profile, 'Example', '')
        letter['sent'] = letter['created']
        advocacy.record(profile, letter)
        before = letter.copy()
        state = storage.load()
        state['advocacy'][letter['ref']]['matches']['one'] = letter['sent']
        state['to_read'] = ['Broker reply']
        storage.save(state)
        letter['answered'] = letter['sent']
        advocacy.record(profile, letter, before)
        saved = storage.load()
        self.assertEqual(saved['to_read'], ['Broker reply'])
        self.assertIn('one', saved['advocacy'][letter['ref']]['matches'])
        with self.assertRaises(errors.Oops):
            advocacy.record(profile, letter, before)

    def test_mail_with_both_references_never_reaches_broker_workflow(self):
        request = self.sent_request()
        letter = advocacy.draft(self.state['profile'], 'Example', '')
        letter['sent'] = letter['created']
        self.state['advocacy'] = {letter['ref']: letter}
        server = test_inbox.InboxTests()
        sender = self.state['brokers'][request['broker']]['email']
        raw = server.raw_mail(sender, letter['subject'] + ' ' + request['ref'], 'Deleted', '<two@example.org>')
        mailbox, _ = server.imap_server({'none': {b'1': raw}})
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        self.assertEqual(inbound.inbox(self.state, 'app-password-for-test', mailbox), [])
        self.assertEqual(request['state'], 'sent')
        self.assertEqual(len(letter['matches']), 1)

    def test_cloud_inbox_uses_headers_and_status_shows_counts_only(self):
        from fuck_data_brokers import cloudmail, mailsettings, tracker
        self.person()
        self.assertNotIn('advocacy', tracker.status(self.state))
        for transport in ('gmail', 'graph'):
            with self.subTest(transport=transport):
                letter = advocacy.draft(self.state['profile'], 'Example', '')
                letter['sent'] = letter['created']
                self.state['advocacy'] = {letter['ref']: letter}
                download = mock.Mock()
                with mock.patch.object(mailsettings, 'load', return_value={'transport': transport}), mock.patch.object(cloudmail, 'connect') as connect:
                    connect.return_value.messages.return_value = [
                        ('office@example.org', letter['subject'], '<reply>', letter['created'], '', download, '1')]
                    inbound.inbox(self.state)
                download.assert_not_called()
                self.assertEqual(tracker.status(self.state)['advocacy'], {'possible_reply': 1})

    def test_cli_does_not_lock_records_while_user_writes(self):
        from fuck_data_brokers import cli
        self.person()
        storage.save(self.state)
        responses = iter(['n', 'n', 'Example', 'A personal detail', 'n', 'n', ''])

        def answer(prompt):
            self.assertFalse(storage.held)
            return next(responses)

        with mock.patch.object(prompts, 'ask', side_effect=answer):
            self.assertEqual(cli.main(['advocate']), 0)
        self.assertEqual(advocacy.summary(storage.load()['advocacy']), {'draft': 1})
