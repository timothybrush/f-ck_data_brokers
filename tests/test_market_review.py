"""The second market review. Each case checks the allowlist and its complement."""

import unittest
from pathlib import Path
from unittest import mock

from fuck_data_brokers import (batch, coverage, errors, formcheck, mcp_server, records,
                               regions, roster, storage, tracker)
from .support import FdbCase


def states(text):
    return {'US-' + s for s in text.split()}


ALL_STATES = {'US'} | states(' '.join(coverage.STATES.keys())) - {'US-DC'}
AUDIENCES = {
    'more-aged-solar-leads': states('CA CO CT UT VA'),
    'more-alumni-us': states('AL AR AZ CA DC FL GA IA IL IN MA MI MN NC NJ NM NY OH OK OR PA SC TX VA WA'),
    'more-amazinghiring': set('BE BG CH CZ DE DK ES FI FR GB GR HU IE IT NL NO PL PT RO SE'.split()),
    'more-binary-house-coresignal': set(('AE AL AR AT AU BD BE BG BR CA CH CN CY CZ DE DK DO EG ES FI FR GB GD GR HR '
                                         'HU IE IN IR IT KE KR LB LU LV MA ME MK NA NG NL NO PK PL PT QA RO RS '
                                         'RU SA SE SK TH TN TR UA UY').split()) | {'CA-QC'},
    'more-callapp-software': states('CA CT FL GA IN MA MI MN MS NC NH NJ NV NY OH VA') |
                             set('BR CO ES FR GB GT IL IN IT MX MY SA ZA'.split()),
    'more-drunk-drivers-drunkdrivers-org': states('AL AR AZ CA CO FL GA IA ID IL IN KS KY LA MD ME MI MN MO MS '
                                                'MT NC ND NE NH NJ NM NV OH OK OR PA SC TN TX UT VA WI WV WY'),
    'more-egentic': set('DE ES FR GB IT SE'.split()),
    'more-mugshots-org': states('AL AZ CA FL IL NC NY PA TX'),
    'more-n-f-o-software-development-me-app': {'IL'},
    'more-propertyrec': ALL_STATES,
    'more-propertyrecs': ALL_STATES,
    'more-sprouts-ai': {'SG', 'MY', 'ID'},
    'more-trade-desk': set('AU CA CA-QC DE DK ES FI FR GB HK ID IN IT JP NO PH SE SG TW US-CA VN'.split()),
    'more-truthviewer': ALL_STATES | {'US-DC'},
    'more-yasni': {'DE'},
    'more-zeotap-data': {'FR', 'DE', 'IT', 'ES', 'GB'},
    'more-zlookup': ALL_STATES | {'US-DC'},
}
HELD = {'more-' + s for s in ('arre-st', 'classmates-com', 'clodura-ai', 'fastbase', 'national-cellular-directory',
                               'propertyiq', 'wyty', 'zeotap')}
MAIL = {'more-' + s for s in ('aged-solar-leads', 'egentic', 'sprouts-ai', 'yasni', 'zeotap-data')}


def resident(place, country='', region=''):
    return dict(place=place, country=country, region=region, city='', name='Test Resident', email='test@example.com')


class MarketReviewTests(unittest.TestCase):
    def test_all_states_countries_territories_and_broad_selections(self):
        markets = coverage.markets()
        self.assertEqual(set(markets['withheld']), HELD)
        self.assertTrue(all(markets['providers'][k]['enforce_market'] for k in AUDIENCES))
        places = set(markets['countries']) | ALL_STATES | {'US-DC', 'CA-QC', 'EEA'}
        rows = {code: coverage.reviewed(code) for code in places}
        rows.update({code.upper(): regions.reviewed(place) for place, code in regions.PLACES.items()})
        for key in AUDIENCES.keys() | HELD:
            with self.subTest(key=key):
                self.assertEqual({code for code in rows if key in rows[code]}, AUDIENCES.get(key, set()))
                for code in AUDIENCES.get(key, set()):
                    record = rows[code][key]
                    self.assertEqual(bool(record['email']), key in MAIL)
                    if key not in MAIL:
                        self.assertTrue(record['rights_url'].startswith('https://'))
                        self.assertTrue(coverage.instructions(key))

    def test_ordinary_requests_and_previews_agree_on_the_new_markets(self):
        selected = AUDIENCES.keys() | HELD
        brokers = {key: coverage.catalog()[1][key] for key in selected}
        for profile in [resident('eu'), resident('eu', 'Germany'), resident('us_other'),
                        resident('uk'), resident('other', 'Malaysia'), resident('israel'),
                        resident('quebec'), resident('us_other', 'USA', 'DC'), resident('colorado')]:
            code = coverage.market(profile)
            state = dict(profile=profile, brokers=brokers.copy(), requests={}, business=True)
            expected = {key for key, markets in AUDIENCES.items() if code in markets}
            sellers = {key for key in expected if brokers[key].get('business')}
            if code == 'EEA':  # sellers alone cover the whole area, and the batch leaves them out
                with self.assertRaises(errors.Oops):
                    batch.plan(state)
            else:
                review = batch.plan(state)
                self.assertEqual({item['key'] for item in review['forms'] + review['letters']} & selected, expected - sellers, code)
            self.assertEqual(regions.available(state).keys() & selected, expected, code)
            for key, broker in brokers.items():
                if key not in expected:
                    for forms in (False, True):
                        self.assertFalse(tracker.eligible_first(state, key, broker, broker['name'].lower(), forms), (code, key))

    def test_withheld_routes_cannot_be_reactivated_by_cached_details(self):
        for key in HELD:
            broker = coverage.catalog()[1][key]
            for profile in [resident('california'), resident('uk'), resident('eu', 'Germany'), resident('china')]:
                state = dict(profile=profile, brokers={key: broker}, requests={}, business=True)
                self.assertFalse(regions.allowed(state, dict(broker=key)), key)
                self.assertFalse(tracker.prepare(state, match=broker['name']), key)
                self.assertFalse(tracker.prepare_forms(state, match=broker['name']), key)


class MarketDeliveryTests(FdbCase):
    def setUp(self):
        super().setUp()
        for target in ['socket.socket', 'webbrowser.open_new_tab']:
            block = mock.patch(target, side_effect=AssertionError(target))
            block.start()
            self.addCleanup(block.stop)

    def test_upgrade_old_mailboxes_offline_without_retargeting_history(self):
        self.state['profile'] = resident('uk')
        key = 'more-callapp-software'
        old = dict(coverage.catalog()[1][key], email='previous@example.com')
        self.state['brokers'][key] = old.copy()
        self.assertFalse(tracker.prepare(self.state, match=old['name']))
        review = batch.plan(self.state)
        self.assertIn(key, {item['key'] for item in review['forms']})
        self.assertFalse(self.state['brokers'][key]['email'])
        self.state['brokers'][key] = old.copy()
        existing = dict(broker=key, ref='old', state='draft', sent_at=0, subject='Old draft', body='Old request')
        self.state['requests']['old'] = existing
        self.assertIn(old['name'], batch.plan(self.state)['unchanged'])
        self.assertEqual(self.state['brokers'][key], old)
        self.assertFalse(regions.allowed(self.state, existing))

    def test_move_hides_forms_and_old_nonbatch_drafts_before_delivery(self):
        self.state['profile'] = resident('eu', 'Germany')
        keys = ('more-yasni', 'more-amazinghiring')
        self.state['brokers'] = {k: coverage.catalog()[1][k] for k in keys}
        mail, = tracker.prepare(self.state)
        form, = tracker.prepare_forms(self.state, match='AmazingHiring, Inc.')
        self.assertTrue(records.unsent(self.state))
        self.assertTrue(records.forms_waiting(self.state))
        self.state['profile'] = resident('eu', 'Austria')
        self.assertFalse(tracker.send_queue(self.state, 100))
        self.assertFalse(records.forms_waiting(self.state))
        for r in [mail, form]:
            with self.assertRaises(errors.Oops):
                tracker.mark_sent(self.state, [r['ref']])

    def test_region_change_invalidates_preview_and_pins_form_destination(self):
        self.state['profile'] = resident('us_other', 'USA', 'WA')
        review = batch.plan(self.state)
        self.state['profile']['region'] = 'DC'
        with self.assertRaises(errors.Oops):
            batch.prepare(self.state, review)
        self.assertEqual(self.state['requests'], {})
        review = batch.plan(self.state)
        result = batch.prepare(self.state, review)
        first = set(self.state['requests'])
        batch.prepare(self.state, batch.plan(self.state))
        self.assertEqual(first, set(self.state['requests']))
        key = 'more-truthviewer'
        request = next(r for r in records.forms_waiting(self.state) if r['broker'] == key)
        self.assertIn('Remove My Information', Path(result['forms_page']).read_text(encoding='utf-8'))
        request['form_url'] = 'https://untrusted.example.com/redirect'
        self.assertEqual(formcheck.request_form(self.state, request), coverage.reviewed('US-DC')[key]['rights_url'])
        self.state['brokers'][key]['rights_url'] = 'https://untrusted.example.com/changed'
        self.assertNotIn(request, records.forms_waiting(self.state))

    def test_old_zeotap_contact_is_not_used_for_its_former_data_division(self):
        self.state['profile'] = resident('uk')
        self.state['brokers']['more-zeotap'] = coverage.catalog()[1]['more-zeotap']
        review = batch.plan(self.state)
        route, = [r for r in review['letters'] if 'zeotap' in r['key']]
        self.assertEqual((route['key'], route['to'].split('@')[1]), ('more-zeotap-data', 'roq.ad'))
        roster.skip_brokers(self.state, 'Zeotap Data')
        self.assertNotIn(route, batch.plan(self.state)['letters'])

    def test_number_unlisting_stays_on_the_provider_site(self):
        self.state['profile'] = resident('israel')
        storage.save(self.state)
        preview = mcp_server.call_tool('fdb_optout_all', {})
        mcp_server.call_tool('fdb_optout_all', dict(action='draft', approved=preview['review_code']))
        result = mcp_server.call_tool('fdb_forms', dict(match='CallApp Software Ltd.'))
        names = {'CallApp Software Ltd.', 'N.F.O Software Development Ltd. (me.app)'}
        forms = [r for r in result['forms'] if r['broker'] in names]
        self.assertEqual({r['broker'] for r in forms}, names)
        for item in forms:
            self.assertEqual(set(item['enter']), {'request_text'})
            self.assertNotIn('test@example.com', str(item))
            self.assertNotIn('Test Resident', str(item))
            self.assertIn('number', item['instructions']['en'])
