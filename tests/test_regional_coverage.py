"""Positive regional coverage at selection, review, form and delivery time."""

import contextlib
import io
import json
import os
import time
from pathlib import Path
from unittest import mock

from fuck_data_brokers import (cli, commands, errors, formcheck, laws, mcp_server, optouts, pages,
                               person, prompts, records, regions, registry, replies, roster, storage, templates, tracker)

from .support import FdbCase


class RegionalCoverageTests(FdbCase):
    def setUp(self):
        super().setUp()
        blocked = mock.patch('socket.socket', side_effect=AssertionError('Network access'))
        blocked.start()
        self.addCleanup(blocked.stop)

    def select(self, place, country=''):
        person.set_profile(self.state, '李小明', 'reply@example.com', 'Private Town', 'Private County',
                           country, place, 'known@example.com', reply_only=True)
        tracker.redraft(self.state)

    def test_only_the_reviewed_work_contacts_even_with_the_worldwide_list_cached(self):
        for place, term in [('china', '第四十七条'), ('hong_kong', '直接促銷'),
                            ('macao', '第8/2005號法律'), ('taiwan', '行銷')]:
            with self.subTest(place=place):
                self.state = storage.load()
                self.person('other')
                self.state['brokers']['custom'] = {'name': 'My Company', 'email': 'privacy@example.com', 'only': [place]}
                roster.business(self.state, True)
                self.select(place)
                with mock.patch.object(registry, 'gather', side_effect=AssertionError('Global import')):
                    report = roster.load_brokers(self.state)
                    size, email = {'china': (22, 12), 'hong_kong': (11, 4), 'macao': (7, 3), 'taiwan': (11, 5)}[place]
                    self.assertEqual((report['in_registry'], report['with_email']), (size, email))
                self.assertFalse(roster.business(self.state)['written_to'])
                self.assertEqual(tracker.status(self.state)['brokers_known'], size)
                companies = roster.find_brokers(self.state)['brokers']
                self.assertEqual(len(companies), size)
                self.assertTrue({'AroundDeal', 'Lusha Systems, Inc'}.issubset(c['name'] for c in companies))
                for row in companies:
                    self.assertTrue(all(row[k].startswith('https://') for k in ('evidence', 'rights_url')))
                self.assertFalse(tracker.prepare(self.state))
                self.assertFalse(tracker.prepare_forms(self.state))
                self.assertFalse(tracker.prepare(self.state, match='Lusha'))
                roster.business(self.state, True)
                self.assertFalse(tracker.prepare(self.state, match='My Company', keys={'custom'}))
                with self.assertRaises(errors.Oops):
                    roster.add_broker(self.state, 'Other', 'privacy@example.com')
                letters = tracker.prepare(self.state, 9999)
                forms = tracker.prepare_forms(self.state, 9999)
                self.assertEqual({q['broker'] for q in letters}, {'ca-1052', 'ca-1064', 'more-signalhire'})
                self.assertEqual({q['broker'] for q in forms}, {'more-arounddeal', 'ca-1083', 'more-moltsets'} |
                                 ({'ca-1320'} if place != 'macao' else set()) |
                                 ({'more-binary-house-coresignal'} if place == 'china' else set()))
                letter = next(q for q in letters if q['broker'] == 'ca-1052')
                form = next(q for q in forms if q['broker'] == 'more-arounddeal')
                for request in letters + forms:
                    self.assertEqual(request['law'], laws.PLACES[place][1])
                    self.assertIn(term, request['body'])
                    self.assertIn('known@example.com', request['body'])
                    self.assertNotIn('Private Town', request['body'])
                    self.assertNotIn('Private County', request['body'])
                    self.assertNotIn('[', request['body'])
                    self.assertIn('customer searches', request['body'])
                self.assertIn('only for privacy requests', letter['body'])
                self.assertEqual(formcheck.request_form(self.state, form), 'https://www.arounddeal.com/remove-profile')
                page = Path(pages.write_forms_page(self.state)).read_text(encoding='utf-8')
                self.assertNotIn('Private Town', page)
                self.assertNotIn('javascript:', page)
                self.assertIn('李小明', page)

    def test_route_matrix_covers_each_supported_and_unsupported_pair(self):
        all_places = set(regions.PLACES)
        expected = {k: all_places for k in ('ca-1052', 'more-arounddeal', 'ca-1064', 'more-signalhire',
                                            'ca-1083', 'more-moltsets', 'step-infobel')}
        expected.update({k: {'china'} for k in ('more-tungee', 'more-qichamao', 'more-qixinbao', 'more-dnb-cn',
                         'step-qcc', 'step-shuidi', 'step-tianyancha', 'step-jiguang', 'step-umeng',
                         'step-talkingdata', 'step-baidu', 'step-tencent', 'step-360', 'step-dianhua')})
        expected['more-binary-house-coresignal'] = {'china'}
        expected['more-trade-desk'] = {'hong_kong', 'taiwan'}
        expected['ca-1320'] = all_places - {'macao'}
        expected['step-vpon'] = all_places - {'china'}
        expected['step-bridgewell'] = expected['step-whoscall'] = expected['step-dnb-tw'] = {'taiwan'}
        expected['step-hkjunkcall'] = expected['more-dnb-hk'] = {'hong_kong'}
        data = json.loads(self.more.read_text(encoding='utf-8'))
        self.assertEqual(set(data['regional']), set(expected))
        for place in all_places:
            self.state = storage.load()
            self.select(place)
            roster.business(self.state, True)
            reviewed = regions.reviewed(place)
            for key, places in expected.items():
                with self.subTest(place=place, key=key):
                    row = data['regional'][key]
                    self.assertEqual(set(row['coverage']), places)
                    self.assertEqual(key in reviewed, place in places)
                    if key in reviewed:
                        self.assertEqual(reviewed[key]['evidence'], row['coverage'][place])
                    if key not in reviewed or row['mode'] == 'manual':
                        self.assertNotIn(key, self.state['brokers'])
                        # A cached or hand-added entry with a plausible name cannot make this route sendable.
                        with mock.patch.dict(self.state['brokers'], {key: {**row, 'only': [place]}}):
                            for form in (False, True):
                                self.assertFalse(tracker.prepare(self.state, match=row['name'], forms=form, keys={key}))
                        continue
                    phone = {'step-hkjunkcall': '+85260000000', 'step-whoscall': '+886900000000'}.get(key)
                    made, = tracker.prepare(self.state, match=row.get('alias', row['name']), forms=not row['email'], my_number=phone)
                    self.assertEqual(made['broker'], key)
                    self.assertTrue(regions.allowed(self.state, made))
                    if row['email']:
                        self.assertEqual(records.unsent(self.state)[-1]['to'], row['email'])
                    else:
                        self.assertEqual(formcheck.request_form(self.state, made), row['rights_url'])
                    if key == 'ca-1064':
                        self.assertIn('Privacy Request', made['subject'])
                    if key.startswith('more-dnb-'):
                        self.assertIn('licensed for B2B marketing', made['body'])
                        self.assertNotIn('customer searches', made['body'])

    def test_a_reviewed_address_is_read_once_and_judged_as_before(self):
        # The address of a reviewed row is judged the way a typed one is: in one pass, with no pattern, with the same answer.
        row = {'mode': 'work', 'category': 'profile'}
        for email in ('', 'privacy@broker.example.com', 'a@b.c', 'first.last+tag@mail.example.org'):
            self.assertTrue(regions.route_ok(dict(row, email=email), 'china'), email)
        for email in ('privacy', 'privacy@', '@broker.example.com', 'privacy@broker', 'privacy@broker.', 'privacy@.com', 'pri vacy@broker.example.com', 'a@b@c.example.com',
                      'privacy@broker.example.com\n', None, 5, ['privacy@broker.example.com']):
            self.assertFalse(regions.route_ok(dict(row, email=email), 'china'), repr(email))
        started = time.perf_counter()
        for email in ('a@' + '.' * 200000 + '@', 'a@' + 'b.' * 100000 + ' ', '.' * 200000):
            self.assertFalse(regions.route_ok(dict(row, email=email), 'china'))
        self.assertLess(time.perf_counter() - started, 20)

    def test_named_requests_keep_their_scope_through_forms_and_followups(self):
        for place, key, scope in [('china', 'more-qixinbao', 'official register'),
                                  ('china', 'more-dnb-cn', 'licensed for B2B marketing'),
                                  ('hong_kong', 'more-dnb-hk', 'licensed for B2B marketing')]:
            with self.subTest(place=place, key=key):
                self.state = storage.load()
                self.select(place)
                broker = regions.reviewed(place)[key]
                profile = person.for_broker(self.state['profile'], broker)
                law = laws.PLACES[place][1]
                title, body = templates.first_letter(profile, broker, law, 'TEST')
                self.assertIn(scope, body)
                self.assertIn('known@example.com', body)
                self.assertNotIn('customer searches', body)
                self.assertEqual(templates.form_text(profile, law, 'TEST', key), body)
                request = dict(subject=title, ref='TEST', sent_at=1234567890, state='sent')
                reminder = templates.reminder_letter(profile, broker, law, request)[1]
                self.assertNotRegex(reminder, '刪除|删除')
                for kind in ('wants_id', 'refused'):
                    text = templates.answer_letter(profile, broker, law, request, kind)[1]
                    self.assertNotIn('stop publishing, selling and sharing', text)
                    self.assertIn('original request', text)

    def test_removing_a_market_or_a_source_fails_closed(self):
        data = json.loads(self.more.read_text(encoding='utf-8'))
        record = data['regional']['more-signalhire']
        record['coverage'].pop('macao')
        self.assertNotIn('more-signalhire', regions.select(data, 'macao'))
        self.assertIn('more-signalhire', regions.select(data, 'china'))
        for field, invalid in (('coverage', []), ('coverage', {'china': 'unknown'}), ('contact_source', ''),
                               ('checked', ''), ('rights_url', 'http://example.com'), ('mode', 'unknown')):
            with mock.patch.dict(record, {field: invalid}):
                self.assertNotIn('more-signalhire', regions.select(data, 'china'))
        data['dead'][record['email']] = 'retired'
        self.assertNotIn('more-signalhire', regions.select(data, 'china'))

    def test_expansion_does_not_enlarge_previously_saved_consent(self):
        self.select('china')
        self.state['business'] = True
        self.state.pop('regional_work', None)
        roster.keep_current(self.state)
        self.assertFalse(tracker.prepare(self.state))
        self.assertFalse(tracker.prepare_forms(self.state))
        roster.business(self.state, True)
        self.state['regional_work'] = ['ca-1052', 'more-arounddeal']
        storage.save(self.state)
        self.state = roster.keep_current(storage.load())
        self.assertEqual([r['broker'] for r in tracker.prepare(self.state)], ['ca-1052'])
        self.assertEqual([r['broker'] for r in tracker.prepare_forms(self.state)], ['more-arounddeal'])
        roster.business(self.state, True)
        self.assertEqual({r['broker'] for r in tracker.prepare(self.state)}, {'ca-1064', 'more-signalhire'})
        self.assertFalse(tracker.prepare(self.state, match='企'))
        selected, = tracker.prepare(self.state, match='启信宝')
        self.assertIn('不要求更改企业登记', selected['body'])
        self.assertEqual(roster.find_brokers(self.state, 'Qixinbao')['matching'], 1)
        self.assertEqual(roster.skip_brokers(self.state, 'Qixinbao')['brokers'], ['启信宝'])
        self.assertNotIn(selected['ref'], self.state['requests'])
        self.select('macao')
        self.assertFalse(records.unsent(self.state))
        self.assertFalse(records.forms_waiting(self.state))
        self.assertFalse(roster.find_brokers(self.state, '启信宝')['matching'])

    def test_each_promoted_mailbox_sends_only_on_explicit_selection(self):
        cases = [
            ('china', 'Qichacha', 'step-qcc', '企业名录'),
            ('china', 'Tianyancha', 'step-tianyancha', '企业名录'),
            ('china', 'Jiguang', 'step-jiguang', '撤回'),
            ('china', '友盟+', 'step-umeng', '撤回'),
            ('china', 'TalkingData', 'step-talkingdata', '撤回'),
            ('hong_kong', 'HKJunkCall', 'step-hkjunkcall', '核實'),
            ('taiwan', 'Whoscall', 'step-whoscall', '核實'),
            ('taiwan', '鄧白氏', 'step-dnb-tw', '商業聯繫資料庫'),
        ]
        for place, name, key, expected in cases:
            with self.subTest(key=key):
                self.state = {'requests': {}, 'brokers': {}}
                self.select(place)
                row = regions.reviewed(place)[key]
                roster.business(self.state, True)
                self.assertFalse(tracker.prepare(self.state, keys={key}))
                self.assertFalse(tracker.prepare(self.state, match=name[:-1], keys={key}))
                roster.skip_brokers(self.state, name)
                self.assertFalse(tracker.prepare(self.state, match=name))
                roster.skip_brokers(self.state, name, undo=True)
                number = {'step-hkjunkcall': '+85260000000', 'step-whoscall': '+886900000000'}.get(key)
                request, = tracker.prepare(self.state, match=name, my_number=number)
                self.assertEqual(request['broker'], key)
                self.assertEqual(request['regional_target'], row['email'])
                self.assertFalse(tracker.prepare(self.state, match=name, my_number=number))
                seen, server, no_wait = self.mail_server()
                with server, no_wait, mock.patch.dict(os.environ, {'FDB_SMTP_HOST': 'smtp.example.com'}):
                    self.assertEqual(tracker.send_all(self.state, password='app-password-for-test'), [request['ref']])
                msg, = seen['messages']
                self.assertEqual(str(msg['To']), row['email'])
                body = msg.get_content()
                self.assertIn(expected, body)
                self.assertNotIn('Private Town', body)
                self.assertNotIn('customer searches', body)
                if number:
                    self.assertIn(number, body)
                    self.assertNotIn(number, str(msg['Subject']))
                    self.assertNotIn(number, str(self.state['profile']))
                if row['category'] in ('number', 'device'):
                    self.assertNotIn('known@example.com', body)
                    self.assertNotIn('李小明', body)
                    request['due_at'] = 1
                    reminder, = tracker.chase(self.state)['reminders']
                    self.assertNotIn('known@example.com', reminder['body'])
                    self.assertNotIn('李小明', reminder['body'])

    def test_five_new_form_routes_need_manual_submission_and_keep_identity_separate(self):
        self.select('china')
        storage.save(self.state)
        for name, key in [('水滴信用', 'step-shuidi'), ('Baidu Number', 'step-baidu'), ('Dianhua', 'step-dianhua'),
                          ('Tencent Mobile Manager', 'step-tencent'), ('InfobelPRO', 'step-infobel')]:
            result = mcp_server.call_tool('fdb_forms', {'match': name})
            item, = [form for form in result['forms'] if form['broker'] == regions.reviewed('china')[key]['name']]
            self.assertEqual(item['form_page'], regions.reviewed('china')[key]['rights_url'])
            self.assertIn('Reference ', item['enter']['request_text'])
            page = Path(result['page_for_the_person']).read_text(encoding='utf-8')
            self.assertNotIn('javascript:', page)
            if key != 'step-infobel':
                self.assertEqual(set(item['enter']), {'request_text'})
                self.assertNotIn('李小明', page)
                self.assertNotIn('known@example.com', page)
            else:
                self.assertIn('listing', item['enter']['request_text'])
                self.assertIn('known@example.com', page)
        state = storage.load()
        self.assertEqual(len(records.forms_waiting(state)), 5)
        self.assertFalse(tracker.send_queue(state, 100))
        self.assertTrue(all(not r['sent_at'] for r in state['requests'].values()))
        self.assertFalse(tracker.prepare_forms(state, match='InfobelPRO'))
        self.state = state
        self.select('hong_kong')
        self.assertFalse(records.forms_waiting(self.state))
        self.assertFalse(tracker.prepare_forms(self.state, match='Dianhua'))

    def test_numbers_cannot_be_borrowed_or_passed_to_any_other_service(self):
        self.select('taiwan')
        read = mock.Mock(return_value='+85260000000')
        for name in ('', 'Whos', 'HKJunkCall', 'InfobelPRO', 'Lusha Systems, Inc'):
            with self.assertRaises(errors.Oops):
                tracker.prepare(self.state, match=name, my_number=read)
        read.assert_not_called()
        for bad in (None, '', '123456', '+85260000000', '+8860900000000', '+886900000000\nCC: user@example.com'):
            with self.assertRaises(errors.Oops):
                tracker.prepare(self.state, match='Whoscall', my_number=bad)
        self.assertFalse(self.state['requests'])
        self.assertFalse(tracker.prepare(self.state, match='Whoscall', my_number=read, confirm=lambda: False))
        read.assert_not_called()
        storage.save(self.state)
        with contextlib.redirect_stdout(io.StringIO()) as out, mock.patch.object(
                prompts, 'read_prompt', side_effect=['y', '+886 900000000']) as ask:
            self.assertEqual(cli.main(['letters', '--match', 'Whoscall', '--my-number']), 0)
        self.assertTrue(ask.call_args.kwargs['secret'])
        self.assertNotIn('900000000', out.getvalue())
        self.state = storage.load()
        self.assertIn('+886900000000', records.unsent(self.state)[0]['body'])
        self.select('hong_kong')
        self.assertFalse(records.unsent(self.state))
        with self.assertRaises(errors.Oops):
            tracker.prepare(self.state, match='HKJunkCall', my_number='+886900000000')
        storage.save(self.state)
        out = mcp_server.call_tool('fdb_write_letters', {'match': 'HKJunkCall', 'my_number': '+85260000000'})
        self.assertEqual(out['written'], 1)
        self.assertNotIn('60000000', str(out))
        self.state = storage.load()
        self.select('hong_kong')
        self.assertFalse(records.unsent(self.state))

    def test_saved_target_and_region_are_checked_again_at_delivery(self):
        self.select('china')
        letter, = tracker.prepare(self.state, match='Qichacha')
        form, = tracker.prepare_forms(self.state, match='Shuidi')
        for r in (letter, form):
            r['regional_target'] = 'changed@example.com'
        roster.keep_current(self.state)
        self.assertFalse(tracker.send_queue(self.state, 100))
        self.assertFalse(records.forms_waiting(self.state))
        self.assertFalse(formcheck.request_form(self.state, form))
        self.assertFalse(tracker.record_sent(self.state, ['all']))
        self.state['profile']['country'] = 'Macao'
        self.assertFalse(regions.available(self.state))
        with self.assertRaises(errors.Oops):
            tracker.prepare(self.state, match='Tianyancha')
        with self.assertRaises(errors.Oops):
            commands.do_control(self.state, '360')

    def test_local_controls_only_open_matching_official_links(self):
        for place in regions.PLACES:
            self.select(place)
            with mock.patch('webbrowser.open_new_tab', return_value=True) as opened, contextlib.redirect_stdout(io.StringIO()):
                for name, key, places in [('Vpon', 'step-vpon', ('hong_kong', 'macao', 'taiwan')),
                                          ('Bridgewell', 'step-bridgewell', ('taiwan',)),
                                          ('360', 'step-360', ('china',))]:
                    opened.reset_mock()
                    if place in places:
                        commands.do_control(self.state, name)
                        opened.assert_called_once_with(regions.reviewed(place)[key]['rights_url'])
                    else:
                        with self.assertRaises(errors.Oops):
                            commands.do_control(self.state, name)
                        opened.assert_not_called()
                for bad in ('', 'Vp', 'Lusha Systems, Inc', 'https://example.com', 'Whoscall'):
                    opened.reset_mock()
                    with self.assertRaises(errors.Oops):
                        commands.do_control(self.state, bad)
                    opened.assert_not_called()
                self.assertFalse(self.state['requests'])
                self.assertFalse(records.unsent(self.state))

    def test_manual_routes_never_use_the_person_or_appear_in_the_outbox(self):
        self.select('china')
        with contextlib.redirect_stdout(io.StringIO()) as out:
            commands.do_find(self.state, '企查查')
            commands.do_forms(self.state, match='360')
        self.assertIn('help.qcc.com', out.getvalue())
        self.assertIn('360.cn/about/contactus', out.getvalue())
        self.assertNotIn('李小明', out.getvalue())
        self.assertNotIn('known@example.com', out.getvalue())
        self.assertFalse(self.state['requests'])
        storage.save(self.state)
        with io.TextIOWrapper(io.BytesIO(), encoding='cp1252') as pipe, contextlib.redirect_stdout(pipe):
            self.assertEqual(cli.main(['find', 'Qichacha']), 0)
            self.assertEqual(pipe.encoding, 'cp1252')
            self.assertIn('企查查', pipe.buffer.getvalue().decode('utf-8'))
        step, = mcp_server.call_tool('fdb_find_brokers', {'text': '360'})['self_service']
        self.assertEqual(step['name'], '360手机卫士')
        self.assertFalse(mcp_server.call_tool('fdb_forms', {'match': '360'})['forms'])
        self.select('taiwan')
        self.assertFalse(roster.find_brokers(self.state, '360')['self_service'])
        self.assertFalse(roster.find_brokers(self.state, 'Jiguang')['brokers'])
        self.assertIn('Bridgewell', ' '.join(person.more(self.state)))

    def test_scheduled_runs_do_not_enrol_anyone_and_skip_still_wins(self):
        self.select('cn')
        initial = tracker.routine(self.state, limit=1000, send=True)
        self.assertEqual((initial['waiting_to_send'], initial['forms_waiting'], initial['sent']), (0, 0, []))
        roster.business(self.state, True)
        self.state['skip'] = ['ca-1052']
        result = tracker.routine(self.state, limit=1000)
        self.assertEqual((result['waiting_to_send'], result['forms_waiting']), (2, 5))
        roster.business(self.state, False)
        self.assertEqual(records.forms_waiting(self.state), [])

    def test_real_send_path_with_a_fake_mail_server_and_explicit_selection(self):
        self.select('中国大陆')
        self.assertFalse(tracker.prepare(self.state, keys={'ca-1052'}))
        letter, = tracker.prepare(self.state, match='Lusha Systems, Inc')
        form, = tracker.prepare_forms(self.state, match='AroundDeal')
        seen, server, no_wait = self.mail_server()
        with server, no_wait, mock.patch.dict(os.environ, {'FDB_SMTP_HOST': 'smtp.example.com'}):
            self.assertEqual(tracker.send_all(self.state, password='app-password-for-test'), [letter['ref']])
        message, = seen['messages']
        self.assertEqual(message['To'], regions.reviewed('china')['ca-1052']['email'])
        self.assertIn('职业档案', str(message['Subject']))
        self.assertIn('第四十七条', message.get_content())
        self.assertEqual(records.forms_waiting(self.state), [form])
        letter['due_at'] = 1
        reminder, = tracker.chase(self.state)['reminders']
        self.assertIn('请告知是否收到', reminder['body'])
        self.assertNotIn('[日期', reminder['body'])

    def test_stale_drafts_forms_and_replies_cannot_reach_an_uncovered_recipient(self):
        self.person()
        self.state['brokers']['form'] = {'name': 'A Form', 'email': '', 'website': 'https://form.example.com'}
        sent, draft = tracker.prepare(self.state, 2)
        sheet, = tracker.prepare_forms(self.state, 1)
        tracker.mark_sent(self.state, [sent['ref']])
        sent['due_at'] = 1
        self.assertTrue(tracker.chase(self.state)['reminders'])
        self.assertEqual(len(records.unsent(self.state)), 2)
        send_page, forms_page = Path(pages.write_send_page(self.state)), Path(pages.write_forms_page(self.state))
        # A legacy profile written before the regional feature, without a setup/redraft migration.
        self.state['profile'].update(place='other', country='Macau')
        self.assertFalse(tracker.send_queue(self.state, 100))
        self.assertFalse(records.forms_waiting(self.state))
        self.assertFalse(tracker.record_sent(self.state, ['all']))
        with self.assertRaisesRegex(errors.Oops, 'setup'):
            tracker.prepare(self.state)
        for op, args in ((tracker.mark_sent, ([draft['ref']],)), (tracker.form_problem, (sheet['ref'], 'broken')),
                         (tracker.form_demands_id, (sheet['ref'],)), (formcheck.form_check, (sheet['ref'],))):
            with self.assertRaises(errors.Oops):
                op(self.state, *args)
        self.select('macao', '澳門')
        storage.save(self.state)
        self.assertIn(sent['ref'], self.state['requests'])
        self.assertNotIn(draft['ref'], self.state['requests'])
        self.assertNotIn(sheet['ref'], self.state['requests'])
        self.assertNotIn(draft['ref'], send_page.read_text(encoding='utf-8'))
        self.assertNotIn(sheet['ref'], forms_page.read_text(encoding='utf-8'))
        self.assertFalse(tracker.chase(self.state)['reminders'])
        result = replies.read_reply(self.state, sent['ref'], 'To proceed, please send a copy of your passport.')
        self.assertFalse(result.get('answer'))
        self.assertFalse(records.unsent(self.state))

    def test_a_changed_destination_missing_evidence_or_regional_move_blocks_delivery(self):
        self.select('hk')
        roster.business(self.state, True)
        letter, = tracker.prepare(self.state, match='Lusha Systems, Inc')
        form, = tracker.prepare_forms(self.state, match='AroundDeal')
        broker = self.state['brokers'][letter['broker']]
        with mock.patch.dict(broker, {'email': 'new@example.com'}):
            self.assertFalse(records.unsent(self.state))
        with mock.patch.dict(broker, {'evidence': ''}):
            self.assertFalse(tracker.send_queue(self.state, 100))
        with mock.patch.object(regions, 'reviewed', return_value={}):
            self.assertFalse(roster.find_brokers(self.state)['matching'])
            self.assertFalse(records.forms_waiting(self.state))
            self.assertFalse(records.unsent(self.state))
        self.state['profile']['place'] = 'taiwan'
        self.assertFalse(records.unsent(self.state))
        self.assertFalse(formcheck.request_form(self.state, form))
        self.select('uk')
        self.assertFalse(records.unsent(self.state))
        self.assertFalse(records.forms_waiting(self.state))
        self.assertFalse(roster.find_brokers(self.state, 'AroundDeal')['matching'])

    def test_a_reply_cannot_change_the_reviewed_mailbox_or_form(self):
        letter = self.sent_request('china')
        broker = self.state['brokers'][letter['broker']]
        original = broker['email']
        result = replies.read_reply(self.state, letter['ref'], 'Please send your request to dsar@' + original.split('@')[1] + ' instead. Thank you.')
        self.assertEqual(result['kind'], 'moved')
        self.assertEqual(broker['email'], original)
        self.assertFalse(records.unsent(self.state))
        letter['form_url'] = 'https://unreviewed.example.com/'
        self.assertEqual(formcheck.request_form(self.state, letter), broker['rights_url'])
        with self.assertRaises(errors.Oops):
            formcheck.form_check(self.state, letter['ref'], letter['form_url'])

    def test_setup_accepts_aliases_and_rejects_conflicting_country(self):
        for raw, place in [('Mainland China', 'china'), ('中國大陸', 'china'), ('澳门', 'macao'),
                           ('Macau', 'macao'), ('香港', 'hong_kong'), ('臺灣', 'taiwan')]:
            with mock.patch.object(prompts, 'ask', return_value=raw), mock.patch('builtins.print'):
                self.assertEqual(commands.pick_place('other'), place)
            self.select(raw)
            self.assertEqual(self.state['profile']['place'], place)
        with self.assertRaisesRegex(errors.Oops, 'setup'):
            self.select('other', 'China')
        self.assertEqual(self.state['profile']['place'], 'taiwan')

    def test_blank_templates_are_separate_from_mcp_setup_and_the_active_region(self):
        with mock.patch.object(storage, 'one_at_a_time', side_effect=AssertionError('state access')):
            text = mcp_server.call_tool('fdb_optout', {'region': 'mo', 'lang': 'pt', 'kind': 'profile'})
            self.assertEqual(text['body'], optouts.template('mo', 'pt', 'profile')[1])
            with self.assertRaises(errors.Oops):
                mcp_server.call_tool('fdb_optout', {'region': 'tw', 'lang': 'pt'})
        result = mcp_server.call_tool('fdb_setup', {'name': '李小明', 'email': 'tester@example.com', 'place': 'tw'})
        self.assertIn('AroundDeal', result['tell_the_person'])
        self.assertEqual(storage.load()['profile']['place'], 'taiwan')
        self.assertFalse(mcp_server.call_tool('fdb_forms', {})['forms'])
        sheet, = mcp_server.call_tool('fdb_forms', {'match': 'AroundDeal'})['forms']
        self.assertEqual(sheet['form_page'], 'https://www.arounddeal.com/remove-profile')
        self.assertIn('行銷', sheet['enter']['request_text'])
