"""The MCP server: what an AI can do, and what it cannot do without the person."""

import contextlib
import io
import json
import os
import sys
from pathlib import Path
from unittest import mock

from fuck_data_brokers import clock, inbound, mcp_server, storage, tracker

from .support import FdbCase


class McpTests(FdbCase):
    def test_an_ai_cannot_send_without_the_persons_app_password(self):
        self.person()
        tracker.prepare(self.state, 1)
        storage.save(self.state)
        result = mcp_server.mcp_reply({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'fdb_send', 'arguments': {}}})['result']
        self.assertTrue(result['isError'])
        self.assertIn('only the person can create', result['content'][0]['text'])
        self.assertEqual({r['state'] for r in storage.load()['requests'].values()}, {'draft'})

    def test_an_ai_can_run_the_whole_thing_over_mcp(self):
        def rpc(method, params=None, ident=1):
            return mcp_server.mcp_reply({'jsonrpc': '2.0', 'id': ident, 'method': method, **({'params': params} if params else {})})

        def call(tool, **args):
            result = rpc('tools/call', {'name': tool, 'arguments': args})['result']
            return result['isError'], result['content'][0]['text']

        hello = rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'test', 'version': '0'}})['result']
        self.assertEqual(hello['protocolVersion'], '2025-06-18')
        self.assertEqual(hello['serverInfo']['name'], 'fuck_data_brokers')
        self.assertIsNone(mcp_server.mcp_reply({'jsonrpc': '2.0', 'method': 'notifications/initialized'}))
        tools = rpc('tools/list')['result']['tools']
        self.assertEqual([t['name'] for t in tools], [t[0] for t in mcp_server.TOOLS])
        for tool in tools:
            self.assertEqual(tool['inputSchema']['type'], 'object')
        self.assertEqual(rpc('nope')['error']['code'], -32601)
        failed, text = call('fdb_write_letters')
        self.assertTrue(failed)
        self.assertIn('setup', text)
        failed, _ = call('fdb_setup', name='Avery Exampleton', email='avery@example.com', place='canada_other')
        self.assertFalse(failed)
        failed, _ = call('fdb_add_broker', name='Example Broker', email='privacy@broker.example.com')
        self.assertFalse(failed)
        send_page = Path(self.folder.name) / 'outbox' / 'send.html'
        self.assertFalse(send_page.exists())
        failed, text = call('fdb_write_letters')
        letters = json.loads(text)
        self.assertEqual(letters['written'], 1)
        self.assertTrue(letters['send_page'].endswith('send.html'))
        self.assertTrue(send_page.exists())
        ref = letters['letters'][0]['ref']
        self.assertEqual(json.loads(call('fdb_mark_sent', refs='all')[1])['marked_sent'], [ref])
        failed, text = call('fdb_read_reply', ref=ref, text='We are unable to process your request.')
        self.assertFalse(failed)
        self.assertEqual(json.loads(text)['kind'], 'refused')
        self.assertEqual(json.loads(call('fdb_status')[1])['requests'], 1)
        self.assertTrue(call('fdb_read_reply', ref='req-nope', text='x')[0])

    def test_letters_and_forms_get_the_broker_list_when_there_is_none_yet(self):
        self.person('california')
        listed = {'ca-9001': {'name': 'Example Broker 1', 'email': 'privacy@broker-one.example.com', 'rights_url': '', 'website': '', 'source': 'ca'}}
        for tool in ('fdb_write_letters', 'fdb_forms'):
            self.state.update(brokers={}, requests={})
            storage.save(self.state)
            with self.subTest(tool=tool), mock.patch.object(mcp_server.roster, 'load_brokers', side_effect=lambda state: state['brokers'].update(json.loads(json.dumps(listed)))) as load:
                answer = mcp_server.answer_to({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': tool, 'arguments': {}}})
                self.assertFalse(answer['result'].get('isError'), answer)
                load.assert_called_once()
                if tool == 'fdb_write_letters':
                    self.assertEqual(json.loads(answer['result']['content'][0]['text'])['written'], 1)

    def test_an_ai_can_read_the_mailbox_over_mcp_only_with_the_persons_app_password(self):
        def call(tool, **args):
            result = mcp_server.mcp_reply({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': tool, 'arguments': args}})['result']
            return result['isError'], result['content'][0]['text']

        self.assertIn('fdb_check_inbox', [tool[0] for tool in mcp_server.TOOLS])
        request = self.sent_request('california')
        storage.save(self.state)
        looked = []

        def fake_inbox(state, password=None, connect=None, missing=None, interactive=False, report=None):
            looked.append(password)
            state['read'] = ['<one@example.com>']
            return [{'ref': request['ref'], 'broker': 'Example Broker 1', 'kind': 'wants_id', 'meaning': 'They want ID.', 'answer': {'subject': 'Re: x', 'body': 'No.'}},
                    {'ref': request['ref'], 'broker': 'Example Broker 1', 'kind': 'stranger', 'meaning': 'Someone else wrote.', 'answer': None}]

        with mock.patch.object(inbound, 'inbox', fake_inbox):
            failed, text = call('fdb_check_inbox')
            self.assertTrue(failed, 'without the person\'s app password the mailbox is not touched')
            self.assertIn('FDB_SMTP_PASS', text)
            self.assertEqual(looked, [])
            os.environ['FDB_SMTP_PASS'] = 'app-password-for-test'
            self.addCleanup(os.environ.pop, 'FDB_SMTP_PASS', None)
            failed, text = call('fdb_check_inbox')
        self.assertFalse(failed)
        result = json.loads(text)
        self.assertEqual(looked, [None], 'the password comes from the environment, never from the AI')
        self.assertEqual(result['new_replies'], 2)
        self.assertEqual([item['kind'] for item in result['replies']], ['wants_id', 'stranger'])
        self.assertTrue(result['send_page'].endswith('send.html'))
        self.assertTrue((Path(self.folder.name) / 'outbox' / 'send.html').exists(), 'an answer was written, so the send page is offered')
        self.assertIn('not sent', result['next'])
        self.assertEqual(storage.load()['read'], ['<one@example.com>'], 'what was read is remembered, so nothing is read twice')
        self.assertNotIn('app-password-for-test', json.dumps(storage.load()))
        with mock.patch.object(tracker, 'routine', lambda state, limit=20, send=False, read=False: {'read': read, 'send': send}):
            self.assertEqual(json.loads(call('fdb_routine', read_inbox='yes')[1]), {'read': True, 'send': False}, 'the routine reads when asked and still never sends')
            self.assertEqual(json.loads(call('fdb_routine')[1]), {'read': False, 'send': False})

    def test_mcp_mark_sent_all_records_queued_follow_up_mail_and_drafts(self):
        request = self.sent_request('california')
        ref = request['ref']
        draft = tracker.prepare(self.state, 1)[0]
        self.state['brokers']['form-a'] = {'name': 'Alpha Forms Inc', 'email': '', 'website': 'https://form-a.example.com'}
        form_req = tracker.prepare_forms(self.state, 1)[0]
        request['due_at'] = clock.now() - 1
        tracker.chase(self.state)
        storage.save(self.state)
        result = mcp_server.mcp_reply({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'fdb_mark_sent', 'arguments': {'refs': 'all'}}})['result']
        self.assertFalse(result['isError'])
        marked = json.loads(result['content'][0]['text'])['marked_sent']
        self.assertEqual(marked, [draft['ref'], ref + ' (reminder)'])
        after = storage.load()
        self.assertEqual(after['mail'], [])
        self.assertEqual(after['requests'][draft['ref']]['state'], 'sent')
        self.assertEqual(after['requests'][form_req['ref']]['state'], 'draft')
        self.assertTrue(any('Reminder sent.' in entry for entry in after['requests'][ref]['log']))

    def test_mcp_mark_sent_takes_a_list_and_refuses_an_unknown_reference(self):
        self.person()
        first, second = tracker.prepare(self.state, 2)
        storage.save(self.state)

        def mark(refs):
            result = mcp_server.mcp_reply({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'fdb_mark_sent', 'arguments': {'refs': refs}}})['result']
            return result['isError'], result['content'][0]['text']

        failed, text = mark(first['ref'] + ', req-nope')
        self.assertTrue(failed)
        self.assertIn('No request with reference req-nope', text)
        self.assertEqual({r['state'] for r in storage.load()['requests'].values()}, {'draft'})
        failed, text = mark([first['ref'], second['ref']])
        self.assertFalse(failed)
        self.assertEqual(json.loads(text)['marked_sent'], [first['ref'], second['ref']])

    def test_mcp_serve_reads_utf8_even_when_stdin_uses_a_legacy_code_page(self):
        # On Windows without UTF-8 mode, piped stdin defaults to a legacy code page such as cp1252.
        # MCP stdio messages are UTF-8: umlauts must not become mojibake, bytes undefined in cp1252
        # (such as 0x81 in CJK UTF-8) must decode cleanly, and bad UTF-8 must not crash the server.
        setup_req = json.dumps({
            'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
            'params': {'name': 'fdb_setup', 'arguments': {
                'name': 'Avery M\u00fcller', 'email': 'avery@example.com',
                'city': 'M\u00fcnchen', 'country': 'Deutschland', 'place': 'germany',
            }},
        }, ensure_ascii=False).encode('utf-8')
        cjk_req = json.dumps({
            'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
            'params': {'name': 'fdb_add_broker', 'arguments': {
                'name': '\u4f01\u67e5\u67e5', 'email': 'privacy@broker.example.com',
            }},
        }, ensure_ascii=False).encode('utf-8')
        ping_req = json.dumps({'jsonrpc': '2.0', 'id': 3, 'method': 'ping'}).encode('utf-8')
        payload = b'\r\n' + setup_req + b'\n' + cjk_req + b'\n' + b'\xff\xfe\n' + ping_req + b'\n'
        stdin = io.TextIOWrapper(io.BytesIO(payload), encoding='cp1252')
        stdout = io.StringIO()
        with mock.patch.object(sys, 'stdin', stdin), contextlib.redirect_stdout(stdout):
            mcp_server.mcp_serve()
        replies = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual([r['id'] for r in replies], [1, 2, None, 3])
        self.assertFalse(replies[0]['result']['isError'])
        saved = storage.load()
        self.assertEqual(saved['profile']['name'], 'Avery M\u00fcller')
        self.assertEqual(saved['profile']['city'], 'M\u00fcnchen')
        self.assertFalse(replies[1]['result']['isError'])
        self.assertIn('\u4f01\u67e5\u67e5', [b['name'] for b in saved['brokers'].values()])
        self.assertEqual(replies[2]['error']['code'], -32700)
        self.assertEqual(replies[3]['result'], {})

    def test_mcp_serve_still_works_with_a_text_stream_without_a_buffer(self):
        stdin = io.StringIO('\n' + json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}) + '\n')
        stdout = io.StringIO()
        with mock.patch.object(sys, 'stdin', stdin), contextlib.redirect_stdout(stdout):
            mcp_server.mcp_serve()
        self.assertEqual(json.loads(stdout.getvalue()), {'jsonrpc': '2.0', 'id': 1, 'result': {}})
