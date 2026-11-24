"""Смена заказчика сохраняет учёт; подписи не заменяют историческое название."""
from decimal import Decimal
from django.test import TestCase,SimpleTestCase
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from accounts.models import User
from catalog.models import CD,Platform
from partners.models import Partner
from warehouse.models import Warehouse,CDWarehouseStock
from .models import Sale
from .services import create_sale,change_sale_customer


class SaleCustomerIdentityTests(TestCase):
    def setUp(self):
        self.user=User.objects.create_superuser('customer-change-admin')
        self.warehouse=Warehouse.objects.create(name='Identity warehouse')
        self.old=Partner.objects.create(name='Old customer')
        self.target=Partner.objects.create(name='Store',contact_person='Максим и Рома')
        product=CD.objects.create(platform=Platform.objects.create(name='Identity PS5'),name='Synthetic disc',
            sku='IDENTITY-CD',wholesale_price=100,cost=40)
        self.stock=CDWarehouseStock.objects.create(warehouse=self.warehouse,cd=product,quantity=3)
        self.sale=create_sale(actor=self.user,warehouse_id=self.warehouse.pk,price_type='wholesale',sale_type='wholesale',
            payment_method='cash_postpay',partner_id=self.old.pk,
            lines=[{'product_type':'cd','product_id':product.pk,'quantity':1,'unit_discount':'0'}])

    def test_change_customer_preserves_historical_items_inventory_totals_and_statuses(self):
        items=list(self.sale.cd_items.values()); self.stock.refresh_from_db(); quantity=self.stock.quantity
        original=Sale.objects.filter(pk=self.sale.pk).values().get()
        sale=change_sale_customer(actor=self.user,sale_id=self.sale.pk,partner_id=self.target.pk)
        changed=Sale.objects.filter(pk=self.sale.pk).values().get()
        for key in ('partner_id','partner_name_snapshot','updated_at'):
            original.pop(key); changed.pop(key)
        self.assertEqual(original,changed)
        self.assertEqual(list(sale.cd_items.values()),items)
        self.stock.refresh_from_db(); self.assertEqual(self.stock.quantity,quantity)
        self.assertEqual(sale.partner_id,self.target.pk); self.assertEqual(sale.total_amount,Decimal('100'))
        self.assertFalse(sale.creditor_movements.exists()); self.assertFalse(sale.prepayment_movements.exists())

    def test_customer_change_checks_edit_permission(self):
        actor=User.objects.create_user('customer-change-denied')
        self.assertRaises(PermissionDenied,change_sale_customer,actor=actor,sale_id=self.sale.pk,partner_id=self.target.pk)
        self.sale.refresh_from_db(); self.assertEqual(self.sale.partner_id,self.old.pk)

    def test_detail_and_incomplete_list_show_contact_in_parentheses(self):
        change_sale_customer(actor=self.user,sale_id=self.sale.pk,partner_id=self.target.pk)
        self.client.force_login(self.user)
        for url in (reverse('sales:detail',args=[self.sale.pk]),reverse('sales:incomplete')):
            self.assertContains(self.client.get(url),'Store (Максим и Рома)')


class SaleCustomerLabelTests(SimpleTestCase):
    def test_labels_preserve_snapshot_and_handle_missing_or_duplicate_contacts(self):
        partner=Partner(pk=1,name='Новое название',contact_person='Рома')
        sale=Sale(partner=partner,partner_name_snapshot='Название при продаже')
        self.assertEqual(sale.customer_display_name,'Название при продаже (Рома)')
        partner.contact_person='Название при продаже'
        self.assertEqual(sale.customer_display_name,'Название при продаже')
        partner.contact_person=''
        self.assertEqual(sale.customer_display_name,'Название при продаже')
        self.assertEqual(Sale(partner_name_snapshot='Ручной заказчик').customer_display_name,'Ручной заказчик')
