"""Синтетические пользователи/Excel; Telegram и рабочие ключи не используются."""
import json
import uuid
from io import BytesIO
from decimal import Decimal
from unittest.mock import patch, Mock
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError, PermissionDenied
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from openpyxl import load_workbook
from catalog.models import CD, Platform
from partners.models import Partner, SalesPlatform
from warehouse.models import Warehouse, CDWarehouseStock
from sales.models import Sale
from sales.services import cancel_sale
from .models import BotConfig, Customer, PriceIssue, OrderIntent, Delivery, Event, Audit, OrderAttention
from . import customer_tools, services, documents
from .handlers import ingest, process_event, deliver_one, menu


class WholesaleTests(TestCase):
    def setUp(self):
        self.actor = get_user_model().objects.create_superuser(username='opt-test')
        self.partner = Partner.objects.create(name='Тестовый опт')
        self.other_partner = Partner.objects.create(name='Другой опт')
        self.warehouse = Warehouse.objects.create(name='Тестовый склад')
        self.config = BotConfig.objects.create(operator=self.actor, warehouse=self.warehouse, enabled=True)
        self.customer = Customer.objects.create(telegram_id=123, first_name='Покупатель', status='pending')
        self.cd = CD.objects.create(name='Тестовая игра', sku='OPT-1', platform=Platform.objects.create(name='PS5'),
                                    cost=100, wholesale_price=150)
        self.stock = CDWarehouseStock.objects.create(cd=self.cd, warehouse=self.warehouse, quantity=5)
        services.authorize(actor=self.actor, customer_id=self.customer.pk, revision=1, action='approve', partner_id=self.partner.pk)
        self.customer.refresh_from_db()

    def issue(self):
        return documents.issue_price(self.customer.pk)

    def set_accepting(self, value):
        self.config.enabled = True
        self.config.save(update_fields=['enabled'])
        self.config.refresh_from_db()
        return services.set_service_state(actor=self.actor, accepting=value, revision=self.config.service_revision)

    def test_service_pause_and_resume_notify_only_authorized_once(self):
        Customer.objects.create(telegram_id=999, status='pending')
        config = self.set_accepting(False)
        self.assertTrue(config.enabled)
        notice = Delivery.objects.get(key__startswith='service:')
        self.assertEqual(notice.customer_id, self.customer.pk)
        self.assertIn('@GameBAT_Store', notice.text)
        self.assertIn('временно', notice.text)
        self.assertTrue(notice.requires_authorization)
        services.set_service_state(actor=self.actor, accepting=False, revision=config.service_revision)
        self.assertEqual(Delivery.objects.filter(key__startswith='service:').count(), 1)
        config = self.set_accepting(True)
        self.assertEqual(Delivery.objects.filter(key__startswith='service:').count(), 2)
        self.assertEqual(Audit.objects.filter(kind__in=['service_paused', 'service_resumed']).count(), 2)
        with self.assertRaises(ValidationError):
            services.set_service_state(actor=self.actor, accepting=False, revision=1)

    def test_paused_messages_callbacks_and_files_do_not_process_orders(self):
        self.set_accepting(False)
        client = Mock()
        for index, payload in enumerate([{'text': 'Скачать оптовый прайс'},
                {'callback': 'w:old:1:confirm'}, {'document': {'file_id': 'no-download'}}], 1):
            event = Event.objects.create(update_id=index, customer=self.customer, payload=payload)
            process_event(event, client)
            event.refresh_from_db()
            self.assertEqual(event.state, 'done')
            self.assertIn('@GameBAT_Store', Delivery.objects.get(key=f'event:{event.pk}').text)
        client.download.assert_not_called()
        self.assertFalse(PriceIssue.objects.exists())
        self.assertFalse(OrderIntent.objects.exists())
        self.assertFalse(Sale.objects.exists())
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, 5)

    def test_paused_service_blocks_direct_business_entries_and_holds_price_delivery(self):
        from .handlers import claim_delivery
        issue = self.issue()
        content = self.order_file(issue)
        self.cd.wholesale_price = 200
        self.cd.save(update_fields=['wholesale_price'])
        intent = self.submit(content)
        document = services.enqueue(self.customer, 'held-price', issue=issue, document=bytes(issue.content))
        self.set_accepting(False)
        with self.assertRaises(ValidationError):
            self.issue()
        with self.assertRaises(ValidationError):
            self.submit(content, 55)
        with self.assertRaises(ValidationError):
            services.confirm(customer_id=self.customer.pk, intent_id=intent.pk, revision=intent.revision)
        for _ in range(Delivery.objects.count()):
            row = claim_delivery()
            if row:
                self.assertNotEqual(row.pk, document.pk)
        document.refresh_from_db()
        self.assertEqual(document.state, 'pending')
        self.assertFalse(Sale.objects.exists())

    def test_request_received_during_pause_is_not_replayed_after_resume(self):
        self.set_accepting(False)
        ingest({'update_id': 77, 'message': {'message_id': 1, 'chat': {'id': 123, 'type': 'private'},
                'from': {'id': 123}, 'text': 'Скачать оптовый прайс'}})
        event = Event.objects.get(update_id=77)
        self.assertTrue(event.payload['paused'])
        self.set_accepting(True)
        process_event(event, Mock())
        self.assertFalse(PriceIssue.objects.exists())
        self.assertIn('Повторите', Delivery.objects.get(key=f'event:{event.pk}').text)

    def test_pause_switch_web_permission_csrf_and_staff_menu(self):
        from django.test import Client
        from telegram_bots.models import StaffBot, StaffBotAccess
        from telegram_bots.menu import WHOLESALE_CONTROL, main_menu
        from .staff import handle
        self.config.enabled = True
        self.config.save(update_fields=['enabled'])
        self.client.force_login(self.actor)
        self.assertContains(self.client.get(reverse('price:index')), 'role="switch"')
        url = reverse('wholesale_bot:service_state')
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.actor)
        self.assertEqual(csrf.post(url, {'accepting': 'off', 'revision': 1}).status_code, 403)
        bot = StaffBot.objects.create(enabled=True)
        access = StaffBotAccess.objects.create(bot=bot, user=self.actor, allowed=True, telegram_user_id=555)
        self.assertIn(WHOLESALE_CONTROL.title, str(main_menu(self.actor)))
        reply = handle(access, {'text': WHOLESALE_CONTROL.title}, {})
        self.assertIn('принимает', reply['text'])
        handle(access, {}, {'data': 'optservice:1:pause'})
        self.config.refresh_from_db()
        self.assertFalse(self.config.accepting_orders)
        denied = get_user_model().objects.create_user(username='no-opt-control')
        self.client.force_login(denied)
        self.assertEqual(self.client.post(url, {'accepting': 'on', 'revision': 2}).status_code, 403)
        with self.assertRaises(PermissionDenied):
            services.set_service_state(actor=denied, accepting=True, revision=2)

    def order_file(self, issue, quantity=2, change=None):
        wb = load_workbook(BytesIO(bytes(issue.content)))
        row = issue.manifest['products'][0]['row']
        wb['Прайс'].cell(row, 4, quantity)
        if change:
            change(wb, row)
        stream = BytesIO()
        wb.save(stream)
        wb.close()
        return stream.getvalue()

    def submit(self, content, number=1):
        return services.receive_order(customer_id=self.customer.pk, message_id=number, content=content)

    def test_regular_sale_and_invoice_use_existing_services(self):
        from cash.models import CashTransaction
        before = CashTransaction.objects.count()
        issue = self.issue()
        intent = self.submit(self.order_file(issue))
        self.assertEqual(intent.state, 'created')
        sale = intent.sale
        self.assertEqual(sale.partner_id, self.partner.pk)
        self.assertEqual(sale.sale_type, Sale.SaleType.WHOLESALE)
        self.assertEqual(sale.payment_method, Sale.PaymentMethod.CASH_POSTPAY)
        self.assertEqual(sale.order_status, Sale.OrderStatus.CREATED)
        self.assertEqual(sale.payment_status, Sale.PaymentStatus.UNPAID)
        self.assertTrue(OrderAttention.objects.filter(sale=sale, acknowledged_at__isnull=True).exists())
        self.assertFalse(sale.is_completed)
        self.assertEqual(sale.total_amount, Decimal('300'))
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, 3)
        self.assertEqual(CashTransaction.objects.count(), before)
        from sales.invoice_excel import sale_invoice_document
        def cells(document):
            wb = load_workbook(BytesIO(document))
            result = list(wb.active.values)
            wb.close()
            return result
        filename, content = documents.invoice(intent)
        other_filename, other_content = sale_invoice_document(sale)
        self.assertEqual(filename, other_filename)
        self.assertEqual(cells(content), cells(other_content))
        self.client.force_login(self.actor)
        response = self.client.get(reverse('sales:invoice', args=[sale.pk]))
        self.assertEqual(cells(response.content), cells(content))

    def test_price_changes_require_a_new_file_without_creating_a_sale(self):
        issue = self.issue()
        for number, price in enumerate((170, None, 140), 1):
            self.cd.wholesale_price = price
            self.cd.save(update_fields=['wholesale_price'])
            intent = self.submit(self.order_file(issue), number)
            self.assertEqual(intent.state, 'invalid')
            self.assertEqual(intent.error, documents.STALE_PRICE)
            self.assertEqual(Delivery.objects.get(key=f'intent:{intent.pk}:{intent.revision}').markup, {})
            self.assertFalse(Sale.objects.exists())
        intent = self.submit(self.order_file(self.issue()), 4)
        self.assertEqual(intent.sale.total_amount, 280)
        self.assertEqual(Sale.objects.count(), 1)

    def test_shortage_never_creates_partial_sale(self):
        issue = self.issue()
        intent = self.submit(self.order_file(issue, quantity=6))
        self.assertEqual(intent.state, 'shortage')
        self.assertEqual(intent.error, documents.STALE_PRICE)
        self.assertFalse(Sale.objects.exists())
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, 5)

    def test_multiple_shortages_require_a_fresh_price_without_partial_reservation(self):
        extra = CD.objects.create(name='Вторая игра', sku='OPT-2', platform=self.cd.platform,
                                  cost=100, wholesale_price=200)
        CDWarehouseStock.objects.create(cd=extra, warehouse=self.warehouse, quantity=1)
        issue = self.issue()
        wb = load_workbook(BytesIO(bytes(issue.content)))
        for product in issue.manifest['products']:
            wb['Прайс'].cell(product['row'], 4, 10)
        stream = BytesIO()
        wb.save(stream)
        wb.close()
        intent = self.submit(stream.getvalue())
        self.assertEqual(intent.state, 'shortage')
        self.assertEqual(intent.error, documents.STALE_PRICE)
        self.assertFalse(Sale.objects.exists())

    def test_customer_uses_own_consignment_report_to_create_one_unfinished_sale(self):
        from consignment.services import transfer_to_consignment

        self.assertNotIn(customer_tools.REPORT, str(menu(self.customer)))
        platform = SalesPlatform.objects.create(name='Площадка опта')
        self.partner.platform = platform
        self.partner.save(update_fields=['platform'])
        self.customer.refresh_from_db()
        self.assertIn(customer_tools.REPORT, str(menu(self.customer)))
        lot = transfer_to_consignment(actor=self.actor, warehouse_id=self.warehouse.pk,
            platform_id=platform.pk, product_type='cd', product_id=self.cd.pk,
            quantity=2, receivable_per_unit=210)
        event = Event.objects.create(update_id=20, customer=self.customer,
            payload={'text': customer_tools.REPORT, 'service_revision': 1})
        process_event(event, Mock())
        delivery = Delivery.objects.get(key=f'consignment-file:{event.pk}:{platform.pk}')
        wb = load_workbook(BytesIO(bytes(delivery.document)))
        sheet = wb['Реализация']
        row = next(row for row in range(5, sheet.max_row) if sheet.cell(row, 6).value)
        sheet.cell(row, 4, 1)
        stream = BytesIO()
        wb.save(stream)
        wb.close()
        content = stream.getvalue()
        other_account = Customer.objects.create(telegram_id=222, status='authorized', partner=self.partner)
        with self.assertRaisesMessage(ValidationError, 'не относится к вашему аккаунту'):
            customer_tools.receive_report(customer_id=other_account.pk, event_id=21, content=content)
        client = Mock()
        client.download.return_value = content
        for update_id in (22, 23):
            event = Event.objects.create(update_id=update_id, customer=self.customer,
                payload={'message_id': update_id, 'service_revision': 1,
                         'document': {'file_name': 'report.xlsx', 'file_size': len(content), 'file_id': 'synthetic'}})
            process_event(event, client)
        sale = Sale.objects.get()
        self.assertEqual(sale.partner, self.partner)
        self.assertEqual(sale.consignment_platform, platform)
        self.assertEqual(sale.payment_status, Sale.PaymentStatus.UNPAID)
        self.assertEqual(sale.payment_method, Sale.PaymentMethod.CASH_POSTPAY)
        self.assertEqual(sale.order_status, Sale.OrderStatus.DELIVERED)
        self.assertFalse(sale.is_completed)
        self.assertEqual(OrderAttention.objects.filter(sale=sale).count(), 1)
        self.assertEqual(sale.total_amount, Decimal('210'))
        self.assertEqual(sale.consignment_items.count(), 1)
        lot.refresh_from_db()
        self.stock.refresh_from_db()
        self.assertEqual(lot.quantity, 1)
        self.assertEqual(self.stock.quantity, 3)

    def test_open_purchases_show_own_crm_numbers_and_live_statuses(self):
        common = dict(
            sale_type=Sale.SaleType.WHOLESALE, price_type=Sale.PriceType.WHOLESALE,
            payment_method=Sale.PaymentMethod.CASH_POSTPAY, warehouse=self.warehouse,
        )
        Sale.objects.create(visible_id='OWN-OPEN-1', partner=self.partner,
                            order_status=Sale.OrderStatus.ASSEMBLED, **common)
        Sale.objects.create(visible_id='OWN-COMPLETE-1', partner=self.partner,
                            order_status=Sale.OrderStatus.DELIVERED, payment_status=Sale.PaymentStatus.PAID, **common)
        Sale.objects.create(visible_id='OTHER-OPEN-1', partner=self.other_partner, **common)
        event = Event.objects.create(update_id=24, customer=self.customer,
            payload={'text': customer_tools.PURCHASES, 'service_revision': 1})
        process_event(event, Mock())
        reply = Delivery.objects.get(key=f'open-purchases:{event.pk}')
        self.assertTrue(reply.requires_authorization)
        self.assertIn('OWN-OPEN-1', reply.text)
        self.assertIn('Собран', reply.text)
        self.assertIn('Не оплачен', reply.text)
        self.assertNotIn('OWN-COMPLETE-1', reply.text)
        self.assertNotIn('OTHER-OPEN-1', reply.text)

    def test_my_balance_shows_only_current_linked_accounts(self):
        from digital_sales.models import BalanceMovement, Buyer

        self.assertIn(customer_tools.BALANCE, str(menu(self.customer)))
        self.assertNotIn(customer_tools.BALANCE, str(menu(Customer(status=Customer.Status.PENDING))))
        buyer = Buyer.objects.create(name='Общий цифровой счёт')
        other_buyer = Buyer.objects.create(name='Чужой цифровой счёт')
        BalanceMovement.objects.create(buyer=buyer, kind='opening', delta=Decimal('120.25'))
        BalanceMovement.objects.create(buyer=other_buyer, kind='opening', delta=Decimal('999.99'))
        self.other_partner.digital_buyer = other_buyer
        self.other_partner.save(update_fields=['digital_buyer'])
        creditor = self.partner.creditor
        Delivery.objects.all().delete()
        event = Event.objects.create(update_id=47, customer=self.customer, payload={'text': customer_tools.BALANCE})
        process_event(event, Mock())
        queued = Delivery.objects.get(key=f'customer-balance:{event.pk}')
        self.assertTrue(queued.requires_authorization)
        self.assertEqual(queued.text, '')
        self.partner.digital_buyer = buyer
        self.partner.save(update_fields=['digital_buyer'])
        creditor.current_debt = Decimal('-45.50')
        creditor.prepayment_balance = Decimal('75.00')
        creditor.save(update_fields=['current_debt', 'prepayment_balance'])
        client = Mock()
        deliver_one(client)
        chat_id, text = client.message.call_args.args
        self.assertEqual(chat_id, self.customer.telegram_id)
        self.assertIn('Ваш баланс: -45.50 ₽ (GameBAT должен вам)', text)
        self.assertIn('Баланс предоплат: 75.00 ₽', text)
        self.assertIn('Баланс для цифровых покупок: 120.25 ₽', text)
        self.assertNotIn('999.99', text)

        event = Event.objects.create(update_id=48, customer=self.customer, payload={'text': customer_tools.BALANCE})
        process_event(event, Mock())
        self.partner.digital_buyer = None
        self.partner.save(update_fields=['digital_buyer'])
        deliver_one(client)
        self.assertNotIn('Баланс для цифровых покупок', client.message.call_args.args[1])

    def test_queued_balance_is_never_delivered_after_revocation(self):
        Delivery.objects.all().delete()
        event = Event.objects.create(update_id=49, customer=self.customer, payload={'text': customer_tools.BALANCE})
        process_event(event, Mock())
        delivery = Delivery.objects.get(key=f'customer-balance:{event.pk}')
        services.authorize(actor=self.actor, customer_id=self.customer.pk, revision=self.customer.revision,
                           action='revoke')
        client = Mock()
        deliver_one(client)
        client.message.assert_not_called()
        delivery.refresh_from_db()
        self.assertEqual(delivery.state, 'cancelled')

    def test_staff_acknowledgement_is_separate_from_delivery_and_payment(self):
        from django.contrib.auth.models import Permission
        from django.test import Client

        sale = self.submit(self.order_file(self.issue())).sale
        attention = OrderAttention.objects.get(sale=sale)
        feed_url = reverse('wholesale_bot:notification_status')
        ack_url = reverse('wholesale_bot:acknowledge', args=[attention.pk])
        viewer = get_user_model().objects.create_user(username='opt-viewer')
        self.client.force_login(viewer)
        self.assertEqual(self.client.get(feed_url).status_code, 403)
        viewer.user_permissions.add(Permission.objects.get(content_type__app_label='sales', codename='view_sales'))
        self.assertEqual(self.client.get(feed_url).json()['orders'][0]['ack_url'], '')
        self.assertEqual(self.client.post(ack_url).status_code, 403)

        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.actor)
        self.assertEqual(csrf.post(ack_url).status_code, 403)
        self.client.force_login(self.actor)
        self.assertContains(self.client.get(reverse('wholesale_bot:pending_orders')), 'data-wholesale-counter')
        snapshot = self.client.get(feed_url).json()
        self.assertEqual((snapshot['count'], snapshot['repeat_seconds']), (1, 300))
        self.assertEqual(snapshot['orders'][0]['order_id'], sale.visible_id)
        self.assertEqual(self.client.post(ack_url).json()['count'], 0)
        attention.refresh_from_db()
        self.assertEqual(attention.acknowledged_by, self.actor)
        saved_time = attention.acknowledged_at
        self.client.post(ack_url)
        attention.refresh_from_db()
        self.assertEqual(attention.acknowledged_at, saved_time)
        sale.refresh_from_db()
        self.assertEqual(sale.order_status, Sale.OrderStatus.CREATED)
        self.assertEqual(sale.payment_status, Sale.PaymentStatus.UNPAID)

    def test_authorization_request_alert_is_visible_only_to_customer_managers(self):
        from django.contrib.auth.models import Permission

        applicant = Customer.objects.create(telegram_id=555, first_name='Новый покупатель')
        event = Event.objects.create(update_id=25, customer=applicant, payload={'text': 'Авторизоваться'})
        process_event(event, Mock())
        manager = get_user_model().objects.create_user(username='opt-customer-manager')
        manager.user_permissions.add(Permission.objects.get(
            content_type__app_label='wholesale_bot', codename='manage_wholesale_customers'))
        self.client.force_login(manager)
        feed_url = reverse('wholesale_bot:notification_status')
        snapshot = self.client.get(feed_url).json()
        self.assertEqual(snapshot['count'], 1)
        notice = snapshot['orders'][0]
        self.assertIn('Новый покупатель', notice['label'])
        self.assertEqual(notice['detail_label'], 'Открыть заявку')
        self.assertContains(self.client.get(reverse('wholesale_bot:pending_orders')), 'data-wholesale-counter')
        self.assertEqual(self.client.get(notice['detail_url']).status_code, 200)

        viewer = get_user_model().objects.create_user(username='opt-sales-only-viewer')
        viewer.user_permissions.add(Permission.objects.get(content_type__app_label='sales', codename='view_sales'))
        self.client.force_login(viewer)
        self.assertEqual(self.client.get(feed_url).json()['count'], 0)
        applicant.refresh_from_db()
        services.authorize(actor=self.actor, customer_id=applicant.pk, revision=applicant.revision, action='reject')
        self.client.force_login(manager)
        self.assertEqual(self.client.get(feed_url).json()['count'], 0)

    def test_old_confirmation_button_requests_fresh_price(self):
        issue = self.issue()
        self.cd.wholesale_price = 170
        self.cd.save(update_fields=['wholesale_price'])
        intent = self.submit(self.order_file(issue))
        OrderIntent.objects.filter(pk=intent.pk).update(state=OrderIntent.State.PRICES)
        self.cd.wholesale_price = 150
        self.cd.save(update_fields=['wholesale_price'])
        intent = services.confirm(customer_id=self.customer.pk, intent_id=intent.pk, revision=intent.revision)
        self.assertEqual(intent.state, 'invalid')
        self.assertEqual(intent.error, documents.STALE_PRICE)
        self.assertFalse(Sale.objects.exists())

    def test_invalid_quantities_and_modified_prices_or_identifiers(self):
        issue = self.issue()
        for number, quantity in enumerate([-1, 1.5, '=1+1', '2', 1000001, 0], 1):
            self.assertEqual(self.submit(self.order_file(issue, quantity), number).state, 'invalid')
        modified_price = self.order_file(issue, change=lambda w, r: w['Прайс'].cell(r, 2, 1))
        self.assertEqual(self.submit(modified_price, 20).error, documents.STALE_PRICE)
        modified_identifier = self.order_file(issue, change=lambda w, r: w['_resource_meta'].cell(1, 2, 'fake'))
        self.assertEqual(self.submit(modified_identifier, 21).error, documents.INVALID)
        self.assertFalse(Sale.objects.exists())

    def test_other_owner_rebinding_revocation_and_archived_partner(self):
        issue = self.issue()
        other = Customer.objects.create(telegram_id=124, status='authorized', partner=self.partner)
        intent = services.receive_order(customer_id=other.pk, message_id=1, content=self.order_file(issue))
        self.assertEqual(intent.state, 'invalid')
        services.authorize(actor=self.actor, customer_id=self.customer.pk, revision=self.customer.revision,
                           action='approve', partner_id=self.other_partner.pk)
        self.assertEqual(self.submit(self.order_file(issue), 2).state, 'invalid')
        self.customer.refresh_from_db()
        services.authorize(actor=self.actor, customer_id=self.customer.pk, revision=self.customer.revision, action='revoke')
        with self.assertRaises(ValidationError):
            self.issue()

    def test_repeated_file_requires_explicit_new_intent_and_cancellation_returns_stock(self):
        issue = self.issue()
        content = self.order_file(issue, 1)
        first = self.submit(content)
        self.assertEqual(self.submit(content).pk, first.pk)
        second = self.submit(content, 2)
        self.assertEqual(second.state, 'duplicate')
        self.assertEqual(Sale.objects.count(), 1)
        second = services.confirm(customer_id=self.customer.pk, intent_id=second.pk, revision=second.revision, repeat=True)
        self.assertEqual(Sale.objects.count(), 2)
        self.assertNotEqual(first.sale_id, second.sale_id)
        cancel_sale(actor=self.actor, sale_id=first.sale_id, comment='Тестовая отмена')
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, 4)

    def test_no_staff_permissions_no_authorization(self):
        user = get_user_model().objects.create_user(username='forbidden')
        with self.assertRaises(PermissionDenied):
            services.authorize(actor=user, customer_id=self.customer.pk, revision=self.customer.revision, action='revoke')
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse('wholesale_bot:dashboard')).status_code, 403)

    def test_pending_user_cannot_get_price_or_order(self):
        customer = Customer.objects.create(telegram_id=999)
        with self.assertRaises(ValidationError):
            documents.issue_price(customer.pk)
        with self.assertRaises(ValidationError):
            services.receive_order(customer_id=customer.pk, message_id=1, content=b'bad')

    def test_broken_zip_is_safe_and_operator_rights_are_fresh(self):
        self.assertEqual(self.submit(b'not an xlsx').state, 'invalid')
        self.actor.is_active = False
        self.actor.save(update_fields=['is_active'])
        with self.assertRaises(ValidationError):
            self.issue()

    def test_long_change_report_is_delivered_in_full_with_one_confirmation_keyboard(self):
        text = ('Товар со старой и новой ценой ' + 'x' * 100 + '\n') * 100
        markup = {'inline_keyboard': [[{'text': 'Подтвердить', 'callback_data': 'synthetic'}]]}
        services.enqueue(self.customer, 'long-report', text=text, markup=markup)
        rows = list(Delivery.objects.filter(key__startswith='long-report').order_by('pk'))
        self.assertGreater(len(rows), 1)
        self.assertEqual(''.join(row.text for row in rows), text)
        self.assertTrue(all(len(row.text) <= 3800 for row in rows))
        self.assertEqual(sum(bool(row.markup) for row in rows), 1)
        self.assertEqual(rows[-1].markup, markup)

    def test_start_authorization_request_is_single_and_username_change_preserves_link(self):
        def update(number, identity=987, text='Авторизоваться', username='before'):
            return {'update_id': number, 'message': {'message_id': number,
                'chat': {'id': identity, 'type': 'private'},
                'from': {'id': identity, 'username': username, 'first_name': 'Test'}, 'text': text}}
        ingest(update(1, text='/start'))
        client = Mock()
        process_event(Event.objects.get(update_id=1), client)
        pending = Customer.objects.get(telegram_id=987)
        self.assertEqual(pending.status, 'new')
        for number in [2, 2, 3]:
            ingest(update(number))
        for event in Event.objects.filter(state='pending'):
            process_event(event, client)
        self.assertEqual(Customer.objects.filter(telegram_id=987).count(), 1)
        self.assertEqual(Audit.objects.filter(customer=pending, kind='access_requested').count(), 1)
        services.authorize(actor=self.actor, customer_id=pending.pk, revision=pending.revision,
                           action='approve', partner_id=self.partner.pk)
        ingest(update(4, username='after'))
        pending.refresh_from_db()
        self.assertEqual(pending.partner_id, self.partner.pk)
        self.assertEqual(pending.username, 'after')
        self.config.refresh_from_db()
        self.assertEqual(self.config.next_update_id, 5)

    def test_groups_and_foreign_callback_owner_are_rejected(self):
        ingest({'update_id': 1, 'message': {'message_id': 1, 'chat': {'id': -1, 'type': 'group'},
                'from': {'id': 123}, 'text': '/start'}})
        self.assertFalse(Event.objects.exists())
        issue = self.issue()
        self.cd.wholesale_price = 200
        self.cd.save(update_fields=['wholesale_price'])
        intent = self.submit(self.order_file(issue))
        other = Customer.objects.create(telegram_id=444, status='authorized', partner=self.partner)
        with self.assertRaises(ValidationError):
            services.confirm(customer_id=other.pk, intent_id=intent.pk, revision=intent.revision)
        self.assertFalse(Sale.objects.exists())

    def test_revocation_blocks_pending_confirmation_and_document_delivery(self):
        issue = self.issue()
        self.cd.wholesale_price = 200
        self.cd.save(update_fields=['wholesale_price'])
        intent = self.submit(self.order_file(issue))
        services.authorize(actor=self.actor, customer_id=self.customer.pk, revision=self.customer.revision, action='revoke')
        with self.assertRaises(ValidationError):
            services.confirm(customer_id=self.customer.pk, intent_id=intent.pk, revision=intent.revision)
        client = Mock()
        for _ in range(Delivery.objects.count()):
            deliver_one(client)
        # Только уведомление об отзыве; никаких частных прайсов/расчётов старой ревизии.
        client.call.assert_not_called()
        self.assertFalse(Sale.objects.exists())

    def test_delivery_failure_keeps_sale_and_retry_does_not_reserve_again(self):
        from telegram_bots.client import TelegramError
        issue = self.issue()
        intent = self.submit(self.order_file(issue))
        Delivery.objects.exclude(sale=intent.sale).delete()
        client = Mock()
        client.call.side_effect = [{'message_id': 90}, TelegramError('network', uncertain=True)]
        deliver_one(client)
        delivery = Delivery.objects.get()
        self.assertEqual(delivery.state, 'uncertain')
        self.assertTrue(delivery.document)
        self.assertTrue(delivery.pickup_label)
        self.assertEqual(delivery.pickup_message_id, 90)
        self.assertEqual([call.args[0] for call in client.call.call_args_list], ['sendPhoto', 'sendDocument'])
        client.call.reset_mock()
        deliver_one(client)
        client.call.assert_not_called()
        self.client.force_login(self.actor)
        self.client.post(reverse('wholesale_bot:retry', args=['delivery', delivery.pk]))
        client.call.side_effect = None
        deliver_one(client)
        client.call.assert_called_once()
        self.assertEqual(client.call.call_args.args[0], 'sendDocument')
        self.assertEqual(Sale.objects.count(), 1)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, 3)

    def test_staff_sales_send_visible_pickup_photo_and_invoice_as_a_reply(self):
        from sales.services import create_sale

        Customer.objects.create(telegram_id=222, status=Customer.Status.AUTHORIZED, partner=self.other_partner)
        Delivery.objects.all().delete()
        for payment_method in (Sale.PaymentMethod.CASH_POSTPAY, Sale.PaymentMethod.CASH):
            sale = create_sale(
                actor=self.actor, warehouse_id=self.warehouse.pk, partner_id=self.partner.pk,
                sale_type=Sale.SaleType.WHOLESALE, price_type=Sale.PriceType.WHOLESALE,
                payment_method=payment_method,
                lines=[{'product_type': 'cd', 'product_id': self.cd.pk, 'quantity': 1}],
            )
            self.assertEqual(sale.is_completed, payment_method == Sale.PaymentMethod.CASH)
            self.assertEqual(Delivery.objects.filter(sale=sale).count(), 1)
            sale.save(update_fields=['visible_id'])
            self.assertEqual(Delivery.objects.filter(sale=sale).count(), 1)
            client = Mock()
            client.call.side_effect = [{'message_id': 71}, {'message_id': 72}]
            deliver_one(client)
            photo, invoice = client.call.call_args_list
            self.assertEqual((photo.args[0], invoice.args[0]), ('sendPhoto', 'sendDocument'))
            for call in (photo, invoice):
                self.assertEqual(call.args[1]['chat_id'], self.customer.telegram_id)
            self.assertIn('Для самовывоза покажите этот код.', photo.args[1]['caption'])
            self.assertEqual(json.loads(invoice.args[1]['reply_parameters']), {'message_id': 71})
            book = load_workbook(BytesIO(invoice.kwargs['files']['document'][1]))
            self.assertIn(sale.visible_id, book.active['A1'].value)
            self.assertEqual(book.active['C5'].value, self.cd.name)
            book.close()
            self.assertTrue(photo.kwargs['files']['photo'][1].startswith(b'\x89PNG\r\n\x1a\n'))

    def test_pending_sale_files_are_cancelled_after_access_revocation(self):
        intent = self.submit(self.order_file(self.issue()))
        delivery = Delivery.objects.get(sale=intent.sale)
        services.authorize(actor=self.actor, customer_id=self.customer.pk, revision=self.customer.revision,
                           action='revoke')
        Delivery.objects.exclude(pk=delivery.pk).delete()
        client = Mock()
        deliver_one(client)
        client.call.assert_not_called()
        delivery.refresh_from_db()
        self.assertEqual(delivery.state, 'cancelled')

    def test_cancel_quote_and_expired_file_or_quote_do_not_create_sale(self):
        from datetime import timedelta
        from django.utils import timezone
        issue = self.issue()
        self.cd.wholesale_price = 200
        self.cd.save(update_fields=['wholesale_price'])
        intent = self.submit(self.order_file(issue))
        OrderIntent.objects.filter(pk=intent.pk).update(state=OrderIntent.State.PRICES)
        services.confirm(customer_id=self.customer.pk, intent_id=intent.pk, revision=intent.revision, cancel=True)
        self.assertFalse(Sale.objects.exists())
        issue.expires_at = timezone.now() - timedelta(seconds=1)
        issue.save(update_fields=['expires_at'])
        self.assertEqual(self.submit(self.order_file(issue), 2).state, 'invalid')

    def test_zip_and_sparse_cell_limits(self):
        from zipfile import ZipFile, ZIP_DEFLATED
        for name, payload in [('xl/a.xml', b'<!DOCTYPE foo><foo/>'), ('xl/vbaProject.bin', b'bad'),
                              ('xl/worksheets/sheet1.xml', b'<c r="A99999999"/>')]:
            stream = BytesIO()
            with ZipFile(stream, 'w', ZIP_DEFLATED) as archive:
                archive.writestr(name, payload)
            with self.subTest(name=name), self.assertRaises(ValidationError):
                documents.open_safe(stream.getvalue())

    def test_dashboard_and_configuration_are_read_only_and_csrf_protected(self):
        self.client.force_login(self.actor)
        with patch('wholesale_bot.client.WholesaleClient.call', side_effect=AssertionError('No network')):
            self.assertEqual(self.client.get(reverse('wholesale_bot:dashboard')).status_code, 200)
            self.assertEqual(self.client.get(reverse('wholesale_bot:configuration')).status_code, 200)
        from django.test import Client
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.actor)
        self.assertEqual(client.post(reverse('wholesale_bot:customer_action', args=[self.customer.pk]),
                                     {'action': 'revoke', 'revision': self.customer.revision}).status_code, 403)

    def test_worker_restart_processes_persisted_event_without_duplicate_sale(self):
        from threading import Event as Stop
        from .worker import run_polling
        # TestCase держит фикстуру в транзакции. Штатный цикл очистки соединений
        # проверяется отдельным процессом/TransactionTestCase, а не закрытием этой фикстуры.
        self.enterContext(patch('wholesale_bot.worker.close_old_connections'))
        self.enterContext(patch('wholesale_bot.worker.connections.close_all'))
        issue = self.issue()
        content = self.order_file(issue)
        update = {'update_id': 777, 'message': {'message_id': 99, 'chat': {'type': 'private', 'id': 123},
            'from': {'id': 123}, 'document': {'file_id': 'synthetic-file', 'file_name': 'order.xlsx', 'file_size': len(content)}}}
        client = Mock()
        replies = [[update], [], []]
        def call(method, *args, **kwargs):
            if method == 'getMe':
                return {'username': self.config.username}
            if method == 'getWebhookInfo':
                return {'url': ''}
            if method == 'getUpdates':
                return replies.pop(0)
            return {'message_id': 123}
        client.call.side_effect = call
        client.download.return_value = content
        with patch('wholesale_bot.worker.expected_status', return_value='required'),\
                patch('wholesale_bot.worker.read_token', return_value='not-a-real-token'):
            run_polling(Stop(), client_factory=lambda _: client, once=True)
            self.assertEqual(Event.objects.get().state, 'pending')
            self.assertFalse(Sale.objects.exists())
            run_polling(Stop(), client_factory=lambda _: client, once=True)
            self.assertEqual(Sale.objects.count(), 1)
            self.assertEqual(Event.objects.get().state, 'done')
            run_polling(Stop(), client_factory=lambda _: client, once=True)
            self.assertEqual(Sale.objects.count(), 1)
        self.config.refresh_from_db()
        self.assertEqual(self.config.next_update_id, 778)


class ConcurrentOrdersTests(TransactionTestCase):
    def setUp(self):
        self.actor = get_user_model().objects.create_superuser(username='parallel-opt')
        self.partner = Partner.objects.create(name='Parallel Partner')
        self.warehouse = Warehouse.objects.create(name='Parallel Warehouse')
        BotConfig.objects.create(operator=self.actor, warehouse=self.warehouse)
        self.cd = CD.objects.create(name='Last Game', sku='OPT-LAST', wholesale_price=150, cost=100,
                                    platform=Platform.objects.create(name='PS5'))
        self.stock = CDWarehouseStock.objects.create(cd=self.cd, warehouse=self.warehouse, quantity=1)
        self.customers = [Customer.objects.create(telegram_id=identity, status='authorized', partner=self.partner)
                          for identity in [123, 124]]
        self.contents = []
        for customer in self.customers:
            issue = documents.issue_price(customer.pk)
            wb = load_workbook(BytesIO(bytes(issue.content)))
            wb['Прайс'].cell(issue.manifest['products'][0]['row'], 4, 1)
            stream = BytesIO()
            wb.save(stream)
            wb.close()
            self.contents.append(stream.getvalue())

    def race(self, operation):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from django.db import connections
        barrier = Barrier(2)
        def run(index):
            try:
                barrier.wait(timeout=10)
                return operation(index)
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(run, [0, 1]))

    def test_last_item_is_used_by_only_one_sale(self):
        result = self.race(lambda index: services.receive_order(customer_id=self.customers[index].pk,
            message_id=1, content=self.contents[index]).state)
        self.assertCountEqual(result, ['created', 'shortage'])
        self.assertEqual(Sale.objects.count(), 1)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, 0)

    def test_repeated_same_document_message_creates_one_sale(self):
        result = self.race(lambda _: services.receive_order(customer_id=self.customers[0].pk,
            message_id=1, content=self.contents[0]).pk)
        self.assertEqual(result[0], result[1])
        self.assertEqual(Sale.objects.count(), 1)
