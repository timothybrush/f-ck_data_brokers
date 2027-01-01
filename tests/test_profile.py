"""Who you are and where you live: the details a letter carries and the setup that asks for them."""

import contextlib
import io
import json
import time
from pathlib import Path
from unittest import mock

from fuck_data_brokers import cli, commands, coverage, errors, laws, mcp_server, person, regions, storage, templates, tracker

from .support import FdbCase


def mcp_call(tool, **args):
    """One tool call the way an AI makes it: the state is read from and saved to disk, as in real use."""
    result = mcp_server.mcp_reply({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': tool, 'arguments': args}})['result']
    return json.loads(result['content'][0]['text']), result['isError']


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

    def test_new_details_reach_every_letter_that_has_not_gone_out(self):
        # Issue #52: someone moving to a new mailbox had hundreds of letters already written with the old one.
        self.person()
        first = tracker.prepare(self.state, 3)
        tracker.mark_sent(self.state, [first[0]['ref']])
        gone = dict(self.state['requests'][first[0]['ref']])
        storage.save(self.state)
        result, _ = mcp_call('fdb_setup', name='Avery Exampleton', email='avery.new@example.net', email2='avery@example.com', city='Newtown', place='california')
        self.state = storage.load()
        self.assertEqual(sorted(result['rewritten']), sorted(r['ref'] for r in first[1:]))
        for ref in result['rewritten']:
            request = self.state['requests'][ref]
            self.assertIn('Email address: avery.new@example.net', request['body'])
            self.assertIn('Other email address: avery@example.com', request['body'])
            self.assertNotIn('Sampleville', request['body'])
            self.assertIn('avery.new@example.net', Path(request['draft']).read_text(encoding='utf-8'), 'the .eml draft too')
        self.assertEqual(self.state['requests'][first[0]['ref']]['body'], gone['body'], 'a letter that went out is history')
        again, _ = mcp_call('fdb_setup', name='Avery Exampleton', email='avery.new@example.net', email2='avery@example.com', city='Newtown', place='california')
        self.assertEqual(again['rewritten'], [], 'the same details change nothing')

    def test_the_form_waiting_after_a_bounce_takes_new_details_but_a_form_after_a_sent_letter_keeps_its_history(self):
        self.person()
        bounced, answered = tracker.prepare(self.state, 2)
        bounced.update(state='form', via='form', body=templates.form_text(self.state['profile'], bounced['law'], bounced['ref']))
        tracker.mark_sent(self.state, [answered['ref']])
        answered.update(state='form', via='form', body=templates.form_text(self.state['profile'], answered['law'], answered['ref']))
        kept = answered['body']
        storage.save(self.state)
        result, _ = mcp_call('fdb_setup', name='Avery Q. Exampleton', email='avery@example.com', place='california')
        self.assertEqual(result['rewritten'], [bounced['ref']])
        self.state = storage.load()
        self.assertIn('Avery Q. Exampleton', self.state['requests'][bounced['ref']]['body'], 'a form text carries the name')
        self.assertEqual(self.state['requests'][answered['ref']]['body'], kept)

    def test_moving_rewrites_waiting_letters_under_the_new_law_and_drops_brokers_that_hold_no_one_there(self):
        self.person()
        made = tracker.prepare(self.state, 2)
        local = made[1]['broker']
        self.state['brokers'][local]['only'] = ['california']
        storage.save(self.state)
        mcp_call('fdb_setup', name='Avery Exampleton', email='avery@example.com', place='uk')
        self.state = storage.load()
        request = self.state['requests'][made[0]['ref']]
        self.assertEqual(request['law'], person.law_of(self.state))
        self.assertIn(laws.LAW_TEXT[request['law']], request['body'])
        self.assertNotIn(made[1]['ref'], self.state['requests'], 'a draft to a California-only broker is dropped once you live elsewhere')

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
            self.assertEqual(bool(steps), place in laws.US_PLACES or place in (
                'canada_other', 'quebec', 'eu', 'uk', 'australia', 'new_zealand', 'india', 'turkey',
                'south_korea', 'singapore', 'hong_kong', 'taiwan', 'china', 'macao', 'philippines', 'spain', 'austria', 'germany', 'netherlands', 'sweden', 'switzerland', 'france', 'belgium', 'portugal'), place)
        direct = {b['rights_url'] for place in regions.PLACES for b in regions.manual(place)}
        self.assertEqual(len(seen), len(person.MORE) + len(direct))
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
                answers = iter(['Example Person', 'tester@example.org', '', '', '', country, '', region, 'other'])

                def respond(prompt):
                    prompts.append(prompt)
                    return next(answers)

                with mock.patch('builtins.input', respond), contextlib.redirect_stdout(io.StringIO()):
                    commands.do_setup(state)
                self.assertTrue(any(region_label + ' (optional)' in prompt for prompt in prompts))
                profile = state['profile']
                self.assertEqual((profile['country'], profile['region'], profile['place']), (country, region, 'other'))
                answers = iter(['', '', '', '', '', '-', '-', '-', ''])
                with mock.patch('builtins.input', respond), contextlib.redirect_stdout(io.StringIO()):
                    commands.do_setup(state)
                self.assertEqual(templates.where(state['profile']), '')

    def test_setup_asks_again_when_someone_says_they_live_everywhere(self):
        answers = iter(['Avery Exampleton', 'avery@example.com', '', '', '', '', '', '', 'everywhere', 'the moon', str(list(laws.PLACES).index('canada_other') + 1)])  # Canada, outside Quebec, wherever the US states put it
        shown = io.StringIO()
        with mock.patch('builtins.input', lambda prompt='': next(answers)), contextlib.redirect_stdout(shown):
            commands.do_setup(self.state)
        self.assertEqual(self.state['profile']['place'], 'canada_other')
        self.assertEqual(self.state['profile']['name'], 'Avery Exampleton', 'nothing they typed was thrown away')
        self.assertIn('Pick one number from the list', shown.getvalue())
        # One check needs two answers, so it runs after the last question: a country that names another place than the one
        # picked. On a fresh profile setup then keeps every answer and asks again.
        self.state['profile'] = None
        answers = iter(['Avery Exampleton', 'avery@example.com', '', '', '', 'Taiwan', '', '', str(list(laws.PLACES).index('other') + 1), '', '', '', '', '', '', '', '', str(list(laws.PLACES).index('taiwan') + 1)])
        with mock.patch('builtins.input', lambda prompt='': next(answers)), contextlib.redirect_stdout(io.StringIO()) as shown:
            commands.do_setup(self.state)
        self.assertEqual((self.state['profile']['name'], self.state['profile']['country'], self.state['profile']['place']), ('Avery Exampleton', 'Taiwan', 'taiwan'))
        self.assertIn('Try again; press Enter to keep an answer.', shown.getvalue())

    def test_a_slip_in_setup_is_asked_again_at_its_own_question(self):
        # Reported on #300: "y" at the catch-all domain question was found only after the last question, and setup then began
        # again at the name. Every answer that can be judged on its own is now judged where it is given.
        asked = []
        answers = iter(['', 'Avery Exampleton', 'avery at example', 'avery@example.com', 'avery@example.com', 'other@example', 'other@example.org', 'n',
                        'y', 'optout.example.net', '', '', '', '', str(list(laws.PLACES).index('other') + 1)])
        with mock.patch('builtins.input', lambda prompt='': asked.append(prompt) or next(answers)), contextlib.redirect_stdout(io.StringIO()) as shown:
            commands.do_setup(self.state)
        said = shown.getvalue()
        times = [sum(prompt.startswith(start) for prompt in asked) for start in ('Your full legal name', 'Your email address', 'Other emails', 'Is your first address', 'Your own catch-all domain', 'Country or territory')]
        self.assertEqual(times, [2, 2, 3, 1, 2, 1])
        for sentence in ('Enter your full legal name as you use it.', 'That does not look like an email address.', 'The other email has to be different from the first one.',
                         'That does not look like a domain, such as optout.example.com. Press Enter to leave it blank.'):
            self.assertIn(sentence, said)
        self.assertNotIn('Try again', said, 'nothing was left for the check after the last question')
        self.assertIn('such as optout.example.com', next(prompt for prompt in asked if 'catch-all' in prompt), 'the question shows what it asks for, so it does not read as yes or no')
        profile = self.state['profile']
        self.assertEqual((profile['name'], profile['email'], profile['email2'], profile['alias_domain']), ('Avery Exampleton', 'avery@example.com', 'other@example.org', 'optout.example.net'))
        # A wrong answer never takes the place of a saved one: Enter at the question asked again keeps the saved domain.
        answers = iter(['', '', '', '', 'y', '', '', '', '', '', ''])
        with mock.patch('builtins.input', lambda prompt='': next(answers)), contextlib.redirect_stdout(io.StringIO()) as shown:
            commands.do_setup(self.state)
        self.assertEqual(self.state['profile']['alias_domain'], 'optout.example.net')
        self.assertIn('That does not look like a domain', shown.getvalue())
        self.assertNotIn('Press Enter to leave it blank', shown.getvalue(), 'Enter keeps the saved domain here, and "-" clears it')
        # With nothing saved, Enter at the question asked again leaves it blank.
        self.state['profile'] = None
        answers = iter(['Avery Exampleton', 'avery@example.com', '', 'n', '', '', '', '', '', str(list(laws.PLACES).index('other') + 1)])
        with mock.patch('builtins.input', lambda prompt='': next(answers)), contextlib.redirect_stdout(io.StringIO()):
            commands.do_setup(self.state)
        self.assertNotIn('alias_domain', self.state['profile'])

    def test_what_setup_refuses_at_a_question_is_what_saving_refuses(self):
        for field, answer in (('name', '12345'), ('name', ''), ('email', 'avery at example'), ('email', ''), ('email2', 'a@example.org, nope'), ('email2', 'AVERY@example.com'), ('alias_domain', 'y'), ('alias_domain', 'optout example net')):
            given = {'name': 'Avery Exampleton', 'email': 'avery@example.com', 'email2': '', 'alias_domain': '', field: answer}
            wrong = person.slip(field, answer, given['email'])
            self.assertTrue(wrong, (field, answer))
            with self.assertRaises(errors.Oops) as refused:
                person.set_profile({}, given['name'], given['email'], '', '', '', 'other', given['email2'], False, given['alias_domain'])
            self.assertEqual(str(refused.exception), wrong, (field, answer))
        for field, answer in (('name', 'Avery Exampleton'), ('email', 'avery@example.com'), ('email2', ''), ('email2', 'a@example.org, b@example.net'), ('alias_domain', ''),
                              ('alias_domain', '@OptOut.Example.net'), ('city', '!'), ('country', ''), ('region', '42')):
            given = {'name': 'Avery Exampleton', 'email': 'avery@example.com', 'email2': '', 'alias_domain': '', 'city': '', 'country': '', 'region': '', field: answer}
            self.assertEqual(person.slip(field, answer, given['email']), '', (field, answer))
            person.set_profile({}, given['name'], given['email'], given['city'], given['region'], given['country'], 'other', given['email2'], False, given['alias_domain'])

    def test_an_address_is_read_once_however_long_it_is(self):
        # A pattern used to judge an address, and on a long run of dots it tried every way to split them: 32,000 took five
        # seconds and 200,000 took minutes, with every other command waiting. An assistant can hand setup any text.
        for address in ('avery@example.com', 'a@b.c', 'avery+brokers@mail.example.org', '\u00e9t\u00e9@ex\u00e4mple.org', 'a@b..c'):
            self.assertTrue(person.address_like(address), address)
        for text in ('', 'avery', 'avery@', '@example.com', 'avery@example', 'avery@.com', 'avery@example.', 'a@b@c.d', 'avery @example.com', 'avery@exam ple.com',
                     'avery@example.com\n', 'avery\u00a0x@example.com', '@', '@.', 'a@.'):
            self.assertFalse(person.address_like(text), ascii(text))
        long_ones = ('a@' + '.' * 200000 + '@', 'a@' + 'b.' * 100000 + ' c', '@' * 200000, '.' * 200000, 'a' * 200000 + '@' + 'b' * 200000)
        started = time.perf_counter()
        for text in long_ones:
            self.assertEqual(person.slip('email', text), 'That does not look like an email address.')
            self.assertEqual(person.slip('email2', 'other@example.org, ' + text, 'avery@example.com'), 'That does not look like an email address.')
            answer = mcp_server.mcp_reply({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'fdb_setup', 'arguments': {'name': 'Avery Exampleton', 'email': text, 'place': 'other'}}})['result']
            self.assertEqual((answer['isError'], answer['content'][0]['text']), (True, 'That does not look like an email address.'))
        self.assertTrue(person.address_like('a@' + '.' * 200000 + 'b'))
        self.assertLess(time.perf_counter() - started, 20, 'the first of these alone used to take minutes')

    def test_a_domain_is_read_once_and_judged_as_before(self):
        # The catch-all domain is judged the way the address is: in one pass, with no pattern, and with the same answer.
        for domain in ('optout.example.com', 'a.bc', 'x-1.mail.example.net', '1.2.ab', '-.ab'):
            self.assertTrue(person.domain_like(domain), domain)
        for text in ('', 'y', 'example', '.com', 'example.', 'example.c', 'example.c0m', 'exa mple.com', 'example..com', 'Example.com', 'ex\u00e4mple.com', 'example.com\n',
                     'a@example.com', 'example.co m', '.', '..'):
            self.assertFalse(person.domain_like(text), ascii(text))
        for answer in ('@OptOut.Example.net', ' optout.example.net '):  # lower case, and an "@" in front or a space around it left off, as before
            self.assertEqual(person.slip('alias_domain', answer), '')
            self.assertEqual(person.set_profile({}, 'Avery Exampleton', 'avery@example.com', '', '', '', 'other', alias_domain=answer)['alias_domain'], 'optout.example.net')
        started = time.perf_counter()
        for text in ('-' * 400000, ('-' * 50 + '.') * 8000 + '!', '.' * 400000, 'ab.' * 130000 + 'c'):
            self.assertEqual(person.slip('alias_domain', text), 'That does not look like a domain, such as optout.example.com.')
            with self.assertRaises(errors.Oops):
                person.set_profile({}, 'Avery Exampleton', 'avery@example.com', '', '', '', 'other', alias_domain=text)
        self.assertLess(time.perf_counter() - started, 20)

    def test_a_detail_with_a_control_character_is_never_saved_or_shown(self):
        # An assistant could save a name carrying the codes a terminal obeys: one renames the window, one clears it. The
        # next setup printed that name as the answer Enter keeps, and "status" and the password question showed it too.
        refused = 'That has a control character in it, which cannot be shown or sent. Type it again without it.'
        for field, value in (('name', 'Avery\x1b]0;renamed\x07 Exampleton'), ('email', 'avery\x1b[2J@example.com'), ('email2', 'other\x07@example.org'),
                             ('city', 'Sample\x1b[2Jville'), ('region', 'C\x00A'), ('country', 'Sample\x9b2Jland'), ('city', 'Sample\x7fville')):
            details = {'name': 'Avery Exampleton', 'email': 'avery@example.com', 'place': 'other', field: value}
            answer = mcp_server.mcp_reply({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'fdb_setup', 'arguments': details}})['result']
            self.assertEqual((answer['isError'], answer['content'][0]['text']), (True, refused), (field, ascii(value)))
            self.assertEqual(person.slip(field, value, 'avery@example.com'), refused, (field, ascii(value)))
        self.assertIsNone(storage.load().get('profile'), 'nothing of it was saved')
        # A tab or a line end inside an answer is a space, as before, and the marks some names are written with are kept.
        saved = person.set_profile(self.state, '\u0639\u0644\u06cc\u200c\u0631\u0636\u0627 Exampleton', 'avery@example.com', 'Sample\tville\nEast', '', '', 'other')
        self.assertEqual((saved['name'], saved['city']), ('\u0639\u0644\u06cc\u200c\u0631\u0636\u0627 Exampleton', 'Sample ville East'))
        self.assertEqual(person.slip('name', '\u0639\u0644\u06cc\u200c\u0631\u0636\u0627 Exampleton'), '')
        self.assertEqual(person.slip('city', 'Sample\tville'), '')
        # The marks that turn the letters after them around cannot be seen and come along with a copied address. They are
        # left out and not refused: no address is shown backwards, and nobody retypes one for a character they cannot see.
        saved = person.set_profile(self.state, '\u202aAvery Exampleton\u202c', '\u202aavery@example.com\u202c', 'Sample\u2067ville\u2069', '', '', 'other', 'other\u202e@example.org')
        self.assertEqual((saved['name'], saved['email'], saved['email2'], saved['city']), ('Avery Exampleton', 'avery@example.com', 'other@example.org', 'Sampleville'))
        self.assertEqual(person.slip('email', '\u202aavery@example.com\u202c'), '')
        self.assertEqual(person.slip('email2', '\u202aavery@example.com\u202c', 'avery@example.com'), 'The other email has to be different from the first one.')
        for domain, kept in (('\u202aoptout.example.net\u202c', 'optout.example.net'), ('\u202e', None)):  # the question and saving agree on these too
            self.assertEqual(person.slip('alias_domain', domain), '')
            self.assertEqual(person.set_profile({}, 'Avery Exampleton', 'avery@example.com', '', '', '', 'other', alias_domain=domain).get('alias_domain'), kept)
        # A mark alone is no answer: setup takes it for a blank, and does not go on to ask about an address that is not there.
        fresh, asked = {'profile': None, 'brokers': {}, 'requests': {}}, []
        answers = iter(['Avery Exampleton', '\u202aavery@example.com\u202c', '\u202e', '\u202e', '', '', '', '', str(list(laws.PLACES).index('other') + 1)])
        with mock.patch('builtins.input', lambda prompt='': asked.append(prompt) or next(answers)), contextlib.redirect_stdout(io.StringIO()) as shown:
            commands.do_setup(fresh)
        self.assertFalse(any(prompt.startswith('Is your first address') for prompt in asked) or 'Try again' in shown.getvalue())
        self.assertEqual((fresh['profile']['email'], fresh['profile'].get('email2'), fresh['profile'].get('alias_domain')), ('avery@example.com', None, None))
        # One saved before they were refused is read without them by every command, and kept that way.
        self.state['profile'] = {'name': 'Avery\x1b]0;renamed\x07 Example\x9b2Jton\u202e', 'email': '\u202aavery@example.com\u202c', 'city': 'Sample\x1b[2Jville', 'region': '', 'country': '', 'place': 'other'}
        storage.save(self.state)
        self.state = storage.load()
        self.assertEqual((self.state['profile']['name'], self.state['profile']['email']), ('Avery ]0;renamed  Example 2Jton', 'avery@example.com'))
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(cli.main(['status']), 0)
        self.assertIn('Avery ]0;renamed  Example 2Jton', shown.getvalue())
        self.assertTrue(person.showable(shown.getvalue().replace('\n', '')) and '\u202e' not in shown.getvalue())
        asked, answers = [], iter([''] * 9)
        with mock.patch('builtins.input', lambda prompt='': asked.append(prompt) or next(answers)), contextlib.redirect_stdout(io.StringIO()) as shown:
            commands.do_setup(self.state)
        self.assertEqual(asked[0], 'Your full legal name [Avery ]0;renamed  Example 2Jton]: ')
        self.assertTrue(all(person.showable(text.replace('\n', '')) for text in asked + [shown.getvalue()]))
        self.assertEqual((self.state['profile']['name'], self.state['profile']['city']), ('Avery ]0;renamed Example 2Jton', 'Sample [2Jville'))

    def test_a_californian_is_told_about_the_states_own_service(self):
        answers = iter(['Avery Exampleton', 'avery@example.com', '', '', '', '', '', '', '1'])
        with mock.patch('builtins.input', lambda prompt='': next(answers)), contextlib.redirect_stdout(io.StringIO()) as shown:
            commands.do_setup(self.state)
        self.assertIn('https://privacy.ca.gov/drop/', shown.getvalue())
        self.assertIn('every 45 days', shown.getvalue())
        answers = iter(['Avery Exampleton', 'avery@example.com', 'avery.other@example.com', 'n', '', '', '', '', '', '6'])
        with mock.patch('builtins.input', lambda prompt='': next(answers)), contextlib.redirect_stdout(io.StringIO()) as shown:
            commands.do_setup(self.state)
        self.assertNotIn('DROP', shown.getvalue())
        self.assertEqual(self.state['profile']['email2'], 'avery.other@example.com')
        self.assertIn('both email addresses', shown.getvalue())
        storage.save(self.state)
        result = mcp_server.mcp_reply({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'fdb_setup', 'arguments': {'name': 'Avery Exampleton', 'email': 'avery@example.com', 'place': 'california'}}})['result']
        self.assertIn('privacy.ca.gov/drop', result['content'][0]['text'])

    def test_setup_says_where_letters_go_from_with_your_own_domain_and_several_addresses(self):
        answers = iter(['Avery Exampleton', 'avery@example.com', 'a@example.org, b@example.net', 'n', 'optout.example.net', '', '', '', '', '6'])
        with mock.patch('builtins.input', lambda prompt='': next(answers)), contextlib.redirect_stdout(io.StringIO()) as shown:
            commands.do_setup(self.state)
        self.assertIn('Each broker is written from an address of its own at optout.example.net', shown.getvalue())
        self.assertIn('Letters give brokers avery@example.com, a@example.org, b@example.net to find you by.', shown.getvalue())
        self.assertNotIn('both email addresses', shown.getvalue())
        answers = iter(['', '', '', '', '-', '', '', '', '', ''])
        with mock.patch('builtins.input', lambda prompt='': next(answers)), contextlib.redirect_stdout(io.StringIO()) as shown:
            commands.do_setup(self.state)
        self.assertNotIn('alias_domain', self.state['profile'])
        self.assertIn('Letters will list all 3 email addresses', shown.getvalue())

    def test_an_oklahoman_who_chose_another_us_state_moves_to_oklahoma(self):
        def reloaded(place, region='', country='USA', **extra):
            self.state['profile'] = {'name': 'Avery Exampleton', 'email': 'avery@example.com', 'city': '', 'region': region, 'country': country, 'place': place, **extra}
            storage.save(self.state)
            return storage.load()['profile']['place']
        for region in ('OK', 'Oklahoma'):
            self.assertEqual(reloaded('us_other', region), 'oklahoma')
        self.assertEqual(reloaded('us_other', '', '', batch_state='OK'), 'oklahoma')
        self.assertEqual(coverage.market(storage.load()['profile']), 'US-OK', 'optout-all still knows where they live')
        for place, region, country in (('us_other', '', 'USA'), ('us_other', 'Ohio', 'USA'), ('us_other', 'OK', 'Canada'), ('texas', 'OK', 'USA')):
            self.assertEqual(reloaded(place, region, country), place)
