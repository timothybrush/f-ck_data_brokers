"""A domain only you use: letters also ask for records under any other address at it."""

import contextlib
import io
from unittest import mock

from fuck_data_brokers import commands, errors, inbound, mcp_server, person, roster, storage, templates, tracker

from .support import REGISTRY, FdbCase

NOTE = 'This request also covers records under any other email address ending in @example.org'


class OwnDomainTests(FdbCase):
    def profile(self, own_domain='example.org', place='california', email='avery@example.org', **more):
        return person.set_profile(self.state, 'Avery Exampleton', email, '', '', '', place, own_domain=own_domain, **more)

    def setup_with(self, *answers):
        answers = iter(answers)
        with mock.patch('builtins.input', lambda prompt='': next(answers)), contextlib.redirect_stdout(io.StringIO()) as shown:
            commands.do_setup(self.state)
        self.assertEqual(list(answers), [], 'every answer was asked for')
        return shown.getvalue()

    def refused(self, domain, why, **more):
        """The question and saving refuse the same domain with the same words."""
        email = more.pop('email', 'avery@example.org')
        wrong = person.slip('own_domain', domain, email, more.get('email2', ''), more.get('reply_only', False), more.get('alias_domain', ''))
        self.assertIn(why, wrong, domain)
        with self.assertRaises(errors.Oops) as problem:
            self.profile(domain, email=email, **more)
        self.assertEqual(str(problem.exception), wrong)

    def test_letters_ask_for_it_only_when_you_gave_one(self):
        self.profile('')
        self.assertNotIn('own_domain', self.state['profile'])
        roster.import_registry(self.state, REGISTRY)
        letter = tracker.prepare(self.state, 1)[0]
        self.assertNotIn('only person who uses', letter['body'])
        self.profile()
        self.assertEqual(tracker.redraft(self.state), [letter['ref']], 'an unsent letter is written again with it')
        self.assertIn(NOTE, self.state['requests'][letter['ref']]['body'])

    def test_it_is_not_listed_as_an_address(self):
        profile = self.profile(email2='old@example.net')
        self.assertEqual(person.lookup_emails(profile), ['avery@example.org', 'old@example.net'])
        self.assertFalse(any('ending in' in line for line in templates.details(profile)))

    def test_it_must_be_a_domain_one_of_your_addresses_is_at(self):
        for written in ('example.org', '@example.org', '*@Example.ORG '):
            self.assertEqual(person.slip('own_domain', written, 'avery@example.org'), '')
            self.assertEqual(self.profile(written)['own_domain'], 'example.org')
        self.assertEqual(self.profile(email='avery@example.com', email2='a@example.net, b@Example.org')['own_domain'], 'example.org')
        for other in ('example.net', 'mail.example.org', 'ample.org'):
            self.refused(other, 'None of the email addresses you gave is at ' + other)
        for wrong in ('y', 'avery@example.org', 'example'):
            self.refused(wrong, 'does not look like a domain')

    def test_a_domain_other_people_use_is_refused_even_with_an_address_there(self):
        for shared in ('gmail.com', 'web.de', 'gmx.de', 't-online.de', 'yahoo.co.uk', 'hotmail.co.uk', 'outlook.de', 'fastmail.com', 'pm.me', 'mac.com', 'comcast.net', 'orange.fr'):
            self.refused(shared, 'Other people have addresses at ' + shared, email='avery@' + shared)
        for ending in ('co.uk', 'com.au', 'or.at', 'co.jp'):
            self.refused(ending, 'Many domains end in ' + ending, email='avery@' + ending)
        self.assertLessEqual(inbound.SHARED_MAIL, person.PROVIDERS)

    def test_a_school_or_government_domain_is_refused_even_with_an_address_there(self):
        for shared in ('example.edu', 'students.example.edu', 'example.ac.uk', 'example.edu.au', 'example.gov', 'example.gov.uk', 'example.gob.mx', 'example.mil', 'example.mil.pl',
                       'example.sch.uk', 'example.nhs.uk'):
            self.refused(shared, 'Other people have addresses at ' + shared, email='avery@' + shared)
        for own in ('example.ac', 'edu.example.com', 'gov.example.org', 'education.example.net', 'example.academy', 'example.co.uk'):
            self.assertEqual(person.slip('own_domain', own, 'avery@' + own), '', own)
            self.assertEqual(self.profile(own, email='avery@' + own)['own_domain'], own)

    def test_it_is_refused_where_letters_are_sent_from(self):
        # One paragraph would ask for every address there, and the next would say that one of them is not in the records.
        self.refused('example.org', 'Your letters are sent from an address at example.org', reply_only=True, email2='old@example.org')
        self.refused('example.org', 'Your letters are sent from an address at example.org', alias_domain='example.org')
        self.assertEqual(self.profile(email='new@example.com', email2='old@example.org', reply_only=True)['own_domain'], 'example.org')
        self.assertEqual(self.profile(alias_domain='optout.example.org')['own_domain'], 'example.org')

    def test_setup_asks_again_at_its_own_question_and_a_dash_clears_it(self):
        shown = self.setup_with('Avery Exampleton', 'avery@example.org', '', '', 'y', 'gmail.com', 'example.net', 'example.org', '', '', '', '1')
        self.assertIn('does not look like a domain, such as example.com. Press Enter to leave it blank.', shown)
        self.assertIn('Other people have addresses at gmail.com', shown)
        self.assertIn('None of the email addresses you gave is at example.net', shown)
        self.assertNotIn('Try again', shown)
        self.assertIn('any other address at example.org', shown)
        self.assertEqual(self.state['profile']['own_domain'], 'example.org')
        # Another address makes the saved domain wrong: Enter cannot keep it, and setup says how to clear it.
        shown = self.setup_with('', 'avery@example.com', '', '', '', '-', '', '', '', '')
        self.assertIn('Type - to clear it.', shown)
        self.assertNotIn('own_domain', self.state['profile'])

    def test_an_assistant_cannot_choose_or_drop_it(self):
        self.profile()
        storage.save(self.state)

        def call(**more):
            arguments = {'name': 'Avery Exampleton', 'email': 'avery@example.org', 'place': 'california', **more}
            return mcp_server.mcp_reply({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'fdb_setup', 'arguments': arguments}})['result']
        answer = call(own_domain='example.net', email2='a@example.net')
        self.assertTrue(answer['isError'])
        self.assertIn('Only the person can say which domain nobody else uses', answer['content'][0]['text'])
        for same in ({}, {'own_domain': '@example.org'}):  # left out or repeated, it stays as the person set it
            self.assertFalse(call(**same)['isError'])
            self.assertEqual(storage.load()['profile']['own_domain'], 'example.org')

    def test_a_german_letter_is_still_the_reviewed_text(self):
        self.profile(place='eu')
        self.state['profile']['language'] = 'de'
        broker = {'name': 'Example Adressen', 'email': 'datenschutz@example.net', 'language': 'de'}
        body = templates.first_letter(self.state['profile'], broker, 'gdpr', 'req-1a2b3c4d')[1]
        self.assertIn('Sehr geehrte Damen und Herren', body)
        self.assertNotIn('Domain', body)
        self.assertIn('Letters in German do not yet.', self.setup_with('', '', '', '', '', '', '', '', ''))
