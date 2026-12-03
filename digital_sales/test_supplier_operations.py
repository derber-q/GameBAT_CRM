"""Квитанции меняют только счёт поставщика; уведомления идут только сотрудникам Digital."""
import uuid
from datetime import timedelta
from unittest.mock import Mock, patch
from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from digital_shop.models import ShopConfig
from telegram_bots.models import StaffBot, StaffBotAccess
from .models import Supplier, DigitalBot, BalanceMovement, BalanceObservation, Buyer, BuyerBalanceChat, BalanceChatPublication
from .request_models import CustomerRequestMessage
from .ingestion import accept_update
from .crypto import decrypt
from . import request_delivery
from .supplier_operations import register, process_pending
from .test_topup_receipts import receipt


class SupplierOperationTests(TestCase):
    def setUp(self):
        self.enterContext(patch('digital_sales.crypto.cipher', return_value=Fernet(Fernet.generate_key())))
        self.actor = get_user_model().objects.create_superuser('automatic-receipt-owner')
        self.supplier = Supplier.objects.create(name='Synthetic supplier', chat_ids=[-123], sender_ids=[55])
        self.owner = uuid.uuid4()
        DigitalBot.objects.create(enabled=True, lease_owner=self.owner, lease_until=timezone.now()+timedelta(minutes=5))
        ShopConfig.objects.create(supplier=self.supplier, actor=self.actor)
        bot = StaffBot.objects.create(enabled=True)
        self.access = StaffBotAccess.objects.create(bot=bot, user=self.actor, allowed=True, telegram_user_id=123)
        buyer = Buyer.objects.create(name='Buyer')
        BuyerBalanceChat.objects.create(chat_id=-456, buyer=buyer, title='Buyer group')
        self.sequence = 0
        self.ingest('Баланс: 1000 руб')

    def ingest(self, text, *, sender=55, edit_id=None, forwarded=False):
        self.sequence += 1
        source = {'chat':{'id':-123,'type':'group'},'from':{'id':sender,'is_bot':True},
            'message_id':edit_id or self.sequence,'date':int(timezone.now().timestamp())+self.sequence,'text':text}
        if edit_id: source['edit_date']=int(timezone.now().timestamp())+self.sequence
        if forwarded: source['forward_origin']={'type':'user','date':source['date'],'sender_user':{'id':55,'is_bot':True}}
        accept_update({'update_id':self.sequence, 'edited_message' if edit_id else 'message':source})
        return BalanceObservation.objects.order_by('-pk').first()

    def test_credit_debit_and_negative_supplier_balance_are_automatic_and_staff_only(self):
        credit = self.ingest(receipt('200','1200'))
        self.assertEqual(self.supplier.balance, 1200)
        self.ingest(receipt('-1500','-300'))
        self.assertEqual(self.supplier.balance, -300)
        self.ingest(receipt('50','-250'))
        self.assertEqual(self.supplier.balance, -250)
        self.assertEqual(BalanceMovement.objects.filter(kind='topup').count(), 2)
        self.assertEqual(BalanceMovement.objects.filter(kind='adjustment',delta='-1500').count(), 1)
        self.assertEqual(list(CustomerRequestMessage.objects.values_list('chat_id',flat=True)), [123]*3)
        self.assertFalse(BalanceChatPublication.objects.exists())
        self.assertTrue(all(row.access_id==self.access.pk and not row.buyer_id and not row.request_id
            for row in CustomerRequestMessage.objects.all()))
        credit.refresh_from_db(); self.assertIsNotNone(credit.topup_movement_id)

    def test_duplicate_and_edited_receipt_do_not_credit_twice(self):
        observation = self.ingest(receipt('200','1200'))
        register(observation); process_pending()
        self.assertEqual(self.supplier.balance, 1200)
        self.ingest(receipt('300','1300'), edit_id=observation.message.message_id)
        self.assertEqual(self.supplier.balance, 1200)
        self.assertEqual(BalanceMovement.objects.filter(kind='topup').count(), 1)

    def test_manual_credit_before_receipt_does_not_get_credited_again(self):
        from .services import move_balance
        move_balance(actor=self.actor, supplier_id=self.supplier.pk, kind='topup', amount='200', reason='Manual receipt')
        self.ingest(receipt('200','1200'))
        self.assertEqual(self.supplier.balance, 1200)
        self.assertEqual(BalanceMovement.objects.filter(kind='topup').count(), 1)

    def test_actual_four_receipts_can_be_backfilled_in_order_once(self):
        from .services import move_balance
        move_balance(actor=self.actor, supplier_id=self.supplier.pk, kind='adjustment',amount='-37371',reason='Fixture debt')
        with patch('digital_sales.supplier_operations.register'):
            observations = [self.ingest(receipt(amount,balance)) for amount,balance in (
                ('18281','-18090'),('61681','43591'),('78721','122312'),('28113','150425'))]
        for observation in observations: register(observation)
        process_pending(); process_pending()
        self.assertEqual(self.supplier.balance, 150425)
        self.assertEqual(BalanceMovement.objects.filter(kind='topup').count(), 4)

    def test_untrusted_sender_or_pending_receipt_cannot_change_money(self):
        self.ingest(receipt('200','1200'),sender=999)
        self.ingest(receipt('200','1200')+'\nСтатус: ожидается')
        self.assertEqual(self.supplier.balance, 1000)
        self.assertFalse(BalanceMovement.objects.filter(kind='topup').exists())

    def test_forwarded_receipt_never_changes_money_automatically(self):
        self.ingest(receipt('200','1200'), forwarded=True)
        self.assertEqual(self.supplier.balance, 1000)

    def test_auto_paid_order_count_is_not_another_expense(self):
        from .models import DigitalOrder
        self.ingest(receipt('200','1200')+'\n✅ Авто-оплачено заказов: 8')
        self.assertEqual(self.supplier.balance, 1200)
        self.assertFalse(DigitalOrder.objects.exists())
        self.assertFalse(BalanceMovement.objects.filter(kind='sale').exists())

    def test_amount_not_matching_balances_requires_review_without_making_up_difference(self):
        self.ingest(receipt('200','1500'))
        self.assertEqual(self.supplier.balance, 1000)
        notice=CustomerRequestMessage.objects.get(kind='staff_balance')
        self.assertIn('провер',decrypt(notice.encrypted_payload)['text'].lower())

    def test_financial_notice_is_delivered_without_customer_ordering_configuration(self):
        self.ingest(receipt('200','1200'))
        client=Mock(); client.call.return_value={'message_id':700}
        request_delivery.publish_one(client,self.owner)
        self.assertEqual(client.call.call_args.args[0],'sendMessage')
        self.assertEqual(client.call.call_args.args[1]['chat_id'],123)
        self.assertIn('200',client.call.call_args.args[1]['text'])

    def test_revoked_employee_does_not_receive_supplier_finances(self):
        self.ingest(receipt('200','1200'))
        self.access.allowed=False; self.access.save(update_fields=['allowed'])
        client=Mock(); request_delivery.publish_one(client,self.owner)
        client.call.assert_not_called()

    def test_notice_retry_never_repeats_the_financial_operation(self):
        from telegram_bots.client import TelegramError
        self.ingest(receipt('200','1200'))
        client=Mock();client.call.side_effect=TelegramError('network',uncertain=True)
        request_delivery.publish_one(client,self.owner)
        notice=CustomerRequestMessage.objects.get(kind='staff_balance')
        self.assertEqual(notice.state,'queued')
        self.assertIsNotNone(notice.next_at)
        process_pending()
        self.assertEqual(self.supplier.balance,1200)
        self.assertEqual(BalanceMovement.objects.filter(kind='topup').count(),1)

    def test_notice_cannot_be_redirected_to_a_customer_group(self):
        self.ingest(receipt('200','1200'))
        notice=CustomerRequestMessage.objects.get(kind='staff_balance')
        notice.chat_id=-456;notice.save(update_fields=['chat_id'])
        client=Mock();request_delivery.publish_one(client,self.owner)
        client.call.assert_not_called()
        notice.refresh_from_db();self.assertEqual(notice.state,'revoked')
