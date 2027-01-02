"""The sign-in check never gets a draft or selects a folder."""

import contextlib
import imaplib
import io
import os
import smtplib
import socket
import ssl
from unittest import mock

from fuck_data_brokers import cli, cloudmail, inbound, mailapi, mailsettings, prompts, roster, storage

from .mail_servers import GmailFake, GraphFake
from .support import FdbCase

PRIVATE = 'private response'


class Run:
    """One `mailcheck` against stand-in servers, each taking the sign-in or failing in its own way."""

    def __init__(self, smtp=None, imap=None, connecting=None, goodbye=None, typed=(), starttls=False):
        with mock.patch('smtplib.SMTP' if starttls else 'smtplib.SMTP_SSL') as self.sending, \
                mock.patch.object(inbound, 'reach', side_effect=connecting) as self.reading, \
                mock.patch.object(prompts, 'read_prompt', side_effect=list(typed)) as self.asked, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.sender, self.reader = self.sending.return_value.__enter__.return_value, self.reading.return_value
            self.sender.login.side_effect, self.reader.login.side_effect = smtp, imap
            self.sending.return_value.__exit__.return_value = None
            self.sending.return_value.__exit__.side_effect = self.reader.logout.side_effect = goodbye
            self.code = cli.main(['mailcheck'])
        self.shown = output.getvalue()

    def reason(self, protocol):
        return self.shown.split(protocol + ' sign-in failed. ')[1].splitlines()[0]


class MailcheckTests(FdbCase):
    def setUp(self):
        super().setUp()
        self.person()
        storage.save(self.state)
        os.environ.update(FDB_SMTP_HOST='smtp.example.com', FDB_SMTP_SSL='1', FDB_SMTP_PASS='app-password-for-test',
                          FDB_IMAP_HOST='imap.example.com', FDB_IMAP_PASS='other')

    def no_saved_password(self):
        del os.environ['FDB_SMTP_PASS'], os.environ['FDB_IMAP_PASS']

    def test_only_login_and_disconnect(self):
        with mock.patch.object(storage, 'save') as save, mock.patch.object(roster, 'keep_current') as refresh:
            run = Run()
        self.assertEqual(run.code, 0)
        self.assertEqual(run.sending.call_args[0], ('smtp.example.com', 465))
        self.assertEqual(run.sender.method_calls, [mock.call.login('avery@example.com', 'app-password-for-test')])
        run.reading.assert_called_once_with(None, 'imap.example.com', mailsettings.endpoint(self.state['profile'], 'IMAP'))
        self.assertEqual(run.reader.method_calls, [mock.call.login('avery@example.com', 'other'), mock.call.logout(), mock.call.shutdown()])
        save.assert_not_called()
        refresh.assert_not_called()

    def test_starttls_comes_before_the_password(self):
        del os.environ['FDB_SMTP_SSL']
        os.environ.update(FDB_SMTP_SECURITY='starttls', FDB_IMAP_SECURITY='starttls')
        run = Run(starttls=True)
        self.assertEqual(run.code, 0)
        self.assertEqual(run.sending.call_args[0], ('smtp.example.com', 587))
        self.assertEqual([call[0] for call in run.sender.method_calls], ['starttls', 'login'])
        options = run.reading.call_args[0][2]
        self.assertEqual((options['port'], options['implicit']), (143, False))

    def test_each_failure_says_what_to_check(self):
        for problem, reason in (
                (smtplib.SMTPAuthenticationError(535, PRIVATE.encode()), 'app password, not your normal one'),
                (smtplib.SMTPAuthenticationError(454, PRIVATE.encode()), 'Wait a while'),
                (smtplib.SMTPServerDisconnected(PRIVATE), 'closed the connection'),
                (smtplib.SMTPConnectError(421, PRIVATE.encode()), 'before any sign-in'),
                (smtplib.SMTPNotSupportedError(PRIVATE), 'does not offer'),
                (ssl.SSLCertVerificationError(PRIVATE), 'FDB_MAIL_CA_FILE'),
                (ssl.SSLError(PRIVATE), 'ssl or starttls'),
                (socket.timeout(PRIVATE), 'did not answer'),
                (TimeoutError(PRIVATE), 'did not answer'),
                (ConnectionRefusedError(PRIVATE), 'Could not reach the server'),
                (socket.gaierror(PRIVATE), 'Could not reach the server'),
                (UnicodeEncodeError('ascii', PRIVATE, 0, 1, PRIVATE), 'accented letter')):
            with self.subTest(problem=repr(problem)):
                run = Run(smtp=problem)
                self.assertEqual(run.code, 1)
                self.assertIn(reason, run.reason('SMTP'))
                self.assertIn('IMAP sign-in succeeded.', run.shown)  # reading is checked all the same
                self.assertIn('Nothing was sent or read.', run.shown)
                self.assertNotIn(PRIVATE, run.shown)

    def test_reading_server_failures(self):
        for when, problem, reason in (
                ('imap', imaplib.IMAP4.error(PRIVATE), 'app password, not your normal one'),
                ('imap', imaplib.IMAP4.error(b'[UNAVAILABLE] ' + PRIVATE.encode()), 'Wait a while'),
                ('imap', imaplib.IMAP4.abort(PRIVATE), 'closed the connection'),
                ('imap', ConnectionResetError(PRIVATE), 'closed the connection'),
                ('connecting', imaplib.IMAP4.error(PRIVATE), 'before any sign-in'),  # it said BYE, or refused STARTTLS
                ('connecting', ssl.SSLCertVerificationError(PRIVATE), 'FDB_MAIL_CA_FILE'),
                ('connecting', socket.timeout(PRIVATE), 'did not answer')):
            with self.subTest(when=when, problem=repr(problem)):
                run = Run(**{when: problem})
                self.assertEqual(run.code, 1)
                self.assertIn('SMTP sign-in succeeded.', run.shown)
                self.assertIn(reason, run.reason('IMAP'))
                self.assertNotIn(PRIVATE, run.shown)
                if when == 'imap':  # no goodbye after a failure, which could hide the reason or wait for a silent server
                    self.assertEqual([call[0] for call in run.reader.method_calls], ['login', 'shutdown'])

    def test_a_bad_goodbye_changes_nothing(self):
        def rude(*_):
            raise smtplib.SMTPResponseException(421, PRIVATE.encode())

        self.assertEqual(Run(goodbye=rude).code, 0)
        run = Run(smtp=smtplib.SMTPAuthenticationError(535, PRIVATE.encode()), goodbye=rude)
        self.assertEqual(run.code, 1)
        self.assertIn('app password, not your normal one', run.reason('SMTP'))
        self.assertNotIn(PRIVATE, run.shown)

    def test_ctrl_c_stops_before_the_reading_server(self):
        def late(*_):
            raise smtplib.SMTPResponseException(235, PRIVATE.encode())  # the sign-in's late answer, read as the goodbye's

        for goodbye in (None, late):
            with self.subTest(goodbye=goodbye):
                run = Run(smtp=KeyboardInterrupt(), goodbye=goodbye)
                self.assertEqual(run.code, 130)
                run.reading.assert_not_called()

    def test_a_typed_password_is_asked_for_once_per_mailbox(self):
        self.no_saved_password()
        run = Run(typed=['typed-for-test'])
        self.assertEqual((run.code, run.asked.call_count), (0, 1))
        for server in (run.sender, run.reader):
            server.login.assert_called_once_with('avery@example.com', 'typed-for-test')
        self.assertNotIn('typed-for-test', run.shown)

    def test_a_typed_password_never_goes_to_another_provider_or_username(self):
        self.no_saved_password()
        for name, value in (('FDB_IMAP_HOST', 'mail.elsewhere.example'), ('FDB_IMAP_USER', 'reader')):
            with self.subTest(name=name), mock.patch.dict(os.environ, {name: value}):
                run = Run(typed=['typed-for-test', 'second-for-test'])
                self.assertEqual((run.code, run.asked.call_count), (0, 2))
                self.assertEqual(run.reader.login.call_args[0][1], 'second-for-test')

    def test_a_password_no_server_can_take_is_not_sent(self):
        os.environ['FDB_IMAP_PASS'] = 'p\xe4ssword'
        run = Run()
        self.assertEqual(run.code, 1)
        self.assertIn('It was not sent.', run.reason('IMAP'))
        run.reading.assert_not_called()

    def test_no_password_stops_before_any_connection(self):
        self.no_saved_password()
        run = Run(typed=[''])
        self.assertEqual(run.code, 1)
        self.assertIn('No password supplied', run.shown)
        run.sending.assert_not_called()
        run.reading.assert_not_called()

    def test_outlook_is_told_before_a_password_is_asked_for(self):
        self.no_saved_password()
        os.environ['FDB_SMTP_HOST'] = mailsettings.FREE_MAIL['outlook.com']
        run = Run()
        self.assertEqual(run.code, 1)
        self.assertIn('setup --mail graph', run.shown)
        run.asked.assert_not_called()

    def test_cloud_identity_only(self):
        for provider in ('gmail', 'graph'):
            settings = {'transport': provider}
            with mock.patch.object(mailsettings, 'load', return_value=settings), mock.patch.object(cloudmail, 'connect') as connect:
                self.assertEqual(cli.main(['mailcheck']), 0)
                connect.assert_called_once_with(settings, interactive=True)
                self.assertEqual(connect.return_value.mock_calls, [])

    def test_cloud_asks_only_whose_mailbox_it_is(self):
        for provider, fake_mailbox in (('gmail', GmailFake), ('graph', GraphFake)):
            for address, code in (('avery@example.com', 0), ('someone-else@example.com', 1)):
                fake = fake_mailbox(address)
                mailsettings.save({'email': 'avery@example.com', 'transport': provider, 'client_id': 'fake-app', 'tenant': 'common'})
                with self.subTest(provider=provider, address=address), contextlib.redirect_stdout(io.StringIO()) as output, \
                        mock.patch.dict(os.environ, {'FDB_' + provider.upper() + '_ACCESS_TOKEN': 'fake'}), \
                        mock.patch.object(mailapi, 'request', side_effect=fake.request) as asked:
                    self.assertEqual(cli.main(['mailcheck']), code)
                    self.assertEqual(asked.call_count, 1)
                    self.assertEqual('identity verified' in output.getvalue(), code == 0)
