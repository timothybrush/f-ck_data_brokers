"""The German first letter: the reviewed text, who gets it, and what stays in English."""

import contextlib
import io
import json
from pathlib import Path
from unittest import mock

from fuck_data_brokers import cli, commands, errors, person, registry, replies, roster, storage, templates, tracker

from .support import FdbCase

REVIEWED = Path(__file__).resolve().parents[1] / 'docs' / 'german-letter-review.md'
SWISS_REVIEWED = Path(__file__).resolve().parents[1] / 'docs' / 'swiss-german-letter-review.md'
GERMAN = 'Sehr geehrte Damen und Herren,'


class GermanLetterTests(FdbCase):
    def setUp(self):
        super().setUp()
        self.live_in('eu')
        broker = {'website': '', 'rights_url': '', 'source': 'test', 'only': ['eu']}
        self.state['brokers'] = {'more-adressen': {**broker, 'name': 'Adressen GmbH', 'email': 'datenschutz@adressen.example', 'language': 'de'},
                                 'more-adresses': {**broker, 'name': 'Adresses SA', 'email': 'dpo@adresses.example'}}

    def live_in(self, place, **more):
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', 'Musterstadt', '', '', place, **more)

    def choose(self, language):
        storage.save(self.state)
        with mock.patch.object(roster, 'keep_current'), contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(cli.main(['setup', '--language', language]), 0)
        self.state = storage.load()
        return shown.getvalue()

    def letters(self):
        tracker.prepare(self.state, 9)
        return {r['broker']: r for r in self.state['requests'].values()}

    def test_the_letter_is_the_reviewed_text_word_for_word(self):
        self.live_in('eu', email2='a@example.org, b@example.net', reply_only=True, own_domain='example.net')
        self.state['profile']['language'] = 'de'
        subject, body = templates.first_letter(self.state['profile'], self.state['brokers']['more-adressen'], 'gdpr', 'req-1a2b3c4d')
        text = REVIEWED.read_text(encoding='utf-8')
        title, rest = text.split('## Betreff\n\n')[1].split('\n\n## Schreiben\n\n')
        expected = rest.split('\n\n## Hinweise')[0]
        for blank, value in (('[Optional bei einer gesonderten Antwortadresse] ', ''), ('[Optional bei einer eigenen Domain] ', ''), ('[Domain]', 'example.net'), ('[Name]', 'Avery Exampleton'), ('[E-Mail-Adresse]', 'a@example.org'),
                             ('[weitere Adressen, falls angegeben]', 'b@example.net'), ('[Ort und Land, falls angegeben]', 'Musterstadt'),
                             ('[Antwortadresse]', 'avery@example.com'), ('[Referenz]', 'req-1a2b3c4d')):
            self.assertIn(blank, expected)
            expected = expected.replace(blank, value)
        self.assertEqual(body, expected)
        self.assertEqual(subject, title.replace('[Referenz]', '[req-1a2b3c4d]'))

    def test_details_you_did_not_give_leave_no_empty_line(self):
        person.set_profile(self.state, 'Avery Exampleton', 'avery@example.com', '', '', '', 'austria')
        self.state['profile']['language'] = 'de'
        _, body = templates.first_letter(self.state['profile'], self.state['brokers']['more-adressen'], 'at_gdpr', 'req-1a2b3c4d')
        self.assertIn('- E-Mail-Adresse: avery@example.com\n\nBitte teilen Sie mir', body)

    def test_only_a_german_speaking_broker_gets_it_and_only_when_you_chose_it(self):
        self.assertFalse(any(GERMAN in r['body'] for r in self.letters().values()), 'nobody gets German without asking for it')
        said = self.choose('de')
        self.assertIn('1 unsent letter', said)
        made = {r['broker']: r for r in self.state['requests'].values()}
        self.assertTrue(made['more-adressen']['body'].startswith(GERMAN))
        self.assertIn('Under Article 17(1)', made['more-adresses']['body'])
        # Entering your details again keeps the choice, and "en" takes it back.
        self.live_in('eu')
        self.assertEqual(self.state['profile']['language'], 'de')
        self.choose('en')
        self.assertFalse(any(GERMAN in r['body'] for r in self.state['requests'].values()))
        self.assertNotIn('language', self.state['profile'])

    def test_german_is_refused_where_the_letter_quotes_another_law(self):
        self.live_in('uk')
        storage.save(self.state)
        with mock.patch.object(roster, 'keep_current'), contextlib.redirect_stdout(io.StringIO()) as shown, contextlib.redirect_stderr(shown):
            self.assertNotEqual(cli.main(['setup', '--language', 'de']), 0)
        self.assertIn('stay as they are', shown.getvalue())  # in Türkiye or China they are not in English either
        self.assertNotIn('language', storage.load()['profile'])

    def test_the_swiss_letter_is_the_reviewed_text_word_for_word(self):
        self.live_in('switzerland', email2='a@example.org, b@example.net', reply_only=True, own_domain='example.net')
        self.state['profile']['language'] = 'de'
        broker = {'name': 'Schweizer Adressen AG', 'email': 'datenschutz@adressen.example', 'only': ['switzerland'], 'language': 'de'}
        subject, body = templates.first_letter(self.state['profile'], broker, 'fadp', 'req-1a2b3c4d')
        text = SWISS_REVIEWED.read_text(encoding='utf-8')
        title, rest = text.split('## Betreff\n\n')[1].split('\n\n## Schreiben\n\n')
        expected = rest.split('\n\n## Hinweise')[0]
        for blank, value in (('[Optional bei einer gesonderten Antwortadresse] ', ''), ('[Optional bei einer eigenen Domain] ', ''), ('[Domain]', 'example.net'), ('[Name]', 'Avery Exampleton'), ('[E-Mail-Adresse]', 'a@example.org'),
                             ('[weitere Adressen, falls angegeben]', 'b@example.net'), ('[Ort und Land, falls angegeben]', 'Musterstadt'),
                             ('[Antwortadresse]', 'avery@example.com'), ('[Referenz]', 'req-1a2b3c4d')):
            self.assertIn(blank, expected)
            expected = expected.replace(blank, value)
        self.assertEqual(body, expected)
        self.assertEqual(subject, title.replace('[Referenz]', '[req-1a2b3c4d]'))
        self.assertNotIn('DSGVO', body)
        self.assertNotIn('DSGVO', subject)

    def test_swiss_german_letter_works_via_cli_and_ignores_quoted_self(self):
        self.live_in('switzerland')
        self.state['brokers'] = {
            'more-ch-de': {'name': 'Schweizer Adressen AG', 'email': 'datenschutz@ch.example', 'only': ['switzerland'], 'language': 'de', 'website': '', 'rights_url': '', 'source': 'test'},
            'more-ch-en': {'name': 'Global Data Inc', 'email': 'privacy@global.example', 'only': ['switzerland'], 'website': '', 'rights_url': '', 'source': 'test'},
        }
        self.assertFalse(any(GERMAN in r['body'] for r in self.letters().values()))
        self.choose('de')
        made = {r['broker']: r for r in self.state['requests'].values()}
        self.assertTrue(made['more-ch-de']['body'].startswith(GERMAN))
        self.assertIn('DSG, SR 235.1', made['more-ch-de']['body'])
        self.assertNotIn('DSGVO', made['more-ch-de']['body'])
        self.assertIn('Federal Act on Data Protection', made['more-ch-en']['body'])
        request = made['more-ch-de']
        tracker.mark_sent(self.state, [request['ref']])
        quoted = '\n\n' + '\n'.join('> ' + line for line in request['body'].splitlines())
        for words, kind in (('', 'unclear'), ('Guten Tag, wir prüfen Ihr Begehren.', 'unclear'), ('Your data has been deleted.', 'done'),
                            ('Wir haben keine Daten zu Ihrer Person gespeichert.', 'no_record')):
            state = json.loads(json.dumps(self.state))
            self.assertEqual(replies.read_reply(state, request['ref'], words + quoted)['kind'], kind, words)

    def test_choosing_german_says_that_german_replies_are_yours_to_read(self):
        """A broker that answers in German is read as unclear and reminded as if it had not answered, so the choice says so."""
        self.letters()
        self.assertIn('read those yourself', self.choose('de'))
        took_back = self.choose('en')
        self.assertIn('no longer written in German', took_back)
        self.assertNotIn('read those yourself', took_back)

    def test_a_subject_the_company_asks_for_is_kept_on_the_german_letter(self):
        self.state['profile']['language'] = 'de'
        broker = dict(self.state['brokers']['more-adressen'], request_subject='Datenschutzanfrage')
        subject, body = templates.first_letter(self.state['profile'], broker, 'gdpr', 'req-1a2b3c4d')
        self.assertEqual(subject, 'Datenschutzanfrage [req-1a2b3c4d]')
        self.assertTrue(body.startswith(GERMAN))

    def test_choosing_the_netherlands_keeps_the_german_letter(self):
        """The Netherlands sends the EU letter word for word, so someone who had German letters under the EU choice keeps them."""
        self.choose('de')
        self.assertIn(GERMAN, self.letters()['more-adressen']['body'])
        self.live_in('netherlands')
        self.assertEqual(self.state['profile'].get('language'), 'de')
        tracker.redraft(self.state)
        letters = self.letters()
        self.assertEqual(letters['more-adressen']['law'], 'nl_gdpr')
        self.assertIn(GERMAN, letters['more-adressen']['body'], 'still in German after the switch')
        self.assertNotIn(GERMAN, letters['more-adresses']['body'])
        self.choose('en')
        self.assertNotIn('language', self.state['profile'])
        self.choose('de')
        self.assertEqual(self.state['profile'].get('language'), 'de')
        self.live_in('spain')  # its letter cites the Spanish act, which the German text does not
        with self.assertRaises(errors.Oops) as refused:
            commands.do_language(self.state, 'de')
        self.assertIn('the European Union, Austria, Germany, the Netherlands, Sweden, France, Belgium, Portugal or Switzerland', str(refused.exception))

    def test_choosing_germany_supports_the_german_letter_and_keeps_it_from_eu(self):
        self.choose('de')
        self.assertIn(GERMAN, self.letters()['more-adressen']['body'])
        self.live_in('germany')
        self.assertEqual(self.state['profile'].get('language'), 'de')
        tracker.redraft(self.state)
        letters = self.letters()
        self.assertEqual(letters['more-adressen']['law'], 'de_gdpr')
        self.assertIn(GERMAN, letters['more-adressen']['body'])
        self.assertNotIn(GERMAN, letters['more-adresses']['body'])
        self.choose('en')
        self.assertNotIn('language', self.state['profile'])
        self.choose('de')
        self.assertEqual(self.state['profile'].get('language'), 'de')

    def test_another_law_or_a_platform_stays_in_english(self):
        broker = self.state['brokers']['more-adressen']
        self.state['profile']['language'] = 'de'
        for law, everything in (('uk_gdpr', None), ('es_gdpr', None), ('gdpr', True), ('gdpr', False), ('gdpr', 'tel'), ('fadp', True), ('fadp', False), ('fadp', 'tel')):
            self.assertNotIn(GERMAN, templates.first_letter(self.state['profile'], broker, law, 'req-1a2b3c4d', everything)[1], (law, everything))

    def test_a_letter_that_says_why_it_skips_an_id_form_still_says_so(self):
        """That paragraph is only in English, so the whole letter stays in English rather than losing it."""
        self.state['profile']['language'] = 'de'
        self.state['brokers']['more-adressen'].update(email='', rights_url='https://adressen.example/formular')
        request = tracker.prepare(self.state, 1, forms=True)[0]
        self.state['brokers']['more-adressen']['email'] = 'datenschutz@adressen.example'
        tracker.form_demands_id(self.state, request['ref'])
        self.assertIn(templates.ID_WALL, request['body'])
        self.assertNotIn(GERMAN, request['body'])
        self.live_in('austria')
        tracker.redraft(self.state)
        self.assertIn(templates.ID_WALL, request['body'], 'and when it is written again')

    def test_our_own_german_words_quoted_back_are_never_read_as_the_brokers(self):
        self.state['profile']['language'] = 'de'
        request = self.letters()['more-adressen']
        tracker.mark_sent(self.state, [request['ref']])
        quoted = '\n\n' + '\n'.join('> ' + line for line in request['body'].splitlines())
        for language in ('de', 'en'):  # switching later must not change how the letter that went out is recognised
            self.state['profile']['language'] = language
            for words, kind in (('', 'unclear'), ('Guten Tag, wir melden uns.', 'unclear'), ('We have received your request.', 'received'), ('Your data has been deleted.', 'done'),
                                ('Wir haben keine Daten zu Ihrer Person gespeichert.', 'no_record')):
                state = json.loads(json.dumps(self.state))
                self.assertEqual(replies.read_reply(state, request['ref'], words + quoted)['kind'], kind, (language, words))

    def test_the_shipped_list_marks_german_speaking_brokers(self):
        registry.MORE_LIST = self.more
        marked = {key: b for key, b in registry.read_more().items() if b.get('language')}
        self.assertIn('more-az-direct', marked)
        self.assertIn('more-az-direct-ag', marked, 'Swiss FADP now has its own German letter')
        self.assertTrue(all(b['language'] == 'de' and (set(b['only']) & {'eu', 'switzerland'}) and b['email'] for b in marked.values()))
        # A mark taken off the list goes from your copy too.
        key, broker = 'more-az-direct', marked['more-az-direct']
        roster.take(self.state, {key: broker})
        self.assertEqual(self.state['brokers'][key]['language'], 'de')
        roster.take(self.state, {key: {k: v for k, v in broker.items() if k != 'language'}})
        self.assertNotIn('language', self.state['brokers'][key])
