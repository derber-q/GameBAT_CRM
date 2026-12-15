from decimal import Decimal

from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse

from catalog.models import CD, Platform
from sales.models import Sale
from warehouse.models import CDWarehouseStock, Warehouse

from .forms import CRMUserUpdateForm
from .models import User


class ShopWorkerTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.worker = User.objects.create_user("test-shop-worker", is_shop_worker=True)
        cls.warehouse = Warehouse.objects.create(name="Склад розницы")
        cls.disc = CD.objects.create(
            name="Игра для магазина", platform=Platform.objects.create(name="PS5"),
            sku="SHOP-001", cost=Decimal("137.86"), avito_price=Decimal("1599.00"),
            wholesale_price=Decimal("567.23"), yandex_market_price=Decimal("1968.43"),
        )
        cls.stock = CDWarehouseStock.objects.create(warehouse=cls.warehouse, cd=cls.disc, quantity=4)

    def setUp(self):
        self.client.force_login(self.worker)
        self.create_url = reverse("sales:create")

    def sale_data(self, **overrides):
        return {
            "warehouse": self.warehouse.pk, "sale_type": Sale.SaleType.RETAIL,
            "price_type": Sale.PriceType.RETAIL, "payment_method": Sale.PaymentMethod.CASH,
            "product_type": "cd", "product_id": self.disc.pk, "quantity": 1,
            **overrides,
        }

    def test_role_can_be_assigned_to_an_existing_staff_member(self):
        worker = User.objects.create_user("test-existing-worker")
        form = CRMUserUpdateForm({"username": worker.username, "is_active": "on", "is_shop_worker": "on"}, instance=worker)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().role_label, "Работник магазина")

    def test_navigation_and_direct_access_remain_restricted_with_extra_permissions(self):
        extra_group = Group.objects.create(name="Дополнительные права")
        extra_group.permissions.add(Permission.objects.get(content_type__app_label="sales", codename="view_sales"))
        self.worker.groups.add(extra_group)
        self.worker.user_permissions.add(Permission.objects.get(content_type__app_label="pricing", codename="view_pricing"))
        self.assertFalse(self.worker.has_perm("sales.view_sales"))
        response = self.client.get(self.create_url)
        self.assertContains(response, reverse("warehouse:detail", args=[self.warehouse.pk]))
        for route in ("sales:list", "pricing:list", "nomenclature:list", "integrations:workers", "admin:index"):
            url = reverse(route)
            with self.subTest(route=route):
                self.assertNotContains(response, f'href="{url}"')
                self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(reverse("warehouse:revision_start", args=[self.warehouse.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("nomenclature:cd_detail", args=[self.disc.pk])).status_code, 403)
        self.assertRedirects(self.client.get(reverse("core:home")), self.create_url)
        self.assertContains(self.client.get(reverse("warehouse:detail", args=[self.warehouse.pk])), self.disc.name)
        global_stock = self.client.get(reverse("catalog:warehouse"))
        self.assertContains(global_stock, self.disc.name)
        self.assertNotContains(global_stock, "На реализации")
        self.assertNotContains(global_stock, "В перемещении")

    def test_autocomplete_and_invalid_form_expose_only_retail_price(self):
        endpoint = reverse("supplies:autocomplete")
        result = self.client.get(endpoint, {"context": "sale", "q": self.disc.sku}).json()["results"][0]
        self.assertEqual(result["prices"], {"retail": "1599.00"})
        self.assertIsNone(result["cost"])
        self.assertIsNone(result["wholesale_price"])
        self.assertEqual(self.client.get(endpoint, {"context": "trip_sale", "q": self.disc.sku}).status_code, 403)
        response = self.client.post(self.create_url, self.sale_data(quantity="bad"))
        for restricted in ("137.86", "567.23", "1968.43", "Себестоимость", "Произвольный товар"):
            self.assertNotContains(response, restricted)
        self.assertContains(response, "1599.00")

    def test_other_sale_channels_are_denied_and_retail_sale_uses_stock(self):
        for parameters in (
            {"sale_type": Sale.SaleType.WHOLESALE, "price_type": Sale.PriceType.WHOLESALE},
            {"price_type": Sale.PriceType.YANDEX_MARKET},
            {"product_type": "consignment"},
        ):
            self.assertEqual(self.client.post(self.create_url, self.sale_data(**parameters)).status_code, 200)
            self.assertFalse(Sale.objects.filter(created_by=self.worker).exists())
        self.assertEqual(self.client.get(self.create_url, {"trip_draft": "1"}).status_code, 403)
        self.assertEqual(self.client.post(self.create_url, self.sale_data(consignment_report="1")).status_code, 403)
        self.assertRedirects(
            self.client.post(self.create_url, self.sale_data()), reverse("core:home"), fetch_redirect_response=False,
        )
        sale = Sale.objects.get(created_by=self.worker)
        self.assertTrue(sale.is_completed)
        self.assertEqual(sale.total_amount, Decimal("1599.00"))
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, 3)
        self.assertEqual(self.client.get(reverse("sales:detail", args=[sale.pk])).status_code, 403)

    def test_worker_must_use_catalog_price_and_pay_in_full(self):
        response = self.client.get(self.create_url)
        self.assertNotContains(response, "Скидка / доплата")
        for method in (Sale.PaymentMethod.CASH_POSTPAY, Sale.PaymentMethod.BANK_TRANSFER_POSTPAY,
                       Sale.PaymentMethod.PARTNER_DEBT, Sale.PaymentMethod.PREPAYMENT_ACCOUNT):
            with self.subTest(method=method):
                self.assertNotContains(response, f'value="{method}"')
                rejected = self.client.post(self.create_url, self.sale_data(payment_method=method))
                self.assertTrue(rejected.context["form"].has_error("payment_method", "invalid_choice"))
        for adjustment in ("100.00", "-100.00", "0.001"):
            with self.subTest(adjustment=adjustment):
                rejected = self.client.post(self.create_url, self.sale_data(unit_discount=adjustment, note="Комментарий"))
                self.assertContains(rejected, "Работнику магазина недоступны скидки и доплаты к цене товара.")
        for amount in ("0", "1500"):
            with self.subTest(amount=amount):
                rejected = self.client.post(self.create_url, self.sale_data(cash_received_amount=amount))
                self.assertTrue(rejected.context["form"].non_field_errors())
        self.assertFalse(Sale.objects.filter(created_by=self.worker).exists())
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, 4)
