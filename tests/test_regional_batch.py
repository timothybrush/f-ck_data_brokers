"""One review for eligible first requests, with no live mail, registry or browser."""

import contextlib
import io
import os
from pathlib import Path
from unittest import mock

from fuck_data_brokers import (batch, cli, cloudmail, errors, intro, mailsettings, mcp_server, person, prompts,
                               records, regions, registry, roster, storage, tracker)

from .support import FdbCase


MAIL = {'FDB_SMTP_HOST': 'smtp.example.com', 'FDB_SMTP_PASS': 'test-password'}


class RegionalBatchTests(FdbCase):
    def setUp(self):
        super().setUp()
        for target in ('socket.socket', 'webbrowser.open_new_tab'):
            blocked = mock.patch(target, side_effect=AssertionError(target))
            blocked.start()
            self.addCleanup(blocked.stop)
        no_import = mock.patch.object(registry, 'gather', side_effect=AssertionError('Global registry'))
        no_import.start()
        self.addCleanup(no_import.stop)

    def select(self, place):
        person.set_profile(self.state, '李小明', 'test@example.com', '', '', '', place)
        tracker.redraft(self.state)
        storage.save(self.state)

    def run_cli(self, *answers, args=('optout-all',), code=0):
        with mock.patch.object(prompts, 'read_prompt', side_effect=answers) as ask, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(list(args)), code, output.getvalue())
            self.assertEqual(ask.call_count, len(answers))
        return output.getvalue(), ask.call_args_list

    def test_all_four_reviews_use_only_exact_local_rows_even_with_a_cached_world_list(self):
        self.state['brokers']['custom'] = {'name': 'Unknown', 'email': 'unsafe@example.com'}
        for place, counts in [('china', (8, 4, 1)), ('hong_kong', (1, 1, 1)),
                              ('macao', (0, 0, 1)), ('taiwan', (1, 1, 2))]:
            with self.subTest(place=place):
                self.select(place)
                review = batch.plan(self.state)
                self.assertEqual(tuple(len(review[k]) for k in ('letters', 'forms', 'controls')), counts)
                self.assertEqual({row['name'] for k in ('letters', 'forms', 'controls') for row in review[k]},
                                 {row['name'] for row in regions.reviewed(place).values() if not regions.sells_work(row)})
                self.assertNotIn('test@example.com', str(review))
                self.assertEqual([r['name'] for r in review['letters'] if r['number_required']],
                                 {'taiwan': ['Whoscall'], 'hong_kong': ['HKJunkCall']}.get(place, []))

    def test_sellers_of_work_contacts_are_written_to_only_by_choice(self):
        self.select('mo')
        out, _ = self.run_cli()  # a script with nothing to approve is not stopped by a question
        self.assertIn('No new requests', out)
        with mock.patch.object(prompts, 'can_ask', return_value=True):
            out, asked = self.run_cli('')
        self.assertIn('E for everyone', asked[0][0][0])
        self.assertIn('Sellers of work contacts left out', out)
        self.assertIn('No new requests', out)
        self.assertFalse(storage.load()['requests'])
        self.state = storage.load()
        first, = tracker.prepare(self.state, match='Lusha Systems, Inc')
        self.assertTrue(regions.allowed(self.state, first))
        roster.business(self.state, True)
        self.assertEqual({r['broker'] for r in tracker.prepare(self.state)}, {'ca-1064', 'more-signalhire'})

    def test_everyone_is_one_choice_for_one_batch(self):
        self.select('mo')
        everyone = {row['name'] for row in regions.reviewed('macao').values() if row['mode'] != 'manual'}
        with mock.patch.object(prompts, 'can_ask', return_value=True):
            self.run_cli('e', 'd')
        state = storage.load()
        self.assertEqual({state['brokers'][r['broker']]['name'] for r in state['requests'].values()}, everyone)
        self.assertFalse(state.get('business'))
        self.assertTrue(all(regions.allowed(state, r) for r in state['requests'].values()))
        self.assertFalse(tracker.prepare(state))  # ordinary runs still leave sellers alone
        roster.keep_current(state)
        self.assertEqual(len(state['requests']), len(everyone))
        letters = [r for r in state['requests'].values() if r.get('via') != 'form']
        seen, server, no_wait = self.mail_server()
        with server, no_wait, mock.patch.dict(os.environ, MAIL):
            self.run_cli('s')  # the saved drafts go out without asking for everyone again
        self.assertEqual(len(seen['messages']), len(letters))

    def test_everyone_flag_skips_the_question_and_honors_skip(self):
        self.select('mo')
        roster.skip_brokers(self.state, 'Lusha')
        storage.save(self.state)
        out, _ = self.run_cli('d', args=('optout-all', '--everyone'))
        self.assertIn('Skipped by you: Lusha', out)
        self.assertNotIn('left out (', out)
        self.assertNotIn('ca-1052', {r['broker'] for r in storage.load()['requests'].values()})
        roster_state = storage.load()
        roster.business(roster_state, False)
        self.assertFalse([r for r in roster_state['requests'].values() if r['state'] == 'draft'])

    def test_an_older_unsent_batch_draft_to_a_seller_cannot_go_out(self):
        self.select('mo')
        def old_draft(sent=False):
            request, = tracker.prepare(self.state, match='Lusha Systems, Inc')
            if sent:
                tracker.mark_sent(self.state, [request['ref']])
            request.update(regional_batch=True, regional_target=regions.reviewed('macao')['ca-1052']['email'])
            return request
        request = old_draft()
        self.assertFalse(regions.allowed(self.state, request))
        self.assertFalse(records.unsent(self.state))
        roster.business(self.state, True)
        self.assertTrue(regions.allowed(self.state, request))
        roster.keep_current(self.state)
        self.assertIn(request['ref'], self.state['requests'])
        self.state['business'] = False
        roster.keep_current(self.state)
        self.assertFalse(self.state['requests'])
        sent = old_draft(sent=True)  # dropping it leaves the seller free to be chosen by name
        self.assertTrue(regions.allowed(self.state, sent))
        roster.keep_current(self.state)
        self.assertIn(sent['ref'], self.state['requests'])

    def test_preview_cancellation_and_unknown_location_never_save(self):
        out, _ = self.run_cli('中国大陆', args=('optout-all', '--preview'))
        self.assertIn('企查查', out)
        self.assertNotIn('Whoscall', out)
        self.run_cli('tw', '')
        self.run_cli('Atlantis', code=1)
        self.assertFalse(storage.load()['profile'])
        self.assertFalse((storage.home() / 'outbox').exists())
        self.select('california')
        self.run_cli(args=('optout-all', '--preview'))
        self.select('hk')
        self.state['profile']['country'] = '台湾'
        storage.save(self.state)
        self.run_cli(code=1)
        self.assertFalse(storage.load()['requests'])

    def test_fresh_profile_and_menu_need_no_optional_fields(self):
        with mock.patch.object(intro, 'show_first_run_agent'), mock.patch.object(prompts, 'confirm_quit', return_value=True):
            out, _ = self.run_cli('A', '中国大陆', 'd', '李小明', 'me@example.com', '0', args=(), code=None)
        self.assertIn('A. Opt out of all', out)
        state = storage.load()
        self.assertEqual(state['profile']['place'], 'china')
        self.assertEqual(len(state['requests']), 12)
        self.assertFalse(state.get('business'))
        self.assertFalse(state.get('letters_warning_accepted'))
        self.assertNotIn('regional_work', state)
        self.assertTrue(all(r['state'] == 'draft' for r in state['requests'].values()))
        self.assertFalse(tracker.prepare(state))

    def test_one_choice_sends_all_mainland_emails_once_and_leaves_forms_and_call_to_user(self):
        self.select('cn')
        seen, server, no_wait = self.mail_server()
        with server, no_wait, mock.patch.dict(os.environ, MAIL):
            out, _ = self.run_cli('s')
            self.assertIn(tracker.LETTERS_WARNING, out)
            self.run_cli()
        expected = {r['email'] for r in regions.reviewed('china').values() if r.get('email') and not regions.sells_work(r)}
        self.assertCountEqual([str(m['To']) for m in seen['messages']], expected)
        state = storage.load()
        self.assertEqual(len(state['requests']), 12)
        self.assertTrue(tracker.needs_letters_warning(state))
        self.assertEqual(len(records.forms_waiting(state)), 4)
        self.assertEqual(sum(r['state'] == 'sent' for r in state['requests'].values()), 8)
        page = (storage.home() / 'outbox' / 'forms.html').read_text(encoding='utf-8')
        self.assertIn('360手机卫士', page)
        self.assertNotIn('Vpon', page)
        self.assertNotIn('step-360', [r['broker'] for r in state['requests'].values()])

    def test_number_is_private_requested_once_and_only_for_its_service(self):
        self.select('tw')
        number = '+886912345678'
        out, asks = self.run_cli('d', number)
        self.assertTrue(asks[-1].kwargs['secret'])
        self.assertIn('Whoscall', asks[-1].args[0])
        self.assertNotIn(number, out)
        before = storage.load()
        self.assertNotIn(number, str(before['profile']))
        self.assertEqual([r['broker'] for r in before['requests'].values() if number in r['body']], ['step-whoscall'])
        seen, server, no_wait = self.mail_server()
        with server, no_wait, mock.patch.dict(os.environ, MAIL):
            out, _ = self.run_cli('s')
        self.assertIn('saved draft with your number', out)
        self.assertNotIn(number, out)
        self.assertEqual(len(seen['messages']), 1)
        self.assertEqual(sum(number in m.get_content() for m in seen['messages']), 1)
        self.assertEqual(set(before['requests']), set(storage.load()['requests']))
        page = (storage.home() / 'outbox' / 'forms.html').read_text(encoding='utf-8')
        self.assertNotIn(number, page)
        self.assertIn('Vpon', page)
        self.assertIn('Bridgewell', page)

    def test_blank_or_wrong_number_skips_only_that_request_then_skip_avoids_prompt(self):
        self.select('hk')
        for number in ('', '+886912345678'):
            out, _ = self.run_cli('d', number)
            self.assertIn('Left out for now: HKJunkCall', out)
            self.assertEqual(len(storage.load()['requests']), 1)
        self.state = storage.load()
        roster.skip_brokers(self.state, 'HKJunkCall')
        storage.save(self.state)
        out, _ = self.run_cli()
        self.assertIn('Skipped by you: HKJunkCall', out)
        self.assertEqual([r['broker'] for r in storage.load()['requests'].values()], ['more-trade-desk'])

    def test_forms_only_never_asks_for_mail_or_marks_anything_sent(self):
        self.select('cn')
        self.state['skip'] = [k for k, b in regions.reviewed('china').items() if b.get('email')]
        storage.save(self.state)
        self.run_cli('y')
        self.run_cli()
        self.assertEqual(len(records.forms_waiting(storage.load())), 4)
        self.assertFalse(records.unsent(storage.load()))

    def test_pending_followups_and_completed_letters_are_outside_the_approved_send(self):
        self.select('cn')
        first, = tracker.prepare(self.state, match='企查猫')
        tracker.mark_sent(self.state, [first['ref']])
        records.queue(self.state, self.state['profile'], self.state['brokers'][first['broker']],
                      first['ref'], 'reminder', 'Unrelated', 'Unrelated')
        other, = tracker.prepare(self.state, match='启信宝')
        storage.save(self.state)
        seen, server, no_wait = self.mail_server()
        with server, no_wait, mock.patch.dict(os.environ, MAIL):
            self.run_cli('s')
        self.assertEqual(len(seen['messages']), 7)
        state = storage.load()
        self.assertEqual(state['requests'][other['ref']]['state'], 'sent')
        self.assertEqual([i['label'] for i in records.unsent(state)], ['reminder'])
        self.assertEqual(tracker.send_queue(state, 99, first_refs=set()), [])

    def test_partial_send_is_resumable_and_scheduled_mail_cannot_release_the_rest(self):
        self.select('cn')
        roster.business(self.state, False)
        tracker.accept_letters_warning(self.state)
        storage.save(self.state)
        seen, server, no_wait = self.mail_server(fail_after=1)
        with server, no_wait, mock.patch.dict(os.environ, MAIL):
            self.run_cli('s', code=1)
        state = storage.load()
        self.assertEqual(len(records.unsent(state)), 7)
        after, server, no_wait = self.mail_server()
        with server, no_wait, mock.patch.dict(os.environ, MAIL):
            self.assertEqual(tracker.routine(state, send=True)['sent'], [])
            self.assertFalse(after['messages'])
            self.run_cli('s')
        self.assertEqual(len({str(m['To']) for m in seen['messages'] + after['messages']}), 8)
        self.assertEqual(len(after['messages']), 7)
        self.assertEqual(storage.load()['regional_work'], self.state['regional_work'])

    def test_stale_target_and_changed_location_are_blocked(self):
        self.select('tw')
        self.run_cli('d', '+886912345678')
        state = storage.load()
        draft = next(r for r in state['requests'].values() if r['broker'] == 'step-whoscall')
        draft['regional_target'] = 'old@example.com'
        self.assertNotIn(draft['ref'], [item['ref'] for item in batch.plan(state)['letters']])
        person.set_profile(state, '李小明', 'me@example.com', '', '', '', 'hk')
        self.assertFalse(records.unsent(state))
        self.assertFalse(records.forms_waiting(state))
        tracker.redraft(state)
        self.assertFalse(state['requests'])
        self.assertEqual(len(batch.plan(state)['letters']), 1)

    def test_declining_unknown_mail_server_leaves_drafts_without_asking_password(self):
        self.select('cn')
        self.run_cli('s', '', code=1)
        self.assertEqual(len(records.unsent(storage.load())), 8)

    def test_connected_mailbox_needs_no_smtp_prompts(self):
        self.select('cn')
        with mock.patch.object(mailsettings, 'load', return_value={'transport': 'gmail'}), \
                mock.patch.object(cloudmail, 'connect') as connect, mock.patch('time.sleep'):
            self.run_cli('s')
        connect.assert_called_once_with({'transport': 'gmail'}, True)
        self.assertEqual(connect.return_value.send.call_count, 8)
        self.assertFalse(records.unsent(storage.load()))

    def test_no_evidence_or_a_changed_review_stops_preparation(self):
        self.select('tw')
        before = batch.plan(self.state)
        roster.skip_brokers(self.state, 'Whoscall')
        with self.assertRaises(errors.Oops):
            batch.prepare(self.state, before, '+886912345678')
        with mock.patch.object(regions, 'reviewed', return_value={}):
            self.run_cli(code=1)
        self.assertFalse(storage.load()['requests'])
        self.assertFalse((storage.home() / 'outbox').exists())

    def test_refused_address_does_not_resend_or_claim_success(self):
        self.select('cn')
        bounced = regions.reviewed('china')['step-qcc']['email']
        seen, server, no_wait = self.mail_server(refuse=[bounced])
        with server, no_wait, mock.patch.dict(os.environ, MAIL):
            out, _ = self.run_cli('s')
            self.assertIn('bounced', out)
            self.run_cli()
        self.assertEqual(len(seen['messages']), 7)
        rejected, = [r for r in storage.load()['requests'].values() if r['broker'] == 'step-qcc']
        self.assertIn(rejected['state'], ('form', 'bounced'))
        self.assertFalse(rejected['sent_at'])

    def test_mcp_requires_fresh_approval_and_has_no_access_to_saved_credentials(self):
        self.select('hk')
        def call(**args):
            return mcp_server.call_tool('fdb_optout_all', args)
        initial = call()
        self.assertFalse(storage.load()['requests'])
        with self.assertRaises(errors.Oops):
            call(action='send')
        roster.skip_brokers(self.state, 'The Trade Desk')
        storage.save(self.state)
        with self.assertRaises(errors.Oops):
            call(action='draft', approved=initial['review_code'])
        code = call()['review_code']
        with self.assertRaisesRegex(errors.Oops, 'FDB_SMTP_PASS'):
            call(action='send', approved=code, my_number='+85223456789')
        with mock.patch.object(mailsettings, 'load', return_value={'transport': 'gmail'}):
            with self.assertRaisesRegex(errors.Oops, 'OAuth'):
                call(action='send', approved=code, my_number='+85223456789')
        result = call(action='draft', approved=code)
        self.assertEqual(result['deferred'], ['HKJunkCall'])
        self.assertTrue(Path(result['forms_page']).is_file())
        seen, server, no_wait = self.mail_server()
        with server, no_wait, mock.patch.dict(os.environ, MAIL):
            sent = call(action='send', approved=call()['review_code'], my_number='+85223456789')
        self.assertEqual(len(sent['email_results']), 1)
        self.assertEqual(len(seen['messages']), 1)
