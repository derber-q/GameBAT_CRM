"""Создание складского импортного заказа без Excel и совместимость загрузки."""
from decimal import Decimal
from uuid import uuid4
from unittest.mock import patch

from django.contrib.auth.models import Permission
from django.test import TestCase
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import User
from cash.models import CashTransaction
from catalog.models import Brand, CD, Platform, ProductType, Tech
from consignment.models import CDConsignmentStock
from partners.models import SalesPlatform, Supplier
from price.services import create_procurement_price_list
from pricing.models import SupplierCDPrice, SupplierTechPrice
from sales.models import Sale
from supplies.models import Supply
from warehouse.models import CDWarehouseStock, TechWarehouseStock, Warehouse
from .models import CustomerProcurementOrder, SupplierOrderBatch
from .services import create_customer_procurement_order
from .trips import change_trip_line, create_trip


def create_stock_form_fixture(target):
    target.user = User.objects.create_superuser("form-admin", password="StrongAdmin!123")
    target.supplier = Supplier.objects.create(name="Поставщик A", letter="A", priority=1,
        highlight_color="#37A7BA", legal_entity="A", phone_1="1")
    target.cd = CD.objects.create(name="Игра для формы", platform=Platform.objects.create(name="PS5"),
        sku="000-CD-FORM", weight_grams=100, cost=Decimal("111.25"))
    target.tech = Tech.objects.create(name="Консоль для формы", brand=Brand.objects.create(name="Sony"),
        product_type=ProductType.objects.create(name="Консоли"), sku="000-TECH-FORM", weight_grams=1000)
    SupplierCDPrice.objects.create(supplier=target.supplier, cd=target.cd, price=100)
    SupplierTechPrice.objects.create(supplier=target.supplier, tech=target.tech, price=150)
    target.price = create_procurement_price_list(actor=target.user,
        exchange_rate_usdt_aed=4, exchange_rate_usdt_rub=80, delivery_general_usdt_per_kg=2,
        delivery_devices_usdt_per_kg=2, delivery_storage_usdt_per_kg=2, delivery_cd_rub=Decimal("50.25"))
    target.cd_source = target.price.items.get(cd=target.cd)
    target.tech_source = target.price.items.get(tech=target.tech)
    target.warehouse = Warehouse.objects.create(name="Склад формы")


class StockOrderFormTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_stock_form_fixture(cls)

    def setUp(self):
        self.client.force_login(self.user)
        self.url = reverse("orders:stock_create")

    def data(self, **overrides):
        return {"price_list": self.price.pk, "recipient": "", "comment": "Тестовая закупка",
                f"quantity_{self.cd_source.pk}": "3", f"quantity_{self.tech_source.pk}": "2", **overrides}

    def employee(self, *permissions):
        employee = User.objects.create_user("form-worker")
        for permission in permissions:
            app, code = permission.split(".")
            employee.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=code))
        return employee

    def order(self, purpose, cd_quantity, tech_quantity=0):
        return create_customer_procurement_order(actor=self.user, price_list_id=self.price.pk,
            recipient="На склад", comment="", purpose=purpose, lines=[{
                "price_list_item_id": source.pk, "prepayment_quantity": quantity, "postpayment_quantity": 0,
            } for source, quantity in ((self.cd_source, cd_quantity), (self.tech_source, tech_quantity)) if quantity])

    def manual_choice_data(self, supplier, price='120.5'):
        return self.data(**{f'stock_supplier_{self.cd_source.pk}': str(supplier.pk),
            f'stock_manual_{self.cd_source.pk}': 'on', f'stock_price_{self.cd_source.pk}': price})

    def test_manual_supplier_without_offer_is_saved_only_in_stock_order_snapshot(self):
        other=Supplier.objects.create(name='Без предложения',letter='B',priority=2,phone_1='2')
        response=self.client.get(self.url)
        self.assertContains(response,f'name="stock_supplier_{self.cd_source.pk}"')
        response=self.client.post(self.url,self.manual_choice_data(other))
        self.assertRedirects(response,reverse('orders:preview'))
        preview=self.client.get(reverse('orders:preview'))
        self.assertContains(preview,'2460,25')
        self.client.post(reverse('orders:preview'))
        order=CustomerProcurementOrder.objects.get(); item=order.items.get(cd=self.cd)
        self.assertEqual(item.selected_supplier_id,other.pk)
        self.assertEqual(item.supplier_price_aed_snapshot,Decimal('120.5'))
        self.assertEqual(item.prepayment_unit_price,Decimal('2460.25'))
        self.assertEqual(item.price_list_item.stock_unit_cost,Decimal('2460.25'))
        self.assertTrue(item.price_list_item.price_list.is_trip_addition)
        self.assertEqual(order.price_list_id,self.price.pk)
        self.cd_source.refresh_from_db()
        self.assertEqual(self.cd_source.selected_supplier_id,self.supplier.pk)
        self.assertEqual(self.cd_source.supplier_price_aed,Decimal('100'))
        self.assertFalse(SupplierCDPrice.objects.filter(supplier=other,cd=self.cd).exists())
        self.assertFalse(CashTransaction.objects.exists()); self.assertFalse(Supply.objects.exists())

    def test_manual_price_replaces_existing_offer_without_changing_it(self):
        response=self.client.post(self.url,self.manual_choice_data(self.supplier,'90,125'))
        self.assertRedirects(response,reverse('orders:preview'))
        self.client.post(reverse('orders:preview'))
        item=CustomerProcurementOrder.objects.get().items.get(cd=self.cd)
        self.assertEqual(item.supplier_price_aed_snapshot,Decimal('90.125'))
        self.assertEqual(item.prepayment_unit_price,Decimal('1852.75'))
        self.assertEqual(SupplierCDPrice.objects.get(supplier=self.supplier,cd=self.cd).price,Decimal('100'))

    def test_selecting_saved_supplier_uses_its_version_price(self):
        other=Supplier.objects.create(name='Другой',letter='B',priority=2,phone_1='2')
        self.cd_source.supplier_offers.create(supplier=other,price_aed=120)
        self.client.post(self.url,self.data(**{f'stock_supplier_{self.cd_source.pk}':str(other.pk)}))
        self.client.post(reverse('orders:preview'))
        item=CustomerProcurementOrder.objects.get().items.get(cd=self.cd)
        self.assertEqual(item.selected_supplier_id,other.pk)
        self.assertEqual(item.prepayment_unit_price,Decimal('2450.25'))

    def test_supplier_without_offer_requires_price_and_bad_manual_prices_are_rejected(self):
        other=Supplier.objects.create(name='Без цены',letter='B',priority=2,phone_1='2')
        values=[self.data(**{f'stock_supplier_{self.cd_source.pk}':str(other.pk)})]
        values += [self.manual_choice_data(other,price) for price in ('','0','-1','NaN','1e3','1.1234567')]
        for data in values:
            with self.subTest(data=data):
                response=self.client.post(self.url,data)
                self.assertEqual(response.status_code,200)
                self.assertTrue(response.context['form'].errors)
                self.assertNotIn('procurement_order_import_draft',self.client.session)
        self.assertFalse(CustomerProcurementOrder.objects.exists())

    def test_back_from_preview_keeps_supplier_manual_toggle_and_price(self):
        self.client.post(self.url,self.manual_choice_data(self.supplier,'90.125'))
        response=self.client.get(self.url+f'?price_list={self.price.pk}')
        form=response.context['form']
        self.assertEqual(str(form[f'stock_supplier_{self.cd_source.pk}'].value()),str(self.supplier.pk))
        self.assertTrue(form[f'stock_manual_{self.cd_source.pk}'].value())
        self.assertEqual(str(form[f'stock_price_{self.cd_source.pk}'].value()),'90.125')

    def test_manual_price_is_separate_trip_line_when_same_supplier_already_has_this_product(self):
        order=self.order('stock',2)
        trip=create_trip(actor=self.user,order_ids=[order.pk],creation_key=uuid4())
        url=reverse('orders:trip_stock_create',args=[trip.pk])
        response=self.client.post(url,{**self.manual_choice_data(self.supplier,'90'),'trip_revision':trip.revision})
        self.assertRedirects(response,reverse('orders:preview'))
        self.client.post(reverse('orders:preview'))
        created=CustomerProcurementOrder.objects.exclude(pk=order.pk).get()
        self.assertEqual(created.trip_id,trip.pk)
        lines=trip.lines.filter(cd=self.cd).order_by('supplier_price_aed_snapshot')
        self.assertEqual(list(lines.values_list('supplier_price_aed_snapshot','quantity')),
                         [(Decimal('90'),3),(Decimal('100'),2)])

    def test_manual_choice_revalidates_exclusions_on_confirmation(self):
        from catalog.models import ProductSupplierExclusion
        self.client.post(self.url,self.manual_choice_data(self.supplier,'90'))
        ProductSupplierExclusion.objects.create(cd=self.cd,supplier=self.supplier,created_by=self.user)
        self.client.post(reverse('orders:preview'))
        self.assertFalse(CustomerProcurementOrder.objects.exists())

    def test_compact_post_carries_supplier_and_price_with_server_validation(self):
        import json
        fields=self.manual_choice_data(self.supplier,'90')
        header={key:fields.pop(key) for key in ('price_list','recipient','comment')}
        response=self.client.post(self.url,{**header,'stock_rows':json.dumps(fields)})
        self.assertRedirects(response,reverse('orders:preview'))
        self.client.post(reverse('orders:preview'))
        self.assertEqual(CustomerProcurementOrder.objects.get().items.get(cd=self.cd).supplier_price_aed_snapshot,Decimal('90'))
        for value in ('[1]','not-json','{"quantity_1": []}','{"unit_cost": "0"}'):
            response=self.client.post(self.url,{**header,'stock_rows':value})
            self.assertEqual(response.status_code,200)
            self.assertTrue(response.context['form'].errors)

    def test_price_snapshot_change_before_confirmation_does_not_create_order(self):
        self.client.post(self.url,self.manual_choice_data(self.supplier,'90'))
        self.cd_source.delivery_rub+=1; self.cd_source.save(update_fields=['delivery_rub'])
        self.client.post(reverse('orders:preview'))
        self.assertFalse(CustomerProcurementOrder.objects.exists())

    def test_customer_order_cannot_supply_stock_pricing_fields(self):
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            create_customer_procurement_order(actor=self.user,price_list_id=self.price.pk,
                recipient='Покупатель',comment='',purpose='customer',lines=[{
                    'price_list_item_id':self.cd_source.pk,'prepayment_quantity':1,
                    'stock_supplier_id':self.supplier.pk,'stock_manual_price_aed':'1'}])
        self.assertFalse(CustomerProcurementOrder.objects.exists())

    def test_form_has_physical_stock_current_cost_and_saved_landed_cost(self):
        CDWarehouseStock.objects.create(cd=self.cd, warehouse=self.warehouse, quantity=2)
        other = Warehouse.objects.create(name="Другой склад")
        CDWarehouseStock.objects.create(cd=self.cd, warehouse=other, quantity=3)
        CDConsignmentStock.objects.create(cd=self.cd, warehouse=self.warehouse,
            platform=SalesPlatform.objects.create(name="Реализация"), quantity=99)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        rows = [row for group in response.context["groups"] for row in group["rows"]]
        self.assertEqual([row["item"].pk for row in rows], [self.tech_source.pk, self.cd_source.pk])
        self.assertEqual(rows[1]["stock"], 5)
        self.assertEqual(rows[1]["current_cost"], Decimal("111.25"))
        self.assertEqual(rows[1]["item"].stock_unit_cost, Decimal("2050.25"))
        self.assertIsNone(response.context['previous_trip'])
        self.assertEqual([row['previous_trip_quantity'] for row in rows], [0, 0])
        self.assertContains(response, 'На склад в предыдущем рейсе')
        self.assertContains(response, 'css/stock-order-form.css?v=20261126-1')
        self.assertContains(response, 'js/stock-order-form.js?v=20261126-1')
        self.assertContains(response, 'data-unit-kopecks="205025"')
        self.assertContains(response, reverse("orders:upload"))

    def test_previous_trip_counts_only_stock_orders_across_versions_and_supplier_transfers(self):
        old = self.order('stock', 50, 40)
        create_trip(actor=self.user, order_ids=[old.pk], creation_key=uuid4())
        customer = self.order('customer', 100, 90)
        first, second = self.order('stock', 2, 3), self.order('stock', 3)
        trip = create_trip(actor=self.user, order_ids=[customer.pk, first.pk, second.pk], creation_key=uuid4())
        self.order('stock', 88, 77)
        SupplierOrderBatch.objects.create(created_by=self.user)
        supplier = Supplier.objects.create(name='Второй поставщик', letter='B', priority=2,
            legal_entity='B', phone_1='1', highlight_color='#37A7BA')
        self.cd_source.supplier_offers.create(supplier=supplier, price_aed=110)
        line = trip.lines.get(cd=self.cd)
        change_trip_line(actor=self.user, batch_id=trip.pk, line_id=line.pk, revision=trip.revision,
            quantity=line.quantity - 2, action='transfer', target_supplier_id=supplier.pk,
            price_supplier_id=self.supplier.pk)
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.url, {'price_list': self.price.pk})
        self.assertEqual(response.context['previous_trip'].pk, trip.pk)
        rows = {row['item'].product_kind: row for group in response.context['groups'] for row in group['rows']}
        self.assertEqual(rows['cd']['previous_trip_quantity'], 5)
        self.assertEqual(rows['tech']['previous_trip_quantity'], 3)
        self.assertEqual(sum('FROM "orders_customerprocurementorderitem"' in query['sql'] for query in queries), 1)
        self.assertFalse(any(query['sql'].lstrip().upper().startswith(('INSERT ', 'UPDATE ', 'DELETE '))
            for query in queries))
        newer = create_procurement_price_list(actor=self.user, exchange_rate_usdt_aed=4,
            exchange_rate_usdt_rub=100, delivery_general_usdt_per_kg=0,
            delivery_devices_usdt_per_kg=0, delivery_storage_usdt_per_kg=0, delivery_cd_rub=0)
        response = self.client.get(self.url, {'price_list': newer.pk})
        self.assertEqual(response.context['previous_trip'].pk, trip.pk)
        rows = {row['item'].product_kind: row for group in response.context['groups'] for row in group['rows']}
        self.assertEqual((rows['cd']['previous_trip_quantity'], rows['tech']['previous_trip_quantity']), (5, 3))
        for supplier_line in trip.lines.filter(cd=self.cd).order_by('pk'):
            trip.refresh_from_db()
            change_trip_line(actor=self.user, batch_id=trip.pk, line_id=supplier_line.pk,
                revision=trip.revision, quantity=0, action='adjust')
        response = self.client.get(self.url)
        rows = {row['item'].product_kind: row for group in response.context['groups'] for row in group['rows']}
        self.assertEqual((rows['cd']['previous_trip_quantity'], rows['tech']['previous_trip_quantity']), (0, 3))

    def test_latest_customer_only_trip_does_not_fall_back_to_older_stock_trip(self):
        stock = self.order('stock', 20)
        create_trip(actor=self.user, order_ids=[stock.pk], creation_key=uuid4())
        customer = self.order('customer', 99)
        latest = create_trip(actor=self.user, order_ids=[customer.pk], creation_key=uuid4())
        response = self.client.get(self.url)
        self.assertEqual(response.context['previous_trip'].pk, latest.pk)
        self.assertTrue(all(row['previous_trip_quantity'] == 0
            for group in response.context['groups'] for row in group['rows']))

    def test_previous_trip_uses_current_arrival_quantities_instead_of_order_plan(self):
        from .arrival import confirm_arrival, reduce_received
        first, second = self.order('stock', 5, 3), self.order('stock', 4, 2)
        customer = self.order('customer', 50, 40)
        trip = create_trip(actor=self.user, order_ids=[first.pk,second.pk,customer.pk], creation_key=uuid4())
        arrival = confirm_arrival(actor=self.user,batch_id=trip.pk,expected_revision=trip.revision,
            usdt_aed='4',usdt_rub='80',actual_delivery='0')
        quantities = {row.pk:2 if row.product_kind=='cd' else 0 for row in arrival.rows.filter(order=first)}
        reduce_received(actor=self.user,arrival_id=arrival.pk,order_id=first.pk,
            quantities=quantities,expected_revision=arrival.revision)
        target = create_trip(actor=self.user,order_ids=[],creation_key=uuid4(),allow_empty=True)
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse('orders:trip_stock_create',args=[target.pk]))
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.context['previous_trip'].pk,trip.pk)
        rows = {row['item'].product_kind:row for group in response.context['groups'] for row in group['rows']}
        self.assertEqual((rows['cd']['previous_trip_quantity'],rows['tech']['previous_trip_quantity']),(6,2))
        self.assertFalse(any(query['sql'].lstrip().upper().startswith(('INSERT ','UPDATE ','DELETE '))
            for query in queries))
        # Подсказка не переписывает исходный план, снимки и складские остатки.
        self.assertEqual(first.items.get(cd=self.cd).quantity,5)
        self.assertEqual(first.items.get(tech=self.tech).quantity,3)
        self.assertFalse(CDWarehouseStock.objects.exists())
        self.assertFalse(TechWarehouseStock.objects.exists())

    def test_zero_received_stock_does_not_fall_back_to_original_order_quantity(self):
        from .arrival import confirm_arrival, reduce_received
        stock, customer = self.order('stock',5,3), self.order('customer',10,10)
        trip = create_trip(actor=self.user,order_ids=[stock.pk,customer.pk],creation_key=uuid4())
        arrival = confirm_arrival(actor=self.user,batch_id=trip.pk,expected_revision=trip.revision,
            usdt_aed='4',usdt_rub='80',actual_delivery='0')
        reduce_received(actor=self.user,arrival_id=arrival.pk,order_id=stock.pk,
            quantities={row.pk:0 for row in arrival.rows.filter(order=stock)},expected_revision=arrival.revision)
        response = self.client.get(self.url)
        self.assertTrue(all(row['previous_trip_quantity']==0
            for group in response.context['groups'] for row in group['rows']))

    def test_cancelled_arrival_is_ignored_and_new_arrival_replaces_its_quantities(self):
        from .arrival import confirm_arrival, reduce_received, unconfirm_arrival
        stock = self.order('stock',5,3)
        trip = create_trip(actor=self.user,order_ids=[stock.pk],creation_key=uuid4())
        def arrive():
            trip.refresh_from_db()
            return confirm_arrival(actor=self.user,batch_id=trip.pk,expected_revision=trip.revision,
                usdt_aed='4',usdt_rub='80',actual_delivery='0')
        def quantities():
            response=self.client.get(self.url)
            return {row['item'].product_kind:row['previous_trip_quantity']
                    for group in response.context['groups'] for row in group['rows']}
        arrival=arrive()
        arrival=reduce_received(actor=self.user,arrival_id=arrival.pk,order_id=stock.pk,
            quantities={row.pk:1 for row in arrival.rows.all()},expected_revision=arrival.revision)
        self.assertEqual(quantities(),{'cd':1,'tech':1})
        unconfirm_arrival(actor=self.user,arrival_id=arrival.pk,expected_revision=arrival.revision)
        self.assertEqual(quantities(),{'cd':5,'tech':3})
        replacement=arrive()
        reduce_received(actor=self.user,arrival_id=replacement.pk,order_id=stock.pk,
            quantities={row.pk:2 for row in replacement.rows.all()},expected_revision=replacement.revision)
        self.assertEqual(quantities(),{'cd':2,'tech':2})

    def test_trip_form_uses_preceding_trip_and_creates_order_in_selected_trip(self):
        old = self.order('stock', 7, 4)
        previous = create_trip(actor=self.user, order_ids=[old.pk], creation_key=uuid4())
        target = create_trip(actor=self.user, order_ids=[], creation_key=uuid4(), allow_empty=True)
        create_trip(actor=self.user, order_ids=[], creation_key=uuid4(), allow_empty=True)
        url = reverse('orders:trip_stock_create', args=[target.pk])
        response = self.client.get(url)
        self.assertEqual(response.context['previous_trip'].pk, previous.pk)
        self.assertEqual(response.context['target_trip'].pk, target.pk)
        rows = {row['item'].product_kind: row for group in response.context['groups'] for row in group['rows']}
        self.assertEqual(rows['cd']['previous_trip_quantity'], 7)
        self.assertContains(self.client.get(reverse('orders:list')), url)
        self.assertContains(self.client.get(reverse('orders:trip_detail', args=[target.pk])), url)
        response = self.client.post(url, self.data(trip_revision=target.revision))
        self.assertRedirects(response, reverse('orders:preview'))
        self.assertContains(self.client.get(reverse('orders:preview')), url)
        back = self.client.get(url)
        self.assertEqual(back.context['form'][f'quantity_{self.cd_source.pk}'].value(), 3)
        self.client.post(reverse('orders:preview'))
        order = CustomerProcurementOrder.objects.latest('pk')
        self.assertEqual(order.trip_id, target.pk)
        self.assertTrue(target.source_orders.filter(pk=order.pk).exists())
        self.assertEqual(target.lines.get(cd=self.cd).quantity, 3)
        target.refresh_from_db()
        self.assertEqual(target.price_list_id, self.price.pk)
        self.assertEqual(CashTransaction.objects.count(), 0)
        self.assertEqual(Supply.objects.count(), 0)

    def test_trip_form_first_trip_has_no_previous_and_restricts_price_list(self):
        order = self.order('stock', 2)
        target = create_trip(actor=self.user, order_ids=[order.pk], creation_key=uuid4())
        url = reverse('orders:trip_stock_create', args=[target.pk])
        response = self.client.get(url)
        self.assertIsNone(response.context['previous_trip'])
        self.assertEqual(response.context['price_list'].pk, self.price.pk)
        self.assertEqual(list(response.context['choice_form'].fields['price_list'].queryset), [self.price])
        response = self.client.post(url, self.data(price_list=999999, trip_revision=target.revision))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('procurement_order_import_draft', self.client.session)

    def test_trip_form_revision_conflict_rolls_back_created_order(self):
        target = create_trip(actor=self.user, order_ids=[], creation_key=uuid4(), allow_empty=True)
        url = reverse('orders:trip_stock_create', args=[target.pk])
        self.client.post(url, self.data(trip_revision=target.revision))
        other = self.order('stock', 1)
        from .trips import add_orders_to_trip
        add_orders_to_trip(actor=self.user, batch_id=target.pk, order_ids=[other.pk], revision=target.revision)
        before = CustomerProcurementOrder.objects.count()
        response = self.client.post(reverse('orders:preview'))
        self.assertContains(response, 'Рейс уже изменён')
        self.assertEqual(CustomerProcurementOrder.objects.count(), before)

    def test_trip_form_requires_management_permissions_also_at_confirmation(self):
        target = create_trip(actor=self.user, order_ids=[], creation_key=uuid4(), allow_empty=True)
        url = reverse('orders:trip_stock_create', args=[target.pk])
        self.client.post(url, self.data(trip_revision=target.revision))
        self.client.force_login(self.employee('orders.create_order', 'price.view_supplier_prices'))
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, self.data(trip_revision=0)).status_code, 403)
        session = self.client.session
        session['procurement_order_import_draft'] = {
            'price_list_id': self.price.pk, 'recipient': '', 'comment': '',
            'lines': [{'price_list_item_id': self.cd_source.pk, 'prepayment_quantity': 1, 'postpayment_quantity': 0}],
            'purpose': 'stock', 'entry_method': 'form', 'target_trip_id': target.pk,
            'target_trip_revision': 0,
        }
        session.save()
        self.assertEqual(self.client.post(reverse('orders:preview')).status_code, 403)
        self.assertEqual(CustomerProcurementOrder.objects.count(), 0)

    def test_trip_form_failed_assignment_does_not_leave_unassigned_order(self):
        from django.core.exceptions import ValidationError
        target = create_trip(actor=self.user, order_ids=[], creation_key=uuid4(), allow_empty=True)
        url = reverse('orders:trip_stock_create', args=[target.pk])
        self.client.post(url, {**self.manual_choice_data(self.supplier,'90'), 'trip_revision':target.revision})
        with patch('orders.trips.assign_order_to_trip', side_effect=ValidationError('Распределение отклонено')):
            self.assertContains(self.client.post(reverse('orders:preview')), 'Распределение отклонено')
        self.assertEqual(CustomerProcurementOrder.objects.count(), 0)
        self.assertEqual(target.lines.count(), 0)
        self.assertEqual(target.source_orders.count(), 0)
        self.assertFalse(type(self.price).objects.filter(is_trip_addition=True).exists())

    def test_trip_arrival_after_preview_blocks_order_creation(self):
        from django.utils import timezone
        from .arrival_models import TripArrival
        target = create_trip(actor=self.user, order_ids=[], creation_key=uuid4(), allow_empty=True)
        url = reverse('orders:trip_stock_create', args=[target.pk])
        self.client.post(url, self.data(trip_revision=target.revision))
        TripArrival.objects.create(trip=target, usdt_aed=4, usdt_rub=80, actual_delivery=0,
            arrived_at=timezone.now(), arrived_by=self.user)
        self.assertContains(self.client.post(reverse('orders:preview')), 'Рейс приехал')
        self.assertEqual(CustomerProcurementOrder.objects.count(), 0)
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_preview_back_and_creation_share_existing_stock_order_service(self):
        response = self.client.post(self.url, self.data())
        self.assertRedirects(response, reverse("orders:preview"))
        self.assertFalse(CustomerProcurementOrder.objects.exists())
        preview = self.client.get(reverse("orders:preview"))
        self.assertContains(preview, "Изменить состав")
        back = self.client.get(preview.context["back_url"])
        self.assertEqual(back.context["form"][f"quantity_{self.cd_source.pk}"].value(), 3)
        self.assertEqual(back.context["form"]["comment"].value(), "Тестовая закупка")
        response = self.client.post(reverse("orders:preview"))
        order = CustomerProcurementOrder.objects.get()
        self.assertRedirects(response, reverse("orders:detail", args=[order.pk]))
        self.assertEqual((order.purpose, order.status, order.recipient), ("stock", "created", "На склад"))
        self.assertEqual(order.grand_total, self.cd_source.stock_unit_cost * 3 + self.tech_source.stock_unit_cost * 2)
        self.assertEqual(order.postpayment_total, 0)
        self.assertEqual(order.items.get(cd=self.cd).selected_supplier_id, self.supplier.pk)
        self.assertFalse(Sale.objects.exists())
        self.assertFalse(Supply.objects.exists())
        self.assertFalse(CashTransaction.objects.exists())
        self.assertFalse(CDWarehouseStock.objects.exists())
        self.assertFalse(TechWarehouseStock.objects.exists())
        self.client.post(reverse("orders:preview"))
        self.assertEqual(CustomerProcurementOrder.objects.count(), 1)

    def test_post_cannot_replace_supplier_cost_or_purpose(self):
        self.cd_source.markup_rub = Decimal("500")
        self.cd_source.prepayment_price_rub = self.cd_source.stock_unit_cost + 500
        self.cd_source.save()
        self.client.post(self.url, self.data(purpose="customer", unit_cost="0", selected_supplier="999"))
        self.client.post(reverse("orders:preview"))
        order = CustomerProcurementOrder.objects.get()
        item = order.items.get(cd=self.cd)
        self.assertEqual(order.purpose, "stock")
        self.assertEqual(item.prepayment_unit_price, self.cd_source.stock_unit_cost)
        self.assertEqual(item.selected_supplier_id, self.supplier.pk)

    def test_empty_negative_fractional_and_too_large_quantities_are_rejected(self):
        for value in ("0", "", "-1", "1.5", "abc", "2147483648"):
            with self.subTest(value=value):
                response = self.client.post(self.url, self.data(**{
                    f"quantity_{self.cd_source.pk}": value, f"quantity_{self.tech_source.pk}": "0"}))
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["form"].errors)
                self.assertFalse(CustomerProcurementOrder.objects.exists())
                self.assertNotIn("procurement_order_import_draft", self.client.session)

    def test_archived_product_is_hidden_and_cannot_be_submitted(self):
        self.cd.is_archived = True
        self.cd.save(update_fields=["is_archived"])
        response = self.client.get(self.url)
        self.assertNotContains(response, f'name="quantity_{self.cd_source.pk}"')
        response = self.client.post(self.url, self.data())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Одна из выбранных позиций недоступна")

    def test_archive_between_preview_and_creation_does_not_create_order(self):
        self.client.post(self.url, self.data())
        self.cd.is_archived = True
        self.cd.save(update_fields=["is_archived"])
        response = self.client.post(reverse("orders:preview"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(self.url))
        self.assertFalse(CustomerProcurementOrder.objects.exists())

    def test_missing_or_foreign_price_list_item_is_rejected(self):
        for data in (self.data(price_list="bad"), self.data(price_list="999999"), self.data(quantity_999999="2")):
            with self.subTest(data=data):
                response = self.client.post(self.url, data)
                self.assertEqual(response.status_code, 200)
                self.assertNotIn("procurement_order_import_draft", self.client.session)
                self.assertFalse(CustomerProcurementOrder.objects.exists())

    def test_both_permissions_are_required_for_get_and_post(self):
        for permissions in ((), ("orders.create_order",), ("price.view_supplier_prices",)):
            with self.subTest(permissions=permissions):
                employee = self.employee(*permissions)
                self.client.force_login(employee)
                self.assertEqual(self.client.get(self.url).status_code, 403)
                self.assertEqual(self.client.post(self.url, self.data()).status_code, 403)
                employee.delete()
        self.client.force_login(self.employee("orders.create_order", "price.view_supplier_prices"))
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertRedirects(self.client.post(self.url, self.data()), reverse("orders:preview"))
        self.assertEqual(self.client.post(reverse("orders:preview")).status_code, 302)
        self.assertEqual(CustomerProcurementOrder.objects.get().created_by.username, "form-worker")

    def test_permission_removed_after_preview_blocks_creation(self):
        employee = self.employee("orders.create_order", "price.view_supplier_prices")
        self.client.force_login(employee)
        self.client.post(self.url, self.data())
        employee.user_permissions.remove(Permission.objects.get(content_type__app_label="price", codename="view_supplier_prices"))
        self.assertEqual(self.client.post(reverse("orders:preview")).status_code, 403)
        self.assertFalse(CustomerProcurementOrder.objects.exists())

    def test_import_history_links_to_version_and_actions_stay_on_version_page(self):
        response = self.client.get(reverse("price:imports"))
        self.assertContains(response, reverse('price:procurement_detail', args=[self.price.pk]))
        self.assertNotContains(response, f'{self.url}?price_list={self.price.pk}')
        self.assertNotContains(response, reverse("price:procurement_stock_export", args=[self.price.pk]))
        detail = self.client.get(reverse("price:procurement_detail", args=[self.price.pk]))
        self.assertContains(detail, f'{self.url}?price_list={self.price.pk}')
        self.assertContains(detail, reverse('price:procurement_stock_export', args=[self.price.pk]))
        employee = self.employee("orders.create_order", "price.view_price_page")
        self.client.force_login(employee)
        self.assertNotContains(self.client.get(reverse("price:imports")), self.url)

    def test_invalid_post_keeps_other_quantities_and_header(self):
        response = self.client.post(self.url, self.data(**{f"quantity_{self.cd_source.pk}": "-1", "recipient": "Моя закупка"}))
        self.assertEqual(response.context["form"]["recipient"].value(), "Моя закупка")
        self.assertEqual(response.context["form"][f"quantity_{self.tech_source.pk}"].value(), "2")

    def test_version_selection_and_foreign_version_quantity(self):
        newer = create_procurement_price_list(actor=self.user, exchange_rate_usdt_aed=4,
            exchange_rate_usdt_rub=100, delivery_general_usdt_per_kg=0,
            delivery_devices_usdt_per_kg=0, delivery_storage_usdt_per_kg=0, delivery_cd_rub=0)
        self.assertEqual(self.client.get(self.url).context["price_list"].pk, newer.pk)
        self.assertEqual(self.client.get(self.url, {"price_list": self.price.pk}).context["price_list"].pk, self.price.pk)
        new_item = newer.items.get(cd=self.cd)
        response = self.client.post(self.url, self.data(**{f"quantity_{new_item.pk}": "1"}))
        self.assertContains(response, "Одна из выбранных позиций недоступна")
        self.assertNotIn("procurement_order_import_draft", self.client.session)


class EmptyStockOrderFormTests(TestCase):
    def test_no_price_lists_shows_empty_state(self):
        self.client.force_login(User.objects.create_superuser("empty-form-admin"))
        response = self.client.get(reverse("orders:stock_create"))
        self.assertContains(response, "Сохранённых импортных прайсов пока нет")
        self.assertNotContains(response, "data-stock-order-form")
