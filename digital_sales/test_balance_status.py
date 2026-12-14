"""Текущая сверка не зависит от задержки оформления и старой разницы снимка."""
import uuid
from datetime import timedelta
from decimal import Decimal
from django.test import TestCase
from django.utils import timezone
from django.contrib.auth import get_user_model
from django.urls import reverse
from sales.models import Sale
from .models import Supplier,DigitalOrder,SupplierPurchase,SupplierMessage,BalanceMovement,BalanceObservation
from .balance_status import supplier_balance_status


class SupplierBalanceStatusTests(TestCase):
    def setUp(self):
        self.supplier=Supplier.objects.create(name='Synthetic balance supplier')
        BalanceMovement.objects.create(supplier=self.supplier,kind='opening',delta='1000',reason='Synthetic opening')

    def purchase(self,cost='100',*,ignored=False,charged=False,at=None):
        sale=None
        if charged:
            sale=Sale.objects.create(sale_type='digital',operation_kind='DIGITAL_PRODUCT',price_type='wholesale',
                payment_method='bank_card',total_amount=150,note='Synthetic digital order',
                order_status='delivered',payment_status='paid')
            BalanceMovement.objects.create(supplier=self.supplier,sale=sale,kind='sale',delta=-Decimal(cost),reason='Synthetic cost')
        order=DigitalOrder.objects.create(supplier=self.supplier,cost=cost,sale=sale,
            state='cancelled' if ignored else 'completed' if charged else 'ready',
            ignored_at=timezone.now() if ignored else None,checklist_received=True,goods_received=True)
        SupplierPurchase.objects.create(order=order,amount=cost,occurred_at=at or timezone.now())
        return order

    def observe(self,actual='900',*,at=None,edited=None,uncertain=False,unverified=False):
        parsed={'unverified_forward':unverified,'source_edit_date':int(edited.timestamp()) if edited else 0}
        message=SupplierMessage.objects.create(supplier=self.supplier,chat_id=-100123,message_id=1+SupplierMessage.objects.count(),
            kind='balance',occurred_at=at or timezone.now(),fingerprint=uuid.uuid4().hex,
            encrypted_payload='synthetic-not-read',parsed=parsed)
        return BalanceObservation.objects.create(supplier=self.supplier,message=message,balance=actual,
            expected=Decimal(actual)+7254,difference=-7254,uncertain=uncertain)

    def test_completed_orders_and_ignored_purchase_do_not_leave_fake_pending_difference(self):
        self.purchase(charged=True); ignored=self.purchase('83',ignored=True)
        observation=self.observe()
        row=supplier_balance_status(self.supplier)
        self.assertEqual((row['internal'],row['expected'],row['latest'].balance),(Decimal('900'),)*3)
        self.assertEqual(row['pending'],0); self.assertEqual(row['closed_purchases'],83)
        self.assertEqual(row['difference'],0); self.assertEqual(row['status'],'matched')
        observation.refresh_from_db(); self.assertEqual(observation.difference,Decimal('-7254'))
        self.assertEqual(SupplierPurchase.objects.get(order=ignored).amount,83)
        self.assertEqual(BalanceMovement.objects.count(),2)

    def test_confirmed_active_purchase_still_reserves_cost_until_posted(self):
        self.purchase(); self.observe()
        row=supplier_balance_status(self.supplier)
        self.assertEqual(row['internal'],1000); self.assertEqual(row['pending'],100)
        self.assertEqual(row['expected'],900); self.assertEqual(row['status'],'matched')

    def test_replacement_is_counted_once_before_and_after_supplier_posting(self):
        original = self.purchase('83', charged=True)
        replacement = self.purchase('83')
        replacement.state = DigitalOrder.State.REPLACEMENT
        replacement.save(update_fields=['state'])
        BalanceMovement.objects.create(supplier=self.supplier, kind='topup', delta=83, reason='Возврат первой закупки')
        self.observe('917')
        before = supplier_balance_status(self.supplier)
        self.assertEqual((before['internal'], before['pending'], before['expected']), (1000, 83, 917))
        BalanceMovement.objects.create(supplier=self.supplier, sale=original.sale, kind='replacement',
            delta=-83, replacement_purchase=replacement.purchase, reason='Повторная закупка')
        after = supplier_balance_status(self.supplier)
        self.assertEqual((after['internal'], after['pending'], after['expected']), (917, 0, 917))
        self.assertEqual(after['status'], 'matched')

    def test_fresh_real_difference_remains_visible(self):
        self.purchase(charged=True); self.observe('850')
        row=supplier_balance_status(self.supplier)
        self.assertEqual(row['status'],'mismatch'); self.assertEqual(row['difference'],-50)

    def test_purchase_after_old_snapshot_requires_fresh_balance_instead_of_false_warning(self):
        observation=self.observe('1000',at=timezone.now()-timedelta(hours=1))
        self.purchase()
        row=supplier_balance_status(self.supplier)
        self.assertEqual(row['status'],'outdated'); self.assertEqual(row['latest'].pk,observation.pk)

    def test_edited_older_message_is_latest_and_late_delivery_is_not_untrusted(self):
        self.purchase(charged=True)
        now=timezone.now()
        self.observe('800',at=now-timedelta(minutes=2))
        latest=self.observe(at=now-timedelta(hours=1),edited=now,uncertain=True)
        row=supplier_balance_status(self.supplier)
        self.assertEqual(row['latest'].pk,latest.pk); self.assertEqual(row['status'],'matched')

    def test_unverified_balance_never_claims_match(self):
        self.purchase(charged=True); self.observe(unverified=True)
        self.assertEqual(supplier_balance_status(self.supplier)['status'],'uncertain')

    def test_dashboard_uses_current_summary_and_labels_history_as_original_snapshot(self):
        self.purchase(charged=True); self.observe()
        user=get_user_model().objects.create_superuser('balance-status-admin'); self.client.force_login(user)
        response=self.client.get(reverse('digital_sales:dashboard'))
        self.assertEqual(response.context['suppliers'][0]['status'],'matched')
        self.assertContains(response,'Текущая сверка')
        self.assertContains(response,'Снимки на момент получения сообщений.')
        self.assertNotContains(response,'Расхождение -7254')
