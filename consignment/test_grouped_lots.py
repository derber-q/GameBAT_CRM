"""Объединённое отображение не стирает партии и историю их списания."""
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from django.core.exceptions import ValidationError
from django.db import close_old_connections, IntegrityError, OperationalError
from django.urls import reverse
from django.test import TestCase, TransactionTestCase
from cash.models import CashRegister
from sales.models import Sale
from sales.services import cancel_sale
from .models import CDConsignmentStock, TechConsignmentStock, ConsignmentActionReceipt
from .test_row_actions import RowFixtures
from .row_actions import action_token, perform_row_action


class GroupedLotTests(RowFixtures, TestCase):
    def lots(self, kind='tech'):
        product = self.tech if kind == 'tech' else self.cd
        model = TechConsignmentStock if kind == 'tech' else CDConsignmentStock
        old = model.objects.create(platform=self.platform, warehouse=self.source,
            lot_key='historical:1', quantity=2, unit_cost=product.cost,
            receivable_per_unit=100, **{kind: product})
        product.quantity_on_consignment = 2
        product.save(update_fields=['quantity_on_consignment'])
        new = self.transfer(kind, quantity=2)
        return old, new

    def row(self, kind='tech'):
        response = self.client.get(reverse('consignment:platform', args=[self.platform.pk]))
        groups = response.context['platforms'][0][f'{kind}_groups']
        return groups[0][1][0]

    def test_identical_lots_are_one_row_with_total_and_signed_group(self):
        for kind in ('cd', 'tech'):
            old, new = self.lots(kind)
            row = self.row(kind)
            self.assertEqual(row['quantity'], 4)
            self.assertEqual(row['potential'], Decimal('400'))
            page = self.client.get(reverse('consignment:platform', args=[self.platform.pk]))
            self.assertContains(page, f'data-consignment-row="{kind}-{old.pk}"', count=1)
            self.assertNotContains(page, f'data-consignment-row="{kind}-{new.pk}"')

    def test_sale_crosses_lots_fifo_and_cancellation_restores_exact_sources(self):
        for kind in ('cd', 'tech'):
            old, new = self.lots(kind)
            result = self.post(old, kind, 'sold', '3', token=self.row(kind)['token'], payment_method='cash')
            self.assertEqual(result.status_code, 200, result.content)
            self.assertEqual(result.json()['quantity'], 1)
            old.refresh_from_db(); new.refresh_from_db()
            self.assertEqual((old.quantity, new.quantity), (0, 1))
            sale = Sale.objects.latest('pk')
            self.assertEqual(sale.total_amount, Decimal('300'))
            self.assertEqual(list(sale.consignment_items.order_by('source_stock_id').values_list(
                'source_stock_id', 'quantity')), [(old.pk, 2), (new.pk, 1)])
            cancel_sale(actor=self.user, sale_id=sale.pk, comment='Проверка возврата партий')
            old.refresh_from_db(); new.refresh_from_db()
            self.assertEqual((old.quantity, new.quantity), (2, 2))
        self.assertEqual(CashRegister.objects.get(warehouse=self.source).balance, 0)

    def test_return_and_repeat_preserve_lots_and_do_not_consume_twice(self):
        old, new = self.lots()
        token = self.row()['token']
        result = self.post(old, 'tech', 'return', '3', token=token)
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(result.json()['quantity'], 1)
        old.refresh_from_db(); new.refresh_from_db()
        self.assertEqual((old.quantity, new.quantity), (0, 1))
        self.assertEqual(self.post(old, 'tech', 'return', '3', token=token).status_code, 409)
        self.assertEqual(ConsignmentActionReceipt.objects.count(), 1)

    def test_different_cost_reward_warehouse_and_platform_are_separate(self):
        old, new = self.lots()
        for index, overrides in enumerate(({'unit_cost': 76}, {'receivable_per_unit': 101},
                {'warehouse': self.target}, {'platform': self.other})):
            values = dict(platform=self.platform, warehouse=self.source, tech=self.tech,
                lot_key=f'different:{index}', quantity=1, unit_cost=75, receivable_per_unit=100)
            values.update(overrides)
            TechConsignmentStock.objects.create(**values)
        page = self.client.get(reverse('consignment:platform', args=[self.platform.pk]))
        rows = [row for _, rows in page.context['platforms'][0]['tech_groups'] for row in rows]
        self.assertEqual(sorted(row['quantity'] for row in rows), [1, 1, 1, 4])

    def test_stale_group_is_rejected_if_another_lot_changed_or_was_added(self):
        old, new = self.lots()
        token = self.row()['token']
        new.quantity = 1
        new.save(update_fields=['quantity'])
        response = self.post(old, 'tech', 'sold', '1', token=token)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Sale.objects.exists())
        self.assertFalse(ConsignmentActionReceipt.objects.exists())
        token = self.row()['token']
        TechConsignmentStock.objects.create(platform=self.platform, warehouse=self.source,
            tech=self.tech, quantity=1, unit_cost=75, receivable_per_unit=100, lot_key='new:3')
        self.assertEqual(self.post(old, 'tech', 'sold', '1', token=token).status_code, 400)

    def test_reward_edit_changes_whole_group_but_keeps_lot_ids_and_other_prices(self):
        old, new = self.lots()
        separate = TechConsignmentStock.objects.create(platform=self.platform, warehouse=self.source,
            tech=self.tech, quantity=1, unit_cost=75, receivable_per_unit=110, lot_key='other-price')
        response = self.client.post(reverse('consignment:reward_update', args=['tech', old.pk]),
            {'receivable_per_unit': '110', 'token': self.row()['token']}, HTTP_ACCEPT='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        old.refresh_from_db(); new.refresh_from_db(); separate.refresh_from_db()
        self.assertEqual((old.receivable_per_unit, new.receivable_per_unit), (110, 110))
        self.assertEqual((old.quantity, new.quantity, separate.quantity), (2, 2, 1))
        self.assertEqual(self.row()['quantity'], 5)
        self.assertIn('platform_html', response.json())


class GroupConcurrencyTests(RowFixtures, TransactionTestCase):
    def test_two_distinct_tokens_cannot_sell_same_group_twice(self):
        old, new = GroupedLotTests.lots(self)
        barrier = Barrier(2)
        tokens = [action_token(old, 'tech', self.user, stocks=[old, new]) for _ in range(2)]

        def sell(token):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                perform_row_action(actor=self.user, kind='tech', stock_id=old.pk,
                    token=token, action='sold', quantity=3, payment_method='bank_account')
                return True
            except (ValidationError, IntegrityError, OperationalError):
                return False
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(sell, tokens)), 1)
        old.refresh_from_db(); new.refresh_from_db()
        self.assertEqual((old.quantity, new.quantity), (0, 1))
        self.assertEqual(Sale.objects.count(), 1)
        self.assertEqual(ConsignmentActionReceipt.objects.count(), 1)
