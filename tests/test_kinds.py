"""The type of each company, and the ways it takes an opt-out."""

import contextlib
import io
import json
from unittest import mock

from fuck_data_brokers import addresses, cli, errors, kinds, mcp_server, prompts, registry, roster, storage, tracker

from .support import FdbCase


class KindsTests(FdbCase):
    def setUp(self):
        super().setUp()
        self.bundled = json.loads(registry.BUNDLED_LIST.read_text(encoding='utf-8'))['brokers']
        self.person('california')
        pick = ('ca-1170', 'ca-1052', 'ca-1053', 'more-alumni-us', 'more-datagma', 'more-criminalregistry-org')
        self.state['brokers'] = {key: self.bundled[key] for key in pick}

    def run_cli(self, *args):
        storage.save(self.state)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(prompts, 'ask', return_value='y'):
            self.assertEqual(cli.main(list(args)), 0, out.getvalue())
        self.state = storage.load()
        return out.getvalue()

    def test_the_shipped_types_fit_the_shipped_list(self):
        data = kinds.shipped()
        self.assertEqual(set(data), {'about', 'listing', 'not_read', 'types'})
        self.assertLessEqual(set(data['types'].values()), set(kinds.TYPES) - {'unsorted'})
        self.assertLessEqual(set(data['not_read']), set(data['types']))
        for key in data['types']:
            self.assertFalse(self.bundled.get(key, {}).get('business'), key + ' is work-contacts already')
        for key, page in data['listing'].items():
            self.assertIn('listing', kinds.optout(key, self.bundled[key]), key)
            self.assertTrue(page.startswith('https://'), key)

    def test_every_company_has_a_type_and_a_way_in(self):
        fixes = json.loads((storage.DATA / 'more_brokers.json').read_text(encoding='utf-8'))
        usable = registry.usable(self.bundled, fixes)
        for key, broker in usable.items():
            self.assertIn(kinds.kind(key, broker), kinds.TYPES, key)
            self.assertTrue(kinds.optout(key, broker), key + ' has no way in')
        total = kinds.count(usable)
        self.assertEqual(sum(total['types'].values()), len(usable))
        self.assertLess(total['types']['unsorted'], 100)
        for key, broker in usable.items():
            if broker.get('business'):
                self.assertEqual(kinds.kind(key, broker), 'work-contacts', key)

    def test_flags_that_were_read_again(self):
        self.assertNotIn('business', self.bundled['more-amazinghiring'], 'it builds profiles of people from public sources, not only of their job')
        for key in ('more-bedirect-kg', 'more-rb-information-services'):
            self.assertTrue(self.bundled[key]['business'], key + ' says it serves business customers only')

    def test_a_type_narrows_and_never_opens_a_door(self):
        made = tracker.prepare(self.state, kind='work-contacts')
        self.assertEqual({r['broker'] for r in made}, {'ca-1052'}, 'a seller of work contacts off the registries waits for "business on"')
        self.assertEqual(tracker.prepare(self.state, kind='platform'), [])
        self.state['business'] = True
        self.assertEqual({r['broker'] for r in tracker.prepare(self.state, kind='work contacts')}, {'more-datagma'})

    def test_an_unknown_type_never_means_everything(self):
        for call in (lambda: tracker.prepare(self.state, kind='peple'), lambda: roster.find_brokers(self.state, kind='peple'), lambda: roster.find_brokers(self.state, way='fax')):
            self.assertRaises(errors.Oops, call)
        self.assertEqual(self.state['requests'], {})

    def test_find_by_type_and_by_way_in(self):
        self.assertEqual({b['name'] for b in roster.find_brokers(self.state, way='listing')['brokers']}, {'Whitepages, Inc', 'Alumni US'})
        shown = self.run_cli('find', '--type', 'people-search')
        self.assertIn('Whitepages, Inc', shown)
        self.assertIn('[people-search; email, listing]', shown)
        self.assertNotIn('Lusha', shown)
        self.assertIn('people-search', self.run_cli('types'))

    def test_the_same_filters_over_mcp(self):
        storage.save(self.state)
        found = mcp_server.run_tool('fdb_find_brokers', {'type': 'people-search'})
        self.assertEqual({b['name'] for b in found['brokers']}, {'Whitepages, Inc', 'Alumni US'})
        forms = mcp_server.run_tool('fdb_forms', {'type': 'people-search'})
        self.assertNotIn('Lusha', json.dumps(forms))

    def test_letters_and_forms_by_type_from_the_command_line(self):
        self.run_cli('letters', '--type', 'people-search')
        self.run_cli('forms', '--type', 'people-search')
        wrote = {r['broker'] for r in self.state['requests'].values()}
        self.assertEqual(wrote, {'ca-1170', 'more-alumni-us'})
        for request in self.state['requests'].values():
            broker = self.state['brokers'][request['broker']]
            self.assertEqual(request.get('via') == 'form', not broker['email'])
            self.assertTrue(broker['email'] or addresses.form_url(broker))

    def test_one_type_from_draft_to_answer(self):
        """The whole way: draft by type, send, read the answer, and see where it stands."""
        self.run_cli('letters', '--type', 'people-search')
        seen, server, no_wait = self.mail_server()
        with server, no_wait, mock.patch.dict('os.environ', {'FDB_SMTP_PASS': 'x', 'FDB_SMTP_HOST': 'smtp.example.com'}):
            self.run_cli('send')
        self.assertEqual(len(seen['messages']), 1)
        request, = self.state['requests'].values()
        self.assertEqual((request['broker'], request['state']), ('ca-1170', 'sent'))
        answer = self.home_file('answer.txt', 'We have deleted your personal information. ' + request['ref'])
        self.run_cli('reply', request['ref'], answer)
        self.assertEqual(self.state['requests'][request['ref']]['state'], 'done')
        self.assertIn('already asked', self.run_cli('find', '--type', 'people-search'))

    def home_file(self, name, text):
        file = storage.home() / name
        file.write_text(text, encoding='utf-8')
        return str(file)
