"""Старые цифровые кнопки CRM-бота не выполняют операции и не дублируют Digital."""
from unittest.mock import Mock, patch
from datetime import timedelta
from django.test import TestCase
from django.utils import timezone
from . import test_screens as fixtures
from .menu import main_menu, DIGITAL, BUYER_BALANCE, SUPPLIER_BALANCE, DIGITAL_PRICES
from digital_sales.models import Supplier, DigitalOrder, Notification, BalanceMovement, StaffConversation
from digital_sales.notifications import enqueue_order, enqueue_alert
from digital_sales.delivery import deliver_one


class DigitalRetirementTests(TestCase):
    setUp = fixtures.ScreenNavigationTests.setUp
    press = fixtures.ScreenNavigationTests.press

    def test_menu_keeps_digital_prices_but_hides_retired_operations(self):
        with patch('digital_prices.services.ready', return_value=True):
            menu = str(main_menu(self.user))
        for item in (DIGITAL, BUYER_BALANCE, SUPPLIER_BALANCE):
            self.assertNotIn(item.code, menu)
        self.assertIn(DIGITAL_PRICES.code, menu)

    def test_legacy_buttons_cannot_call_digital_handlers_or_change_orders(self):
        order = DigitalOrder.objects.create(supplier=Supplier.objects.create(name='Test'), state='ready')
        StaffConversation.objects.create(access=self.access, order=order, revision=1, field='price',
                                         expires_at=timezone.now() + timedelta(minutes=10))
        callbacks = [DIGITAL.code, BUYER_BALANCE.code, SUPPLIER_BALANCE.code,
                     f'dg:{order.pk}:1:confirm', f'dg:{order.pk}:1:ignore',
                     'dbal:1:10000', 'dbalcheck:1', 'buyerbalance:send:1:legacy']
        with patch('digital_sales.telegram.handle') as sales, \
                patch('digital_sales.reconciliation.handle') as balances, \
                patch('digital_sales.staff_balances.handle') as buyer:
            for number, callback in enumerate(callbacks, 1):
                reply = self.press(number, callback)
                self.assertIn('Digital-бот', reply['text'])
                self.assertNotIn('dg:', str(reply.get('reply_markup')))
            sales.assert_not_called()
            balances.assert_not_called()
            buyer.assert_not_called()
        order.refresh_from_db()
        self.assertIsNone(order.sale_id)
        self.assertFalse(order.processing_stopped)
        self.assertFalse(BalanceMovement.objects.exists())

    def test_new_order_alerts_are_not_enqueued_for_crm_bot(self):
        order = DigitalOrder.objects.create(supplier=Supplier.objects.create(name='Test'), state='ready')
        enqueue_order(order)
        enqueue_alert('supplier_topup:synthetic', 'Synthetic balance')
        self.assertFalse(Notification.objects.exists())

    def test_price_prefix_cannot_reenable_delivery_of_order_details(self):
        from digital_sales.notifications import notification_allowed
        order = DigitalOrder.objects.create(supplier=Supplier.objects.create(name='Test'), state='ready')
        row = Notification.objects.create(access=self.access,order=order,event_key='price_dispatch:old-order',text='')
        with patch('digital_prices.services.ready',return_value=True):
            self.assertFalse(notification_allowed(row))

    def test_old_queued_notifications_are_revoked_but_price_alerts_are_sent(self):
        import uuid
        self.bot.lease_owner = uuid.uuid4()
        self.bot.lease_until = timezone.now() + timedelta(minutes=3)
        self.bot.save()
        legacy = Notification.objects.create(access=self.access, event_key='order:old', text='Old digital order')
        price = Notification.objects.create(access=self.access, event_key='price_dispatch:synthetic', text='Price update failed')
        client = Mock()
        client.message.return_value = {'message_id': 900}
        deliver_one(client, bot_id=self.bot.pk, owner=self.bot.lease_owner)
        client.message.assert_not_called()
        legacy.refresh_from_db()
        self.assertEqual(legacy.state, 'revoked')
        with patch('digital_prices.services.ready', return_value=True):
            deliver_one(client, bot_id=self.bot.pk, owner=self.bot.lease_owner)
        client.message.assert_called_once_with(101, price.text, None)
        price.refresh_from_db()
        self.assertEqual(price.state, 'done')
