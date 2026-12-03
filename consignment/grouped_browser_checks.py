"""Браузерная проверка объединённой строки на отдельной тестовой БД."""
from pathlib import Path
from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright
from .models import TechConsignmentStock
from .test_row_actions import RowFixtures


class GroupedLotBrowserChecks(RowFixtures, StaticLiveServerTestCase):
    def test_fifo_sale_reward_merge_and_collapse_after_ajax(self):
        old = TechConsignmentStock.objects.create(platform=self.platform, warehouse=self.source,
            tech=self.tech, quantity=2, unit_cost=75, receivable_per_unit=100, lot_key='history')
        self.tech.quantity_on_consignment = 2
        self.tech.save(update_fields=['quantity_on_consignment'])
        new = self.transfer('tech', quantity=2)
        TechConsignmentStock.objects.create(platform=self.platform, warehouse=self.source,
            tech=self.tech, quantity=2, unit_cost=75, receivable_per_unit=110, lot_key='different-price')
        self.tech.refresh_from_db()
        self.tech.quantity_on_consignment += 2
        self.tech.save(update_fields=['quantity_on_consignment'])
        output = Path(settings.BASE_DIR) / 'outputs/consignment_groups_20261201'
        output.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            context = browser.new_context(viewport={'width': 1440, 'height': 1000})
            context.add_cookies([{'name': settings.SESSION_COOKIE_NAME,
                'value': self.client.cookies[settings.SESSION_COOKIE_NAME].value, 'url': self.live_server_url}])
            page = context.new_page()
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(self.live_server_url + reverse('consignment:platform', args=[self.platform.pk]))
            rows = page.locator('[data-consignment-row]')
            expect(rows).to_have_count(2)
            row = page.locator(f'[data-consignment-row="tech-{old.pk}"]')
            expect(row).to_have_attribute('data-quantity', '4')
            row.get_by_role('button', name='Товар реализован', exact=True).click()
            page.locator('#consignment-action-quantity').fill('3')
            page.locator('#consignment-action-payment').select_option('bank_account')
            page.get_by_role('button', name='Подтвердить', exact=True).click()
            row = page.locator(f'[data-consignment-row="tech-{new.pk}"]')
            expect(row).to_have_attribute('data-quantity', '1')
            row.locator('[name="receivable_per_unit"]').fill('110')
            row.get_by_role('button', name='Сохранить', exact=True).click()
            expect(rows).to_have_count(1)
            expect(rows.first).to_have_attribute('data-quantity', '3')
            toggle = page.locator('.consignment-product-group [data-collapse-toggle]')
            toggle.click()
            expect(toggle).to_have_attribute('aria-expanded', 'false')
            toggle.click()
            expect(toggle).to_have_attribute('aria-expanded', 'true')
            expect(rows.first).to_be_visible()
            page.screenshot(path=str(output/'grouped-desktop.png'), full_page=True)
            page.set_viewport_size({'width': 390, 'height': 844})
            expect(rows.first.get_by_role('button', name='Товар реализован', exact=True)).to_be_visible()
            page.screenshot(path=str(output/'grouped-mobile.png'), full_page=True)
            self.assertEqual(errors, [])
            context.close(); browser.close()
        old.refresh_from_db(); new.refresh_from_db()
        self.assertEqual((old.quantity, new.quantity), (0, 1))
