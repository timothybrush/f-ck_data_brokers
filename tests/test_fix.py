"""A broker the list has wrong, corrected by the person: the correction outlasts every reading of the list."""

import contextlib
import io
from pathlib import Path

from fuck_data_brokers import cli, errors, mcp_server, records, replies, roster, storage, tracker

from .support import FdbCase


class FixTest(FdbCase):

    def key(self, name):
        return next(key for key, b in self.state['brokers'].items() if b['name'] == name)

    def test_a_correction_outlasts_every_reading_of_the_list(self):
        self.person()
        key = self.key('Example Broker 7')
        listed = dict(self.state['brokers'][key])
        done = roster.fix_broker(self.state, 'example broker 7', email='Requests@Broker7.example.com', page='broker7.example.com/privacy-request')
        self.assertEqual(done['fixed'], {'email': 'requests@broker7.example.com', 'rights_url': 'https://broker7.example.com/privacy-request'})
        for _ in range(2):
            roster.take(self.state, {key: listed})
            broker = self.state['brokers'][key]
            self.assertEqual((broker['email'], broker['rights_url']), ('requests@broker7.example.com', 'https://broker7.example.com/privacy-request'))
        # Undone, the list is believed again the next time it is read.
        roster.fix_broker(self.state, 'example broker 7', undo=True)
        self.assertNotIn(key, self.state['fixed'])
        roster.take(self.state, {key: listed})
        self.assertEqual(self.state['brokers'][key]['email'], listed['email'])

    def test_a_correction_changes_only_what_it_names(self):
        self.person()
        key = self.key('Example Broker 7')
        listed = dict(self.state['brokers'][key])
        roster.fix_broker(self.state, 'Example Broker 7', page='https://broker7.example.com/privacy-request')
        roster.take(self.state, {key: {**listed, 'email': 'dpo@broker7.example.com'}})
        broker = self.state['brokers'][key]
        self.assertEqual(broker['email'], 'dpo@broker7.example.com', 'a list that changes the address it was not corrected on is believed')
        self.assertEqual(broker['rights_url'], 'https://broker7.example.com/privacy-request')

    def test_a_whole_name_wins_and_an_unclear_one_changes_nothing(self):
        self.person()
        # "Example Broker 1" is in "Example Broker 10" to "Example Broker 19" as well: the whole name picks the one.
        self.assertEqual(roster.fix_broker(self.state, 'Example Broker 1', email='dpo@broker1.example.com')['broker'], 'Example Broker 1')
        with self.assertRaises(errors.Oops) as said:
            roster.fix_broker(self.state, 'broker 2', email='dpo@broker2.example.com')
        self.assertIn('11 match', str(said.exception))
        with self.assertRaises(errors.Oops):
            roster.fix_broker(self.state, 'nobody at all', email='dpo@nobody.example.com')
        with self.assertRaises(errors.Oops):
            roster.fix_broker(self.state, 'Example Broker 3', email='not an address')
        with self.assertRaises(errors.Oops):
            roster.fix_broker(self.state, 'Example Broker 3', page='not a page')
        with self.assertRaises(errors.Oops):
            roster.fix_broker(self.state, 'Example Broker 3')
        self.assertEqual(list(self.state['fixed']), [self.key('Example Broker 1')])

    def test_an_unsent_letter_goes_to_the_corrected_address(self):
        self.person()
        tracker.accept_letters_warning(self.state)
        request = tracker.prepare(self.state, 1, match='Example Broker 7')[0]
        done = roster.fix_broker(self.state, 'Example Broker 7', email='requests@broker7.example.com')
        self.assertEqual(done['readdressed'], [request['ref']])
        self.assertEqual(request['state'], 'draft')
        self.assertIn('To: requests@broker7.example.com', Path(request['draft']).read_text(encoding='utf-8'))
        self.assertEqual([item['to'] for item in records.unsent(self.state)], ['requests@broker7.example.com'])

    def test_a_letter_sent_to_the_wrong_address_goes_again_and_one_that_was_answered_does_not(self):
        self.person()
        tracker.accept_letters_warning(self.state)
        unanswered, answered = tracker.prepare(self.state, 2, match='Example Broker 2')[:2]
        tracker.mark_sent(self.state, [unanswered['ref'], answered['ref']])
        replies.read_reply(self.state, answered['ref'], 'We have received your request and will respond within 45 days.')
        self.assertEqual(answered['state'], 'acknowledged')
        for request in (unanswered, answered):
            name = self.state['brokers'][request['broker']]['name']
            roster.fix_broker(self.state, name, email='requests@' + name.split()[-1] + '.example.com')
        self.assertEqual(unanswered['state'], 'draft')
        self.assertIn('the same letter is ready to go there', unanswered['log'][-1])
        self.assertIn('To: requests@', Path(unanswered['draft']).read_text(encoding='utf-8'))
        self.assertEqual(answered['state'], 'acknowledged', 'a broker that answered got the letter')

    def test_a_correction_wins_over_an_address_a_reply_named(self):
        request = self.sent_request('california')
        key = request['broker']
        listed = dict(self.state['brokers'][key])
        domain = listed['email'].split('@')[1]
        self.assertEqual(replies.read_reply(self.state, request['ref'], 'This mailbox is not monitored. Please send your request to requests@' + domain + ' instead.')['kind'], 'moved')
        roster.fix_broker(self.state, self.state['brokers'][key]['name'], email='dpo@' + domain)
        roster.take(self.state, {key: listed})
        broker = self.state['brokers'][key]
        self.assertEqual((broker['email'], 'moved_to' in broker), ('dpo@' + domain, False))
        self.assertIn('To: dpo@' + domain, Path(request['draft']).read_text(encoding='utf-8'))

    def test_fix_from_the_command_line_is_saved(self):
        self.person()
        storage.save(self.state)
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(cli.main(['fix', 'Example Broker 7', '--email', 'requests@broker7.example.com']), 0)
        self.assertIn('Example Broker 7: email requests@broker7.example.com. Kept every time the list is read.', shown.getvalue())
        loaded = storage.load()
        key = next(key for key, b in loaded['brokers'].items() if b['name'] == 'Example Broker 7')
        self.assertEqual(loaded['fixed'][key], {'email': 'requests@broker7.example.com'})
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(cli.main(['fix', 'Example Broker 7', '--undo']), 0)
        self.assertIn('your correction is dropped', shown.getvalue())
        self.assertEqual(storage.load()['fixed'], {})

    def test_an_assistant_cannot_correct_an_address(self):
        # An address an assistant gives has not been seen by the person (add_broker's "unseen"); a correction is made by the person only.
        self.assertNotIn('fdb_fix_broker', [tool['name'] for tool in mcp_server.mcp_reply({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})['result']['tools']])
