"""Итоги скачиваемого заказа конкретному поставщику, без нулевых строк."""
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from .test_excel_grouping import create_export_fixture
from .trip_excel import supplier_order_xlsx
from .trips import create_trip


class SupplierTripTotalsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_export_fixture(cls)
        cls.trip = create_trip(actor=cls.user,order_ids=[cls.first.pk,cls.second.pk],creation_key=uuid4())

    def row(self,price,quantity):
        return SimpleNamespace(product_kind='cd',product=self.cd,
            product_name_snapshot=self.cd.name,article_snapshot=self.cd.sku,
            supplier_price_aed_snapshot=Decimal(price),quantity=quantity)

    def test_http_export_totals_only_the_selected_supplier(self):
        self.client.force_login(self.user)
        for supplier,units,total in ((self.a,12,1200),(self.b,3,420)):
            with self.subTest(supplier=supplier.pk):
                response=self.client.get(reverse('orders:trip_export',args=[self.trip.pk,supplier.pk]))
                self.assertEqual(response.status_code,200)
                book=load_workbook(BytesIO(response.content));sheet=book.active
                self.assertEqual(list(sheet.values)[-3:],[
                    ('Количество позиций',None,None,1,None),
                    ('Количество товаров, шт.',None,None,units,None),
                    ('Итого, AED',None,None,total,None),
                ])
                self.assertEqual(sheet.auto_filter.ref,f'A1:E{sheet.max_row-3}')
                self.assertIn(str(sheet.max_row),str(sheet.print_area))
                book.close()

    def test_zero_rows_excluded_and_fractional_saved_prices_totalled_exactly(self):
        lines=[self.row('1.123456',3),self.row('2.5',2),self.row('999',0)]
        book=load_workbook(BytesIO(supplier_order_xlsx(self.trip,self.a,iter(lines))))
        sheet=book.active
        self.assertEqual(sheet.cell(sheet.max_row-2,4).value,2)
        self.assertEqual(sheet.cell(sheet.max_row-1,4).value,5)
        self.assertEqual(Decimal(str(sheet.cell(sheet.max_row,4).value)),Decimal('8.370368'))
        self.assertEqual(sheet.cell(sheet.max_row,4).number_format,'#,##0.00####')
        self.assertTrue(sheet.cell(sheet.max_row,4).font.bold)
        book.close()

    def test_export_without_price_permission_has_counts_but_no_money(self):
        book=load_workbook(BytesIO(supplier_order_xlsx(
            self.trip,self.a,[self.row('100',3)],show_prices=False)))
        sheet=book.active
        self.assertEqual(sheet.max_column,4)
        self.assertEqual(list(sheet.values)[-2:],[
            ('Количество позиций',None,None,1),('Количество товаров, шт.',None,None,3),
        ])
        self.assertNotIn('Итого, AED',str(list(sheet.values)))
        book.close()

    def test_empty_supplier_export_has_zero_totals_and_no_product_rows(self):
        book=load_workbook(BytesIO(supplier_order_xlsx(self.trip,self.a,[self.row('999',0)])))
        sheet=book.active
        self.assertEqual(sheet.max_row,4)
        self.assertEqual([sheet.cell(index,4).value for index in (2,3,4)],[0,0,0])
        self.assertEqual(sheet.auto_filter.ref,'A1:E1')
        book.close()
