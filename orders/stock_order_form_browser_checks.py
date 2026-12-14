"""Ручной складской заказ на двух ширинах; только тестовая БД и подменённые курсы."""
from contextlib import closing
import os
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.db import connections
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from .models import CustomerProcurementOrder
from .test_stock_order_form import create_stock_form_fixture
from .services import create_customer_procurement_order
from .trips import create_trip
from partners.models import Supplier
from decimal import Decimal


class StockOrderFormBrowserChecks(StaticLiveServerTestCase):
    @patch.dict(os.environ, {"DJANGO_ALLOW_ASYNC_UNSAFE": "true"})
    def test_trip_button_in_transit_quantities_and_assignment_on_two_widths(self):
        create_stock_form_fixture(self)
        other=Supplier.objects.create(name='Без предложения',letter='B',priority=2,phone_1='2')
        self.client.force_login(self.user)
        old = create_customer_procurement_order(actor=self.user, price_list_id=self.price.pk,
            recipient='Склад прошлого рейса', comment='', purpose='stock', lines=[{
                'price_list_item_id': self.cd_source.pk, 'prepayment_quantity': 7, 'postpayment_quantity': 0}])
        create_trip(actor=self.user, order_ids=[old.pk], creation_key=uuid4())
        target = create_trip(actor=self.user, order_ids=[], creation_key=uuid4(), allow_empty=True)
        url = reverse('orders:trip_stock_create', args=[target.pk])
        output = Path(settings.BASE_DIR) / 'outputs/stock-order-form-browser'
        output.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as pw, closing(connections['default']):
            browser = pw.chromium.launch()
            for existing_count, width in enumerate((1280, 390)):
                context = browser.new_context(viewport={'width': width, 'height': 900})
                context.add_cookies([{'name': settings.SESSION_COOKIE_NAME,
                    'value': self.client.cookies[settings.SESSION_COOKIE_NAME].value, 'url': self.live_server_url}])
                context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(
                    self.live_server_url + '/') else route.abort())
                context.route('**/crm/api/exchange-rates/', lambda route: route.fulfill(json={'rates': {}, 'available': False}))
                page = context.new_page()
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(self.live_server_url + reverse('orders:list'))
                button = page.locator(f'a[href="{url}"]')
                button.hover()
                page.screenshot(path=str(output / f'trip-list-{width}.png'), full_page=True)
                button.click()
                expect(page.locator('[data-stock-order-in-transit]')).to_contain_text('всех рейсов')
                cd = page.locator(f'[name="quantity_{self.cd_source.pk}"]')
                expect(page.locator('[data-stock-order-row]').filter(has=cd).locator(
                    '[data-stock-order-in-transit-quantity]')).to_have_text(str(7 + existing_count))
                cd.fill('1')
                row=page.locator('[data-stock-order-row]').filter(has=cd)
                row.locator('[data-stock-supplier]').select_option(str(other.pk))
                expect(row.locator('[data-stock-manual-toggle]')).to_be_checked()
                row.locator('[data-stock-manual-price]').fill('90,125')
                expect(row.locator('[data-stock-unit-cost]')).to_have_text('1 852,75')
                expect(page.locator('[data-stock-order-total]')).to_have_text('1 852,75')
                page.locator('[name="recipient"]').fill(f'Рейс форма {width}')
                self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), width)
                page.screenshot(path=str(output / f'trip-form-{width}.png'), full_page=True)
                page.get_by_role('button', name='Проверить и показать состав', exact=True).click()
                expect(page.get_by_text(f'Заказ будет создан для рейса №{target.pk}', exact=False)).to_be_visible()
                page.get_by_role('link', name='Изменить состав', exact=True).click()
                expect(page).to_have_url(self.live_server_url + url + f'?price_list={self.price.pk}')
                expect(cd).to_have_value('1')
                expect(row.locator('[data-stock-supplier]')).to_have_value(str(other.pk))
                expect(row.locator('[data-stock-manual-toggle]')).to_be_checked()
                expect(row.locator('[data-stock-manual-price]')).to_have_value('90.125')
                page.get_by_role('button', name='Проверить и показать состав', exact=True).click()
                page.get_by_role('button', name='Создать заказ', exact=True).click()
                order = CustomerProcurementOrder.objects.get(recipient=f'Рейс форма {width}')
                self.assertEqual(order.trip_id, target.pk)
                item=order.items.get(cd=self.cd)
                self.assertEqual(item.selected_supplier_id,other.pk)
                self.assertEqual(item.prepayment_unit_price,Decimal('1852.75'))
                self.assertEqual(errors, [])
                context.close()
            browser.close()

    @patch.dict(os.environ, {"DJANGO_ALLOW_ASYNC_UNSAFE": "true"})
    def test_import_page_form_preview_back_and_creation_on_two_widths(self):
        create_stock_form_fixture(self)
        self.client.force_login(self.user)
        previous_orders = [create_customer_procurement_order(actor=self.user, price_list_id=self.price.pk,
            recipient='Предыдущий рейс', comment='', purpose=purpose, lines=[{
                'price_list_item_id': source.pk, 'prepayment_quantity': quantity, 'postpayment_quantity': 0,
            } for source, quantity in ((self.cd_source, cd_quantity), (self.tech_source, tech_quantity))])
            for purpose, cd_quantity, tech_quantity in (('stock', 5, 3), ('customer', 99, 88))]
        create_trip(actor=self.user, order_ids=[order.pk for order in previous_orders], creation_key=uuid4())
        output = Path(settings.BASE_DIR) / "outputs/stock-order-form-browser"
        output.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as pw, closing(connections["default"]):
            browser = pw.chromium.launch()
            for width in (1280, 390):
                context = browser.new_context(viewport={"width": width, "height": 900})
                context.add_cookies([{"name": settings.SESSION_COOKIE_NAME,
                    "value": self.client.cookies[settings.SESSION_COOKIE_NAME].value, "url": self.live_server_url}])
                context.route("**/crm/api/exchange-rates/", lambda route: route.fulfill(json={"rates": {}, "available": False}))
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(self.live_server_url + reverse("price:imports"))
                history = page.locator('.price-history').filter(
                    has=page.get_by_role('heading', name='Последние версии', exact=True))
                expect(history.locator('a.button')).to_have_count(0)
                page.locator(f'a[href="{reverse("price:procurement_detail", args=[self.price.pk])}"]').click()
                page.locator(f'a[href="{reverse("orders:stock_create")}?price_list={self.price.pk}"]').click()
                expect(page.get_by_role("heading", name="Заказ на склад через форму", exact=True)).to_be_visible()
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width)
                cd = page.locator(f'[name="quantity_{self.cd_source.pk}"]')
                tech = page.locator(f'[name="quantity_{self.tech_source.pk}"]')
                expect(page.locator('[data-stock-order-in-transit]')).to_contain_text('всех рейсов')
                expect(page.locator('[data-stock-order-row]').filter(has=cd).locator(
                    '[data-stock-order-in-transit-quantity]')).to_have_text('5')
                expect(page.locator('[data-stock-order-row]').filter(has=tech).locator(
                    '[data-stock-order-in-transit-quantity]')).to_have_text('3')
                cd.fill("3")
                tech.fill("2")
                expect(page.locator("[data-stock-order-total]")).to_have_text("12 470,75")
                expect(page.locator("[data-stock-order-units]")).to_have_text("5")
                search = page.get_by_role("searchbox", name="Поиск товара")
                search.fill("000-CD-FORM")
                expect(cd).to_be_visible()
                expect(tech).to_be_hidden()
                expect(page.locator("[data-stock-order-total]")).to_have_text("12 470,75")
                search.fill("Нет такого товара")
                expect(page.locator("[data-stock-order-no-results]")).to_be_visible()
                search.fill("")
                expect(tech).to_be_visible()
                page.locator('[name="recipient"]').fill(f"Закупка {width}")
                page.locator('[name="comment"]').fill("Через форму")
                expect(page.get_by_role("link", name="Загрузить заказ из Excel", exact=True)).to_be_visible()
                page.screenshot(path=str(output / f"form-{width}.png"), full_page=True)
                page.get_by_role("button", name="Проверить и показать состав", exact=True).click()
                expect(page.get_by_role("columnheader", name="Количество", exact=True)).to_be_visible()
                page.get_by_role("link", name="Изменить состав", exact=True).click()
                expect(cd).to_have_value("3")
                expect(tech).to_have_value("2")
                expect(page.locator('[name="comment"]')).to_have_value("Через форму")
                cd.fill("4")
                page.get_by_role("button", name="Проверить и показать состав", exact=True).click()
                page.screenshot(path=str(output / f"preview-{width}.png"), full_page=True)
                page.get_by_role("button", name="Создать заказ", exact=True).click()
                order = CustomerProcurementOrder.objects.get(recipient=f"Закупка {width}")
                expect(page.get_by_role("heading", name=f"Заказ на склад №{order.pk}", exact=True)).to_be_visible()
                self.assertEqual((order.purpose, order.status, order.total_units), ("stock", "created", 6))
                self.assertEqual(order.items.get(cd=self.cd).prepayment_unit_price, self.cd_source.stock_unit_cost)
                self.assertEqual(errors, [])
                context.close()
            browser.close()
