import threading
import uuid
from unittest.mock import Mock, patch
from cryptography.fernet import Fernet
from django.test import TestCase, SimpleTestCase, override_settings
from .models import DigitalBot, Supplier, DigitalOrder, SupplierMessage
from .worker import run_polling, SupplierClient
from .crypto import decrypt
from .test_parser import checklist


class CopyableOrderNumberTests(SimpleTestCase):
    def outbound(self, method, data, *, files=None):
        from telegram_bots.client import TelegramClient
        with patch.object(TelegramClient, 'call', return_value={'message_id': 1}) as transport:
            SupplierClient.__new__(SupplierClient).call(method, data, files=files)
        return transport.call_args.args[1]

    def test_numbers_are_code_in_customer_messages_and_staff_edits(self):
        for method in ('sendMessage', 'editMessageText'):
            with self.subTest(method=method):
                text='✅ Заказ №D-000003 принят. Следующий: D-000004.'
                payload=self.outbound(method, {'text':text, 'chat_id':123})
                self.assertEqual(payload['parse_mode'], 'HTML')
                self.assertIn('№<code>D-000003</code>', payload['text'])
                self.assertIn('<code>D-000004</code>.', payload['text'])

    def test_account_data_and_customer_text_remain_literal_and_buttons_unchanged(self):
        from html import unescape
        text='Заказ D-000003\nПароль: test<&>\"\'\n<b>текст покупателя</b>'
        buttons={'inline_keyboard':[[{'text':'D3', 'callback_data':'dr:3:1:open'}]]}
        original={'text':text,'chat_id':123,'reply_markup':buttons,'reply_parameters':{'message_id':8}}
        payload=self.outbound('sendMessage',original)
        visible=unescape(payload['text'].replace('<code>','').replace('</code>',''))
        self.assertEqual(visible,text)
        self.assertNotIn('<b>',payload['text'])
        self.assertEqual(payload['reply_markup'],buttons)
        self.assertEqual(payload['reply_parameters'],{'message_id':8})
        self.assertEqual(original['text'],text)
        self.assertNotIn('parse_mode',original)

    def test_captions_are_formatted_for_photo_document_and_edit(self):
        for method in ('sendPhoto','sendDocument','editMessageCaption'):
            with self.subTest(method=method):
                payload=self.outbound(method,{'caption':'Заказ D-000003'},files={'photo':('test.png',b'fake')})
                self.assertEqual(payload['caption'],'Заказ <code>D-000003</code>')
                self.assertEqual(payload['parse_mode'],'HTML')

    def test_existing_instruction_html_and_other_entity_formats_are_preserved(self):
        from digital_prices.instructions import instruction_text
        for payload in ({'text':instruction_text(),'parse_mode':'HTML'},
                        {'text':'D-000003','entities':[{'type':'code','offset':0,'length':8}]}):
            with self.subTest(payload=payload):
                self.assertEqual(self.outbound('sendMessage',payload),payload)

    def test_staff_header_has_copyable_number_and_preserves_original_link(self):
        from types import SimpleNamespace
        from .request_service import header
        request=SimpleNamespace(number='D-000003',buyer_name='Synthetic <buyer>',sender_username='test_staff',
            sender_id=123,sender_name='Test & Staff',original_chat_username='',original_chat_id=-1001234567890,
            original_message_id=77)
        payload=header(request)
        self.assertIn('<code>D-000003</code>',payload['text'])
        self.assertIn('https://t.me/c/1234567890/77',payload['text'])
        self.assertIn('Synthetic &lt;buyer&gt;',payload['text'])

    def test_non_message_calls_and_text_without_order_numbers_are_unchanged(self):
        for method,payload in (('getUpdates',{'offset':3}),('answerCallbackQuery',{'text':'D-000003'}),
                               ('sendMessage',{'text':'SALE-000003, #10064, ID-D-000003-X'})):
            with self.subTest(method=method):
                self.assertEqual(self.outbound(method,payload),payload)


class FakeClient:
    def __init__(self, updates, *, username='ReSOURSE_digital_goods_BOT', webhook='', membership='member', privacy_disabled=True):
        self.updates, self.username, self.webhook = updates, username, webhook
        self.calls = []
        self.membership, self.privacy_disabled = membership, privacy_disabled

    def call(self, method, data=None):
        self.calls.append((method, data))
        if method == 'getMe':
            return {'id': 999, 'username': self.username, 'can_read_all_group_messages': self.privacy_disabled}
        if method == 'getChatMember':
            return {'status': self.membership}
        if method == 'getWebhookInfo':
            return {'url': self.webhook}
        if method == 'getUpdates':
            return self.updates
        raise AssertionError('Непредусмотренный внешний метод: ' + method)

    def download(self, file_id):
        return b'SYNTHETIC-FILE-CONTENT'

    def close(self):
        pass


@override_settings(GAMEBAT_ENV='local_live')
class WorkerTests(TestCase):
    def setUp(self):
        self.enterContext(patch('digital_sales.crypto.cipher', return_value=Fernet(Fernet.generate_key())))
        self.enterContext(patch('digital_sales.worker.read_token', return_value='synthetic-not-a-token'))
        self.enterContext(patch('digital_sales.worker.expected_status', return_value='required'))
        self.enterContext(patch('digital_sales.worker.close_old_connections'))
        self.enterContext(patch('digital_sales.worker.connections.close_all'))
        self.bot = DigitalBot.objects.create(enabled=True)
        self.supplier = Supplier.objects.create(name='Fake', chat_ids=[-123], sender_ids=[55])

    def event(self, text, number=1, **fields):
        from django.utils import timezone
        message = {'message_id': number, 'date': int(timezone.now().timestamp()),
                   'chat': {'id': -123, 'type': 'supergroup'}, 'from': {'id': 55}, 'text': text}
        message.update(fields)
        return {'update_id': number, 'message': message}

    def run_once(self, client):
        run_polling(uuid.uuid4(), threading.Event(), client_factory=lambda token: client, once=True)

    def test_restart_uses_saved_offset_without_duplicate_or_supplier_reply(self):
        event = self.event(checklist())
        first = FakeClient([event])
        self.run_once(first)
        second = FakeClient([event])
        self.run_once(second)
        self.assertEqual(DigitalOrder.objects.count(), 1)
        self.assertEqual(next(data for method, data in second.calls if method == 'getUpdates')['offset'], 2)
        self.assertTrue(all(method in ('getMe', 'getWebhookInfo', 'getUpdates', 'getChatMember') for method, _ in first.calls + second.calls))

    def test_missing_supplier_membership_cannot_report_success(self):
        client, health = FakeClient([], membership='left'), Mock()
        run_polling(uuid.uuid4(), threading.Event(), client_factory=lambda _: client, once=True, health=health)
        self.bot.refresh_from_db()
        self.assertEqual(self.bot.error_category, 'supplier_chat_access')
        self.assertIsNone(self.bot.last_success_at)
        health.progress.assert_called_with(verified=False, error='supplier_chat_access')
        self.assertTrue(any(method == 'getUpdates' for method, _ in client.calls))

    def test_privacy_requires_all_messages_or_admin_membership(self):
        for membership, expected in [('member', 'supplier_chat_privacy'), ('administrator', '')]:
            client = FakeClient([], membership=membership, privacy_disabled=False)
            self.run_once(client)
            self.bot.refresh_from_db()
            self.assertEqual(self.bot.error_category, expected)
        self.assertIsNotNone(self.bot.last_success_at)

    def test_access_is_rechecked_and_recovers_without_restart(self):
        import itertools
        client, stop, health = FakeClient([], membership='left'), threading.Event(), Mock()
        original, polls = client.call, []
        def call(method, data=None):
            if method == 'getUpdates':
                polls.append(data)
                if len(polls) == 2:
                    client.membership = 'member'
                    stop.set()
            return original(method, data)
        client.call = call
        with patch('digital_sales.worker.time.monotonic', side_effect=itertools.count(0, 61)):
            run_polling(uuid.uuid4(), stop, client_factory=lambda _: client, health=health)
        self.bot.refresh_from_db()
        self.assertEqual(self.bot.error_category, '')
        self.assertIsNotNone(self.bot.last_success_at)
        self.assertTrue(all(data['offset'] == 0 for data in polls))
        health.progress.assert_any_call(verified=False, error='supplier_chat_access')
        health.progress.assert_called_with(verified=True, error='')

    def test_lost_access_is_audited_without_legacy_crm_notification(self):
        from django.contrib.auth import get_user_model
        from telegram_bots.models import StaffBot, StaffBotAccess
        from .models import Notification, AuditEvent
        user = get_user_model().objects.create_superuser(username='supplier-access-alert')
        staff_bot = StaffBot.objects.create(enabled=True)
        StaffBotAccess.objects.create(bot=staff_bot, user=user, allowed=True, telegram_user_id=77)
        for _ in range(2):
            self.run_once(FakeClient([], membership='left'))
        self.assertEqual(Notification.objects.count(), 0)
        self.assertEqual(AuditEvent.objects.filter(kind='supplier_access_lost').count(), 1)
        self.bot.refresh_from_db()
        self.assertEqual(self.bot.error_category, 'supplier_chat_access')

    def test_webhook_and_wrong_bot_are_blocked_without_deletion(self):
        for client in [FakeClient([], webhook='https://example.invalid/webhook'), FakeClient([], username='WrongBot')]:
            self.run_once(client)
            self.assertFalse(any(method == 'getUpdates' for method, _ in client.calls))
            self.bot.refresh_from_db()
            self.assertIn(self.bot.error_category, ['webhook', 'wrong_bot'])

    def test_three_timeouts_resume_with_saved_offset(self):
        from telegram_bots.client import TelegramError
        client, stop, polls = FakeClient([]), threading.Event(), []
        original_call = client.call
        def call(method, data=None):
            if method == 'getUpdates':
                polls.append(data)
                if len(polls) <= 3:
                    raise TelegramError('timeout')
                stop.set()
                return []
            return original_call(method, data)
        client.call = call
        with patch.object(stop, 'wait', return_value=False), patch('digital_sales.worker.expected_status',
                side_effect=['required'] * 7 + ['disabled']):
            run_polling(uuid.uuid4(), stop, client_factory=lambda _: client)
        self.assertEqual(len(polls), 4)
        self.assertTrue(all(data['offset'] == self.bot.next_update_id for data in polls))
        self.bot.refresh_from_db()
        self.assertEqual(self.bot.error_category, '')

    def test_file_reply_is_stored_encrypted(self):
        self.run_once(FakeClient([self.event(checklist())]))
        file = {'file_id': 'synthetic-id', 'file_size': 22, 'file_name': 'test.txt'}
        self.run_once(FakeClient([self.event('', number=2, reply_to_message={'message_id': 1}, document=file)]))
        source = SupplierMessage.objects.get(message_id=2)
        self.assertEqual(source.attachment_state, 'done')
        self.assertNotIn('SYNTHETIC-FILE-CONTENT', source.encrypted_payload)
        self.assertEqual(len(decrypt(source.encrypted_payload)['attachments']), 1)

    def test_bad_structure_is_ignored_without_crashing(self):
        from .ingestion import accept_update
        for index, message in enumerate([{'chat': []}, {'chat': {'id': -123}, 'from': []}], start=1):
            accept_update({'update_id': index, 'message': message})
        self.assertFalse(SupplierMessage.objects.exists())
