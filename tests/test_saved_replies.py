"""A reply saved to a file, and commands given a name or a number that fits nothing."""

import base64
import contextlib
import io
import unittest
from pathlib import Path

from fuck_data_brokers import cli, errors, inbound, mcp_server, storage
from tests.support import FdbCase


DELETED = 'We have deleted your personal information from our systems as you requested.'


class SavedReplies(FdbCase):
    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.main(list(args))
        return code, out.getvalue()

    def test_a_saved_reply_is_read_however_it_was_saved(self):
        ref = self.sent_request()['ref']
        mail = ('From: Privacy <privacy@broker1.example.com>\r\nSubject: Re: [' + ref + ']\r\nMIME-Version: 1.0\r\nContent-Type: text/plain; charset=utf-8\r\n'
                'Content-Transfer-Encoding: base64\r\n\r\n' + base64.b64encode(DELETED.encode()).decode() + '\r\n').encode()
        for name, raw in (('plain.txt', DELETED.encode()), ('bom.txt', DELETED.encode('utf-8-sig')), ('powershell.txt', DELETED.encode('utf-16')), ('mail.eml', mail)):
            file = Path(self.folder.name, name)
            file.write_bytes(raw)
            self.assertIn(DELETED, inbound.saved_reply(file), name)
        storage.save(self.state)
        code, said = self.run_cli('reply', str(Path(self.folder.name, 'mail.eml')))  # the reference is in its subject
        self.assertEqual(code, 0, said)
        self.assertEqual(storage.load()['requests'][ref]['state'], 'done')

    def test_a_file_that_is_not_text_or_not_there_records_nothing(self):
        ref = self.sent_request()['ref']
        storage.save(self.state)
        file = Path(self.folder.name, 'reply.msg')
        file.write_bytes(b'\xd0\xcf\x11\xe0\0\0 We have deleted your data')
        with self.assertRaises(errors.Oops):
            inbound.saved_reply(file)
        for args in (('reply', ref, 'no-such.txt'), ('reply', 'no-such.txt')):
            code, said = self.run_cli(*args)
            self.assertEqual(code, 1)
            self.assertIn('There is no file called no-such.txt', said)
        self.assertEqual(storage.load()['requests'][ref]['state'], 'sent')

    def test_a_name_or_a_number_that_fits_nothing_is_said_plainly(self):
        self.person()
        storage.save(self.state)
        code, said = self.run_cli('skip', 'Exampel')
        self.assertEqual(code, 1)
        self.assertIn('No broker on your list has "Exampel" in its name', said)
        self.assertIn('1 broker matches.', self.run_cli('find', 'Example Broker 17')[1])
        self.assertIn('--limit 0 asks for no letters', self.run_cli('letters', '--limit', '0')[1])
        for command in ('letters', 'forms', 'send', 'auto'):
            with self.assertRaises(SystemExit):
                self.run_cli(command, '--limit', '-1')
        with self.assertRaises(errors.Oops):  # 0 as a number was read as "use the default" and wrote twenty letters
            mcp_server.call_tool('fdb_write_letters', {'limit': 0})
        self.assertFalse(storage.load()['requests'])


if __name__ == '__main__':
    unittest.main()
