"""Список импортных заказов остаётся доступным при большом числе ценовых партий."""
from decimal import Decimal
from uuid import uuid4

from django.test import TestCase
from django.urls import reverse

from .models import SupplierOrderBatchLine, SupplierTripAllocation
from .services import create_customer_procurement_order
from .test_excel_grouping import create_export_fixture
from .trips import create_trip
from .views import _order_queryset


class LargeOrderListLoadingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_export_fixture(cls)
        cls.large_order = create_customer_procurement_order(
            actor=cls.user, price_list_id=cls.price.pk, recipient='Большой заказ', comment='',
            lines=[{'price_list_item_id':cls.cd_source.pk,
                    'prepayment_quantity':1050,'postpayment_quantity':0}],
        )
        cls.trip = create_trip(actor=cls.user,order_ids=[cls.large_order.pk],creation_key=uuid4())
        item = cls.large_order.items.get()
        # Разные ценовые партии одного товара: общий объём заказа остаётся 1050 шт.
        cls.trip.lines.all().first().allocations.all().delete()
        cls.trip.lines.all().delete()
        lines = SupplierOrderBatchLine.objects.bulk_create([
            SupplierOrderBatchLine(batch=cls.trip,supplier=cls.a,product_kind='cd',cd=cls.cd,
                product_name_snapshot=cls.cd.name,article_snapshot=cls.cd.sku,quantity=1,
                supplier_price_aed_snapshot=Decimal('100')+Decimal(index)/100)
            for index in range(1050)
        ])
        SupplierTripAllocation.objects.bulk_create([
            SupplierTripAllocation(line=line,order_item=item,prepayment_quantity=1,prepayment_cap=1)
            for line in lines
        ])

    def test_all_allocations_and_their_suppliers_load_without_sqlite_depth_error(self):
        order = _order_queryset().get(pk=self.large_order.pk)
        with self.assertNumQueries(0):
            item = list(order.items.all())[0]
            allocations = list(item.trip_allocations.all())
            self.assertEqual(len(allocations),1050)
            self.assertEqual(sum(row.quantity for row in allocations),item.quantity)
            self.assertTrue(all(row.line.supplier.pk == self.a.pk for row in allocations))
            self.assertEqual(item.cd.platform.name,self.cd.platform.name)
            self.assertEqual(item.selected_supplier.pk,self.a.pk)

    def test_import_list_with_many_price_parties_opens_for_staff(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('orders:list'))
        self.assertEqual(response.status_code,200)
        self.assertContains(response,'Большой заказ')
