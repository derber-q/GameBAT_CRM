"""Ручное оформление: синтетические заказы, прежние деньги/outbox, никакой реальной сети."""
from decimal import Decimal
from unittest.mock import patch
from django.core.exceptions import ValidationError,PermissionDenied
from django.utils import timezone
from django.test import TestCase
from . import test_customer_requests as fixtures
from .request_models import CustomerRequest,CustomerRequestMessage
from .models import DigitalOrder,BalanceMovement,SupplierPurchase
from .crypto import decrypt,encrypt
from .request_models import ManualRequestDraft
from . import request_manual as manual,request_manual_bot as bot


class ManualRequestTests(TestCase):
    setUp=fixtures.CustomerWorkflowTests.setUp
    event=fixtures.CustomerWorkflowTests.event
    request=fixtures.CustomerWorkflowTests.request
    sent_request=fixtures.CustomerWorkflowTests.sent_request
    drain=fixtures.CustomerWorkflowTests.drain
    supplier_order=fixtures.CustomerWorkflowTests.supplier_order
    callback=fixtures.CustomerWorkflowTests.callback
    retail_request=fixtures.CustomerWorkflowTests.retail_request

    def manual_callback(self,draft,action):
        draft.refresh_from_db()
        return self.event('',sender=123,chat=123,kind='private',data=bot.button(draft,'Action',action)['callback_data'])

    def test_only_staff_private_command_offers_recovery_outside_main_menu(self):
        self.event('/manual_sale',sender=88,chat=-999,kind='group')
        self.assertFalse(ManualRequestDraft.objects.exists())
        self.event('/manual_sale',sender=88,chat=88,kind='private')
        self.assertFalse(ManualRequestDraft.objects.exists())
        self.assertFalse(CustomerRequestMessage.objects.filter(access=self.access,event_key__startswith='manual:').exists())
        self.event('/manual_sale',sender=123,chat=123,kind='private')
        self.assertTrue(CustomerRequestMessage.objects.filter(access=self.access,event_key__startswith='manual:').exists())
        from . import request_service as service
        self.assertNotIn('dm:list:0',str(service.menu_payload()))
        self.assertNotIn('Ручное создание продажи',str(service.menu_payload()))

    def test_pending_accepted_orders_only_and_pagination(self):
        request=self.sent_request();order=self.supplier_order(request)
        self.assertEqual([row.pk for row in manual.requests_for(self.access)],[request.pk])
        request.sent_at=None;request.save(update_fields=['sent_at'])
        self.assertEqual(manual.requests_for(self.access),[])
        request.sent_at=timezone.now();request.save(update_fields=['sent_at'])
        self.event('✅ Ваш заказ #6099 готов!',sender=55,chat=-100123,kind='supergroup')
        self.assertEqual(manual.requests_for(self.access),[])

    def test_missing_price_and_cost_cannot_be_confirmed_even_by_forged_callback(self):
        request=self.sent_request();order=self.supplier_order(request)
        draft=manual.open_draft(request.pk,self.access)
        self.assertIsNone(draft.price)
        self.assertNotIn('Создать продажу',str(bot.card(draft)))
        with self.assertRaises(ValidationError):manual.choose_result(draft.pk,draft.revision,self.access)
        with self.assertRaises(ValidationError):manual.finish(draft.pk,draft.revision,self.access,mode='completed')
        for value in ('0','-1','NaN','1.001'):
            with self.subTest(value=value),self.assertRaises(ValidationError):
                manual.set_amount(draft.pk,draft.revision,self.access,'price',value)
        self.assertIsNone(DigitalOrder.objects.get(pk=order.pk).sale_id)

    def test_cost_and_price_changes_remain_drafts_and_are_applied_to_snapshots(self):
        request=self.sent_request();order=self.supplier_order(request)
        original_cost=order.cost
        purchase=SupplierPurchase.objects.get(order=order)
        draft=manual.open_draft(request.pk,self.access)
        draft=manual.set_amount(draft.pk,draft.revision,self.access,'cost','123.45')
        draft=manual.set_amount(draft.pk,draft.revision,self.access,'price','222.22')
        order.refresh_from_db();purchase.refresh_from_db()
        self.assertEqual(order.cost,original_cost);self.assertEqual(purchase.amount,original_cost)
        draft=manual.choose_result(draft.pk,draft.revision,self.access)
        sale=manual.finish(draft.pk,draft.revision,self.access,mode='completed')
        order.refresh_from_db();purchase.refresh_from_db()
        self.assertEqual(order.cost,Decimal('123.45'));self.assertEqual(purchase.amount,Decimal('123.45'))
        self.assertEqual(sale.total_amount,Decimal('222.22'))
        self.assertEqual(sale.custom_items.get().unit_cost_snapshot,Decimal('123.45'))

    def test_manual_text_creates_sale_and_only_customer_message_is_queued(self):
        request=self.sent_request();self.supplier_order(request)
        draft=manual.open_draft(request.pk,self.access)
        draft=manual.set_amount(draft.pk,draft.revision,self.access,'price','999')
        draft=manual.choose_result(draft.pk,draft.revision,self.access)
        sale=manual.finish(draft.pk,draft.revision,self.access,mode='manual',text='Код: SYNTHETIC-RESULT\nАктивация завершена.')
        self.assertTrue(sale.is_completed)
        payload=decrypt(CustomerRequestMessage.objects.get(request=request,kind='customer_result').encrypted_payload)
        self.assertIn('Код: SYNTHETIC-RESULT',payload['text'])
        for hidden in ('PanYan','6099','844'):self.assertNotIn(hidden,payload['text'])

    def test_supplier_credentials_preview_requires_explicit_approval(self):
        request=self.sent_request('PS Deluxe на существующий аккаунт sample@example.invalid')
        order=self.supplier_order(request)
        self.event('Почта PS: sample@example.invalid\nПароль PS: SYNTHETIC-PASSWORD',sender=55,chat=-100123,kind='supergroup',
            reply=order.messages.get(kind='checklist').message_id)
        draft=manual.open_draft(request.pk,self.access)
        draft=manual.set_amount(draft.pk,draft.revision,self.access,'price','1000')
        draft=manual.choose_result(draft.pk,draft.revision,self.access)
        self.assertEqual(draft.result_mode,'supplier')
        self.assertIn('SYNTHETIC-PASSWORD',str(decrypt(draft.encrypted_result)))
        self.assertFalse(request.deliveries.filter(kind='customer_result').exists())
        sale=manual.finish(draft.pk,draft.revision,self.access,mode='supplier')
        self.assertTrue(sale.is_completed)
        self.assertIn('SYNTHETIC-PASSWORD',decrypt(request.deliveries.get(kind='customer_result').encrypted_payload)['text'])

    def test_customer_data_cannot_include_supplier_or_purchase_amounts(self):
        request=self.sent_request();self.supplier_order(request)
        draft=manual.open_draft(request.pk,self.access)
        draft=manual.set_amount(draft.pk,draft.revision,self.access,'price','1000')
        draft=manual.choose_result(draft.pk,draft.revision,self.access)
        for text in ('PanYanStore', 'Себестоимость 844', '844 руб', '@YanPtach', 'https://yanstore.invalid', 'Заказ #6099'):
            with self.subTest(text=text),self.assertRaises(ValidationError):
                manual.finish(draft.pk,draft.revision,self.access,mode='manual',text=text)
        self.assertFalse(request.deliveries.filter(kind='customer_result').exists())

    def test_expired_or_changed_order_and_revoked_access_block_stale_draft(self):
        from datetime import timedelta
        request=self.sent_request();order=self.supplier_order(request)
        draft=manual.open_draft(request.pk,self.access)
        order.revision+=1;order.save(update_fields=['revision'])
        with self.assertRaises(ValidationError):manual.set_amount(draft.pk,draft.revision,self.access,'price','1000')
        draft=manual.open_draft(request.pk,self.access)
        draft.expires_at=timezone.now()-timedelta(seconds=1);draft.save(update_fields=['expires_at'])
        with self.assertRaises(ValidationError):manual.set_amount(draft.pk,draft.revision,self.access,'price','1000')
        draft=manual.open_draft(request.pk,self.access)
        self.access.allowed=False;self.access.save(update_fields=['allowed'])
        from telegram_bots.access import BotDenied
        with self.assertRaises((PermissionDenied,BotDenied)):manual.set_amount(draft.pk,draft.revision,self.access,'price','1000')

    def test_personal_bot_flow_amount_choice_custom_input_and_duplicate_update(self):
        from .ingestion import accept_update
        request=self.sent_request();self.supplier_order(request)
        self.event('/manual_sale',sender=123,chat=123,kind='private')
        self.event('',sender=123,chat=123,kind='private',data=f'dm:open:{request.pk}')
        draft=ManualRequestDraft.objects.latest('created_at')
        self.manual_callback(draft,'price')
        self.event('1200',sender=123,chat=123,kind='private')
        draft.refresh_from_db();self.assertEqual(draft.price,Decimal('1200'))
        self.manual_callback(draft,'create')
        self.manual_callback(draft,'custom')
        update=self.event('Код: CUSTOMER-ONLY',sender=123,chat=123,kind='private')
        draft.refresh_from_db();self.assertEqual(draft.state,'completed')
        accept_update(update,owner=self.owner)
        self.assertEqual(BalanceMovement.objects.filter(sale=draft.sale,buyer=self.buyer).count(),1)

    def test_private_manual_callback_does_not_execute_from_group(self):
        request=self.sent_request();self.supplier_order(request)
        draft=manual.open_draft(request.pk,self.access)
        self.event('',sender=123,chat=-999,kind='group',data=bot.button(draft,'Price','price')['callback_data'])
        draft.refresh_from_db();self.assertEqual(draft.stage,'card')

    def test_retail_manual_sale_is_paid_by_card_without_buyer_wallet(self):
        request=self.retail_request(price='1700');self.drain();request.refresh_from_db()
        order=self.supplier_order(request)
        draft=manual.open_draft(request.pk,self.access)
        # Цена автора сохраняется, дополнительный ввод не нужен.
        self.assertEqual(draft.price,Decimal('1700'))
        draft=manual.choose_result(draft.pk,draft.revision,self.access)
        sale=manual.finish(draft.pk,draft.revision,self.access,mode='completed')
        self.assertTrue(sale.is_completed);self.assertEqual(sale.cash_received_amount,Decimal('1700'))
        self.assertFalse(BalanceMovement.objects.filter(sale=sale,buyer__isnull=False).exists())

    def test_unparsed_accepted_order_requires_explicit_cost_and_keeps_existing_reference(self):
        request=self.sent_request('Особая услуга на аккаунте')
        self.event('⏳ Заказ #5001 принят в работу!',sender=55,chat=-100123,kind='supergroup',reply=request.supplier_message_id)
        request.refresh_from_db();order=request.digital_order
        draft=manual.open_draft(request.pk,self.access)
        self.assertIsNone(draft.cost)
        draft=manual.set_amount(draft.pk,draft.revision,self.access,'cost','0')
        draft=manual.set_amount(draft.pk,draft.revision,self.access,'price','500')
        draft=manual.choose_result(draft.pk,draft.revision,self.access)
        sale=manual.finish(draft.pk,draft.revision,self.access,mode='completed')
        order.refresh_from_db()
        self.assertEqual(list(order.references.values_list('number',flat=True)),['5001'])
        self.assertEqual(sale.custom_items.get().article_snapshot,'5001')
        self.assertEqual(order.cost,Decimal('0'));self.assertEqual(DigitalOrder.objects.count(),1)

    def test_two_staff_cannot_apply_two_manual_sales_for_same_request(self):
        from django.contrib.auth import get_user_model
        from telegram_bots.models import StaffBotAccess
        request=self.sent_request();self.supplier_order(request)
        user=get_user_model().objects.create_superuser(username='manual-other-staff')
        other=StaffBotAccess.objects.create(bot=self.access.bot,user=user,allowed=True,telegram_user_id=555)
        one=manual.open_draft(request.pk,self.access);two=manual.open_draft(request.pk,other)
        for draft,access in ((one,self.access),(two,other)):
            draft=manual.set_amount(draft.pk,draft.revision,access,'price','777')
            manual.choose_result(draft.pk,draft.revision,access)
        one.refresh_from_db();two.refresh_from_db()
        manual.finish(one.pk,one.revision,self.access,mode='completed')
        with self.assertRaises(ValidationError):manual.finish(two.pk,two.revision,other,mode='completed')
        self.assertEqual(BalanceMovement.objects.filter(buyer=self.buyer,kind='sale').count(),1)

    def test_supplier_edit_after_preview_invalidates_old_confirmation(self):
        from .models import SupplierMessage
        request=self.sent_request();order=self.supplier_order(request)
        draft=manual.open_draft(request.pk,self.access)
        draft=manual.set_amount(draft.pk,draft.revision,self.access,'price','1000')
        draft=manual.choose_result(draft.pk,draft.revision,self.access)
        event=SupplierMessage.objects.filter(order=order).latest('pk')
        event.encrypted_payload=encrypt({'text':'Изменённый оригинал'});event.save(update_fields=['encrypted_payload'])
        with self.assertRaises(ValidationError):manual.finish(draft.pk,draft.revision,self.access,mode='completed')
        self.assertFalse(request.deliveries.filter(kind='customer_result').exists())

    def test_other_staff_cannot_open_someone_elses_draft(self):
        from django.contrib.auth import get_user_model
        from telegram_bots.models import StaffBotAccess
        request=self.sent_request();self.supplier_order(request)
        draft=manual.open_draft(request.pk,self.access)
        user=get_user_model().objects.create_superuser(username='manual-intruder')
        other=StaffBotAccess.objects.create(bot=self.access.bot,user=user,allowed=True,telegram_user_id=555)
        with self.assertRaises(ManualRequestDraft.DoesNotExist):
            manual.set_amount(draft.pk,draft.revision,other,'price','1000')

    def test_pagination_covers_all_eligible_requests(self):
        from .models import SupplierMessage,OrderReference
        for n in range(13):
            order=DigitalOrder.objects.create(supplier=self.supplier,buyer=self.buyer,
                state='goods',items=[{'name':'Service','cost':'10','number':str(2000+n)}],cost=10)
            OrderReference.objects.create(order=order,supplier=self.supplier,number=str(2000+n))
            SupplierMessage.objects.create(order=order,supplier=self.supplier,chat_id=-100123,sender_id=55,
                message_id=5000+n,occurred_at=timezone.now(),kind='checklist',parsed={},fingerprint=str(n),
                encrypted_payload=encrypt({'text':'Synthetic checklist'}))
            CustomerRequest.objects.create(chat=self.chat,buyer=self.buyer,buyer_name=self.buyer.name,sender_id=88,
                sender_name='Test',original_chat_id=-999,original_message_id=100+n,original_update_id=500+n,
                encrypted_text=encrypt({'text':'Service'}),fingerprint=str(n),state='linked',supplier=self.supplier,
                supplier_chat_id=-100123,supplier_message_id=4000+n,sent_at=timezone.now(),digital_order=order)
        pages=[bot.listing(self.access,index)['reply_markup']['inline_keyboard'] for index in (0,1)]
        keys=[button['callback_data'] for page in pages for row in page for button in row if button['callback_data'].startswith('dm:open:')]
        self.assertEqual(len(keys),13);self.assertEqual(len(set(keys)),13)

    def test_new_draft_data_is_included_in_encrypted_backup_map(self):
        from crm_backups.configuration import columns
        self.assertIn(('digital_sales_manualrequestdraft','encrypted_result','DIGITAL_SALES_KEY'),columns()[1])

    def test_manual_draft_creates_completed_sale_once_and_no_data_before_choice(self):
        from . import request_manual as manual
        request=self.sent_request();order=self.supplier_order(request)
        draft=manual.open_draft(request.pk,self.access)
        self.assertIsNone(order.sale_id)
        draft=manual.set_amount(draft.pk,draft.revision,self.access,'price','1000')
        self.assertFalse(request.deliveries.filter(kind='customer_result').exists())
        before=list(BalanceMovement.objects.values_list('pk','delta'))
        draft=manual.choose_result(draft.pk,draft.revision,self.access)
        self.assertEqual(list(BalanceMovement.objects.values_list('pk','delta')),before)
        sale=manual.finish(draft.pk,draft.revision,self.access,mode='completed')
        order.refresh_from_db();request.refresh_from_db()
        self.assertTrue(sale.is_completed);self.assertEqual(sale.payment_status,'paid')
        self.assertEqual(order.sale_id,sale.pk);self.assertEqual(request.state,'completed')
        self.assertEqual(self.buyer.balance,Decimal('-1000'))
        self.assertEqual(manual.finish(draft.pk,draft.revision,self.access,mode='completed').pk,sale.pk)
        self.assertEqual(BalanceMovement.objects.filter(sale=sale,buyer=self.buyer).count(),1)
        messages=request.deliveries.filter(kind='customer_result')
        self.assertEqual(messages.count(),1)
        self.assertEqual(decrypt(messages.get().encrypted_payload)['text'],f'✅ Заказ №{request.number}\nЗаказ выполнен.')
