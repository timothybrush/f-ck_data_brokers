"""Sending a form problem follow-up after a reminder keeps an emailed deletion request on email."""

from fuck_data_brokers import clock, records, replies, tracker

from .support import FdbCase


class FormFollowupAfterReminderTests(FdbCase):
    def test_form_problem_followup_after_reminder_restores_email_request(self):
        request = self.sent_request()
        ref, original_body = request['ref'], request['body']

        request['due_at'] = clock.now() - 1
        tracker.chase(self.state)
        self.assertTrue(request.get('reminded'))
        tracker.mark_sent(self.state, [ref])
        self.assertTrue(request.get('reminded'))
        self.assertFalse(records.unsent(self.state))

        replies.read_reply(self.state, ref, 'Please submit your request through our privacy portal.')
        self.assertEqual(request['state'], 'form')
        self.assertEqual(request.get('via'), 'form')
        self.assertEqual(request.get('email_body'), original_body)
        self.assertNotEqual(request['body'], original_body)

        tracker.form_problem(self.state, ref, 'broken')
        self.assertEqual(request['state'], 'form_followup')
        self.assertEqual(request.get('form_previous'), 'form')

        tracker.mark_sent(self.state, [ref])
        self.assertEqual(request['state'], 'answered')
        self.assertNotIn('via', request)
        self.assertNotIn('email_body', request)
        self.assertEqual(request['body'], original_body)
        self.assertFalse(tracker.opt_out_settles(request))
        self.assertEqual(
            tracker.request_address(self.state, request),
            self.state['brokers'][request['broker']]['email'].lower(),
        )

        replies.read_reply(self.state, ref, 'Your data has been blocked from future sharing.')
        self.assertEqual(request['state'], 'suppressed')
        self.assertTrue(tracker.waiting_for_reply(request))
