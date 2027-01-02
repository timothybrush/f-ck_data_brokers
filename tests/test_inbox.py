"""Reading replies from the person's own mailbox, through a stand-in IMAP server."""

import contextlib
import email
import imaplib
import io
import json
import os
import re
from pathlib import Path
from unittest import mock

from fuck_data_brokers import clock, commands, errors, inbound, person, records, replies, tracker

from .support import FdbCase


def imap_heads(box, numbers, arrived=None, blank=b''):
    """What a mail server answers to a fetch of INTERNALDATE and a few header lines for a set of messages."""
    items = [b'9 (FLAGS (\\Seen))']  # servers may slip another message's flag change in first (issue #21)
    for number in numbers.split(b','):
        head = re.split(rb'\r?\n\r?\n', box[number] or blank, maxsplit=1)[0] + b'\r\n\r\n'
        stamp = imaplib.Time2Internaldate((arrived or {}).get(number, clock.now())).encode()
        items += [(number + b' (INTERNALDATE ' + stamp + b' BODY[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID)] {' + str(len(head)).encode() + b'}', head), b')']
    return 'OK', items


class InboxTests(FdbCase):
    def raw_mail(self, sender, subject, body, ident=None, markup=False, headers=None):
        from email.message import EmailMessage
        message = EmailMessage()
        if sender is not None:
            message['From'] = sender
        if subject is not None:
            message['Subject'] = subject
        if ident is not None:
            message['Message-ID'] = ident
        for name, value in (headers or {}).items():
            message[name] = value
        message.set_content(body, subtype='html' if markup else 'plain')
        return bytes(message)

    def test_a_mail_is_read_without_its_styling(self):
        """Issue 199: the style sheet of an HTML mail was read as the broker's words. A long one filled what is read of a
        reply before its first sentence, and a rule for a whole notice found code around it."""
        def words(page):
            return inbound.message_text(email.message_from_bytes(self.raw_mail('privacy@example.com', 'Your request', page, markup=True), policy=email.policy.default))
        deleted = '<p>Your personal data has been deleted.</p>'
        for block in ('<style>.pending{color:red}</style>', '<STYLE type="text/css">\n.pending{}\n</STYLE >', '<script>var pending = "<b>1</b>"</script>',
                      '<!--[if mso]><style>.pending{}</style><![endif]-->', '<!--[if !mso]><!--><style>.pending{}</style><!--<![endif]-->', '<style>.pending{}</style>' * 3):
            self.assertEqual(words('<html><head>' + block + '</head><body>' + deleted + '</body></html>').split(), 'Your request Your personal data has been deleted.'.split(), block)
        long = '<style>' + '.pending{color:red}' * (replies.READ_LIMIT // 10) + '</style>'
        self.assertEqual(replies.classify(words(long + deleted)), 'done')
        # What a mail program shows is read: words between two comments, after a tag that closes itself or a title that names one.
        asks = '<p>Please reply with your date of birth.</p>'
        for shown in ('<!--<script>-->' + asks + '<!--</script>-->', '<!-- <style> -->' + asks, '<svg><style/></svg>' + asks + '<style>.a{}</style>', '<p title="<style>">' + asks + '</p><style>.a{}</style>',
                      '<style><!-- .a{} </style>' + asks + '<!-- x -->', '<!-->' + asks + '<!-- x -->', '<!-- note --!>' + asks + '<!-- x -->', '<style-x>' + asks + '</style-x>', '<p>1 < 2 ' + asks + '<style>.a{}</style>'):
            self.assertIn('Please reply with your date of birth.', words(shown + '<p>Your request has been completed.</p>'), shown)
            self.assertEqual(replies.classify(words(shown + '<p>Your request has been completed.</p>')), 'wants_details', shown)
        self.assertNotIn('deleted', words('<!-- <p>Your data has been deleted.</p> --><p>We received your request.</p>'))
        # A block nobody closed stays, and so does everything said after it.
        self.assertIn('has been deleted', words('<style>.a{}' + deleted))
        self.assertIn('we will style your answer', words('<p>we will style your answer &lt;style&gt;</p>'))
        notice = ('<html><head><title>(Request ID: ABCD1234EF) Your Privacy Request has been completed</title><style>.link{color:red}</style></head><body><h1>Example GmbH</h1><p>Dear Avery Exampleton,</p>'
                  '<p>Your privacy-related request (Request ID: ABCD1234EF) has been completed. To view your completed request in the privacy portal, click the following link.</p>'
                  '<a href="https://example.com/r">Open request</a><p>If you have any questions, please contact a member of the privacy team.</p><p>This email was sent from Example GmbH</p></body></html>')
        message = email.message_from_bytes(self.raw_mail('privacy@example.com', '(Request ID: ABCD1234EF) Your Privacy Request has been completed', notice, markup=True), policy=email.policy.default)
        self.assertEqual(replies.classify(inbound.message_text(message)), 'done')

    def imap_server(self, boxes, calls=None):
        """A stand-in for the IMAP mailbox: `boxes` maps `ref` -> {msg_num: raw_bytes_or_None}."""
        calls = [] if calls is None else calls
        flat = {number: raw for per_ref in boxes.values() for number, raw in per_ref.items()}
        # A message whose body never comes back still has headers: its subject names the request it is filed under.
        heads = {number: raw or ('Subject: Re: ' + ref).encode() for ref, per_ref in boxes.items() for number, raw in per_ref.items()}

        class Mailbox:
            def __init__(self, host, ssl_context=None):
                calls.append(('connect', host, ssl_context is not None))

            def __enter__(self):
                return self

            def __exit__(self, *problem):
                return False

            def login(self, user, password):
                calls.append(('login', user, password))
                if password != 'app-password-for-test':
                    raise imaplib.IMAP4.error('AUTHENTICATIONFAILED')

            def select(self, folder, readonly=False):
                calls.append(('select', folder, readonly))
                return 'OK', [b'1']

            def search(self, charset, *criteria):
                calls.append(('search',) + criteria)
                return 'OK', [b' '.join(sorted(flat))]

            def fetch(self, number, what):
                calls.append(('fetch', what))
                if what.startswith('(INTERNALDATE'):
                    return imap_heads(heads, number)
                raw = flat.get(number)
                # Servers may slip another message's flag change in first, or send no body at all (issue #21).
                return 'OK', [b'9 (FLAGS (\\Seen))', (b'x', raw), b')'] if raw else [number + b' (BODY[] NIL)']

        return Mailbox, calls

    def test_a_short_answer_to_the_original_subject_from_issue_199(self):
        self.person()
        first, second = tracker.prepare(self.state, 2)
        tracker.mark_sent(self.state, [first['ref'], second['ref']])
        for request, body, outcome in (
            (first, 'We do not have an Avery Exampleton in our database.', 'no_record'),
            (second, self.state['brokers'][second['broker']]['name'] + ' has processed your data deletion request.', 'done'),
        ):
            broker = self.state['brokers'][request['broker']]
            raw = self.raw_mail(broker['email'], 'Re: ' + request['subject'], 'Thank you for contacting us.\n\n' + body)
            result = inbound.read_message(self.state, self.state['profile'], self.state['requests'], set(), set(),
                                          request['ref'], 'domain', raw)
            self.assertEqual((result['kind'], request['state']), (outcome, outcome))

    def passed_on(self, request, body, writer='', subject='', sender='', headers=None, act=True):
        """A mail the way SimpleLogin passes it on: from its own address, with the writer's in a header."""
        named = {'X-SimpleLogin-Type': 'Forward', 'X-SimpleLogin-Original-From': writer} if writer else {'X-SimpleLogin-Type': 'Forward'}
        raw = self.raw_mail(sender or 'ab12cd34@' + inbound.SIMPLELOGIN, subject or 'Re: ' + request['subject'], body, headers=dict(named, **(headers or {})))
        return inbound.read_message(self.state, self.state['profile'], self.state['requests'], set(), set(), request['ref'], 'subject', raw, act=act)

    def test_a_reply_through_simplelogin_is_judged_by_who_wrote_it(self):
        """Issue 357: a broker's answer to an alias comes from an address of SimpleLogin's own, so it was listed as a stranger's."""
        deleted = 'Your information has been deleted.'
        request = self.sent_request()
        theirs = self.state['brokers'][request['broker']]['email']
        fresh = dict(request, log=list(request['log']))
        for writer in (theirs, 'Privacy Team <' + theirs + '>', 'Privacy, Team <' + theirs.upper() + '>', '"J\u00f6rg (Privacy)" <' + theirs + '>', '<other@example.org> via desk <' + theirs + '>'):
            request.clear()
            request.update(fresh, log=list(fresh['log']))
            self.assertEqual(self.passed_on(request, deleted, writer, act=False)['kind'], 'done', writer)
            self.assertEqual((self.passed_on(request, deleted, writer)['kind'], request['state']), ('done', 'done'), writer)
        request.clear()
        request.update(fresh, log=list(fresh['log']))
        # Everyone who was given the alias can write to it, and quote the reference of a letter that was passed on to them.
        for writer in ('someone@example.org', theirs + ' <someone@example.org>', '"Team <' + theirs + '>" <someone@example.org>', 'x@' + theirs.partition('@')[2] + '.example.org', '', 'nobody'):
            found = self.passed_on(request, deleted, writer)
            self.assertEqual((found['kind'], request['state']), ('stranger', 'sent'), writer)
            if '@' in writer:
                self.assertNotIn(inbound.SIMPLELOGIN, found['meaning'])
        # The header is SimpleLogin's word only in mail SimpleLogin passed on, where it stands once.
        for changed in ({'sender': 'someone@example.org'}, {'headers': {'X-SimpleLogin-Type': 'Reply'}}, {'sender': 'x@' + inbound.SIMPLELOGIN + '.example.org'}):
            self.assertEqual(self.passed_on(request, deleted, theirs, **changed)['kind'], 'stranger', changed)
        twice = self.raw_mail('ab12cd34@' + inbound.SIMPLELOGIN, 'Re: ' + request['subject'], deleted, headers={'X-SimpleLogin-Type': 'Forward', 'X-SimpleLogin-Original-From': 'someone@example.org'})
        twice = b'X-SimpleLogin-Original-From: ' + theirs.encode() + b'\n' + twice
        self.assertEqual(inbound.read_message(self.state, self.state['profile'], self.state['requests'], set(), set(), request['ref'], 'subject', twice)['kind'], 'stranger')
        # Mail that failed SimpleLogin's own sender check, or your provider's check of SimpleLogin, proves nothing.
        found = self.passed_on(request, deleted, theirs, subject='[Possible phishing attempt] Re: ' + request['subject'])
        self.assertEqual((found['kind'], request['state']), ('unconfirmed', 'sent'))
        self.assertIn("SimpleLogin's checks", found['meaning'])
        found = self.passed_on(request, deleted, theirs, headers={'Authentication-Results': 'mx.example.com; dkim=none; spf=fail smtp.mailfrom=example.org; dmarc=fail header.from=' + inbound.SIMPLELOGIN})
        self.assertEqual((found['kind'], request['state']), ('unconfirmed', 'sent'))
        self.assertIn("your mail provider's checks", found['meaning'])

    def test_doubts_about_who_wrote_to_an_alias_are_kept(self):
        """Found by trying to break the rule above."""
        request = self.sent_request()
        theirs, deleted = self.state['brokers'][request['broker']]['email'], 'Your information has been deleted.'
        home = theirs.partition('@')[2]
        # A mailbox can have a fixed subject for all mail: SimpleLogin's warning is then in the text only.
        warning = 'This email failed anti-phishing checks when it was received by SimpleLogin, be careful with its content.\n\n'
        self.assertEqual(self.passed_on(request, warning + deleted, theirs, subject='New mail for your alias')['kind'], 'unconfirmed')
        # SimpleLogin leaves in the lines a mail came with, below the one your provider writes about SimpleLogin.
        def checked(*lines, act=True):
            raw = self.raw_mail('ab12cd34@' + inbound.SIMPLELOGIN, 'Re: ' + request['subject'], deleted, headers={'X-SimpleLogin-Type': 'Forward', 'X-SimpleLogin-Original-From': theirs})
            raw = b''.join(b'Authentication-Results: ' + line.encode() + b'\n' for line in lines) + raw
            return inbound.read_message(self.state, self.state['profile'], self.state['requests'], set(), set(), request['ref'], 'subject', raw, act=act)['kind']
        mine = 'mx.example.com; dkim=pass header.d=simplelogin.co; spf=pass smtp.mailfrom=sl.1@' + inbound.SIMPLELOGIN + '; dmarc=pass header.from=simplelogin.co'
        several = ('dmarc.example.com; dmarc=pass header.from=simplelogin.co', 'dkim.example.com; dkim=pass header.d=simplelogin.co', 'spf.example.com; spf=softfail smtp.mailfrom=sl.1@' + inbound.SIMPLELOGIN)
        for bad in ('mx.simplelogin.co; dkim=pass header.d=example.org; spf=pass smtp.mailfrom=bounce@example.org', 'mx.simplelogin.co; spf=fail smtp.mailfrom=' + theirs, 'mx.simplelogin.co; dmarc=fail header.from=' + home):
            self.assertEqual((checked(mine, bad), checked(*several, bad), request['state']), ('unconfirmed', 'unconfirmed', 'sent'), bad)
        for good in ((mine,), several, (mine, 'mx.simplelogin.co; dkim=pass header.d=' + home), (mine, 'mx.simplelogin.co; dkim=pass header.d=example.org; dmarc=pass header.from=' + home),
                     (mine, 'mx.simplelogin.co; dkim=none; spf=none'), (*several, 'mx.simplelogin.co; spf=pass smtp.mailfrom=bounce@mail.' + home)):
            self.assertEqual(checked(*good, act=False), 'done', good)
        # Their server's delivery report says the same through an alias as it does directly.
        for body, kind in (('Your message to old.desk@example.org could not be delivered.', None), ('Delivery incomplete: ' + theirs + '. We are still trying.\n\nAction: delayed\n', 'delayed'),
                           ('Delivery has failed: ' + theirs + ' user unknown.', 'bounced')):
            for found in (self.passed_on(request, body, 'postmaster@' + home, subject='Undeliverable: ' + request['subject'], act=False),
                          inbound.read_message(self.state, self.state['profile'], self.state['requests'], set(), set(), request['ref'], 'subject', self.raw_mail('postmaster@' + home, 'Undeliverable: ' + request['subject'], body), act=False)):
                self.assertEqual(found and found['kind'], kind, body)

    def test_the_address_simplelogin_made_for_a_broker_is_known_again(self):
        """Without SimpleLogin's header, which can be switched off, and at any of its domains."""
        request = self.sent_request()
        theirs = self.state['brokers'][request['broker']]['email']
        request['relay'] = {'alias': 'alias@example.net', 'reverse': 'ab12cd34@example.net', 'to': theirs}
        self.assertEqual(self.passed_on(request, 'Your information has been deleted.', sender='ef56@example.net')['kind'], 'stranger')
        self.assertEqual(self.passed_on(request, 'Your information has been deleted.', theirs, sender='ef56@example.net', act=False)['kind'], 'done')
        self.assertEqual(self.passed_on(request, 'We received your request.', sender='ab12cd34@example.net', subject='[Possible phishing attempt] Re: ' + request['subject'])['kind'], 'unconfirmed')
        self.passed_on(request, 'Your information has been deleted.', sender='ab12cd34@example.net')
        self.assertEqual(request['state'], 'done')

    def test_a_letter_simplelogin_could_not_deliver_has_bounced(self):
        request = self.sent_request()
        ref, broker = request['ref'], self.state['brokers'][request['broker']]
        self.state['simplelogin_aliases'] = {request['broker']: {'id': 1, 'email': 'alias@example.net'}}
        notice, body = 'noreply@simplelogin.io', 'Email cannot be sent to {0} from your alias {1}\n\nThis might mean {0}\n- is not a valid address, or\n- doesn\'t exist, or\n- its mail server refuses your email.\n'
        subject = 'Email cannot be sent to {} from your alias {}'
        named = lambda to, alias, sender=notice: inbound.simplelogin_refusal(self.state, self.state['requests'], sender, subject.format(to, alias))
        self.assertEqual(named(broker['email'], 'alias@example.net'), ref)
        for other in ((broker['email'], 'other@example.net'), ('old@example.org', 'alias@example.net'), (broker['email'], 'alias@example.net', 'noreply@example.org')):
            self.assertEqual(named(*other), '', other)
            if len(other) == 2:  # it reaches the reader only when something else in it names the request
                raw = self.raw_mail(notice, subject.format(*other), body.format(*other))
                inbound.read_message(self.state, self.state['profile'], self.state['requests'], set(), set(), ref, 'bounce', raw)
                self.assertEqual(request['state'], 'sent', other)
        records.queue(self.state, self.state['profile'], broker, ref, 'reminder', 'Reminder', 'Please answer.')
        raw = self.raw_mail(notice, subject.format(broker['email'], 'alias@example.net'), body.format(broker['email'], 'alias@example.net'))
        forged = b'Authentication-Results: mx.example.com; spf=fail smtp.mailfrom=example.org; dmarc=fail header.from=simplelogin.io\n' + raw
        self.assertEqual(inbound.read_message(self.state, self.state['profile'], self.state['requests'], set(), set(), ref, 'bounce', forged)['kind'], 'unconfirmed')
        self.assertEqual((request['state'], len(self.state['mail'])), ('sent', 1))
        result = inbound.read_message(self.state, self.state['profile'], self.state['requests'], set(), set(), ref, 'bounce', raw)
        self.assertEqual((result['kind'], request['state'], request['via'], request['bounced_to'], self.state['mail']), ('bounced', 'form', 'form', broker['email'], []))
        # A fixed alias is known from the letter itself. One address asked twice names neither request.
        request.update(state='sent', relay={'alias': 'fixed@example.net', 'reverse': 'ab12cd34@example.net', 'to': broker['email']})
        self.state['simplelogin_aliases'] = {}
        self.assertEqual(named(broker['email'].upper(), 'fixed@example.net'), ref)
        self.state['requests']['req-00000000'] = dict(request, ref='req-00000000')
        self.assertEqual(named(broker['email'], 'fixed@example.net'), '')
        request['state'] = 'done'
        self.assertEqual(named(broker['email'], 'fixed@example.net'), 'req-00000000')

    def test_identity_form_needs_a_matching_sender_and_request(self):
        request = self.sent_request()
        ref = request['ref']
        sender = self.state['brokers'][request['broker']]['email']
        subject = 'Re: ' + request['subject']
        body = ('You can verify your identity by filling out the form located at https://broker1.example.com/removal/. '
                'We will respond pursuant to applicable law.')

        def read(address, title):
            raw = self.raw_mail(address, title, body, headers={'Auto-Submitted': 'auto-generated'})
            return inbound.read_message(self.state, self.state['profile'], self.state['requests'], set(), set(), ref, 'domain', raw)

        self.assertEqual(read('privacy@unrelated.example.com', subject)['kind'], 'stranger')
        self.assertEqual(read(sender, 'Verify your identity')['kind'], 'unconfirmed')
        self.assertEqual(request['state'], 'sent')
        result = read(sender, subject)
        self.assertEqual((result['kind'], request['state'], result['answer']), ('use_form', 'form', None))
        self.assertEqual(request['form_url'], 'https://broker1.example.com/removal/')
        self.assertIn('noid ' + ref, result['meaning'])
        self.assertFalse(self.state['mail'])

    def test_replies_a_mail_rule_filed_in_another_folder_are_read_and_a_missing_folder_is_named(self):
        request = self.sent_request('california')
        broker = self.state['brokers'][request['broker']]
        filed = {b'1': self.raw_mail('Privacy Team <noreply@' + broker['email'].split('@')[1] + '>', 'Re: ' + request['subject'],
                                     'Your information has been deleted.', '<filed@example.com>')}
        # Keyed by the wire form of each name, in modified UTF-7 and quoted when the name holds a space.
        folders, selected = {'INBOX': {}, 'Brokers': {}, 'Donn&AOk-es': filed, '"Broker Replies"': {}}, []

        class Mailbox:
            def __init__(self, host, ssl_context=None):
                self.open = None

            def __enter__(self):
                return self

            def __exit__(self, *problem):
                return False

            def login(self, user, password):
                pass

            def select(self, folder, readonly=False):
                folder.encode('ascii')  # imaplib sends the name as ASCII, as a real server connection does
                selected.append((folder, readonly))
                self.open = folders.get(folder)
                return ('OK', [b'1']) if self.open is not None else ('NO', [b'Mailbox does not exist'])

            def search(self, charset, *criteria):
                return 'OK', [b' '.join(sorted(self.open))]

            def fetch(self, number, what):
                if what.startswith('(INTERNALDATE'):
                    return imap_heads(self.open, number)
                return 'OK', [(b'x', self.open[number]), b')']

        with mock.patch.dict(os.environ, {'FDB_IMAP_HOST': 'imap.example.com'}):
            os.environ.pop('FDB_IMAP_FOLDERS', None)
            self.assertEqual(inbound.inbox(self.state, 'app-password-for-test', Mailbox), [], 'unset, only INBOX is read')
            self.assertEqual(selected, [('INBOX', True)])
            os.environ['FDB_IMAP_FOLDERS'] = 'INBOX, Brokers ,Missing,Données,Broker Replies'
            missing = []
            self.assertEqual([item['kind'] for item in inbound.inbox(self.state, 'app-password-for-test', Mailbox, missing=missing)], ['done'])
            self.assertEqual(request['state'], 'done')
            self.assertEqual(selected[1:], [('INBOX', True), ('Brokers', True), ('Missing', True), ('Donn&AOk-es', True), ('"Broker Replies"', True)])
            self.assertEqual(missing, ['Missing'], 'a folder the server does not have is named, and the rest are still read')
            self.assertEqual(inbound.inbox(self.state, 'app-password-for-test', Mailbox), [], 'a filed reply is read once')

    def test_your_copy_of_a_letter_sent_from_a_per_broker_address_is_never_read_as_their_reply(self):
        request = self.sent_request('california')
        broker = self.state['brokers'][request['broker']]
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Sampleville', 'CA', 'USA', 'california', alias_domain='optout.example.net')
        alias = person.for_broker(self.state['profile'], broker)['email']
        # Your Bcc copy, filed by a rule in a folder FDB_IMAP_FOLDERS names, quotes the letter: read as theirs it would answer it.
        copy = {b'1': self.raw_mail(alias, request['subject'], request['body'], '<copy@optout.example.net>')}
        folders = {'INBOX': {}, 'Requests': copy}

        class Mailbox:
            def __init__(self, host, ssl_context=None):
                self.open = None

            def __enter__(self):
                return self

            def __exit__(self, *problem):
                return False

            def login(self, user, password):
                pass

            def select(self, folder, readonly=False):
                self.open = folders.get(folder)
                return 'OK', [b'1']

            def search(self, charset, *criteria):
                return 'OK', [b' '.join(sorted(self.open))]

            def fetch(self, number, what):
                if what.startswith('(INTERNALDATE'):
                    return imap_heads(self.open, number)
                return 'OK', [(b'x', self.open[number]), b')']

        with mock.patch.dict(os.environ, {'FDB_IMAP_HOST': 'imap.example.com', 'FDB_IMAP_FOLDERS': 'INBOX,Requests'}):
            self.assertEqual(inbound.inbox(self.state, 'app-password-for-test', Mailbox), [])
        self.assertEqual(request['state'], 'sent')

    def test_a_folder_name_goes_out_as_imap_takes_it(self):
        for name, wire in (('INBOX', 'INBOX'), ('Données', 'Donn&AOk-es'), ('A&B', 'A&-B'), ('Broker Replies', '"Broker Replies"'),
                           ('~peter/mail/日本語/台北', '~peter/mail/&ZeVnLIqe-/&U,BTFw-')):  # the last is RFC 3501's own example
            self.assertEqual(inbound.imap_folder(name), wire, name)

    def test_the_inbox_command_names_a_folder_it_could_not_find(self):
        self.sent_request('california')

        def found_nothing(state, password=None, connect=None, missing=None, interactive=False, report=None):
            missing.append('Brokres')
            return []

        out = io.StringIO()
        with mock.patch.object(inbound, 'inbox', found_nothing), mock.patch.dict(os.environ, {'FDB_SMTP_PASS': 'app-password-for-test', 'FDB_IMAP_HOST': 'imap.example.com'}), \
                contextlib.redirect_stdout(out):
            commands.do_inbox(self.state)
        self.assertIn('No new replies.', out.getvalue())
        self.assertIn(inbound.MISSING_FOLDERS + 'Brokres', out.getvalue())

    def test_a_privacy_platform_counts_only_when_it_quotes_the_reference(self):
        request = self.sent_request('california')
        ref = request['ref']
        box = {b'1': self.raw_mail('Privacy Team at broker.example <noreply@platform.example>', 'Confirmation: Your request has been completed',
                                   'Request ' + ref + ': your request has been completed and your data deleted.', '<p-1@example.com>'),
               b'2': self.raw_mail('noreply@platform.example', 'Confirmation: Your request has been completed', 'Your data has been deleted.', '<p-2@example.com>')}
        Mailbox, calls = self.imap_server({ref: box})
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        with mock.patch.object(inbound, 'PLATFORMS', ('platform.example',)):
            found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([item['kind'] for item in found], ['done'], 'the notice without the reference is not about this request')
        self.assertEqual(request['state'], 'done')

    def test_a_platform_notice_that_names_the_broker_but_not_the_request_is_listed_and_changes_nothing(self):
        # OneTrust and Forgetmenaut write "On behalf of X" / "A message from X" and quote no reference.
        request = self.sent_request('california')
        name = self.state['brokers'][request['broker']]['name']
        box = {b'1': self.raw_mail('"On behalf of ' + name + '" <noreply@m.platform.example>', 'Your privacy request',
                                   'A message from ' + name + ': we have no record of you.', '<n-1@example.com>')}
        Mailbox, _ = self.imap_server({'none': box})
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        with mock.patch.object(inbound, 'PLATFORMS', ('platform.example',)):
            found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
            self.assertEqual([(item['ref'], item['kind']) for item in found], [(request['ref'], 'unconfirmed')])
            self.assertEqual(request['state'], 'sent')
            self.assertEqual(inbound.named_request(self.state, {request['ref']: request}, 'A message from Someone Else Entirely'), '')
        # Issue 298: a platform wrote "Digitalvikingmedia" for Digital Viking Media. The name as one word names the broker;
        # the words of a notice are never joined to make a name, so "has been verified" names nobody.
        self.state['brokers'].update({'more-a': {'name': 'Sample Viking Media, Inc.', 'email': 'privacy@viking.example.com'}, 'more-b': {'name': 'BeenVerified', 'email': 'privacy@verified.example.com'},
                                      'more-c': {'name': 'Ab Cd', 'email': 'privacy@abcd.example.com'}, 'more-d': {'name': 'sampl.es', 'email': 'privacy@sampl.example.com'}})
        sent = {'req-0000000' + key[-1]: {'broker': key, 'state': 'sent'} for key in ('more-a', 'more-b', 'more-c', 'more-d')}
        for text, ref in (('A message from Samplevikingmedia\nRequest Resolved', 'req-0000000a'), ('On behalf of Sample Viking Media', 'req-0000000a'), ('On behalf of SAMPLEVIKINGMEDIA, Inc.', 'req-0000000a'),
                          ('Your request has been verified.', ''), ('A message from BeenVerified', 'req-0000000b'), ('Samplevikingmediagroup wrote', ''), ('Sample Vikingmedia wrote', ''),
                          ('A message from Abcd', ''), ('Samplevikingmedia and Beenverified', ''), ('We hold no samples of your data.', ''), ('A message from sampl.es', 'req-0000000d')):
            self.assertEqual(inbound.named_request(self.state, sent, text), ref, text)

    def test_the_junk_folder_is_read_unless_folders_are_named(self):
        request = self.sent_request('california')
        reply = self.raw_mail(self.state['brokers'][request['broker']]['email'], 'Re: ' + request['ref'], 'We have deleted your data.', '<j-1@example.com>')
        folders, selected = {'INBOX': {}, '"[Gmail]/Spam"': {b'1': reply}}, []

        class Mailbox:
            def __init__(self, host, ssl_context=None):
                self.open = None

            def __enter__(self):
                return self

            def __exit__(self, *problem):
                return False

            def login(self, user, password):
                pass

            def list(self):
                return 'OK', [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren \\Junk) "/" "[Gmail]/Spam"']

            def select(self, folder, readonly=False):
                selected.append(folder)
                self.open = folders.get(folder)
                return ('OK', [b'1']) if self.open is not None else ('NO', [b''])

            def search(self, charset, *criteria):
                return 'OK', [b' '.join(sorted(self.open))]

            def fetch(self, number, what):
                if what.startswith('(INTERNALDATE'):
                    return imap_heads(self.open, number)
                return 'OK', [(b'x', self.open[number]), b')']

        with mock.patch.dict(os.environ, {'FDB_IMAP_HOST': 'imap.example.com'}):
            os.environ.pop('FDB_IMAP_FOLDERS', None)
            self.assertEqual([item['kind'] for item in inbound.inbox(self.state, 'app-password-for-test', Mailbox)], ['done'])
            self.assertEqual(selected, ['INBOX', '"[Gmail]/Spam"'])
            os.environ['FDB_IMAP_FOLDERS'] = 'INBOX'
            inbound.inbox(self.state, 'app-password-for-test', Mailbox)
            self.assertEqual(selected[2:], ['INBOX'], 'named folders are read as named')
            # A junk folder the server lists and then will not open is passed over: nobody typed its name, so it is
            # not reported as a mistake in FDB_IMAP_FOLDERS.
            os.environ.pop('FDB_IMAP_FOLDERS', None)
            del folders['"[Gmail]/Spam"']
            missing = []
            self.assertEqual(inbound.inbox(self.state, 'app-password-for-test', Mailbox, missing=missing), [])
            self.assertEqual((selected[3:], missing), (['INBOX', '"[Gmail]/Spam"'], []))
            os.environ['FDB_IMAP_FOLDERS'] = 'INBOX,Typo'
            inbound.inbox(self.state, 'app-password-for-test', Mailbox, missing=missing)
            self.assertEqual(missing, ['Typo'], 'a name the person typed still is')

    def test_a_broker_whose_own_address_is_on_a_platform_still_shows_mail_without_the_reference(self):
        # FamilyTreeNow's address is on its own Zendesk subdomain: its domain is matched first, as before platforms were read.
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Sampleville', 'CA', 'USA', 'california')
        self.state['brokers']['b-1'] = {'name': 'Desk Broker', 'email': 'privacy@desk.platform.example', 'website': ''}
        req = tracker.prepare(self.state, 1)[0]
        tracker.mark_sent(self.state, [req['ref']])
        reply = self.raw_mail('privacy@desk.platform.example', 'Your privacy request', 'We have deleted your data.', '<desk-1@example.com>')
        Mailbox, _ = self.imap_server({req['ref']: {b'1': reply}})
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        with mock.patch.object(inbound, 'PLATFORMS', ('platform.example',)):
            found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([(item['ref'], item['kind']) for item in found], [(req['ref'], 'unconfirmed')])
        self.assertEqual(req['state'], 'sent')

    def test_replies_are_read_from_the_persons_own_mailbox_without_changing_it(self):
        request = self.sent_request('california')
        ref, broker = request['ref'], self.state['brokers'][request['broker']]
        draft = tracker.prepare(self.state, 1)[0]
        domain = broker['email'].split('@')[1]
        box = {b'1': self.raw_mail('Privacy Team <noreply@' + domain + '>', 'Re: ' + request['subject'], '<p>Your information <b>has&nbsp;been deleted</b>. We&#39;re done.</p>', '<one@example.com>', True),
               b'2': self.raw_mail('helper@somewhere-else.example', 'Re: ' + request['subject'], 'Please send a copy of your passport.', '<two@example.com>'),
               b'3': self.raw_mail(self.state['profile']['email'], request['subject'], 'my own letter', '<three@example.com>'),
               b'4': None}  # a match whose body never comes back
        Mailbox, calls = self.imap_server({ref: box})

        with self.assertRaises(errors.Oops, msg='a provider it does not know is said so, not guessed'):
            inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual(calls, [])
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        with self.assertRaises(errors.Oops):
            inbound.inbox(self.state, 'wrong', Mailbox)
        found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([item['kind'] for item in found], ['done', 'stranger'])
        self.assertEqual(request['state'], 'done', 'the reply from the broker\'s own domain was acted on; the stranger\'s was not')
        self.assertIn('somewhere-else.example', found[1]['meaning'])
        # It only looks: the folder is opened read-only, messages are peeked at, and only its own references are searched for.
        self.assertIn(('select', 'INBOX', True), calls)
        self.assertEqual({call[1] for call in calls if call[0] == 'fetch'}, {'(INTERNALDATE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID IN-REPLY-TO REFERENCES)])', '(BODY.PEEK[])'})
        since = inbound.imap_day(request['sent_at'])
        self.assertEqual([call[1:] for call in calls if call[0] == 'search'], [('SINCE', since)], 'one search a look, for mail since the first letter; the matching is done here')
        self.assertNotIn(b'my own letter', b''.join(str(call).encode() for call in calls))
        self.assertEqual(sum(1 for call in calls if call == ('fetch', '(BODY.PEEK[])')), 3, 'only the matches are downloaded, and not your own letter')
        self.assertTrue(all(call[2] for call in calls if call[0] == 'connect'))
        self.assertNotIn(draft['ref'], str(calls))
        # A second look reads nothing twice.
        self.assertEqual(inbound.inbox(self.state, 'app-password-for-test', Mailbox), [])
        self.assertNotIn('app-password-for-test', json.dumps(self.state))

    def test_a_bounce_and_a_reply_that_drops_the_reference_are_still_read(self):
        from email.message import EmailMessage
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Sampleville', 'CA', 'USA', 'california')  # only the brokers below
        for n in (1, 2, 3):
            self.state['brokers']['b-' + str(n)] = {'name': 'Broker ' + str(n), 'email': 'privacy@broker' + str(n) + '.example.com', 'website': 'https://broker' + str(n) + '.example.com'}
        self.state['brokers']['b-4'] = {'name': 'Broker 1 Again', 'email': 'other@broker1.example.com', 'website': 'https://broker1.example.com'}  # once privacy@broker4, corrected
        self.state['brokers']['b-5'] = {'name': 'Free Mail Broker', 'email': 'brokerfive@freemail.example.com', 'website': ''}
        made = {r['broker']: r for r in tracker.prepare(self.state, 10)}
        tracker.mark_sent(self.state, [r['ref'] for r in made.values()])
        dead, quiet = made['b-2'], made['b-3']
        self.state['brokers']['b-2']['website'] = ''  # no form to fall back on, so the bounce closes the request

        bounce = EmailMessage()
        bounce['From'], bounce['Subject'], bounce['Message-ID'] = 'Mail Delivery Subsystem <mailer-daemon@mail.example.com>', 'Delivery Status Notification (Failure)', '<bounce@example.com>'
        bounce.set_content("Address not found. Your message wasn't delivered to privacy@broker2.example.com because the address couldn't be found.")
        bounce.add_attachment('From: x\nSubject: ' + dead['subject'] + '\n', subtype='rfc822-headers')
        reply = EmailMessage()
        reply['From'], reply['Subject'], reply['Message-ID'] = 'privacy@broker3.example.com', 'Identity Verification Required', '<reply@example.com>'
        reply.set_content("Please respond to this email with a copy of your driver's license or passport.\n\n> Subject: " + quiet['subject'])
        # Mail from the broker's domain that does not name the request may be about something else entirely.
        receipt = EmailMessage()
        receipt['From'], receipt['Subject'], receipt['Message-ID'] = 'orders@broker3.example.com', 'Your order', '<receipt@example.com>'
        receipt.set_content('Your payment has been processed. Thank you for shopping with us.')
        # A server still trying says so in its delivery report; it has not given up.
        delay = ('From: Mail Delivery Subsystem <mailer-daemon@mail.example.com>\nSubject: Delivery Status Notification (Delay)\nMessage-ID: <delay@example.com>\n'
                 'MIME-Version: 1.0\nContent-Type: multipart/report; report-type=delivery-status; boundary="b"\n\n'
                 '--b\nContent-Type: text/plain\n\nDelivery incomplete. There was a temporary problem delivering your message to privacy@broker3.example.com. Gmail will retry for 46 more hours.\n'
                 '--b\nContent-Type: message/delivery-status\n\nReporting-MTA: dns; mail.example.com\n\nFinal-Recipient: rfc822; privacy@broker3.example.com\nAction: delayed\nStatus: 4.4.1\n'
                 '--b\nContent-Type: text/rfc822-headers\n\nTo: privacy@broker3.example.com\nSubject: ' + quiet['subject'] + '\n--b--\n').encode()
        # Outlook's bounce carries the letter's subject, so the reference search finds it; it still must name the address in use now.
        outlook = EmailMessage()
        outlook['From'], outlook['Subject'], outlook['Message-ID'] = 'postmaster@outlook.example.com', 'Undeliverable: ' + made['b-4']['subject'], '<outlook@example.com>'
        outlook.set_content("Your message to privacy@broker4.example.com couldn't be delivered.")
        # A bounce from before the letter was sent again to a corrected address names the old address. It is not a bounce of this letter.
        old = EmailMessage()
        old['From'], old['Subject'], old['Message-ID'] = 'Mail Delivery Subsystem <mailer-daemon@mail.example.com>', 'Delivery Status Notification (Failure)', '<old-bounce@example.com>'
        old.set_content("Address not found. Your message wasn't delivered to privacy@broker4.example.com because the domain couldn't be found.")
        old.add_attachment('From: x\nTo: privacy@broker4.example.com\nSubject: ' + made['b-4']['subject'] + '\n', subtype='rfc822-headers')
        # Mail from a domain two open requests share, from a free mail domain, or from before the letter, names nobody.
        shared_domain, free, early = EmailMessage(), EmailMessage(), EmailMessage()
        for message, sender, ident in ((shared_domain, 'news@broker1.example.com', '<shared@example.com>'), (free, 'brokerfive@freemail.example.com', '<free@example.com>'),
                                       (early, 'privacy@broker3.example.com', '<early@example.com>')):
            message['From'], message['Subject'], message['Message-ID'] = sender, 'Your data has been deleted', ident
            message.set_content('Your data has been deleted.')
        box = {b'5': bytes(outlook), b'6': bytes(old), b'7': bytes(bounce), b'8': bytes(reply), b'9': bytes(receipt), b'10': delay,
               b'11': bytes(shared_domain), b'12': bytes(free), b'13': bytes(early)}
        arrived = {b'13': dead['sent_at'] - 3 * clock.DAY}  # a server's search by day can still return it
        searched, fetched = [], []

        class Mailbox:
            def __init__(self, host, ssl_context=None):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *problem):
                return False

            def login(self, user, password):
                pass

            def select(self, folder, readonly=False):
                assert readonly
                return 'OK', [b'1']

            def search(self, charset, *criteria):
                searched.append(criteria)
                return 'OK', [b' '.join(sorted(box, key=int)) if criteria == ('SINCE', inbound.imap_day(dead['sent_at'])) else b'']

            def fetch(self, number, what):
                fetched.append(number)
                return imap_heads(box, number, arrived) if what.startswith('(INTERNALDATE') else ('OK', [(b'x', box[number]), b')'])

        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        self.addCleanup(os.environ.pop, 'FDB_IMAP_HOST', None)
        shared = mock.patch.object(inbound, 'SHARED_MAIL', inbound.SHARED_MAIL | {'freemail.example.com'})
        shared.start()
        self.addCleanup(shared.stop)
        found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([(item['ref'], item['kind']) for item in found], [(dead['ref'], 'bounced'), (quiet['ref'], 'wants_id'), (quiet['ref'], 'unconfirmed'), (quiet['ref'], 'delayed')])
        self.assertEqual(dead['state'], 'bounced', 'the bounce is matched by the copy of the letter it carries')
        self.assertIn('I do not agree to send one', found[1]['answer']['body'], 'the reply that names the request only in its quote is answered like any other')
        self.assertEqual((found[2]['reads_as'], found[2]['answer']), ('done', None))
        self.assertNotIn(quiet['state'], ('done', 'bounced'), 'neither the delay nor the receipt closed the request')
        self.assertFalse({b'11', b'12', b'13'} & set(fetched[1:]), 'a shared domain, a free mail domain and mail from before the letter are not downloaded')
        self.assertEqual(len(searched), 1)
        before = len(fetched)
        self.assertEqual(inbound.inbox(self.state, 'app-password-for-test', Mailbox), [], 'nothing is read twice')
        self.assertEqual(len(fetched) - before, 1, 'nor downloaded twice, not even a bounce of an old address: only the header list is asked for again')
        self.assertNotIn(made['b-4']['state'], ('bounced', 'form'), 'the old bounce left the corrected letter alone')
        self.assertEqual(inbound.imap_day(clock.DAY), '01-Jan-1970', 'a server dates mail in its own timezone, so the search starts a day early')

    def two_letters(self):
        """Two letters out, each with the ID it went out with on record."""
        self.person('california')
        made = tracker.prepare(self.state, 2)
        tracker.mark_sent(self.state, [request['ref'] for request in made])
        for request, ident in zip(made, ('<letter-one@example.org>', '<letter-two@example.org>')):
            request['sent_ids'] = [ident]
        return made

    def look(self, box):
        Mailbox, _ = self.imap_server({'all': box})
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        return [(item['ref'], item['kind']) for item in inbound.inbox(self.state, 'app-password-for-test', Mailbox)]

    def test_a_reply_from_the_broker_that_answers_the_letters_id_is_read(self):
        # Neither reply quotes the reference: a help desk that writes its own subject still answers the letter's ID.
        first, second = self.two_letters()
        homes = [self.state['brokers'][request['broker']]['email'].split('@')[1] for request in (first, second)]
        box = {
            b'1': self.raw_mail('Helpdesk <canned@' + homes[0] + '>', 'Your privacy request', 'Your information has been deleted.', '<reply-one@example.com>',
                                headers={'In-Reply-To': first['sent_ids'][0]}),
            b'2': self.raw_mail('noreply@' + homes[1], 'Ticket 4411', 'Your information has been deleted.', '<reply-two@example.com>',
                                headers={'References': '<older@elsewhere.example.net> ' + second['sent_ids'][0]}),
            b'3': self.raw_mail('helper@stranger.example.net', 'Your privacy request', 'Your information has been deleted.', '<other-thread@example.com>',
                                headers={'In-Reply-To': '<not-our-letter@example.net>'}),
        }
        self.assertEqual(self.look(box), [(first['ref'], 'done'), (second['ref'], 'done')], 'mail that answers some other letter is not looked at')
        self.assertEqual((first['state'], second['state']), ('done', 'done'))

    def vouched(self, sender, result='pass', domain=''):
        """The line a provider writes on top of a mail it took in."""
        home = domain or sender.split('@')[1].rstrip('>')
        return {'Authentication-Results': 'mx.example.net; dkim=pass header.d=' + home + '; dmarc=' + result + ' (p=REJECT) header.from=' + home}

    def test_a_number_the_same_address_gave_the_request_names_it_later(self):
        # Issue 298, one company's three replies: a receipt with a number, a check that brings a second number, and an
        # answer that quotes only the second.
        first, second = self.two_letters()
        home = self.state['brokers'][first['broker']]['email'].split('@')[1]
        sender = 'no-reply@' + home
        kept = "We've confirmed your deletion request (Ref PRV-4H8ZC1WYNE)"
        answer = ('Thank you for confirming your request to delete your personal information. We have already stopped selling or sharing the personal information in our '
                  'records that matches the details you provided. We will complete your request by February 9, 2027 and email you when it is done. Your reference number is PRV-4H8ZC1WYNE.')
        receipt = self.raw_mail('Privacy <' + sender + '>', 'Re: ' + first['subject'] + ' (Ref PRV-7QK2M9XTBD)', 'We received your request.', '<r1@example.com>', headers=self.vouched(sender))
        self.assertEqual(self.look({b'1': receipt}), [(first['ref'], 'received')])
        self.assertEqual(first['numbers'], [{'number': 'PRV-7QK2M9XTBD', 'from': sender}])
        check = self.raw_mail('Privacy <' + sender + '>', 'Please confirm your deletion request (Ref PRV-4H8ZC1WYNE)', 'Please confirm by clicking the link below within 7 days.', '<r2@example.com>', headers=self.vouched(sender))
        self.assertEqual(self.look({b'1': check}), [(first['ref'], 'unconfirmed')], 'a number nobody accepted is shown to the person')
        self.assertEqual(len(first['numbers']), 1)
        saved = Path(self.folder.name) / 'check.eml'
        saved.write_bytes(check)
        with contextlib.redirect_stdout(io.StringIO()):
            commands.do_reply(self.state, first['ref'], str(saved))  # the person says it answers this request
        self.assertEqual([item['number'] for item in first['numbers']], ['PRV-7QK2M9XTBD', 'PRV-4H8ZC1WYNE'])
        self.assertEqual(first['their_ref'], 'PRV-7QK2M9XTBD', 'the first one stays the one shown')
        self.assertEqual(self.look({b'1': self.raw_mail('Privacy <' + sender + '>', kept, answer, '<r3@example.com>', headers=self.vouched(sender))}), [(first['ref'], 'suppressed')])
        self.assertEqual((first['state'], second['state']), ('suppressed', 'sent'))
        self.assertFalse(tracker.opt_out_settles(first), 'they stopped selling it; the deletion is still open')

    def test_a_number_from_anyone_else_or_without_your_providers_word_changes_nothing(self):
        first, second = self.two_letters()
        home = self.state['brokers'][first['broker']]['email'].split('@')[1]
        sender, number = 'no-reply@' + home, 'PRV-7QK2M9XTBD'
        first['numbers'] = [{'number': number, 'from': sender}]
        subject, gone = 'Your request (Ref ' + number + ')', 'Your information has been deleted.'
        plain = {'their provider says nothing': {}, 'DMARC failed': self.vouched(sender, 'fail'), 'no DMARC record': self.vouched(sender, 'none'), 'a guess': self.vouched(sender, 'bestguesspass'),
                 'a pass the sender wrote into its own envelope address': {'Authentication-Results': 'mx.example.net; spf=pass smtp.mailfrom="x; dmarc=pass header.from=' + home + ' y"@elsewhere.example'},
                 'the same, around the real result': {'Authentication-Results': 'mx.example.net; spf=pass smtp.mailfrom=x; dmarc=pass header.from=' + home + ' y@elsewhere.example; dmarc=none header.from=' + home},
                 'a pass for another domain': self.vouched(sender, 'pass', 'elsewhere.example'), 'a pass for a longer name': self.vouched(sender, 'pass', 'x' + home)}
        for n, (why, headers) in enumerate(plain.items()):
            self.assertEqual(self.look({b'1': self.raw_mail(sender, subject, gone, '<no%d@example.com>' % n, headers=headers)}), [(first['ref'], 'unconfirmed')], why)
        forged = self.raw_mail(sender, subject, gone, '<below@example.com>', headers=self.vouched(sender))
        top = b'Authentication-Results: ' + self.vouched(sender, 'none')['Authentication-Results'].encode() + b'\n'
        self.assertEqual(self.look({b'1': top + forged}), [(first['ref'], 'unconfirmed')], 'only the top line is your provider\'s')
        two = self.raw_mail(sender, subject, gone, '<twice@example.com>', headers=self.vouched(sender))
        self.assertEqual(self.look({b'1': two.replace(b'Subject:', b'From: someone@elsewhere.example\nSubject:', 1)}), [(first['ref'], 'unconfirmed')], 'two senders are none')
        for n, (address, title) in enumerate((('privacy@' + home, subject), (sender, 'Your request'), (sender, 'Ref ' + number + '7'), (sender, 'Ref X-' + number), (sender, 'Ref ' + number.lower()))):
            self.assertEqual(self.look({b'1': self.raw_mail(address, title, gone + ' ' + number, '<other%d@example.com>' % n, headers=self.vouched(address))}), [(first['ref'], 'unconfirmed')], (address, title))
        self.assertEqual(self.look({b'1': self.raw_mail('no-reply@stranger.example.net', subject, gone, '<st@example.com>', headers=self.vouched('no-reply@stranger.example.net'))}), [])
        twice = self.raw_mail(sender + ', other@elsewhere.example', subject, gone, '<both@example.com>', headers=self.vouched(sender))
        self.assertEqual(inbound.vouched_sender(email.message_from_bytes(twice)), '', 'two addresses in one From are no sender')
        self.assertNotIn('done', [kind for _, kind in self.look({b'1': twice})])
        for n, line in enumerate(('mx.example.net; dmarc=none (x; dmarc=pass header.from=' + home + ')', 'mx.example.net; spf=pass (x (y) dmarc=pass header.from=' + home + ' )', 'mx.example.net; spf=pass smtp.mailfrom="' + '\\"' * 60000,
                                  'mx.example.net; spf=pass smtp.mailfrom=x; dmarc=pass header.from=' + home + ' y@elsewhere.example',
                                  'mx.example.net; spf=pass smtp.mailfrom="x; dmarc=pass header.from=' + home, 'mx.example.net; spf=pass (x (y) ; dmarc=pass header.from=' + home + '; z)',
                                  'mx.example.net; dmarc=pass header.from=' + home + '; dmarc=none header.from=' + home,
                                  'mx.example.net; arc=pass (i=1 dmarc=pass fromdomain=' + home + '); dmarc=none header.from=' + home, 'mx.example.net; arc=pass (i=1 dmarc=pass fromdomain=' + home + ')', 'mx.example.net; x-note=' + 'a' * 5000 + '; dmarc=pass header.from=' + home)):
            message = email.message_from_bytes(self.raw_mail(sender, subject, gone, '<c%d@example.com>' % n))
            message['Authentication-Results'] = line
            self.assertEqual(inbound.vouched_sender(message), '', line[:90])
        for line in ('mx.example.net; dkim=pass header.i=@' + home + '; spf=pass (example.net: domain of x designates 192.0.2.1 as permitted sender) smtp.mailfrom="a b"@' + home + '; dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from=' + home,
                     'mx.example.net; spf=pass smtp.mailfrom=' + home + '; dmarc=pass action=none header.from=' + home + ';compauth=pass reason=100', 'mx.example.net; dmarc=pass(p=REJECT) header.from=' + home + ';',
                     'mx.example.net; dkim=pass header.i=@' + home + '; arc=pass (i=1 spf=pass spfdomain=' + home + ' dkim=pass dkdomain=' + home + ' dmarc=pass fromdomain=' + home + '); dmarc=pass (p=REJECT) header.from=' + home):
            message = email.message_from_bytes(self.raw_mail(sender, subject, gone, '<real@example.com>'))
            message['Authentication-Results'] = line
            self.assertEqual(inbound.vouched_sender(message), sender, line)
        for n, title in enumerate(('Newsletter settings, customer ID ' + number, 'Ticket ' + number + '.2', 'Closing ' + number, 'Your account [' + number + ']', 'Customer #' + number + ': address changed',
                                    'Your order (' + number + ')', 'Newsletter, Customer-ID: ' + number, 'Your invoice, ref ' + number, 'Kundennummer, Ref ' + number)):
            self.assertEqual(self.look({b'1': self.raw_mail(sender, title, gone, '<lab%d@example.com>' % n, headers=self.vouched(sender))}), [(first['ref'], 'unconfirmed')], title)
        item = self.look({b'1': self.raw_mail(sender, subject, 'About ' + second['ref'] + ': ' + gone, '<other-ref@example.com>', headers=self.vouched(sender))})
        self.assertEqual(item, [(first['ref'], 'unconfirmed')], 'it names another request as well')
        second['numbers'] = [{'number': 'PRV-4H8ZC1WYNE', 'from': sender}]
        item = self.look({b'1': self.raw_mail(sender, subject, 'Request PRV-4H8ZC1WYNE: ' + gone, '<other-number@example.com>', headers=self.vouched(sender))})
        self.assertEqual(item, [(first['ref'], 'unconfirmed')], 'it names another request by its number')
        second.pop('numbers')
        first['numbers'] = [{'number': 'DSR-2026', 'from': sender}]
        self.assertEqual(self.look({b'1': self.raw_mail(sender, 'Ref DSR-2026', gone, '<weak@example.com>', headers=self.vouched(sender))}), [(first['ref'], 'unconfirmed')], 'a weak number in saved records names nothing')
        first['numbers'] = [{'number': number, 'from': sender}]
        daemon = 'mailer-daemon@' + home
        first['numbers'].append({'number': number, 'from': daemon})
        failed = 'Your message to ' + self.state['brokers'][first['broker']]['email'] + ' could not be delivered.'
        with mock.patch.object(inbound, 'believed_bounce', return_value=True):
            self.assertEqual(self.look({b'1': self.raw_mail(daemon, subject, failed, '<bounce@example.com>', headers=self.vouched(daemon))}), [(first['ref'], 'unconfirmed')], 'a bounce never goes by a number')
        self.assertEqual(first['state'], 'sent')
        first['numbers'].pop()
        second['numbers'] = list(first['numbers'])
        self.assertNotIn('done', [kind for _, kind in self.look({b'1': self.raw_mail(sender, subject, gone, '<two@example.com>', headers=self.vouched(sender))})], 'two open requests hold it')
        self.assertEqual((first['state'], second['state']), ('sent', 'sent'))
        second['state'] = 'done'
        self.assertEqual(self.look({b'1': self.raw_mail(sender, subject, gone, '<ok@example.com>', headers=self.vouched(sender))}), [(first['ref'], 'done')], 'the same mail, with nothing against it')
        for damaged in (None, 'x', {'number': number}, [number, None, {'number': 7, 'from': sender}]):
            self.assertEqual(inbound.accepted_numbers({'numbers': damaged}), [])

    def test_a_number_is_kept_only_from_an_address_your_provider_vouched_for(self):
        first, _ = self.two_letters()
        home = self.state['brokers'][first['broker']]['email'].split('@')[1]
        sender, body = 'no-reply@' + home, 'We received your request. Ref PRV-7QK2M9XTBD'
        plain = self.raw_mail(sender, 'Re: ' + first['subject'], body, '<n1@example.com>')
        self.assertEqual(self.look({b'1': plain}), [(first['ref'], 'received')])
        saved = Path(self.folder.name) / 'plain.eml'
        saved.write_bytes(plain)
        self.assertEqual(inbound.saved_sender(saved), '')
        with contextlib.redirect_stdout(io.StringIO()):
            commands.do_reply(self.state, first['ref'], str(saved))
        self.assertNotIn('numbers', first)
        self.assertEqual(first['their_ref'], 'PRV-7QK2M9XTBD', 'still shown, as before')

    def test_mail_the_reader_stops_at_after_noting_it_is_still_listed(self):
        first, second = self.two_letters()
        home = self.state['brokers'][first['broker']]['email'].split('@')[1]
        mixed = self.raw_mail('privacy@' + home, 'Your request', 'About ' + second['ref'] + ': your information has been deleted.', '<mixed@example.com>', headers={'In-Reply-To': first['sent_ids'][0]})
        self.assertEqual(self.look({b'1': mixed}), [(first['ref'], 'unreadable')])
        self.assertEqual(self.look({b'1': mixed}), [], 'listed once')
        self.assertEqual((first['state'], second['state']), ('sent', 'sent'))

    def test_a_number_on_a_request_closed_in_the_same_run_says_so(self):
        first, _ = self.two_letters()
        sender = 'no-reply@' + self.state['brokers'][first['broker']]['email'].split('@')[1]
        first['numbers'] = [{'number': 'PRV-7QK2M9XTBD', 'from': sender}]
        Mailbox, _ = self.imap_server({'all': {b'1': self.raw_mail(sender, 'Re: ' + first['subject'], 'Your information has been deleted.', '<s1@example.com>', headers=self.vouched(sender)),
                                               b'2': self.raw_mail(sender, 'How did we do? (Ref PRV-7QK2M9XTBD)', 'Rate us.', '<s2@example.com>', headers=self.vouched(sender))}})
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([item['kind'] for item in found], ['done', 'unconfirmed'])
        self.assertIn('yours is closed', found[1]['meaning'])
        self.assertNotIn('did not confirm', found[1]['meaning'])

    def test_a_platforms_number_counts_only_beside_the_brokers_name(self):
        first, _ = self.two_letters()
        name, sender = self.state['brokers'][first['broker']]['name'], 'do-not-reply@' + 'compliance.fmnotify.com'
        opened = self.raw_mail(sender, 'Request opened', 'A message from ' + name + '. About ' + first['ref'] + '. Request ID x7Kq2MbP. We received your request.', '<p1@example.com>', headers=self.vouched(sender))
        self.assertEqual(self.look({b'1': opened}), [(first['ref'], 'received')])
        self.assertEqual(first['numbers'], [{'number': 'x7Kq2MbP', 'from': sender}])
        subject, body = 'Request Resolved: Deletion \u2014 ID x7Kq2MbP', 'Your information has been deleted.'
        self.assertEqual(self.look({b'1': self.raw_mail(sender, subject, body, '<p2@example.com>', headers=self.vouched(sender))}), [(first['ref'], 'stranger')])
        self.assertEqual(self.look({b'1': self.raw_mail(sender, subject, 'A message from ' + name + '. ' + body, '<p3@example.com>', headers=self.vouched(sender))}), [(first['ref'], 'done')])

    def test_only_a_long_mixed_number_from_the_company_is_accepted(self):
        for number in ('PRV-7QK2M9XTBD', 'x7Kq2MbP', 'AB12CD34EF', 'PRV-ABCDEFGH1J', '550e8400-e29b-41d4-a716-446655440000'):
            self.assertTrue(inbound.strong_number(number), number)
        for number in ('48213', 'DSR-2026', 'REQ-237981', '20261229', '29122026', 'DSAR-20261229', '11111111', 'PRV-1111111111', '', '4815162342', '1-800-' + '555-0199',
                       '29-Dec-2026', '29-Dezember-2026', '2026-12-29T14', 'ABCDEFGHIJ', 'AB12CD3', 'DSR-A1B2C3', 'AAAA1111', 'A1A1A1A1A1'):
            self.assertFalse(inbound.strong_number(number), number)
        first, _ = self.two_letters()
        broker = self.state['brokers'][first['broker']]
        inbound.accept_number(first, broker, 'PRV-7QK2M9XTBD', 'someone@stranger.example.net', 'Ref PRV-7QK2M9XTBD')
        self.assertNotIn('numbers', first)
        for text in ('Your customer reference: PRV-7QK2M9XTBD.', 'Order reference: PRV-7QK2M9XTBD', 'Account-ID PRV-7QK2M9XTBD', 'PRV-7QK2M9XTBD'):
            inbound.accept_number(first, broker, 'PRV-7QK2M9XTBD', broker['email'], text)
            self.assertNotIn('numbers', first, text)
        replies.read_reply(self.state, first['ref'], 'We received your request. Ref PRV-7QK2M9XTBD')  # pasted: nobody vouches for who wrote it
        self.assertEqual((first['their_ref'], 'numbers' in first), ('PRV-7QK2M9XTBD', False))

    def test_requests_at_one_mail_domain_are_told_apart_by_the_letters_id(self):
        # Several companies answer from one privacy desk. Without the reference, the sender's domain cannot say which request it is.
        first, second = self.two_letters()
        self.state['brokers'][first['broker']]['email'] = 'privacy@desk.example.net'
        self.state['brokers'][second['broker']]['email'] = 'optout@desk.example.net'
        box = {b'1': self.raw_mail('noreply@desk.example.net', 'Your privacy request', 'Your information has been deleted.', '<desk-1@example.com>',
                                   headers={'In-Reply-To': second['sent_ids'][0]})}
        self.assertEqual(self.look(box), [(second['ref'], 'done')])
        self.assertEqual((first['state'], second['state']), ('sent', 'done'))

    def test_answering_the_letters_id_from_another_address_is_listed_and_changes_nothing(self):
        # Whoever a letter was passed on to has its ID. That finds the mail; it does not make the writer the broker.
        first, second = self.two_letters()
        other = self.state['brokers'][second['broker']]['email']
        answers = {'In-Reply-To': first['sent_ids'][0]}
        box = {
            b'1': self.raw_mail('helper@stranger.example.net', 'Your privacy request', 'Your information has been deleted.', '<s-1@example.com>', headers=answers),
            # Quoting the reference as well changes nothing either way.
            b'2': self.raw_mail('helper@stranger.example.net', 'Re: ' + first['subject'], 'Your information has been deleted.', '<s-2@example.com>', headers=answers),
            # Another company on the list, answering a letter that was forwarded to it, does not close the first one's request.
            b'3': self.raw_mail(other, 'Your privacy request', 'We have no record of you.', '<s-3@example.com>', headers=answers),
        }
        self.assertEqual(self.look(box), [(first['ref'], 'stranger')] * 3)
        self.assertEqual((first['state'], second['state']), ('sent', 'sent'))

    def test_a_platform_that_answers_the_letters_id_counts_as_one_that_quotes_the_reference(self):
        first, second = self.two_letters()
        box = {b'1': self.raw_mail('Privacy desk <noreply@m.platform.example>', 'Your request has been completed', 'Your data has been deleted.', '<p-9@example.com>',
                                   headers={'In-Reply-To': first['sent_ids'][0]}),
               # The same notice answering nothing of ours is still not about any request.
               b'2': self.raw_mail('Privacy desk <noreply@m.platform.example>', 'Your request has been completed', 'Your data has been deleted.', '<p-10@example.com>',
                                   headers={'In-Reply-To': '<not-our-letter@example.net>'})}
        with mock.patch.object(inbound, 'PLATFORMS', ('platform.example',)):
            self.assertEqual(self.look(box), [(first['ref'], 'done')])
        self.assertEqual((first['state'], second['state']), ('done', 'sent'))

    def test_an_autoresponder_header_only_holds_back_a_refusal(self):
        self.person('california')
        made = tracker.prepare(self.state, 5)
        tracker.mark_sent(self.state, [r['ref'] for r in made])
        first, second, third, fourth, fifth = made
        domain = lambda r: self.state['brokers'][r['broker']]['email'].split('@')[1]
        refusal = 'We are unable to verify your identity, so we have denied your request. This request is now closed.'
        box = {
            b'1': self.raw_mail('privacy@' + domain(first), 'Re: ' + first['subject'], refusal, '<auto-1@example.com>', headers={'Auto-Submitted': 'auto-replied'}),
            b'2': self.raw_mail('privacy@' + domain(second), 'Re: ' + second['subject'], 'We cannot process your request.', '<auto-2@example.com>', headers={'X-Autoreply': 'yes'}),
            b'3': self.raw_mail('privacy@' + domain(third), 'Re: ' + third['subject'], 'To continue, please send a copy of your passport.', '<auto-3@example.com>', headers={'Auto-Submitted': 'auto-replied'}),
            b'4': self.raw_mail('privacy@' + domain(fourth), 'Re: ' + fourth['subject'], 'We cannot process your request.', '<auto-4@example.com>', headers={'Auto-Submitted': 'auto-generated'}),
            b'5': self.raw_mail('privacy@' + domain(fifth), 'Re: ' + fifth['subject'], 'We cannot process your request.', '<auto-5@example.com>', headers={'Precedence': 'bulk'}),
        }
        Mailbox, _ = self.imap_server({'all': box})
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([item['kind'] for item in found], ['received', 'received', 'wants_id', 'refused', 'refused'])
        self.assertEqual([r['state'] for r in (first, second, third, fourth, fifth)], ['acknowledged', 'acknowledged', 'answered', 'answered', 'answered'])
        self.assertEqual([item['answer'] for item in found], [None, None, found[2]['answer'], found[3]['answer'], found[4]['answer']])
        self.assertTrue(all(item['answer'] for item in found[2:]), 'a real demand or refusal still gets its answer')

    def test_a_canned_refusal_right_after_your_answer_sets_off_no_final_notice(self):
        """Issue 199: the broker's system refused the answer itself, in the minute it arrived. Its own later refusal still counts."""
        request = self.sent_request('california')
        sender = 'privacy@' + self.state['brokers'][request['broker']]['email'].split('@')[1]
        self.assertTrue(replies.read_reply(self.state, request['ref'], 'We cannot process your request.')['answer'])
        records.clear_mail(self.state, lambda item: item['ref'] == request['ref'])
        request['answered_at'] = went = clock.now()

        def refusal(ident, received, date):
            headers = {name: email.utils.formatdate(when) if name == 'Date' else 'from mx.example by mail.example; ' + email.utils.formatdate(when)
                       for name, when in (('Received', received), ('Date', date)) if when}
            return self.raw_mail(sender, 'Re: ' + request['subject'], 'We cannot process your request.', ident, headers=headers)
        # The provider's own line counts, never the date the sender wrote.
        box = {b'1': refusal('<quick@example.com>', went + 30, went + 9 * 86400)}
        self.assertEqual(self.look(box), [(request['ref'], 'refused')])
        self.assertEqual((request['state'], records.unsent(self.state)), ('answered', []))
        self.assertNotIn('final_notice', request['answers'])
        box[b'2'] = refusal('<slow@example.com>', went + 2 * 86400, went + 30)
        self.assertEqual(self.look(box), [(request['ref'], 'refused')])
        self.assertEqual((request['state'], 'final_notice' in request['answers']), ('refused', True))

    def test_mail_from_a_request_platform_counts_only_with_the_reference(self):
        request = self.sent_request('california')
        for number, sender in enumerate(('no-reply@' + 'm.ketch.com', 'no-reply@' + 'trustcenter.to')):
            request.update(state='sent', answers=[])
            name = self.state['brokers'][request['broker']]['name']
            box = {b'1': self.raw_mail(sender, name + ' privacy request', 'Your personal information has been deleted.', '<plain-%d@example.com>' % number)}
            self.look(box)
            self.assertEqual(request['state'], 'sent', sender)
            box[b'2'] = self.raw_mail(sender, 'Request ' + request['ref'], 'Your personal information has been deleted.', '<ref-%d@example.com>' % number)
            self.look(box)
            self.assertEqual(request['state'], 'done', sender)

    def test_when_a_mail_came_in(self):
        import email.policy
        for line, when in (('by mail.example; Mon, 30 Nov 2026 10:00:00 +0000\nReceived: by other.example; Mon, 30 Nov 2026 09:00:00 +0000', 1796032800),
                           ('by mail.example; Mon, 30 Nov 2026 10:00:00 -0000', 1796032800), ('by mail.example; Mon, 30 Nov 2026 10:00:00', 1796032800),
                           ('by mail.example;\n Mon, 30 Nov 2026 12:00:00 +0200 (EET)', 1796032800), ('by mail.example with no date\nDate: Mon, 30 Nov 2026 10:00:00 +0000', 0),
                           ('by mail.example; not a date', 0), ('by mail.example; Mon, 99 Nov 9999999 10:00:00', 0), ('by mail.example; Mon, 30 Nov 2026 10:00:00 +9999999999999', 0)):
            self.assertEqual(inbound.arrived_at(email.message_from_string('Received: ' + line + '\n\nx', policy=email.policy.default)), when, line)

    def test_inbox_reads_multiple_headerless_messages_without_blocking_or_repeating(self):
        request = self.sent_request('california')
        ref, broker = request['ref'], self.state['brokers'][request['broker']]
        domain = broker['email'].split('@')[1]
        box = {
            b'1': self.raw_mail('privacy@' + domain, 'Re: ' + request['subject'], 'We have received your request. Ticket 101.', None, headers={'Date': 'Mon, 30 Nov 2026 10:00:00 +0000', 'X-Server-Tag': 'fetch-1'}),
            b'2': self.raw_mail('privacy@' + domain, 'Re: ' + request['subject'], 'Your information has been deleted.', '   ', headers={'Date': 'Mon, 30 Nov 2026 10:05:00 +0000'}),
        }
        Mailbox, _ = self.imap_server({ref: box})
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([item['kind'] for item in found], ['received', 'done'])
        self.assertEqual(request['state'], 'done')
        self.assertNotIn('None', self.state['read'])
        self.assertEqual(len(self.state['read']), 2)
        self.assertTrue(all(ident.startswith('sha256:') for ident in self.state['read']))
        box[b'1'] = self.raw_mail('privacy@' + domain, 'Re: ' + request['subject'], 'We have received your request. Ticket 101.', None, headers={'Date': 'Mon, 30 Nov 2026 10:00:00 +0000', 'X-Server-Tag': 'fetch-2'})
        self.assertEqual(inbound.inbox(self.state, 'app-password-for-test', Mailbox), [])

    def test_a_run_that_stops_partway_keeps_the_mail_it_already_read(self):
        """A mailbox that goes quiet after a refusal was read must not make the next run read that refusal again: the answer
        already sent would then count as ignored, and a second refusal and a final notice would follow."""
        request = self.sent_request('california')
        ref, broker = request['ref'], self.state['brokers'][request['broker']]
        domain = broker['email'].split('@')[1]
        Mailbox, _ = self.imap_server({ref: {
            b'1': self.raw_mail('privacy@' + domain, 'Re: ' + request['subject'], "Please respond to this email with a copy of your driver's license or passport.", '<first@example.com>'),
            b'2': self.raw_mail('privacy@' + domain, 'Re: ' + request['subject'], 'We have received your request. Ticket 101.', '<second@example.com>')}})
        quiet = [b'2']  # the messages whose body the server never delivers

        class Drops(Mailbox):
            def fetch(self, number, what):
                if what == '(BODY.PEEK[])' and number in quiet:
                    raise TimeoutError('timed out')
                return super().fetch(number, what)

        os.environ['FDB_IMAP_HOST'], os.environ['FDB_SMTP_HOST'] = 'imap.example.com', 'mail.example.com'
        with self.assertRaises(TimeoutError):
            inbound.inbox(self.state, 'app-password-for-test', Drops)
        self.assertEqual(request['answers'], ['wants_id'], 'the first message was read and answered')
        self.assertEqual(request['state'], 'answered')
        self.assertEqual(self.state.get('read'), ['<first@example.com>'], 'it is recorded as read although the run stopped')
        self.assertEqual([item['label'] for item in self.state['mail']], ['answer-wants_id'])

        seen, server, no_wait = self.mail_server()
        with server, no_wait:
            tracker.send_all(self.state, 10, 'app-password-for-test')
        self.assertEqual([str(message['To']) for message in seen['messages']], [broker['email']], 'the answer went out')
        self.assertEqual(self.state['mail'], [])

        quiet.clear()
        found = inbound.inbox(self.state, 'app-password-for-test', Drops)
        self.assertEqual([item['kind'] for item in found], ['received'], 'only the message the first run never got is read now')
        self.assertEqual(request['answers'], ['wants_id'], 'the refusal is not counted a second time')
        self.assertEqual(request['state'], 'answered')
        self.assertNotIn('notice_due', request)
        self.assertEqual(self.state['mail'], [], 'no final notice is queued')
        self.assertEqual(self.state['read'], ['<first@example.com>', '<second@example.com>'])

    def test_inbox_never_matches_empty_domains(self):
        self.person('california')
        self.state['brokers']['form-only'] = {'name': 'Form Only Broker Inc', 'email': '', 'website': 'https://formonly.example.com'}
        sheet = tracker.prepare_forms(self.state, 1)[0]
        tracker.mark_sent(self.state, [sheet['ref']])
        emailed = tracker.prepare(self.state, 1)[0]
        tracker.mark_sent(self.state, [emailed['ref']])
        Mailbox, _ = self.imap_server({
            sheet['ref']: {
                b'1': self.raw_mail(None, 'Re: ' + sheet['subject'], 'Your information has been deleted.', '<no-from-form@example.com>'),
                b'2': self.raw_mail('someone@other.example.com', 'Re: ' + sheet['subject'], 'Your information has been deleted.', '<stranger-form@example.com>'),
            },
            emailed['ref']: {
                b'3': self.raw_mail(None, 'Re: ' + emailed['subject'], 'Your information has been deleted.', '<no-from-mail@example.com>'),
            },
        })
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([item['kind'] for item in found], ['stranger', 'stranger', 'stranger'])
        self.assertEqual((sheet['state'], emailed['state']), ('sent', 'sent'))
        self.assertIn('an unknown address', found[0]['meaning'])

    def test_a_sender_that_only_looks_like_the_broker_changes_nothing(self):
        """The broker's address written into the name in front of <...>, or a domain that only starts like theirs, is
        someone else: such mail once closed a request as done."""
        request = self.sent_request('california')
        broker = self.state['brokers'][request['broker']]
        domain = broker['email'].split('@')[1]
        Mailbox, _ = self.imap_server({request['ref']: {
            b'1': self.raw_mail('"' + broker['email'] + '" <thief@collector.example.net>', 'Re: ' + request['subject'], 'We have deleted your personal information.', '<name@x.example>'),
            b'2': self.raw_mail('privacy@' + domain + '_x.collector.example.net', 'Re: ' + request['subject'], 'We have deleted your personal information.', '<alike@x.example>'),
            b'3': self.raw_mail('Their Privacy Team <PRIVACY@' + domain.upper() + '>', 'Re: ' + request['subject'], 'We have deleted your personal information.', '<real@x.example>')}})
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([item['kind'] for item in found], ['stranger', 'stranger', 'done'], 'only the broker\'s own address, inside <...>, is the broker')
        self.assertIn('thief@collector.example.net', found[0]['meaning'], 'the person is told who really wrote')
        self.assertEqual(request['state'], 'done')

    def test_a_reply_from_a_brokers_subdomain_or_site_domain_is_theirs(self):
        # Issue 199: a reply from a subdomain of the broker's mail domain, or from a site named in its record, was set
        # aside by sender domain. A lookalike that is not under either domain is still a stranger.
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Sampleville', 'CA', 'USA', 'california')
        self.state['brokers']['b-1'] = {'name': 'Subdomain Broker', 'email': 'privacy@broker1.example.com', 'website': 'https://broker1.example.com'}
        self.state['brokers']['b-2'] = {'name': 'Site Domain Broker', 'email': 'legal@newname.example', 'website': 'https://www.oldname.example; https://www.othersite.example'}
        # A request platform or form host named in the record is not the broker's own, even on a subdomain.
        self.assertEqual(inbound.own_domains({'email': 'privacy@broker.example',
                                              'website': 'https://broker.example; https://privacyportal.onetrust.com'}),
                         {'broker.example'})
        for hosted in ('https://broker.privacy.saymine.io/broker', 'https://app.termly.io/policy-viewer/policy.html', 'https://broker.slack.com/archives/1', 'https://portal.usepylon.com/broker/forms/privacy'):
            self.assertEqual(inbound.own_domains({'email': 'privacy@broker.example', 'rights_url': hosted}), {'broker.example'}, hosted)
        made = {request['broker']: request for request in tracker.prepare(self.state, 2)}
        tracker.mark_sent(self.state, [request['ref'] for request in made.values()])
        first, second = made['b-1'], made['b-2']
        body = 'We do not hold any personal information about you.'
        box = {
            first['ref']: {
                b'1': self.raw_mail('privacy@mg.broker1.example.com', 'Your privacy request', body, '<sub-domain@example.com>'),
                b'2': self.raw_mail('privacy@mg.broker1.example.com', 'Re: ' + first['subject'], body, '<sub-ref@example.com>'),
            },
            second['ref']: {
                b'3': self.raw_mail('dataprotection@oldname.example', 'Your privacy request', body, '<site-domain@example.com>'),
                b'4': self.raw_mail('privacy@oldname.example.evil.example', 'Re: ' + second['subject'], body, '<lookalike@example.com>'),
                b'5': self.raw_mail('dataprotection@oldname.example', 'Re: ' + second['subject'], body, '<site-ref@example.com>'),
                b'6': self.raw_mail('privacy@othersite.example', 'Your privacy request', body, '<other-site@example.com>'),
            },
        }
        Mailbox, _ = self.imap_server(box)
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([(item['ref'], item['kind']) for item in found],
                         [(first['ref'], 'unconfirmed'), (first['ref'], 'no_record'),
                          (second['ref'], 'unconfirmed'), (second['ref'], 'stranger'), (second['ref'], 'no_record'),
                          (second['ref'], 'unconfirmed')])
        self.assertEqual((first['state'], second['state']), ('no_record', 'no_record'))

    def test_mail_at_a_domain_goes_to_the_broker_that_takes_its_mail_there(self):
        # Another entry naming that domain only as its website must not make the match ambiguous.
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Sampleville', 'CA', 'USA', 'california')
        self.state['brokers']['b-1'] = {'name': 'Parent Broker', 'email': 'privacy@parent.example', 'website': 'https://child.example'}
        self.state['brokers']['b-2'] = {'name': 'Child Broker', 'email': 'privacy@child.example', 'website': 'https://child.example'}
        made = {request['broker']: request for request in tracker.prepare(self.state, 2)}
        tracker.mark_sent(self.state, [request['ref'] for request in made.values()])
        Mailbox, _ = self.imap_server({made['b-2']['ref']: {b'1': self.raw_mail('legal@child.example', 'Your privacy request', 'We hold nothing.', '<child@example.com>')}})
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([(item['ref'], item['kind']) for item in found], [(made['b-2']['ref'], 'unconfirmed')])

    def test_a_bounce_is_believed_only_from_your_provider_the_broker_or_with_the_letters_id(self):
        """Anyone can write "mailer-daemon" in front of their own domain, and a bounce closes a request. So a bounce is
        believed only when it carries the ID the letter went out with, or comes from your own provider's mail server or
        from the broker's own domain. Any other is listed for you and changes nothing. Mail that cannot be read is
        listed too, and the rest is still read."""
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.org', 'Sampleville', 'CA', 'USA', 'california')
        for n in range(1, 6):  # no website, so no form: a believed bounce closes the request
            self.state['brokers']['b-' + str(n)] = {'name': 'Broker ' + str(n), 'email': 'privacy@broker' + str(n) + '.example.com', 'website': ''}
        made = {r['broker']: r for r in tracker.prepare(self.state, 10)}
        os.environ['FDB_SMTP_HOST'] = 'mail.example.org'
        seen, server, no_wait = self.mail_server()
        with server, no_wait:
            tracker.send_all(self.state, 10, 'app-password-for-test')
        went = {message['To']: message['Message-ID'] for message in seen['messages']}
        self.assertEqual(made['b-2']['sent_ids'], [went['privacy@broker2.example.com']], 'the ID each letter went out with is kept')

        def bounce(sender, key, carries_id=False):
            to, request = self.state['brokers'][key]['email'], made[key]
            copy = 'To: ' + to + '\nSubject: ' + request['subject'] + '\n' + ('Message-ID: ' + request['sent_ids'][0] + '\n' if carries_id else '')
            return ('From: ' + sender + '\nSubject: Undelivered Mail Returned to Sender\nMessage-ID: <' + key + '@bounce.example>\nMIME-Version: 1.0\n'
                    'Content-Type: multipart/report; report-type=delivery-status; boundary="b"\n\n'
                    '--b\nContent-Type: text/plain\n\nYour message to ' + to + ' could not be delivered: the address does not exist.\n'
                    '--b\nContent-Type: message/delivery-status\n\nFinal-Recipient: rfc822; ' + to + '\nAction: failed\nStatus: 5.1.1\n'
                    '--b\nContent-Type: text/rfc822-headers\n\n' + copy + '--b--\n').encode()
        odd = ('From: privacy@broker5.example.com\nSubject: Re: ' + made['b-5']['subject'] + '\nMessage-ID: <odd@broker5.example>\n'
               'Content-Type: text/plain; charset=x-no-such-charset\n\nWe have deleted your data.\n').encode()
        Mailbox, _ = self.imap_server({'all': {
            b'1': bounce('Mail Delivery System <MAILER-DAEMON@collector.example.net>', 'b-1'),  # a stranger's, with no ID
            b'2': odd,  # a charset nobody knows: reading it raises
            b'3': bounce('Mail Delivery System <mailer-daemon@relay.elsewhere.example>', 'b-2', carries_id=True),  # someone else's server, with the ID
            b'4': bounce('Mail Delivery Subsystem <mailer-daemon@mx.example.org>', 'b-3'),  # your own provider's server
            b'5': bounce('postmaster@mx.broker4.example.com', 'b-4')}})  # the broker's own mail server
        os.environ['FDB_IMAP_HOST'] = 'imap.example.org'
        found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([(item['ref'], item['kind']) for item in found], [(made['b-1']['ref'], 'unconfirmed'), (made['b-5']['ref'], 'unreadable'), (made['b-2']['ref'], 'bounced'),
                                                                          (made['b-3']['ref'], 'bounced'), (made['b-4']['ref'], 'bounced')])
        self.assertEqual((made['b-1']['state'], made['b-5']['state']), ('sent', 'sent'), 'the stranger\'s bounce and the mail that could not be read changed nothing')
        self.assertEqual(found[0]['reads_as'], 'bounced')
        self.assertIn('collector.example.net', found[0]['meaning'], 'the person is told who really wrote')
        self.assertIn('reply', found[1]['meaning'], 'and how to hand over what could not be read')
        self.assertEqual(inbound.inbox(self.state, 'app-password-for-test', Mailbox), [], 'none of it is read twice')

    def test_a_mailbox_that_cannot_be_read_never_stops_the_scheduled_run(self):
        self.sent_request('california')
        with mock.patch.object(inbound, 'inbox', mock.Mock(side_effect=LookupError('unknown encoding: x-no-such-charset'))):
            done = tracker.routine(self.state, 1, read=True)
        self.assertTrue(any(note.startswith('Your mailbox was not read') for note in done['notes']), done['notes'])
        self.assertIn('send_page', done, 'the rest of the run still happened')

    def test_a_run_that_stops_partway_keeps_what_only_the_person_can_judge(self):
        """The mail is marked as read, so a list lost with the connection was never shown by any later run."""
        request = self.sent_request('california')
        domain = self.state['brokers'][request['broker']]['email'].split('@')[1]
        Mailbox, _ = self.imap_server({request['ref']: {
            b'1': self.raw_mail('privacy@' + domain, 'Your ticket 5521', 'Hello, a word about your account.', '<first@example.com>'),
            b'2': self.raw_mail('privacy@' + domain, 'Re: ' + request['subject'], 'We have received your request.', '<second@example.com>')}})

        class Drops(Mailbox):
            def fetch(self, number, what):
                if what == '(BODY.PEEK[])' and number == b'2':
                    raise TimeoutError('timed out')
                return super().fetch(number, what)

        os.environ['FDB_IMAP_HOST'], os.environ['FDB_SMTP_HOST'] = 'imap.example.com', 'mail.example.com'
        with self.assertRaises(TimeoutError):
            inbound.inbox(self.state, 'app-password-for-test', Drops)
        self.assertEqual(self.state['read'], ['<first@example.com>'])
        self.assertEqual(len(self.state.get('to_read', [])), 1)
        self.assertIn('Subject: "Your ticket 5521"', self.state['to_read'][0])
        found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([item['kind'] for item in found], ['received'])
        self.assertEqual(len(self.state['to_read']), 1, 'a run that finishes returns its list and sets nothing aside itself')

    def test_a_scheduled_run_keeps_the_replies_it_changed_nothing_for_until_inbox_shows_them(self):
        """Each message is read once. A reply only the person can judge is printed by auto, kept in the records, listed by
        status and shown once by the next inbox, so a run on a schedule that prints to nobody loses none of them."""
        request = self.sent_request('california')
        found = [{'ref': request['ref'], 'broker': 'Example Broker 1', 'kind': 'unconfirmed', 'subject': 'Your ticket 5521', 'answer': None,
                  'meaning': 'Mail came from privacy@broker1.example.com, the broker\'s own domain, but it does not name your request, so I changed nothing.'},
                 {'ref': request['ref'], 'broker': 'Example Broker 1', 'kind': 'delayed', 'answer': None, 'meaning': 'Your mail server is still trying.'}]
        with mock.patch.object(inbound, 'inbox', return_value=found), mock.patch.object(tracker.roster, 'load_brokers', return_value={'new': 0}), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            commands.do_auto(self.state, 1, False, True)
        self.assertIn('does not name your request', printed.getvalue(), 'auto prints what it read, as inbox does')
        self.assertIn('still trying', printed.getvalue())
        self.assertEqual(len(self.state['to_read']), 1, 'only the reply it could not act on waits for the person')
        self.assertIn('Subject: "Your ticket 5521"', self.state['to_read'][0], 'with what to look for in the mailbox')
        self.assertEqual(tracker.status(self.state)['read_yourself'], self.state['to_read'])
        os.environ.update(FDB_SMTP_PASS='app-password-for-test', FDB_IMAP_HOST='imap.example.org')
        with mock.patch.object(inbound, 'inbox', return_value=[]), contextlib.redirect_stdout(io.StringIO()) as printed:
            commands.do_inbox(self.state)
        self.assertIn('No new replies.', printed.getvalue())
        self.assertIn('Set aside by an earlier run', printed.getvalue())
        self.assertIn('Your ticket 5521', printed.getvalue())
        self.assertNotIn('to_read', self.state, 'shown once, then cleared')
        self.assertNotIn('read_yourself', tracker.status(self.state))

    def test_the_reading_server_stays_with_the_sending_servers_company(self):
        """The app password goes to the reading server, so a name that only contains "smtp" is never rewritten into
        another company's domain: mail.smtp2go.com is not mail.imap2go.com."""
        self.assertEqual(inbound.imap_host({'email': 'avery@gmail.com'}), 'imap.gmail.com')
        for sending, reading in (('smtp.gmail.com', 'imap.gmail.com'), ('smtp.mail.yahoo.com', 'imap.mail.yahoo.com'), ('smtp.mail.me.com', 'imap.mail.me.com'),
                                 ('mail.example.org', 'mail.example.org'), ('mail.smtp2go.com', 'mail.smtp2go.com'), ('smtp.smtpmail.example', 'imap.smtpmail.example')):
            os.environ['FDB_SMTP_HOST'] = sending
            self.assertEqual(inbound.imap_host({'email': 'avery@example.org'}), reading, sending)

    def test_bounce_matches_the_named_request_even_when_broker_domain_has_an_open_request_and_mixed_case(self):
        from email.message import EmailMessage
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Sampleville', 'CA', 'USA', 'california')
        self.state['brokers']['b-1'] = {'name': 'First Broker', 'email': 'Privacy@Shared.Example.com', 'website': ''}
        self.state['brokers']['b-2'] = {'name': 'Second Broker', 'email': 'Other@Shared.Example.com', 'website': ''}
        made = {r['broker']: r for r in tracker.prepare(self.state, 10)}
        tracker.mark_sent(self.state, [r['ref'] for r in made.values()])
        # Bounce comes from mailer-daemon@shared.example.com and names b-2 even though b-1 shares that domain.
        bounce = EmailMessage()
        bounce['From'] = 'mailer-daemon@shared.example.com'
        bounce['Subject'] = 'Undelivered Mail Returned to Sender'
        bounce['Message-ID'] = '<shared-bounce@example.com>'
        bounce.set_content('Could not deliver to Other@Shared.Example.com.\n\nSubject: ' + made['b-2']['subject'])
        # Domain-matched reply with mixed-case broker email.
        reply = EmailMessage()
        reply['From'] = 'privacy@shared.example.com'
        reply['Subject'] = 'Your deletion request'
        reply['Message-ID'] = '<upper-domain@example.com>'
        reply.set_content('Your information has been deleted.\n\n> Subject: ' + made['b-1']['subject'])
        Mailbox, _ = self.imap_server({made['b-2']['ref']: {b'1': bytes(bounce)}})
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([(item['ref'], item['kind']) for item in found], [(made['b-2']['ref'], 'bounced')])
        self.assertEqual(made['b-2']['state'], 'bounced')
        self.assertEqual(made['b-1']['state'], 'sent', 'only b-2 bounced; with 1 open request left, domain match now works')
        Mailbox2, _ = self.imap_server({made['b-1']['ref']: {b'2': bytes(reply)}})
        found2 = inbound.inbox(self.state, 'app-password-for-test', Mailbox2)
        self.assertEqual([(item['ref'], item['kind']) for item in found2], [(made['b-1']['ref'], 'done')])
        self.assertEqual(made['b-1']['state'], 'done')

    def test_unreferenced_bounce_from_broker_domain_with_single_open_request_is_unconfirmed(self):
        from email.message import EmailMessage
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Sampleville', 'CA', 'USA', 'california')
        self.state['brokers']['b-1'] = {'name': 'Single Broker', 'email': 'privacy@single.example.com', 'website': ''}
        req = tracker.prepare(self.state, 1)[0]
        tracker.mark_sent(self.state, [req['ref']])
        bounce = EmailMessage()
        bounce['From'] = 'mailer-daemon@single.example.com'
        bounce['Subject'] = 'Undelivered Mail Returned to Sender'
        bounce['Message-ID'] = '<unreferenced-bounce@example.com>'
        bounce.set_content('Your message to privacy@single.example.com could not be delivered.')
        Mailbox, _ = self.imap_server({req['ref']: {b'1': bytes(bounce)}})
        os.environ['FDB_IMAP_HOST'] = 'imap.example.com'
        found = inbound.inbox(self.state, 'app-password-for-test', Mailbox)
        self.assertEqual([(item['ref'], item['kind']) for item in found], [(req['ref'], 'unconfirmed')])
        self.assertEqual(req['state'], 'sent')
