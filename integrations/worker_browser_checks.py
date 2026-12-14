"""Реальный Chromium и отдельная БД; ОС, внешние API и принтер не запускаются."""
from pathlib import Path
import uuid

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import expect, sync_playwright

from accounts.models import User
from integrations.models import IntegrationCredential
from integrations.worker_models import WorkerController, WorkerService


class WorkerBrowserChecks(StaticLiveServerTestCase):
    def test_staff_layout_and_visual_status_without_audio(self):
        user = User.objects.create_user('worker-browser')
        self.client.force_login(user)
        now = timezone.now()
        IntegrationCredential.objects.create(provider='avito', encrypted_client_id='test',
            encrypted_client_secret='test', last_success_at=now)
        WorkerController.objects.create(mode='managed', heartbeat_at=now)
        incident = uuid.uuid4()
        WorkerService.objects.create(code='avito', expected='required', status='stopped',
            observed_at=now, incident=incident, incident_started_at=now)
        output = Path(settings.BASE_DIR) / 'outputs/worker_monitoring/browser'
        output.mkdir(parents=True, exist_ok=True)
        snapshot = self.client.get(reverse('integrations:worker_status')).json()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            context = browser.new_context(viewport={'width': 1366, 'height': 1000})
            context.route('**/crm/api/exchange-rates/', lambda route: route.fulfill(json={'available': False, 'rates': {}}))
            context.add_cookies([{'name': settings.SESSION_COOKIE_NAME,
                'value': self.client.cookies[settings.SESSION_COOKIE_NAME].value, 'url': self.live_server_url}])
            context.add_init_script('''
                window.__audioCreated = 0;
                window.Audio = class {
                    constructor() {window.__audioCreated++;}
                };
            ''')
            pages = [context.new_page(), context.new_page()]
            errors = []
            for page in pages:
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(self.live_server_url + reverse('integrations:workers'))
                expect(page.locator('[data-worker-row]')).to_have_count(len(snapshot['services']))
                expect(page.locator('[data-worker-alert]')).to_be_visible()
                expect(page.locator('[data-worker-row="avito"] [data-field="status_label"]')).to_have_text('Остановлен')
                expect(page.get_by_role('button', name='Восстановить все')).to_have_count(0)
                expect(page.get_by_role('link', name='API ключи', exact=True)).to_have_count(0)
                expect(page.locator('[data-notification-sound-enable]')).to_have_count(0)
                self.assertEqual(page.evaluate('window.__audioCreated'), 0)
            page = pages[0]
            page.screenshot(path=str(output / 'desktop.png'))
            for tab in pages:
                tab.route('**/crm/integrations/workers/status/', lambda route: route.fulfill(json=snapshot))
            pages[1].reload()
            expect(pages[1].locator('[data-worker-alert] .worker-error-icon')).to_be_visible()
            self.assertEqual(pages[1].evaluate('window.__audioCreated'), 0)

            page.set_viewport_size({'width': 390, 'height': 844})
            expect(page.locator('[data-worker-alert]')).to_be_visible()
            self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), 390)
            page.screenshot(path=str(output / 'mobile.png'))
            page.get_by_role('button', name='Открыть навигацию').click()
            page.keyboard.press('Escape')

            snapshot['alarm'] = False
            snapshot['incidents'] = []
            snapshot['services'][0].update(status='running', status_label='Работает', alarm=False)
            page.get_by_role('button', name='Обновить', exact=True).click()
            expect(page.locator('[data-worker-alert]')).to_be_hidden()
            snapshot.update(reconnecting=True, reconnecting_count=1)
            page.get_by_role('button', name='Обновить', exact=True).click()
            expect(page.locator('[data-worker-alert]')).to_have_attribute('data-state', 'starting')
            expect(page.locator('[data-worker-alert]')).to_have_attribute('aria-label',
                'Восстановление связи с Telegram — автоматическое переподключение')
            expect(page.locator('[data-worker-summary]')).to_contain_text('восстанавливается автоматически')
            snapshot.update(alarm=True, reconnecting=False,
                incidents=[{'id': str(uuid.uuid4()), 'started_at': snapshot['server_time']}])
            page.get_by_role('button', name='Обновить', exact=True).click()
            expect(page.locator('[data-worker-alert]')).to_have_attribute('data-state', 'error')
            expect(page.locator('[data-worker-alert] .worker-error-icon')).to_be_visible()
            page.unroute('**/crm/integrations/workers/status/')
            page.route('**/crm/integrations/workers/status/', lambda route: route.abort())
            page.get_by_role('button', name='Обновить', exact=True).click()
            expect(page.locator('[data-worker-alert]')).to_be_visible()
            expect(page.locator('[data-worker-summary]')).to_contain_text('Нет актуальных данных')
            self.assertEqual(page.evaluate('window.__audioCreated'), 0)
            self.assertEqual(errors, [])
            browser.close()
