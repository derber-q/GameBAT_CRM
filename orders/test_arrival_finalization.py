"""Общая финализация сохраняет сумму рейса и не проводит его документы."""
from decimal import Decimal
import uuid
from django.core.exceptions import ValidationError
from django.test import TestCase
from .test_arrival_documents import ArrivalDocumentFixture
from .arrival_finalization import finalization_rows, finalize_arrival, readiness
from .arrival import reduce_received
from supplies.services import confirm_supply_price_review
from creditors.models import PrepaymentTransaction
from creditors.prepayments import fund_prepayment
from cash.models import CashTransaction
from sales.services import cancel_sale, advance_order_status, mark_sale_paid


class ArrivalFinalizationFixture(ArrivalDocumentFixture):
    def prepare(self):
        self.arrival = self.arrive()
        sale, supply = self.sale(), self.supply()
        self.arrival.refresh_from_db()
        return sale, supply

    def inputs(self):
        return [dict(product_type=row.product_type, product_id=row.product_id,
            baseline_quantity=row.global_quantity, baseline_cost=str(row.current_cost),
            corrected_cost=str(row.current_cost), change_source='unchanged')
            for row in finalization_rows(self.arrival)]

    def finalize(self, rows=None, prices=None):
        return finalize_arrival(actor=self.user, arrival_id=self.arrival.pk,
            expected_revision=self.arrival.revision, raw_rows=rows or self.inputs(), proposed_prices=prices or {})

    def post_reviewed_supply(self, supply, prices=None, expenses=None):
        from .arrival_finalization import prepare_supply_price_review
        prepare_supply_price_review(actor=self.user,supply_id=supply.pk,independent_expenses=expenses)
        supply.refresh_from_db()
        return confirm_supply_price_review(actor=self.user,supply_id=supply.pk,
            expected_revision_number=supply.revision_number,price_changes=prices)


class ArrivalFinalizationTests(ArrivalFinalizationFixture, TestCase):
    def test_prepayment_account_sale_after_finalization_debits_only_partner_balance(self):
        sale, _ = self.prepare()
        self.finalize()
        cancel_sale(actor=self.user, sale_id=sale.pk, comment='Переоформление со счёта предоплаты')
        entry = fund_prepayment(actor=self.user, creditor_id=self.partner.creditor_id,
            warehouse_id=self.warehouse.pk, amount='50000', money_source_type='bank',
            operation_key=uuid.uuid4())
        cash_count = CashTransaction.objects.count()

        prepaid_sale = self.sale(payment_method='prepayment_account')

        self.partner.creditor.refresh_from_db()
        self.arrival.refresh_from_db()
        movement = PrepaymentTransaction.objects.get(sale=prepaid_sale,
            kind=PrepaymentTransaction.Kind.PAYMENT)
        self.assertTrue(self.arrival.finalized)
        self.assertTrue(prepaid_sale.is_completed)
        self.assertEqual(prepaid_sale.payment_status, prepaid_sale.PaymentStatus.PAID)
        self.assertEqual(prepaid_sale.order_status, prepaid_sale.OrderStatus.DELIVERED)
        self.assertEqual(prepaid_sale.cash_received_amount, Decimal('0.00'))
        self.assertEqual(prepaid_sale.prepayment_used_amount, prepaid_sale.total_amount)
        self.assertEqual((movement.amount, movement.old_balance, movement.new_balance),
            (prepaid_sale.total_amount, entry.new_balance, entry.new_balance-prepaid_sale.total_amount))
        self.assertEqual(self.partner.creditor.prepayment_balance, entry.new_balance-prepaid_sale.total_amount)
        self.assertFalse(CashTransaction.objects.filter(sale=prepaid_sale).exists())
        self.assertEqual(CashTransaction.objects.count(), cash_count)

    def test_prepayment_account_sale_is_deferred_until_trip_finalization(self):
        self.arrival = self.arrive()
        entry = fund_prepayment(actor=self.user, creditor_id=self.partner.creditor_id,
            warehouse_id=self.warehouse.pk, amount='50000', money_source_type='bank',
            operation_key=uuid.uuid4())
        sale = self.sale(payment_method='prepayment_account')
        self.supply()

        self.partner.creditor.refresh_from_db()
        self.assertEqual(sale.payment_status, sale.PaymentStatus.UNPAID)
        self.assertTrue(sale.deferred_trip_prepayment)
        operation = sale.trip_operation
        self.assertEqual(operation.calculation['payment_method_after_finalization'],
            sale.PaymentMethod.PREPAYMENT_ACCOUNT)
        self.assertEqual(sale.prepayment_used_amount, Decimal('0.00'))
        self.assertEqual(self.partner.creditor.prepayment_balance, entry.new_balance)
        self.assertFalse(PrepaymentTransaction.objects.filter(sale=sale).exists())
        with self.assertRaisesMessage(ValidationError, 'финализацию всего рейса'):
            mark_sale_paid(actor=self.user, sale_id=sale.pk, payment_method=sale.PaymentMethod.PREPAYMENT_ACCOUNT)

        self.arrival.refresh_from_db()
        self.finalize()
        self.finalize()

        sale.refresh_from_db()
        self.partner.creditor.refresh_from_db()
        movement = PrepaymentTransaction.objects.get(sale=sale, kind=PrepaymentTransaction.Kind.PAYMENT)
        self.assertEqual(sale.payment_status, sale.PaymentStatus.PAID)
        self.assertEqual(sale.payment_method, sale.PaymentMethod.PREPAYMENT_ACCOUNT)
        self.assertFalse(sale.deferred_trip_prepayment)
        self.assertTrue(sale.is_completed)
        self.assertEqual(sale.prepayment_used_amount, sale.total_amount)
        self.assertEqual(movement.amount, sale.total_amount)
        self.assertEqual(self.partner.creditor.prepayment_balance, entry.new_balance-sale.total_amount)
        self.assertFalse(CashTransaction.objects.filter(sale=sale).exists())

    def test_insufficient_prepaid_balance_rolls_back_trip_finalization(self):
        self.arrival = self.arrive()
        sale = self.sale(payment_method='prepayment_account')
        self.supply()
        self.arrival.refresh_from_db()

        with self.assertRaisesMessage(ValidationError, 'Недостаточно предоплаты'):
            self.finalize()

        self.arrival.refresh_from_db()
        sale.refresh_from_db()
        self.partner.creditor.refresh_from_db()
        self.assertFalse(self.arrival.finalized)
        self.assertEqual(sale.payment_status, sale.PaymentStatus.UNPAID)
        self.assertTrue(sale.deferred_trip_prepayment)
        self.assertEqual(self.partner.creditor.prepayment_balance, Decimal('0.00'))
        self.assertFalse(PrepaymentTransaction.objects.filter(sale=sale).exists())

    def test_readiness_requires_each_order_document(self):
        self.arrival = self.arrive()
        self.assertFalse(readiness(self.arrival)['ready'])
        self.sale()
        self.arrival.refresh_from_db()
        self.assertFalse(readiness(self.arrival)['ready'])
        self.supply()
        self.arrival.refresh_from_db()
        self.assertTrue(readiness(self.arrival)['ready'])

    def test_finalization_preserves_total_and_defers_stock_and_prices(self):
        sale, supply = self.prepare()
        self.finalize()
        self.arrival.refresh_from_db(); sale.refresh_from_db(); supply.refresh_from_db()
        self.assertTrue(self.arrival.finalized)
        self.assertFalse(sale.is_completed)
        self.assertEqual(sale.total_amount, Decimal('35000'))
        self.assertEqual(supply.status, supply.Status.WAITING_TRIP_FINALIZATION)
        self.no_stock_change()
        self.assertEqual(self.cd.wholesale_price, Decimal('9999'))
        self.post_reviewed_supply(supply,prices={('cd',self.cd.pk):{'wholesale_price':'4800','avito_price':'5000'}})
        self.cd.refresh_from_db(); self.stock.refresh_from_db()
        self.assertEqual((self.stock.quantity,self.cd.wholesale_price,self.cd.avito_price),(7,Decimal('4800'),Decimal('5000')))

    def test_cost_can_move_between_customer_and_warehouse_without_changing_total(self):
        sale, supply = self.prepare()
        rows = self.inputs()
        # 10 клиентских единиц × +10 ₽ и 2 складских × -50 ₽ сохраняют 100 ₽.
        sources = {row.product_id:row.cost_row for row in finalization_rows(self.arrival)}
        for row in rows:
            delta = Decimal('10') if sources[row['product_id']].order_id==self.order.pk else Decimal('-50')
            row['corrected_cost'] = str(Decimal(row['baseline_cost'])+delta)
            row['change_source'] = 'manual'
        self.finalize(rows)
        self.assertEqual(sale.cd_items.get().unit_cost_snapshot,Decimal('2516.01'))
        supply.refresh_from_db()
        self.assertEqual(supply.grand_total,Decimal('4912.02'))
        self.arrival.refresh_from_db()
        self.assertEqual(sum(self.arrival.rows.values_list('final_total',flat=True)),self.arrival.control_total)

    def test_unbalanced_and_stale_forms_cannot_be_finalized(self):
        self.prepare()
        rows = self.inputs(); rows[0]['corrected_cost']='0'
        with self.assertRaises(ValidationError): self.finalize(rows)
        rows=self.inputs(); source=self.arrival.rows.get(order=self.order)
        reduce_received(actor=self.user,arrival_id=self.arrival.pk,order_id=self.order.pk,
            quantities={source.pk:9},expected_revision=self.arrival.revision)
        with self.assertRaises(ValidationError): self.finalize(rows)

    def test_cancel_and_recreate_after_finalization_reuses_fixed_costs(self):
        sale, _ = self.prepare()
        self.finalize()
        original_cost = sale.cd_items.get().unit_cost_snapshot
        self.arrival.refresh_from_db(); before=self.arrival.control_total
        cancel_sale(actor=self.user,sale_id=sale.pk,comment='Повторное оформление')
        replacement=self.sale()
        self.assertEqual(replacement.cd_items.get().unit_cost_snapshot,original_cost)
        self.arrival.refresh_from_db()
        self.assertEqual(self.arrival.control_total,before)
        self.assertTrue(self.arrival.finalized)
        advance_order_status(actor=self.user,sale_id=replacement.pk,next_status='assembled')
        advance_order_status(actor=self.user,sale_id=replacement.pk,next_status='delivered')
        mark_sale_paid(actor=self.user,sale_id=replacement.pk)
        replacement.refresh_from_db(); self.assertTrue(replacement.is_completed)
