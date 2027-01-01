"""Check positive evidence, geographic boundaries and one-time delivery outside the Chinese-language lists."""

import contextlib
import io
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from fuck_data_brokers import (addresses, batch, cli, coverage, errors, laws, mcp_server,
                               person, prompts, records, regions, replies, roster, storage, tracker)
from .support import FdbCase


def profile(place, country='', region=''):
    return {'place': place, 'country': country, 'region': region, 'city': '', 'name': 'Test Example', 'email': 'test@example.com'}


def in_batch(code):
    return {key for key, row in coverage.reviewed(code).items() if not row.get('business')}


class WorldEvidenceTests(unittest.TestCase):
    def test_every_setup_choice_has_evidence_and_no_global_fallback(self):
        cached = {'custom': {'name': 'Unknown', 'only': list(laws.PLACES), 'email': 'fake@example.com'}}
        for place in laws.PLACES:
            with self.subTest(place=place):
                state = dict(brokers=cached.copy(), profile=profile(place, {'other': 'Nigeria', 'eu': 'Germany'}.get(place, '')), requests={})
                review = batch.plan(state)
                items = review['letters'] + review['forms']
                eligible = {row['key'] for row in items}
                self.assertEqual(bool(items), place != 'macao')  # only sellers of work contacts and one browser control there
                self.assertEqual(len(eligible), len(items))
                self.assertTrue(all(row['evidence'].startswith('https://') for row in items))
                self.assertFalse(any(k.startswith(('app-', 'tel-', 'custom')) for k in eligible))
                self.assertFalse(state['requests'])
                self.assertFalse(state.get('business'))
                if place not in regions.PLACES:
                    self.assertEqual(eligible, in_batch(review['market']))
                    self.assertFalse(any(row.get('number_required') for row in items))
                    self.assertFalse(any(k.startswith('step-') for k in eligible))
                    self.assertFalse(review['controls'])

    def test_registry_ids_are_state_specific_even_for_secondary_registrations(self):
        raw, usable, excluded = coverage.catalog()
        for code, prefix in coverage.REGISTRIES.items():
            by_state = coverage.reviewed(code)
            original = {n for n in raw if n.startswith(prefix + '-') and n not in excluded}
            expected = {raw[n].get('same_as', n) for n in original} & set(usable)
            self.assertEqual({k for k in by_state if not k.startswith('more-')}, expected)
            for key in expected:
                number = by_state[key]['proof']
                self.assertIn(number, original)
                self.assertEqual(raw[number].get('same_as', number), key)
            self.assertFalse(expected & set(coverage.reviewed('US-VA')))
        self.assertGreater(len(coverage.reviewed('US-OR')), 300)
        self.assertGreater(len(coverage.reviewed('US-TX')), 400)
        self.assertGreater(len(coverage.reviewed('US-CA')), 600)
        self.assertFalse(coverage.reviewed('US-CA')['ca-1151']['email'])
        self.assertIn('optout.speedeondata.com', coverage.reviewed('US-CA')['ca-1151']['rights_url'])

    def test_every_market_has_positive_links_and_an_actionable_route(self):
        raw, usable, blocked = coverage.catalog()
        markets = coverage.markets()
        self.assertFalse(set(regions.PLACES.values()) & {k.lower() for k in markets['countries']})
        for key, proof in markets['providers'].items():
            self.assertEqual(usable[key]['name'], proof['name'])
            for source in proof['sources']:
                self.assertTrue(source['url'].startswith('https://'))
                self.assertTrue(source['markets'])
                for code in source['markets']:
                    self.assertIn(key, coverage.reviewed(code))
                    self.assertTrue(code in markets['countries'] or code == 'CA-QC' or
                                    (code.startswith('US-') and code[3:] in coverage.STATES))
        for code in list(markets['countries']) + ['US-' + k for k in coverage.STATES] + ['CA-QC', 'EEA']:
            rows = coverage.reviewed(code)
            self.assertTrue(rows, code)
            self.assertFalse(set(rows) & blocked)
            for key, row in rows.items():
                self.assertIn(key, usable)
                self.assertFalse(row.get('same_as'))
                self.assertTrue(row['email'] or addresses.form_url(row).startswith('https://'))
                self.assertTrue(row['evidence'].startswith('https://'))

    def test_state_names_keep_small_words_in_lower_case(self):
        self.assertEqual(coverage.label('US-DC'), 'District of Columbia')
        self.assertEqual(coverage.label('US-WV'), 'West Virginia')

    def test_state_and_country_boundaries(self):
        def names(where):
            return {row['name'] for row in coverage.reviewed(where).values()}
        for code, name in [('US-OH', 'Ohio Resident Database'), ('US-CO', 'Colorado Resident Directory'),
                           ('US-FL', 'FloridaParcels.com'), ('US-MA', 'BayParcels.com')]:
            for other in ['US', 'US-TX', 'US-CO', 'US-OH', 'US-FL', 'US-MA', 'CA', 'GB']:
                self.assertEqual(name in names(other), other == code)
        self.assertIn('RecentlyBooked.com', names('US-TX'))
        self.assertNotIn('RecentlyBooked.com', names('US-RI'))
        self.assertIn('AZ Direct Österreich GmbH', names('AT'))
        self.assertNotIn('AZ Direct Österreich GmbH', names('DE') | names('EEA') | names('ES'))
        self.assertIn('Acxiom Deutschland GmbH', names('DE'))
        self.assertNotIn('Acxiom Deutschland GmbH', names('AT') | names('FR') | names('EEA'))
        self.assertTrue(all(names('EEA') <= names(country) for country in coverage.EEA))
        self.assertIn('TodosBiz', names('BZ'))
        self.assertNotIn('TodosBiz', names('BR'))
        self.assertIn('AroundDeal', names('PH'))
        self.assertNotIn('AroundDeal', names('GB'))

    def test_ambiguous_or_conflicting_profiles_are_never_guessed(self):
        for p in [profile('other'), profile('other', 'Atlantis'), profile('california', 'United Kingdom'),
                  profile('texas', 'USA', 'Oregon'), profile('us_other', 'USA', 'CA'), profile('quebec', 'Canada', 'Ontario'),
                  profile('eu', 'Brazil'), profile('spain', 'France'), profile('other', '香港'), profile('bogus')]:
            with self.subTest(p=p), self.assertRaises(errors.Oops):
                batch.plan(dict(profile=p, brokers={}, requests={}))
        self.assertEqual(coverage.market(profile('eu', 'Österreich')), 'AT')
        for p in [profile('netherlands', 'Belgium'), profile('netherlands', 'Germany'), profile('austria', 'Netherlands'), profile('sweden', 'Denmark'), profile('austria', 'Sweden'), profile('germany', 'Austria'), profile('austria', 'Germany')]:
            with self.subTest(p=p), self.assertRaises(errors.Oops):
                coverage.market(p)
        self.assertEqual(coverage.choice('Germany'), {'place': 'germany'})
        for text in ('Deutschland', 'DE', 'de'):
            self.assertEqual(coverage.choice(text), {'place': 'germany', 'batch_country': 'DE'}, text)
        for p in [profile('germany'), profile('germany', 'Germany'), profile('germany', 'Deutschland'),
                  profile('eu', 'Germany'), profile('eu', 'Deutschland')]:
            self.assertEqual(coverage.market(p), 'DE', p)
        self.assertEqual(coverage.choice('Netherlands'), {'place': 'netherlands'})
        self.assertEqual(coverage.choice('France'), {'place': 'france'})
        self.assertEqual(coverage.choice('FR'), {'place': 'france', 'batch_country': 'FR'})
        self.assertEqual(coverage.choice('Belgium'), {'place': 'belgium'})
        self.assertEqual(coverage.choice('Portugal'), {'place': 'portugal'})
        for text in ('PT', 'pt'):
            self.assertEqual(coverage.choice(text), {'place': 'portugal', 'batch_country': 'PT'}, text)
        for text in ('Belgique', 'België', 'BE', 'be'):
            self.assertEqual(coverage.choice(text), {'place': 'belgium', 'batch_country': 'BE'}, text)
        for text in ('Nederland', 'The Netherlands', 'Holland', 'NL', 'nl'):
            self.assertEqual(coverage.choice(text), {'place': 'netherlands', 'batch_country': 'NL'}, text)
        self.assertEqual(coverage.choice('Sweden'), {'place': 'sweden'})
        for text in ('Sverige', 'SE', 'se'):
            self.assertEqual(coverage.choice(text), {'place': 'sweden', 'batch_country': 'SE'}, text)
        for p in [profile('sweden'), profile('sweden', 'Sverige'),
                  profile('eu', 'Sweden'), profile('eu', 'Sverige')]:
            self.assertEqual(coverage.market(p), 'SE', p)
        for p in [profile('netherlands'), profile('netherlands', 'Nederland'), profile('netherlands', 'The Netherlands'),
                  profile('eu', 'Netherlands'), profile('eu', 'Holland')]:  # the last two chose the EU before the Netherlands was a choice
            self.assertEqual(coverage.market(p), 'NL')
        self.assertEqual(coverage.market(profile('france', 'France')), 'FR')
        self.assertEqual(coverage.market(profile('eu', 'France')), 'FR')
        self.assertEqual(coverage.market(profile('france')), 'FR')
        for p in [profile('belgium'), profile('belgium', 'Belgium'), profile('belgium', 'Belgique'), profile('eu', 'Belgium'), profile('eu', 'België')]:
            self.assertEqual(coverage.market(p), 'BE', p)
        self.assertEqual(coverage.market(profile('canada_other', 'Canada', 'NL')), 'CA')  # Newfoundland and Labrador, as before
        for place, asked, code, same in [('germany', 'eu', 'DE', True), ('eu', 'germany', 'DE', True), ('sweden', 'eu', 'SE', True), ('eu', 'sweden', 'SE', True), ('netherlands', 'eu', 'NL', True), ('eu', 'netherlands', 'NL', True), ('eu', 'eu', 'DE', True), ('spain', 'eu', 'ES', True),
                                         ('germany', 'austria', 'DE', False), ('austria', 'germany', 'DE', False), ('sweden', 'norway', 'SE', False), ('austria', 'sweden', 'SE', False), ('austria', 'eu', 'NL', False), ('netherlands', 'spain', 'NL', False), ('netherlands', 'austria', 'NL', False),
                                         ('uk', 'eu', 'GB', False), ('vietnam', 'other', 'VN', True), ('other', 'vietnam', 'VN', True), ('vietnam', 'eu', 'VN', False), ('vietnam', 'thailand', 'VN', False),
                                         ('sweden', 'other', 'SE', False), ('eu', None, 'NL', False), ('netherlands', '', 'NL', False), ('oklahoma', 'us_other', 'US-OK', True), ('us_other', 'oklahoma', 'US-OK', True), ('oklahoma', 'us_other', 'US-TX', False), ('us_other', 'ohio', 'US-OH', False),
                                         ('netherlands', ['eu'], 'NL', False), ('eu', {'netherlands': 1}, 'NL', False), ('netherlands', 7, 'NL', False)]:  # a damaged file is refused, not a crash
            self.assertEqual(coverage.same_home(place, asked, code), same, (place, asked, code))
        self.assertEqual(coverage.market(profile('us_other', 'USA', 'MO')), 'US-MO')
        self.assertEqual(coverage.market(profile('us_other', 'USA', 'MA')), 'US-MA')
        self.assertEqual(coverage.market(profile('uk', 'England')), 'GB')
        self.assertEqual(coverage.market(profile('eu')), 'EEA')
        self.assertFalse(coverage.reviewed('US-invalid'))
        self.assertNotIn('more-batchdata-entree', coverage.reviewed('US-DC'))


class WorldBatchTests(FdbCase):
    def setUp(self):
        super().setUp()
        for target in ['socket.socket', 'webbrowser.open_new_tab']:
            blocked = mock.patch(target, side_effect=AssertionError(target))
            blocked.start()
            self.addCleanup(blocked.stop)

    def run_cli(self, *answers, preview=False, code=0):
        with mock.patch.object(prompts, 'read_prompt', side_effect=answers) as ask, contextlib.redirect_stdout(io.StringIO()) as out:
            args = ['optout-all'] + (['--preview'] if preview else [])
            self.assertEqual(cli.main(args), code, out.getvalue()[-200:])
            self.assertEqual(ask.call_count, len(answers))
        return out.getvalue()

    def test_fresh_state_preview_and_decline_are_local_and_read_only(self):
        for args in [('US', 'Ohio'), ('Canada', 'y'), ('Germany',), ('Uganda',), ('eu', 'Portugal')]:
            self.assertIn('https://', self.run_cli(*args, preview=True))
        self.run_cli('Atlantis', code=1)
        self.run_cli('France', '')
        self.assertFalse(storage.load()['profile'])
        self.assertFalse((storage.home() / 'outbox').exists())

    def test_only_missing_location_is_asked_and_reused_without_adding_to_letters(self):
        self.state['profile'] = profile('eu')
        storage.save(self.state)
        self.run_cli('Germany', 'd')
        state = storage.load()
        self.assertEqual(state['profile']['batch_country'], 'DE')
        self.assertEqual(state['profile']['country'], '')
        self.assertEqual({r['broker'] for r in state['requests'].values()}, in_batch('DE'))
        self.run_cli('d')
        self.assertEqual(set(storage.load()['requests']), set(state['requests']))
        self.assertFalse(tracker.send_queue(state, 100, scheduled=True))
        self.assertFalse(state.get('business'))

    def test_large_group_sends_all_and_never_releases_the_rest_of_the_queue(self):
        self.state['profile'] = profile('uk')
        self.state['brokers']['outside'] = dict(name='Not reviewed', email='wrong@example.com', website='https://example.com')
        unrelated, = tracker.prepare(self.state)
        storage.save(self.state)
        seen, server, no_wait = self.mail_server()
        with server, no_wait, mock.patch.dict(os.environ, {'FDB_SMTP_HOST': 'smtp.example.com', 'FDB_SMTP_PASS': 'app-password-for-test'}):
            self.run_cli('s')
            self.run_cli()
        expected = [b['email'] for b in coverage.reviewed('GB').values() if b['email'] and not b.get('business')]
        self.assertGreater(len(expected), 20)
        self.assertCountEqual([str(msg['To']) for msg in seen['messages']], expected)
        self.assertEqual([r['ref'] for r in records.unsent(storage.load())], [unrelated['ref']])
        self.assertNotIn('wrong@example.com', (storage.home() / 'outbox' / 'optout-send.html').read_text(encoding='utf-8'))

    def test_old_forms_and_unseen_brokers_cannot_join_a_batch(self):
        self.state['profile'] = profile('australia')
        self.state['brokers']['outside'] = dict(name='Forbidden', email='', website='https://example.com/', rights_url='https://example.com/remove')
        tracker.prepare_forms(self.state)
        key, broker = next((k, r) for k, r in coverage.reviewed('AU').items() if r['email'])
        self.state['brokers'][key] = dict(broker, unseen=True)
        review = batch.plan(self.state)
        self.assertIn(broker['name'], review['unchanged'])
        result = batch.prepare(self.state, review)
        self.assertNotIn('Forbidden', Path(result['forms_page']).read_text(encoding='utf-8'))
        self.assertFalse(set(result['first_refs']) & {ref for ref, r in self.state['requests'].items() if r['broker'] == key})

    def test_revalidation_after_a_move_and_tampered_destination(self):
        self.run_cli('US-OH', 'd', 'Example Person', 'test@example.com')
        state = storage.load()
        self.assertEqual(coverage.market(state['profile']), 'US-OH')
        item = records.unsent(state)[0]
        request = state['requests'][item['ref']]
        state['brokers'][request['broker']]['email'] = 'other@example.com'
        self.assertFalse(regions.allowed(state, request))
        state['profile']['batch_state'] = 'FL'
        self.assertFalse(records.unsent(state))
        self.assertFalse(records.forms_waiting(state))
        tracker.redraft(state)
        self.assertFalse(state['requests'])

    def test_named_country_on_an_older_general_profile_retains_general_wording(self):
        self.state['profile'] = profile('other', 'France')
        review = batch.plan(self.state)
        self.assertFalse(review['unchanged'])
        batch.prepare(self.state, review)
        tracker.redraft(self.state)
        self.assertEqual({r['broker'] for r in self.state['requests'].values()}, in_batch('FR'))
        self.assertTrue(all(r['law'] == 'policy' for r in self.state['requests'].values()))
        self.assertEqual(len(records.unsent(self.state)), len(review['letters']))
        self.assertFalse(laws.covers('other', {'only': ['eu']}))

    def test_skip_before_drafting_and_refresh_afterwards(self):
        self.state['profile'] = profile('new_zealand')
        first = batch.plan(self.state)
        name = (first['letters'] + first['forms'])[0]['name']
        roster.skip_brokers(self.state, name)
        review = batch.plan(self.state)
        self.assertIn(name, review['skipped'])
        batch.prepare(self.state, review)
        before = set(self.state['requests'])
        roster.unwanted_business(self.state, refresh=True)
        self.assertEqual(set(self.state['requests']), before)
        self.assertFalse(tracker.prepare(self.state))

    def test_sellers_leave_every_batch_and_stay_reachable_by_choice(self):
        broad = batch.plan(dict(profile=profile('eu'), brokers={}, requests={}))
        self.assertFalse(broad['letters'] + broad['forms'])
        self.assertTrue(broad['sellers_left_out'])
        for place, country, key in [('eu', 'Germany', 'more-b2b-datenbank-de'), ('eu', 'Germany', 'more-moltsets'),
                                    ('uk', '', 'more-kaspr'), ('other', 'Philippines', 'more-arounddeal')]:
            with self.subTest(key=key, place=place):
                seller = coverage.catalog()[1][key]
                state = dict(profile=profile(place, country), brokers={}, requests={})
                roster.take(state, dict(coverage.market_sellers(), **{key: seller}))
                review = batch.plan(state)
                self.assertNotIn(key, {row['key'] for row in review['letters'] + review['forms']})
                self.assertIn(seller['name'], review['sellers_left_out'])
                full = batch.plan(state, True)
                self.assertIn(key, {row['key'] for row in full['letters'] + full['forms']})
                self.assertFalse(full['sellers_left_out'])
                form = not seller['email']
                self.assertFalse(tracker.eligible_first(state, key, seller, '', form))
                self.assertTrue(tracker.eligible_first(state, key, seller, seller['name'].lower(), form))
                state['business'] = True
                self.assertTrue(tracker.eligible_first(state, key, seller, '', form))
                switched = batch.plan(state)
                self.assertIn(key, {row['key'] for row in switched['letters'] + switched['forms']})
        elsewhere = dict(profile=profile('brazil'), brokers=coverage.market_sellers(), requests={}, business=True)
        self.assertNotIn('more-arounddeal', regions.available(elsewhere))

    def test_everyone_reaches_every_documented_company_in_every_market(self):
        for place, country in [('eu', 'Germany'), ('uk', ''), ('other', 'Uganda'), ('other', 'Cuba'), ('canada_other', ''), ('brazil', '')]:
            with self.subTest(place=place, country=country):
                state = dict(profile=profile(place, country), brokers={}, requests={})
                full = batch.plan(state, True)
                self.assertEqual({row['key'] for row in full['letters'] + full['forms']}, set(coverage.reviewed(full['market'])))
                self.assertFalse(state.get('business'))

    def test_mcp_everyone_needs_its_own_approval(self):
        self.state['profile'] = profile('eu', 'Germany')
        storage.save(self.state)
        first = mcp_server.call_tool('fdb_optout_all', {})
        with self.assertRaises(errors.Oops):
            mcp_server.call_tool('fdb_optout_all', {'action': 'draft', 'approved': first['review_code'], 'everyone': 'yes'})
        full = mcp_server.call_tool('fdb_optout_all', {'everyone': 'yes'})
        self.assertGreater(len(full['letters']), len(first['letters']))
        mcp_server.call_tool('fdb_optout_all', {'action': 'draft', 'approved': full['review_code'], 'everyone': 'yes'})
        self.assertIn('more-b2b-datenbank-de', {r['broker'] for r in storage.load()['requests'].values()})

    def test_mcp_approval_is_bound_to_current_market(self):
        self.state['profile'] = profile('eu', 'Germany')
        storage.save(self.state)
        first = mcp_server.call_tool('fdb_optout_all', {})
        self.assertEqual(first['market'], 'DE')
        self.state['profile']['country'] = 'France'
        storage.save(self.state)
        with self.assertRaises(errors.Oops):
            mcp_server.call_tool('fdb_optout_all', {'action': 'draft', 'approved': first['review_code']})
        self.assertFalse(storage.load()['requests'])

    def test_a_batch_saved_before_oklahoma_had_its_own_choice_still_goes_out(self):
        # As the version before saved it: "Another US state", and companies that name that choice but not Oklahoma.
        self.addCleanup(coverage.resolve.cache_clear)
        with mock.patch.object(storage, 'moved_place'), mock.patch.object(laws, 'US_PLACES', tuple(place for place in laws.US_PLACES if place != 'oklahoma')):
            coverage.resolve.cache_clear()
            mcp_server.call_tool('fdb_setup', dict(name='Example Person', email='test@example.com', region='OK', country='USA', place='us_other'))
            review = mcp_server.call_tool('fdb_optout_all', {})
            mcp_server.call_tool('fdb_optout_all', {'action': 'draft', 'approved': review['review_code']})
            state = storage.load()
            for broker in state['brokers'].values():
                if 'only' in broker:
                    broker['only'] = [place for place in broker['only'] if place != 'oklahoma']
            storage.save(state)
            before = batch.plan(state)
        coverage.resolve.cache_clear()
        self.assertTrue(before['letters'] and before['forms'])
        self.assertEqual(state['profile']['place'], 'us_other')
        state = storage.load()
        self.assertEqual(state['profile']['place'], 'oklahoma')
        self.assertTrue(all(regions.allowed(state, r) for r in state['requests'].values()))
        self.assertEqual({r['law'] for r in state['requests'].values()}, {'us_other'}, 'each keeps the law it quoted')
        self.assertEqual(len(tracker.send_queue(state, 999)), len(before['letters']))
        after = batch.plan(state)
        for kind in ('letters', 'forms'):
            self.assertEqual([item['ref'] for item in after[kind]], [item['ref'] for item in before[kind]], kind)
        self.assertEqual(after['unchanged'], before['unchanged'])

    def test_choosing_your_own_country_after_the_eu_keeps_every_request_working(self):
        def draft_the_batch():
            review = mcp_server.call_tool('fdb_optout_all', {})
            mcp_server.call_tool('fdb_optout_all', {'action': 'draft', 'approved': review['review_code']})

        for country, place, law in (('Netherlands', 'netherlands', 'nl_gdpr'), ('Austria', 'austria', 'at_gdpr'), ('Germany', 'germany', 'de_gdpr'), ('Spain', 'spain', 'es_gdpr'), ('Sweden', 'sweden', 'se_gdpr'), ('France', 'france', 'fr_gdpr'), ('Belgium', 'belgium', 'be_gdpr'), ('Portugal', 'portugal', 'pt_gdpr')):
            with self.subTest(country=country), mock.patch.dict(os.environ, {'FDB_HOME': os.path.join(self.folder.name, place)}):
                who = dict(name='Example Person', email='test@example.com', country=country)
                mcp_server.call_tool('fdb_setup', dict(who, place='eu'))
                draft_the_batch()
                state = storage.load()
                code = coverage.market(state['profile'])
                before = {r['broker'] for r in state['requests'].values()}
                self.assertEqual(before, in_batch(code))
                overdue, refused = [item['ref'] for item in records.unsent(state)][:2]
                tracker.mark_sent(state, [overdue, refused])
                state['requests'][overdue]['due_at'] = 1
                self.assertTrue(replies.read_reply(state, refused, 'Your request has been denied.')['answer'])
                waiting = len(records.unsent(state))
                storage.save(state)

                mcp_server.call_tool('fdb_setup', dict(who, place=place))  # the same home under its own name
                draft_the_batch()  # and asking for the batch again writes to nobody twice
                state = storage.load()
                requests = state['requests']
                self.assertEqual(sorted(r['broker'] for r in requests.values()), sorted(before), 'nothing is thrown away or added')
                self.assertTrue(all(regions.allowed(state, r) for r in requests.values()))
                self.assertFalse(regions.allowed(state, dict(requests[overdue], batch_place=['eu'])), 'a damaged record is refused, not a crash')
                # Austria, the Netherlands, Sweden, France and Belgium send the EU letter word for word, so a letter that went out takes their complaint route. Spain's letter differs.
                went_out = law if law in laws.EU_LETTER else 'gdpr'
                self.assertEqual({ref: r['law'] for ref, r in requests.items() if r['sent_at']}, {overdue: went_out, refused: went_out})
                unsent = [r for r in requests.values() if not r['sent_at']]
                self.assertEqual({r['law'] for r in unsent}, {law}, 'one that has not gone out is written again')
                self.assertTrue(any(laws.LAW_TEXT[law] in r['body'] for r in unsent), 'with the text of the new choice')
                if laws.LAW_TEXT[law] != laws.LAW_TEXT['gdpr']:
                    self.assertFalse([r['broker'] for r in unsent if laws.LAW_TEXT['gdpr'] in r['body']], 'and none keeps the old text')
                self.assertEqual(len(records.unsent(state)), waiting, 'the answer to the refusal still goes out')
                self.assertEqual([item['ref'] for item in tracker.chase(state)['reminders']], [overdue])
                again = replies.read_reply(state, refused, 'Your request has been denied.')
                self.assertTrue(again['answer'])
                self.assertNotIn('off the list', again['meaning'])
                self.assertEqual(laws.REGULATOR[law][1] in again['meaning'], law in laws.ROUTE_WITH_REFUSAL, 'the Dutch route comes with the refusal')
                review = batch.plan(state)
                self.assertFalse([item for item in review['letters'] + review['forms'] if not item['ref']], 'nobody is asked twice')

                mcp_server.call_tool('fdb_setup', dict(who, place='eu'))  # and back again
                state = storage.load()
                self.assertEqual(sorted(r['broker'] for r in state['requests'].values()), sorted(before))
                self.assertTrue(all(regions.allowed(state, r) for r in state['requests'].values()))
                self.assertEqual({r['law'] for r in state['requests'].values()}, {'gdpr'})

    def test_a_batch_from_before_your_country_was_a_choice_keeps_working(self):
        who = dict(name='Example Person', email='test@example.com', country='Vietnam')
        mcp_server.call_tool('fdb_setup', dict(who, place='other'))
        review = mcp_server.call_tool('fdb_optout_all', {})
        mcp_server.call_tool('fdb_optout_all', {'action': 'draft', 'approved': review['review_code']})
        state = storage.load()
        before, (overdue, refused) = sorted(r['broker'] for r in state['requests'].values()), [item['ref'] for item in records.unsent(state)][:2]
        self.assertGreater(len(before), 2)
        tracker.mark_sent(state, [overdue, refused])
        state['requests'][overdue]['due_at'] = 1
        storage.save(state)

        mcp_server.call_tool('fdb_setup', dict(who, place='vietnam'))
        state = storage.load()
        self.assertEqual(sorted(r['broker'] for r in state['requests'].values()), before, 'nothing is thrown away')
        self.assertTrue(all(regions.allowed(state, r) for r in state['requests'].values()))
        self.assertEqual({r['law'] for r in state['requests'].values() if not r['sent_at']}, {'vn_pdpl'}, 'one that has not gone out carries the new letter')
        self.assertEqual([item['ref'] for item in tracker.chase(state)['reminders']], [overdue])
        answer = replies.read_reply(state, refused, 'Your request has been denied.')
        self.assertTrue(answer['answer'])
        self.assertNotIn('off the list', answer['meaning'])

    def test_moving_to_another_eu_country_still_ends_the_old_requests(self):
        moves = ((('eu', 'Netherlands'), ('austria', 'Austria')), (('netherlands', 'Netherlands'), ('austria', 'Austria')), (('netherlands', 'Netherlands'), ('eu', 'Belgium')),
                 (('eu', 'Netherlands'), ('eu', 'Belgium')))
        for number, (first, then) in enumerate(moves):
            with self.subTest(first=first, then=then), mock.patch.dict(os.environ, {'FDB_HOME': os.path.join(self.folder.name, 'move-' + str(number))}):
                who = dict(name='Example Person', email='test@example.com')
                mcp_server.call_tool('fdb_setup', dict(who, place=first[0], country=first[1]))
                review = mcp_server.call_tool('fdb_optout_all', {})
                mcp_server.call_tool('fdb_optout_all', {'action': 'draft', 'approved': review['review_code']})
                state = storage.load()
                sent = records.unsent(state)[0]['ref']
                tracker.mark_sent(state, [sent])
                state['requests'][sent]['due_at'] = 1
                law = state['requests'][sent]['law']
                storage.save(state)
                mcp_server.call_tool('fdb_setup', dict(who, place=then[0], country=then[1]))
                state = storage.load()
                self.assertEqual(list(state['requests']), [sent], 'only the letter that went out keeps its record')
                self.assertFalse(regions.allowed(state, state['requests'][sent]))
                self.assertEqual(state['requests'][sent]['law'], law, 'and it keeps the law it was sent under')
                self.assertFalse(tracker.chase(state)['reminders'])

    def test_a_batch_request_follows_the_address_a_new_list_gives(self):
        self.run_cli('Germany', 'd', 'Example Person', 'test@example.com')
        now = storage.load()
        letters = [r for r in now['requests'].values() if r.get('via') != 'form' and now['brokers'][r['broker']]['email']]
        for saved in ('draft', 'sent', 'draft, list read before'):
            state = json.loads(json.dumps(now))
            request = state['requests'][letters[0]['ref']]
            broker = state['brokers'][request['broker']]
            address = broker['email']
            if saved != 'draft, list read before':  # an older version may have downloaded the new list already
                broker['email'] = 'before@example.org'
            request['regional_target'] = 'before@example.org'
            if saved == 'sent':
                request.update(state='sent', sent_at=1, due_at=1)
            self.assertFalse(regions.allowed(state, request))
            roster.take(state, {request['broker']: dict(broker, email=address)})
            with self.subTest(saved=saved):
                self.assertTrue(regions.allowed(state, request))
                if saved != 'sent':
                    self.assertIn(address, Path(request['draft']).read_text(encoding='utf-8'))
                    self.assertIn(address, [item['to'] for item in records.unsent(state) if item['ref'] == request['ref']])
                if saved == 'sent':
                    self.assertEqual([item['ref'] for item in tracker.chase(state)['reminders']], [request['ref']])

    def test_a_batch_form_becomes_a_letter_when_the_company_now_takes_email(self):
        self.run_cli('Germany', 'd', 'Example Person', 'test@example.com')
        state = storage.load()
        key = 'more-acxiom-deutschland'
        request = next(r for r in state['requests'].values() if r['broker'] == key)
        entry = dict(state['brokers'][key])
        state['brokers'][key]['email'] = ''
        request.update(via='form', regional_target=roster.route(state['brokers'][key]))
        request.pop('draft', None)
        roster.take(state, {key: entry})
        self.assertTrue(regions.allowed(state, request))
        self.assertNotIn('via', request)
        self.assertEqual([item['to'] for item in records.unsent(state) if item['ref'] == request['ref']], [entry['email']])

    def test_set_profile_preserves_batch_market_when_place_is_unchanged(self):
        self.run_cli('Italy', 'd', 'Example Person', 'test@example.com')
        state = storage.load()
        self.assertEqual(state['profile'].get('batch_country'), 'IT')
        sent_ref = records.unsent(state)[0]['ref']
        tracker.mark_sent(state, [sent_ref])
        before_refs = set(state['requests'])
        person.set_profile(state, 'Example Person', 'test@example.com', '', '', '', 'eu', email2='other@example.com')
        self.assertEqual(state['profile'].get('batch_country'), 'IT')
        tracker.redraft(state)
        self.assertEqual(set(state['requests']), before_refs)
        self.assertTrue(regions.allowed(state, state['requests'][sent_ref]))
        # Explicitly setting a different country or changing place clears batch_country
        person.set_profile(state, 'Example Person', 'test@example.com', '', '', 'Belgium', 'eu')
        self.assertNotIn('batch_country', state['profile'])
        self.assertEqual(coverage.market(state['profile']), 'BE')

    def test_set_profile_preserves_batch_state_when_place_is_unchanged(self):
        self.run_cli('US-OH', 'd', 'Example Person', 'test@example.com')
        state = storage.load()
        self.assertEqual(state['profile'].get('batch_state'), 'OH')
        before_refs = set(state['requests'])
        person.set_profile(state, 'Example Person', 'test@example.com', '', '', '', 'us_other')
        self.assertEqual(state['profile'].get('batch_state'), 'OH')
        tracker.redraft(state)
        self.assertEqual(set(state['requests']), before_refs)
        person.set_profile(state, 'Example Person', 'test@example.com', '', '', '', 'california')
        self.assertNotIn('batch_state', state['profile'])
