"""Who you are and where you live: the details a letter carries and the setup that asks for them."""

import contextlib
import io
from unittest import mock

from fuck_data_brokers import commands, errors, laws, mcp_server, person, storage, templates

from .support import FdbCase


class ProfileTests(FdbCase):
    def test_profile_rejects_nonsense_and_keeps_only_the_minimum(self):
        for name, email, place in [('  ', 'avery@example.com', 'california'), (None, 'avery@example.com', 'other'), ('-', 'avery@example.com', 'other'), ('42', 'avery@example.com', 'other'),
                                   ('Avery Exampleton', 'nope', 'california'), ('Avery Exampleton', 'avery@example.com', 'mars')]:
            with self.assertRaises(errors.Oops):
                person.set_profile(self.state, name, email, '', '', '', place)
        profile = person.set_profile(self.state, '  Avery   Exampleton ', 'avery@example.com', 'Sampleville', 'CA', 'USA', 'california')
        self.assertEqual(profile['name'], 'Avery Exampleton')
        self.assertEqual(sorted(profile), ['city', 'country', 'email', 'name', 'place', 'region'], 'no street, birthday or ID is ever stored')
        with self.assertRaises(errors.Oops):
            person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', '', '', '', 'california', 'nope')
        with self.assertRaises(errors.Oops):
            person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', '', '', '', 'california', 'avery@example.com')
        both = person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Sampleville', 'CA', 'USA', 'california', 'avery.other@example.com')
        self.assertEqual(both['email2'], 'avery.other@example.com')
        self.assertIn('Other email address: avery.other@example.com', '\n'.join(templates.details(both)))
        self.assertEqual(person.own_emails(both), ['avery@example.com', 'avery.other@example.com'])
        cleared = person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Sampleville', 'CA', 'USA', 'california', '')
        self.assertNotIn('email2', cleared)

    def test_legal_names_can_be_written_without_spaces(self):
        for name in ('Avery', '示例'):
            with self.subTest(name=name):
                profile = person.set_profile(self.state, name, 'person@example.com', '', '', '', 'other')
                self.assertEqual(profile['name'], name)
                self.assertIn('  Full legal name: ' + name, templates.details(profile))

    def test_more_than_brokers_lists_only_steps_for_where_the_person_lives_each_with_its_official_page(self):
        seen = set()
        for place in laws.PLACES:
            person.set_profile(self.state, 'Sample Person', 'sample@example.com', 'Town', '', '', place)
            steps = person.more(self.state)
            seen.update(steps)
            self.assertTrue(all('https://' in step for step in steps), place)
            self.assertEqual(bool(steps), place not in ('brazil', 'switzerland', 'mexico', 'south_africa', 'japan', 'chile', 'argentina', 'colombia', 'ecuador', 'peru', 'uruguay', 'israel', 'other'), place)
        self.assertEqual(len(seen), len(person.MORE))
        self.assertTrue(all(place in laws.PLACES for places, _ in person.MORE for place in places))
        person.set_profile(self.state, 'Sample Person', 'sample@example.com', 'Town', '', '', 'uk')
        self.assertTrue(all('Do Not Call' not in step and 'credit' not in step.lower() for step in person.more(self.state)))

    def test_international_setup_keeps_location_optional_and_jurisdiction_explicit(self):
        for country, region_label, region in (
            ('U.K.', 'County or local area', 'Norfolk'),
            ('Canada', 'Province or territory', 'Québec'),
            ('Australia', 'State or territory', 'Victoria'),
            ('日本', 'Prefecture', '東京都'),
            ('Singapore', 'County, province, state or other region', ''),
        ):
            with self.subTest(country=country):
                state = {}
                prompts = []
                answers = iter(['Example Person', 'tester@example.org', '', country, '', region, 'other'])

                def respond(prompt):
                    prompts.append(prompt)
                    return next(answers)

                with mock.patch('builtins.input', respond), contextlib.redirect_stdout(io.StringIO()):
                    commands.do_setup(state)
                self.assertTrue(any(region_label + ' (optional)' in prompt for prompt in prompts))
                profile = state['profile']
                self.assertEqual((profile['country'], profile['region'], profile['place']), (country, region, 'other'))
                answers = iter(['', '', '', '-', '-', '-', ''])
                with mock.patch('builtins.input', respond), contextlib.redirect_stdout(io.StringIO()):
                    commands.do_setup(state)
                self.assertEqual(templates.where(state['profile']), '')

    def test_setup_asks_again_when_someone_says_they_live_everywhere(self):
        answers = iter(['Avery Exampleton', 'avery@example.com', '', '', '', '', 'everywhere', 'the moon', '4'])
        shown = io.StringIO()
        with mock.patch('builtins.input', lambda prompt='': next(answers)), contextlib.redirect_stdout(shown):
            commands.do_setup(self.state)
        self.assertEqual(self.state['profile']['place'], 'canada_other')
        self.assertEqual(self.state['profile']['name'], 'Avery Exampleton', 'nothing they typed was thrown away')
        self.assertIn('Pick one number from the list', shown.getvalue())
        # A missing name on a fresh profile keeps the other answers and asks again.
        self.state['profile'] = None
        answers = iter(['', 'avery@example.com', '', '', '', '', str(list(laws.PLACES).index('other') + 1), 'Avery Exampleton', '', '', '', '', '', ''])
        with mock.patch('builtins.input', lambda prompt='': next(answers)), contextlib.redirect_stdout(io.StringIO()):
            commands.do_setup(self.state)
        self.assertEqual((self.state['profile']['name'], self.state['profile']['place']), ('Avery Exampleton', 'other'))

    def test_a_californian_is_told_about_the_states_own_service(self):
        answers = iter(['Avery Exampleton', 'avery@example.com', '', '', '', '', '1'])
        with mock.patch('builtins.input', lambda prompt='': next(answers)), contextlib.redirect_stdout(io.StringIO()) as shown:
            commands.do_setup(self.state)
        self.assertIn('https://privacy.ca.gov/drop/', shown.getvalue())
        self.assertIn('every 45 days', shown.getvalue())
        answers = iter(['Avery Exampleton', 'avery@example.com', 'avery.other@example.com', '', '', '', '6'])
        with mock.patch('builtins.input', lambda prompt='': next(answers)), contextlib.redirect_stdout(io.StringIO()) as shown:
            commands.do_setup(self.state)
        self.assertNotIn('DROP', shown.getvalue())
        self.assertEqual(self.state['profile']['email2'], 'avery.other@example.com')
        self.assertIn('both email addresses', shown.getvalue())
        storage.save(self.state)
        result = mcp_server.mcp_reply({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'fdb_setup', 'arguments': {'name': 'Avery Exampleton', 'email': 'avery@example.com', 'place': 'california'}}})['result']
        self.assertIn('privacy.ca.gov/drop', result['content'][0]['text'])
