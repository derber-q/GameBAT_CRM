"""Повторяется только приглашение к вводу; закупки и выдача остаются однократными."""
from datetime import timedelta
from django.test import TestCase
from django.utils import timezone
from telegram_bots.client import TelegramError
from . import test_customer_requests as fixtures, request_delivery as delivery
from .request_models import CustomerRequestMessage, CustomerRequestPrompt, CustomerRequest
from .models import BalanceMovement, DigitalOrder


class PromptRetryTests(TestCase):
    setUp = fixtures.CustomerWorkflowTests.setUp
    event = fixtures.CustomerWorkflowTests.event
    retail_request = fixtures.CustomerWorkflowTests.retail_request

    def test_retail_price_question_recovers_without_creating_another_request(self):
        request=self.retail_request(price=None)
        row=CustomerRequestMessage.objects.get(request=request,kind='customer_ack')
        row.state='uncertain';row.error_category='network';row.attempts=1;row.save()
        delivery.recover(self.owner)
        row.refresh_from_db()
        self.assertEqual(row.state,'queued')
        self.assertEqual(CustomerRequest.objects.count(),1)
        self.assertFalse(DigitalOrder.objects.exists())
        self.assertEqual(CustomerRequest.objects.get().state,'awaiting_price')

    def test_partner_ack_without_input_prompt_is_not_retried(self):
        row=CustomerRequestMessage.objects.create(chat_id=-999,kind='customer_ack',event_key='partner-ack',
            state='uncertain',error_category='network',attempts=1,
            encrypted_payload=fixtures.encrypt({'text':'Заказ принят'}))
        delivery.recover(self.owner)
        row.refresh_from_db()
        self.assertEqual(row.state,'uncertain')

    def invitation(self):
        from .models import DigitalBot
        bot=DigitalBot.objects.get(pk=1);bot.username='SyntheticDigitalBot';bot.save()
        self.event('/new_order@SyntheticDigitalBot')
        return CustomerRequestMessage.objects.get(kind='prompt')

    def test_network_failure_retries_invitation_without_order_or_money(self):
        row = self.invitation()
        self.client.call.side_effect = TelegramError('network', uncertain=True)
        delivery.publish_one(self.client,self.owner)
        row.refresh_from_db()
        self.assertEqual(row.state,'queued')
        self.assertGreater(row.next_at,timezone.now())
        self.client.call.side_effect = None
        self.client.call.return_value = {'message_id':900}
        row.next_at = timezone.now()-timedelta(seconds=1);row.save()
        delivery.publish_one(self.client,self.owner)
        row.refresh_from_db()
        self.assertEqual(row.state,'sent')
        self.assertEqual(row.error_category,'')
        self.assertIsNone(row.next_at)
        self.assertEqual(CustomerRequestPrompt.objects.get().prompt_message_id,900)
        self.assertFalse(CustomerRequest.objects.exists())
        self.assertFalse(DigitalOrder.objects.exists())
        self.assertFalse(BalanceMovement.objects.exists())

    def test_restart_reschedules_old_uncertain_prompt_but_not_supplier_send(self):
        row = self.invitation()
        row.state='uncertain';row.error_category='network';row.attempts=1;row.save()
        delivery.recover(self.owner)
        row.refresh_from_db()
        self.assertEqual(row.state,'queued')
        self.assertIsNotNone(row.next_at)

    def test_expired_or_superseded_or_answered_prompt_is_not_sent(self):
        row = self.invitation()
        prompt = CustomerRequestPrompt.objects.get()
        for values in ({'active':False},{'expires_at':timezone.now()-timedelta(seconds=1)},
                       {'command_update_id':prompt.command_update_id+1}):
            original = {key:getattr(prompt,key) for key in values}
            for key,value in values.items():setattr(prompt,key,value)
            prompt.save()
            row.state='queued';row.next_at=None;row.save()
            delivery.publish_one(self.client,self.owner)
            row.refresh_from_db()
            self.assertEqual(row.state,'revoked')
            for key,value in original.items():setattr(prompt,key,value)
            prompt.save()
        self.client.call.assert_not_called()

    def test_retry_limit_does_not_create_endless_prompts(self):
        row = self.invitation()
        row.attempts=4;row.save()
        self.client.call.side_effect=TelegramError('timeout',uncertain=True)
        delivery.publish_one(self.client,self.owner)
        delivery.recover(self.owner)
        row.refresh_from_db()
        self.assertEqual(row.state,'uncertain')
        self.assertEqual(row.attempts,5)
