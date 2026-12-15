"""Точечные проверки нового процесса: синтетические данные и подменённая сеть."""
from django.test import SimpleTestCase
from django.core.exceptions import ValidationError,PermissionDenied
from .request_results import account_values
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import Mock,patch
from cryptography.fernet import Fernet
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.utils import timezone
from catalog.models import SystemProduct
from telegram_bots.models import StaffBot,StaffBotAccess
from telegram_bots.client import TelegramError
from .models import DigitalBot,Supplier,Buyer,BuyerBalanceChat,DigitalOrder,BalanceMovement,BalanceChatPublication
from .request_models import CustomerRequestConfig,CustomerRequest,CustomerRequestStaff,CustomerRequestMessage
from .ingestion import accept_update
from .crypto import decrypt,encrypt
from . import request_service as service,request_delivery as delivery,request_matching as matching
from .test_parser import checklist


class CustomerWorkflowTests(TestCase):
    def _photo_before_ready(self,*,legacy=False,document=False,downloaded=True,
            text='PS Deluxe 12 мес на существующий аккаунт\nsample@example.invalid',new_account=False):
        import base64
        from io import BytesIO
        from PIL import Image
        from .models import SupplierMessage
        request=self.sent_request(text)
        rows='● Новый аккаунт · 45 руб\n● PS Deluxe 12 Мес. · 844 руб | #6099' if new_account else '● PS Deluxe 12 Мес. · 844 руб | #6099'
        order=self.supplier_order(request,rows=rows,total='889' if new_account else '844')
        # Чек-лист может штатно установить начальную сверку поставщика.
        # Фото, готовность и обновление карточек не должны менять этот журнал.
        movements=list(BalanceMovement.objects.values_list('pk','delta'))
        source_id=order.messages.get(kind='checklist').message_id
        self.event('Скриншот ошибки входа. PanYanStore, 9285 руб',sender=55,chat=-100123,kind='supergroup',reply=source_id)
        event=SupplierMessage.objects.filter(order=order,kind='data').latest('pk')
        bitmap=BytesIO();Image.new('RGB',(8,8),'white').save(bitmap,'JPEG')
        payload=decrypt(event.encrypted_payload)
        payload['file']={'file_id':'synthetic-photo','file_size':len(bitmap.getvalue()),
            'file_name':'codes.pdf' if document else None,'mime_type':'application/pdf' if document else None}
        if not legacy:payload['file_kind']='document' if document else 'photo'
        if downloaded:payload['attachments']=[{'name':'file','mime':'application/octet-stream','data':base64.b64encode(bitmap.getvalue()).decode()}]
        event.encrypted_payload=encrypt(payload);event.attachment_state='done' if downloaded else 'pending';event.save()
        self.event('✅ Ваш заказ #6099 готов!\n• PS Deluxe — СНГ, 12 мес.',sender=55,chat=-100123,kind='supergroup',reply=source_id)
        request.refresh_from_db();order.refresh_from_db()
        self.assertEqual(list(BalanceMovement.objects.values_list('pk','delta')),movements)
        self.photo_balance_snapshot=movements
        return request,order,event,bitmap.getvalue()

    def test_earlier_service_photo_does_not_hide_sale_button_after_trusted_completion(self):
        request,order,photo,_=self._photo_before_ready()
        self.assertEqual(request.result_status,'ready')
        self.assertTrue(service.can_create_sale(request))
        self.assertIn('Создать продажу',str(service.controls(request)))
        public='\n'.join(decrypt(request.encrypted_result)['parts'])
        for hidden in ('PanYanStore','9285','Скриншот','ошибки входа'):self.assertNotIn(hidden,public)
        self.assertIn('Заказ выполнен',public)
        self.assertEqual(decrypt(request.encrypted_result)['intermediate_photo_ids'],[photo.pk])
        self.assertIsNone(order.sale_id)
        self.assertEqual(list(BalanceMovement.objects.values_list('pk','delta')),self.photo_balance_snapshot)
        self.assertFalse(request.deliveries.filter(kind__in=['customer_result','customer_receipt']).exists())

    def test_legacy_service_photo_is_recognized_from_stored_image(self):
        request,order,_,_=self._photo_before_ready(legacy=True)
        self.assertTrue(service.can_create_sale(request))

    def test_existing_account_backup_codes_do_not_mean_purchase_of_a_code(self):
        request,order,_,_=self._photo_before_ready(legacy=True,
            text='Купить PS Deluxe на существующий аккаунт sample@example.invalid\nРезервные коды: SYNTHETIC')
        self.assertTrue(service.can_create_sale(request))

    def test_documents_and_new_account_photos_still_require_result_review(self):
        request,order,_,_=self._photo_before_ready(document=True)
        self.assertEqual(request.result_status,'review');self.assertFalse(service.can_create_sale(request))

    def test_new_account_photo_never_replaces_required_credentials(self):
        request,order,_,_=self._photo_before_ready(new_account=True,text='PS Deluxe 12 мес на новый аккаунт')
        self.assertEqual(request.result_status,'review');self.assertFalse(service.can_create_sale(request))

    def test_code_order_photo_is_not_treated_as_service_progress(self):
        request,order,_,_=self._photo_before_ready(text='Код PS Deluxe 12 мес на аккаунт sample@example.invalid')
        self.assertEqual(request.result_status,'review');self.assertFalse(service.can_create_sale(request))

    def test_late_photo_download_refreshes_request_and_buttons_without_money(self):
        from .worker import download_one
        request,order,photo,bitmap=self._photo_before_ready(legacy=True,downloaded=False)
        self.assertEqual(request.result_status,'review')
        self.client.download.return_value=bitmap
        download_one(self.client,self.owner)
        request.refresh_from_db();order.refresh_from_db()
        self.assertEqual(request.result_status,'ready');self.assertTrue(service.can_create_sale(request))
        self.assertIsNone(order.sale_id)
        self.assertEqual(list(BalanceMovement.objects.values_list('pk','delta')),self.photo_balance_snapshot)

    def test_photo_after_completion_is_not_automatically_dismissed(self):
        from .request_results import prepare_result
        request,order,photo,_=self._photo_before_ready()
        photo.occurred_at=timezone.now()+timedelta(seconds=30);photo.save(update_fields=['occurred_at'])
        with self.assertRaisesMessage(ValidationError,'Вложение результата'):
            prepare_result(order,request.number)

    def test_unverified_photo_still_requires_review(self):
        from .request_results import prepare_result
        request,order,photo,_=self._photo_before_ready()
        photo.parsed={**photo.parsed,'unverified_forward':True};photo.save(update_fields=['parsed'])
        with self.assertRaisesMessage(ValidationError,'Автор результата'):
            prepare_result(order,request.number)

    def test_photo_without_fulfillment_does_not_enable_sale(self):
        from .request_results import prepare_result
        request,order,photo,_=self._photo_before_ready()
        order.goods_received=False;order.save(update_fields=['goods_received'])
        with self.assertRaisesMessage(ValidationError,'Вложение результата'):
            prepare_result(order,request.number)

    def test_existing_photo_fingerprint_is_reused_after_type_metadata_is_added(self):
        import hashlib,json
        from .models import SupplierMessage
        request=self.sent_request('PS Deluxe на существующий аккаунт sample@example.invalid')
        order=self.supplier_order(request)
        reply=order.messages.get(kind='checklist').message_id
        self.sequence+=1
        source={'message_id':self.sequence,'date':int(timezone.now().timestamp()),
            'chat':{'id':-100123,'type':'supergroup'},'from':{'id':55},
            'caption':'Промежуточный снимок','reply_to_message':{'message_id':reply},
            'photo':[{'file_id':'test-photo','file_unique_id':'unique','file_size':20}]}
        payload={'text':'Промежуточный снимок','forward_origin':{},'attachments':[],
            'file':{key:source['photo'][0].get(key) for key in ('file_id','file_unique_id','file_size','file_name','mime_type')}}
        SupplierMessage.objects.create(supplier=self.supplier,order=order,chat_id=-100123,message_id=self.sequence,
            sender_id=55,occurred_at=timezone.now(),kind='data',parsed={'numbers':['6099']},
            encrypted_payload=encrypt(payload),fingerprint=hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest())
        count=SupplierMessage.objects.count()
        update={'update_id':self.sequence,'message':source}
        accept_update(update,owner=self.owner)
        self.assertEqual(SupplierMessage.objects.count(),count)

    def test_saved_compact_reply_can_be_recovered_without_another_supplier_order_or_sale(self):
        from .recovery import recover_lifecycle_message
        from .models import SupplierPurchase
        request=self.sent_request()
        order=self.supplier_order(request)
        checklist_id=order.messages.get(kind='checklist').message_id
        with patch('digital_sales.ingestion.parse',return_value=None):
            self.event('✅ @GameBAT_Store | #6099 готов | Показать ✅\n• PS Deluxe — СНГ, 12 мес.\nПо вопросам: @YanPtach',
                sender=55,chat=-100123,kind='supergroup',reply=checklist_id)
        message=order.messages.latest('pk')
        self.assertEqual(message.kind,'data')
        movements=list(BalanceMovement.objects.values_list('pk','delta'))
        for unused in range(2):
            recover_lifecycle_message(actor=self.user,message_id=message.pk)
        request.refresh_from_db(); message.refresh_from_db(); order.refresh_from_db()
        self.assertTrue(order.goods_received); self.assertEqual(message.kind,'goods')
        self.assertEqual(request.state,'ready'); self.assertEqual(request.result_status,'ready')
        self.assertEqual(DigitalOrder.objects.count(),1); self.assertEqual(SupplierPurchase.objects.count(),1)
        self.assertIsNone(order.sale_id)
        self.assertEqual(list(BalanceMovement.objects.values_list('pk','delta')),movements)
        self.assertFalse(request.deliveries.filter(kind__in=['customer_result','customer_receipt']).exists())

    def test_compact_fulfillment_after_checklist_edit_makes_request_ready_without_sale_or_disclosure(self):
        request=self.sent_request('Пополнение турецкого аккаунта 1000 лир')
        created=self.event('⏳ Заказ #10733 принят в работу!',sender=55,chat=-100123,kind='supergroup',reply=request.supplier_message_id)
        source_id=created['message']['message_id']
        text=checklist('• Игра PS · 1000 · 2029 руб | #10733','2029','105460').replace('🇷🇺','🇹🇷')
        self.event(text.replace('✅ Выполнено','⏳ В работе'),sender=55,chat=-100123,kind='supergroup',reply=request.supplier_message_id,edit_id=source_id)
        self.event(text,sender=55,chat=-100123,kind='supergroup',reply=request.supplier_message_id,edit_id=source_id)
        request.refresh_from_db(); self.assertEqual(request.state,'linked')
        order=request.digital_order
        movements=list(BalanceMovement.objects.values_list('pk','delta'))
        event=self.event('✅ @GameBAT_Store | #10733 готов | Показать ✅\n\n• Игра PS — 🇹🇷 Турция, 1000 вал.\n\nПо вопросам: @YanPtach',
            sender=55,chat=-100123,kind='supergroup',reply=source_id)
        request.refresh_from_db(); order.refresh_from_db()
        self.assertTrue(order.goods_received); self.assertEqual(order.state,'ready')
        self.assertEqual(request.state,'ready'); self.assertEqual(request.result_status,'ready')
        self.assertEqual(DigitalOrder.objects.count(),1)
        self.assertEqual(request.digital_order_id,order.pk)
        self.assertFalse(order.messages.filter(kind='data').exists())
        result=str(decrypt(request.encrypted_result))
        for secret in ('YanPtach','2029','105460','10733'): self.assertNotIn(secret,result)
        accept_update(event,owner=self.owner)
        self.assertEqual(DigitalOrder.objects.count(),1)
        self.assertEqual(list(BalanceMovement.objects.values_list('pk','delta')),movements)
        self.assertFalse(request.deliveries.filter(kind__in=['customer_result','customer_receipt']).exists())

    def test_compact_priced_xbox_delivery_accepts_backup_address_and_password_on_separate_lines(self):
        from .models import SupplierPurchase

        request = self.sent_request('Xbox Ultimate на новый аккаунт, 1 мес.')
        order = self.supplier_order(request, rows='● Xbox Ultimate Новый аккаунт 1 мес. · 1011 руб | #6099', total='1011')
        checklist_id = order.messages.get(kind='checklist').message_id
        heading = '✅ @Synthetic_store | #6099 | 1011 руб | Показать ✅\n• Xbox Ultimate — Новый акк, 1 мес.\nДанные аккаунта ниже\n'
        body = 'Логин -- primary@example.invalid\nПароль -- SyntheticMain123\n\nРезервная почта:\nbackup@example.invalid\nSyntheticBackup123'
        entity = {'type':'pre','offset':len(heading.encode('utf-16-le'))//2,'length':len(body.encode('utf-16-le'))//2}
        before = list(BalanceMovement.objects.values_list('pk', 'delta'))
        update = self.event(heading+body, sender=55, chat=-100123, kind='supergroup', reply=checklist_id, entities=[entity])
        accept_update(update, owner=self.owner)
        request.refresh_from_db()
        order.refresh_from_db()
        self.assertTrue(order.goods_received)
        self.assertTrue(service.can_create_sale(request))
        result = '\n'.join(decrypt(request.encrypted_result)['parts'])
        self.assertIn('Резервная почта: backup@example.invalid', result)
        self.assertIn('Пароль резервной почты: SyntheticBackup123', result)
        self.assertNotIn('1011 руб', result)
        self.assertEqual(SupplierPurchase.objects.filter(order=order).count(), 1)
        self.assertEqual(list(BalanceMovement.objects.values_list('pk', 'delta')), before)
        self.assertIsNone(order.sale_id)
        self.assertFalse(request.deliveries.filter(kind='customer_result').exists())

    def test_compact_priced_delivery_with_wrong_amount_requires_review(self):
        request = self.sent_request()
        order = self.supplier_order(request)
        self.event('✅ @Synthetic_store | #6099 | 500 руб | Показать ✅',
                   sender=55, chat=-100123, kind='supergroup', reply=order.messages.get(kind='checklist').message_id)
        order.refresh_from_db()
        request.refresh_from_db()
        self.assertFalse(order.goods_received)
        self.assertEqual(order.state, DigitalOrder.State.REVIEW)
        self.assertEqual(order.cost, Decimal('844'))
        self.assertFalse(service.can_create_sale(request))

    def test_supplier_cancellation_closes_linked_request_and_notifies_customer_once(self):
        request = self.sent_request()
        order = self.supplier_order(request)
        movements = list(BalanceMovement.objects.values_list('pk', 'delta'))
        for _ in range(2):
            self.event('❌ @GameBAT_Store | Заказ #6099 отменён', sender=55,
                       chat=-100123, kind='supergroup')
        request.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(order.state, DigitalOrder.State.CANCELLED)
        self.assertEqual(request.state, 'cancelled')
        self.assertEqual(service.controls(request)['reply_markup']['inline_keyboard'], [])
        self.assertNotIn(request.number, service.menu_payload()['text'])
        self.assertEqual(list(BalanceMovement.objects.values_list('pk', 'delta')), movements)
        notice = request.deliveries.get(kind='customer_cancel')
        self.assertEqual(notice.chat_id, self.chat.pk)
        self.assertEqual(decrypt(notice.encrypted_payload), {'text': f'Заказ №{request.number} отменён.'})
        self.drain()
        notice.refresh_from_db()
        self.assertEqual(notice.state, 'sent')

    def test_supplier_cancellation_as_direct_first_reply_closes_request(self):
        request = self.sent_request()
        self.event('❌ Заказ #6099 отменён', sender=55, chat=-100123, kind='supergroup',
                   reply=request.supplier_message_id)
        request.refresh_from_db()
        self.assertEqual(request.state, 'cancelled')
        self.assertEqual(request.digital_order.state, DigitalOrder.State.CANCELLED)
        self.assertEqual(request.deliveries.filter(kind='customer_cancel').count(), 1)

    def test_cancelled_sent_request_card_preserves_truth_about_supplier_delivery(self):
        request=self.sent_request()
        request.state='cancelled'; request.save(update_fields=['state'])
        text=service.order_card(request)['text']
        self.assertIn('История отправки поставщику сохранена',text)
        self.assertNotIn('Поставщику не отправлена',text)

    def test_customer_request_automatically_queues_and_sends_once_without_confirmation(self):
        request=self.request()
        self.assertEqual(request.state,'sending')
        self.assertIsNone(request.approved_by_id)
        self.assertNotIn('Принять и отправить',str(service.order_card(request)))
        self.assertEqual(delivery.card_type(service.order_card(request)),'order')
        self.assertNotIn('требует проверки',service.order_card(request)['text'])
        self.client.call.assert_not_called()  # Приём сообщения только сохраняет очередь.
        self.drain(); request.refresh_from_db()
        self.assertEqual(request.state,'sent')
        self.callback(request,'send'); self.drain()
        outgoing=[call.args[1] for call in self.client.call.call_args_list
                  if call.args[0]=='sendMessage' and call.args[1]['chat_id']==-100123]
        self.assertEqual(len(outgoing),1)
        self.assertEqual(outgoing[0],{'chat_id':-100123,'text':f'Номер заказа: {request.number}\n\nPS Deluxe 12 мес'})
        self.assertFalse(DigitalOrder.objects.exists()); self.assertFalse(BalanceMovement.objects.exists())

    def test_retail_price_automatically_sends_without_exposing_customer_price(self):
        request=self.retail_request(price=None)
        self.assertFalse(request.deliveries.filter(kind='supplier_order').exists())
        self.event('0',chat=-777,kind='supergroup')
        self.event('19990',sender=89,chat=-777,kind='supergroup')
        self.assertFalse(request.deliveries.filter(kind='supplier_order').exists())
        update=self.event('19 990,50 ₽',chat=-777,kind='supergroup')
        accept_update(update,owner=self.owner)
        request.refresh_from_db()
        self.assertEqual(request.final_price,Decimal('19990.50')); self.assertEqual(request.state,'sending')
        self.drain(); request.refresh_from_db()
        outgoing=[call.args[1] for call in self.client.call.call_args_list if call.args[1].get('chat_id')==-100123]
        self.assertEqual(len(outgoing),1)
        self.assertNotIn('19990',outgoing[0]['text'])
        self.assertFalse(BalanceMovement.objects.exists())

    def test_automatic_sending_does_not_depend_on_employee_opening_private_bot(self):
        CustomerRequestStaff.objects.all().delete()
        self.access.allowed=False; self.access.save()
        request=self.request(); self.drain(); request.refresh_from_db()
        self.assertEqual(request.state,'sent')
        self.assertIsNone(request.deliveries.get(kind='supplier_order').access_id)
        self.assertFalse(any(call.args[1].get('chat_id')==123 for call in self.client.call.call_args_list))

    def test_automatic_supplier_send_rechecks_customer_binding(self):
        request=self.request()
        self.chat.buyer=Buyer.objects.create(name='Changed binding'); self.chat.save()
        self.drain(); request.refresh_from_db()
        self.assertFalse(any(call.args[1].get('chat_id')==-100123 for call in self.client.call.call_args_list))
        self.assertEqual(request.deliveries.get(kind='supplier_order').state,'revoked')

    def test_automatic_supplier_send_stops_if_target_configuration_changes(self):
        request=self.request()
        config=CustomerRequestConfig.objects.get(pk=1)
        self.supplier.chat_ids.append(-100456); self.supplier.save()
        config.supplier_chat_id=-100456; config.save()
        self.drain()
        self.assertFalse(any(call.args[1].get('chat_id') in (-100123,-100456) for call in self.client.call.call_args_list))
        self.assertEqual(request.deliveries.get(kind='supplier_order').state,'revoked')

    def test_automatic_uncertain_send_never_repeats_after_restart_or_old_button(self):
        request=self.request()
        def send(method,payload):
            if payload.get('chat_id')==-100123: raise TelegramError('timeout',uncertain=True)
            return {'message_id':1000}
        self.client.call.side_effect=send
        self.drain(); request.refresh_from_db()
        self.assertEqual(request.state,'send_uncertain')
        delivery.recover(self.owner); self.callback(request,'send'); self.drain()
        self.assertEqual(sum(call.args[1].get('chat_id')==-100123 for call in self.client.call.call_args_list),1)

    def test_edit_before_automatic_send_replaces_only_unsent_order(self):
        request=self.request('Original request')
        self.event('Updated request',edit_id=request.original_message_id)
        request.refresh_from_db(); self.assertEqual(request.state,'sending')
        self.drain(); request.refresh_from_db()
        self.assertEqual(request.deliveries.filter(kind='supplier_order').count(),1)
        outgoing=[call.args[1]['text'] for call in self.client.call.call_args_list if call.args[1].get('chat_id')==-100123]
        self.assertEqual(outgoing,[f'Номер заказа: {request.number}\n\nUpdated request'])
        self.event('After sending',edit_id=request.original_message_id); self.drain(); request.refresh_from_db()
        self.assertEqual(request.state,'changed')
        self.assertEqual(sum(call.args[1].get('chat_id')==-100123 for call in self.client.call.call_args_list),1)

    def test_existing_manual_review_is_not_automatically_sent_on_worker_start(self):
        request=self.legacy_review_request()
        delivery.refresh_existing_cards(); delivery.ensure_menus(); self.drain(); request.refresh_from_db()
        self.assertEqual(request.state,'review')
        self.assertFalse(request.deliveries.filter(kind='supplier_order').exists())
        self.assertFalse(any(call.args[1].get('chat_id')==-100123 for call in self.client.call.call_args_list))

    def test_automatic_marker_is_required_to_send_without_manual_authorization(self):
        request=self.request()
        row=request.deliveries.get(kind='supplier_order')
        payload=decrypt(row.encrypted_payload); payload.pop(service.AUTOMATIC_SEND_KEY)
        row.encrypted_payload=encrypt(payload); row.save(update_fields=['encrypted_payload'])
        self.drain(); row.refresh_from_db()
        self.assertEqual(row.state,'revoked')
        self.assertFalse(any(call.args[1].get('chat_id')==-100123 for call in self.client.call.call_args_list))

    def test_automatic_retail_send_rechecks_final_price_before_network(self):
        request=self.retail_request()
        request.final_price=None; request.save(update_fields=['final_price'])
        self.drain()
        self.assertEqual(request.deliveries.get(kind='supplier_order').state,'revoked')
        self.assertFalse(any(call.args[1].get('chat_id')==-100123 for call in self.client.call.call_args_list))

    def test_automatic_supplier_reply_does_not_bypass_revoked_staff_rights(self):
        request=self.request(); self.drain(); request.refresh_from_db()
        self.access.allowed=False; self.access.save()
        order=self.supplier_order(request); request.refresh_from_db()
        self.assertIsNone(request.digital_order_id)
        self.assertIsNone(order.buyer_id); self.assertIsNone(order.sale_id)
        self.assertFalse(request.deliveries.filter(kind='customer_result').exists())

    def test_supplier_message_without_customer_request_cannot_be_sent(self):
        row=service.enqueue('supplier_order','synthetic-without-request',-100123,
            payload={'text':'Synthetic',service.AUTOMATIC_SEND_KEY:True})
        self.drain(); row.refresh_from_db()
        self.assertEqual(row.state,'revoked'); self.client.call.assert_not_called()

    def test_edit_during_automatic_send_never_repeats_supplier_request(self):
        request=self.request('Original request')
        def send(method,payload):
            if payload.get('chat_id')==-100123:
                self.event('Changed during delivery',edit_id=request.original_message_id)
            return {'message_id':1000+CustomerRequestMessage.objects.filter(state='sent').count()}
        self.client.call.side_effect=send
        self.drain(); request.refresh_from_db()
        self.assertEqual(request.state,'changed')
        self.assertEqual(request.deliveries.get(kind='supplier_order').state,'sent')
        sent=[call.args[1]['text'] for call in self.client.call.call_args_list if call.args[1].get('chat_id')==-100123]
        self.assertEqual(sent,[f'Номер заказа: {request.number}\n\nOriginal request'])

    def xbox_account_card(self):
        return ('📌 Регион: 🎮 Xbox США\n💰 Цена покупки: 32 руб\n📅 Дата покупки: '+timezone.now().date().isoformat()+
            '\n\n📝 Данные аккаунта:\nxbox-owner@example.invalid;SyntheticXb&2026!\n\n📞 Поддержка: @YanPtach')

    def test_xbox_account_not_in_catalog_accepts_semicolon_pair_and_releases_only_after_sale(self):
        request=self.sent_request('Создать пустой аккаунт Xbox США')
        self.event(checklist('● Пустой аккаунт · 32 руб | #10359','32').replace('🇷🇺','🎮 Xbox США'),
            sender=55,chat=-100123,kind='supergroup',reply=request.supplier_message_id)
        request.refresh_from_db(); order=request.digital_order
        self.event(self.xbox_account_card(),sender=55,chat=-100123,kind='supergroup',reply=order.messages.get(kind='checklist').message_id)
        order.refresh_from_db(); request.refresh_from_db()
        self.assertEqual(order.state,'ready'); self.assertEqual(request.result_status,'ready')
        self.assertTrue(service.can_create_sale(request)); self.assertIsNone(order.price)
        result='\n'.join(decrypt(request.encrypted_result)['parts'])
        self.assertIn('Логин: xbox-owner@example.invalid',result)
        self.assertIn('Пароль: SyntheticXb&2026!',result)
        for private in ('32 руб','YanPtach','Цена покупки','Регион:'): self.assertNotIn(private,result)
        self.assertFalse(CustomerRequestMessage.objects.filter(request=request,kind='customer_result').exists())
        self.callback(request,'price'); self.event('150',sender=123,chat=123,kind='private')
        self.callback(request,'confirm'); request.refresh_from_db()
        self.assertEqual(request.state,'completed'); self.assertEqual(request.digital_order.price,Decimal('150'))
        self.assertEqual(CustomerRequestMessage.objects.filter(request=request,kind='customer_result').count(),1)

    def test_xbox_semicolon_data_before_checklist_and_waiting_status_are_completed(self):
        request=self.sent_request('Пустой аккаунт Xbox США')
        self.event(self.xbox_account_card(),sender=55,chat=-100123,kind='supergroup',reply=5000)
        self.event(checklist('● Пустой аккаунт · 32 руб | #10359','32').replace('🇷🇺','🎮 Xbox США').replace('✅ Выполнено','🕐 В очереди'),
            sender=55,chat=-100123,kind='supergroup',reply=request.supplier_message_id,edit_id=5000)
        request.refresh_from_db()
        self.assertTrue(request.digital_order.goods_received); self.assertTrue(request.digital_order.checklist_received)
        self.assertEqual(request.result_status,'ready')

    def test_xbox_pair_rejects_partial_multiple_rows_and_free_text(self):
        from .request_results import account_values,credential_blocks
        for invalid in ('xbox-owner@example.invalid;', 'email;password',
                'xbox-owner@example.invalid;p1\nother@example.invalid;p2',
                'Данные аккаунта:\nxbox-owner@example.invalid;p1\nСтоимость 100 руб'):
            with self.subTest(invalid=invalid): self.assertRaises(ValidationError,account_values,invalid)
        text='xbox-owner@example.invalid;SyntheticXb&2026!'
        self.assertEqual(credential_blocks({'entities':[{'type':'pre','offset':0,'length':len(text)}]},text),[text])
    def test_staff_can_quote_retail_before_supplier_order_and_automatically_send(self):
        request=self.retail_request(price=None)
        card=service.order_card(request)
        self.assertIn('Указать цену',str(card['reply_markup']))
        self.assertEqual(delivery.card_type(card),'order')
        self.callback(request,'price')
        self.event('0',sender=123,chat=123,kind='private'); request.refresh_from_db()
        self.assertEqual(request.state,'awaiting_price')
        self.event('19990',sender=123,chat=123,kind='private'); request.refresh_from_db()
        self.assertEqual(request.final_price,Decimal('19990')); self.assertEqual(request.state,'sending')
        self.assertIsNone(request.digital_order_id)
        self.assertFalse(DigitalOrder.objects.exists()); self.assertFalse(BalanceMovement.objects.exists())
        saved=CustomerRequestMessage.objects.get(event_key__startswith='request:price_saved:')
        self.assertNotIn('Принять и отправить',str(decrypt(saved.encrypted_payload)['reply_markup']))
        self.assertFalse(service.can_price_before_send(request))
        ack=decrypt(CustomerRequestMessage.objects.get(request=request,kind='customer_ack').encrypted_payload)
        self.assertIn(request.number,ack['text']); self.assertNotIn('Укажите конечную цену',ack['text'])
        self.callback(request,'send'); self.drain(); request.refresh_from_db()
        outgoing=CustomerRequestMessage.objects.get(request=request,kind='supplier_order')
        self.assertNotIn('19990',decrypt(outgoing.encrypted_payload)['text'])
        order=self.supplier_order(request); self.assertEqual(order.price,Decimal('19990'))

    def test_staff_quote_survives_late_creator_reply_and_expired_creator_prompt(self):
        from .request_models import CustomerRequestPrompt
        request=self.retail_request(price=None)
        prompt=CustomerRequestPrompt.objects.get(price_request=request)
        prompt.expires_at=timezone.now()-timedelta(hours=1); prompt.save()
        self.callback(request,'price'); self.event('1200',sender=123,chat=123,kind='private')
        self.event('900',chat=-777,kind='supergroup'); request.refresh_from_db(); prompt.refresh_from_db()
        self.assertEqual(request.final_price,Decimal('1200')); self.assertFalse(prompt.active)

    def test_creator_quote_racing_staff_input_keeps_new_price_and_clears_stale_session(self):
        request=self.retail_request(price=None); self.callback(request,'price')
        self.event('900',chat=-777,kind='supergroup')
        self.event('1200',sender=123,chat=123,kind='private'); request.refresh_from_db()
        self.assertEqual(request.final_price,Decimal('900'))
        self.assertIsNone(CustomerRequestStaff.objects.get(access=self.access).price_request_id)
        self.callback(request,'price'); self.event('1200',sender=123,chat=123,kind='private'); request.refresh_from_db()
        self.assertEqual(request.final_price,Decimal('900'))
        self.assertFalse(service.can_price_before_send(request))

    def test_cancelled_or_already_sent_retail_request_cannot_be_requoted_before_send(self):
        for cancelled in (True,False):
            request=self.retail_request(price=None if cancelled else '999')
            self.callback(request,'cancel' if cancelled else 'send'); request.refresh_from_db()
            self.assertFalse(service.can_price_before_send(request))
            self.assertRaises(ValidationError,service.save_request_price,actor=self.user,
                request_id=request.pk,revision=request.revision,price='1200')

    def test_retail_creator_is_asked_final_price_before_supplier_send(self):
        request=self.retail_request(price=None)
        self.assertEqual(request.state,'awaiting_price')
        ack=CustomerRequestMessage.objects.get(request=request,kind='customer_ack')
        self.assertIn('конечную цену',decrypt(ack.encrypted_payload)['text'])
        self.assertRaises(ValidationError,service.approve,request.pk,request.revision,self.user,access=self.access)
        self.event('777',sender=89,chat=-777,kind='supergroup'); request.refresh_from_db()
        self.assertIsNone(request.final_price)
        for bad in ('0','-100','сто рублей','NaN'):
            self.event(bad,chat=-777,kind='supergroup'); request.refresh_from_db()
            self.assertEqual(request.state,'awaiting_price')
        self.event('19 990,50 ₽',chat=-777,kind='supergroup'); request.refresh_from_db()
        self.assertEqual(request.final_price,Decimal('19990.50')); self.assertEqual(request.state,'sending')
        service.approve(request.pk,request.revision,self.user,access=self.access)
        body=decrypt(CustomerRequestMessage.objects.get(request=request,kind='supplier_order').encrypted_payload)['text']
        self.assertNotIn('19990',body)
        self.drain(); request.refresh_from_db(); order=self.supplier_order(request)
        order.refresh_from_db(); self.assertEqual(order.price,Decimal('19990.50')); self.assertEqual(order.cost,Decimal('844'))

    def test_retail_new_order_resumes_waiting_price_without_duplicate_request(self):
        request=self.retail_request(price=None)
        self.event('/new_order',chat=-777,kind='supergroup')
        self.assertEqual(CustomerRequest.objects.count(),1)
        self.event('1500',chat=-777,kind='supergroup'); request.refresh_from_db()
        self.assertEqual(request.final_price,Decimal('1500'))

    def test_retail_waiting_price_can_be_cancelled(self):
        request=self.retail_request(price=None); self.callback(request,'cancel')
        request.refresh_from_db(); self.assertEqual(request.state,'cancelled')
        self.event('500',chat=-777,kind='supergroup'); request.refresh_from_db(); self.assertIsNone(request.final_price)

    def test_changed_binding_during_price_input_does_not_block_receiver(self):
        request=self.retail_request(price=None)
        binding=request.chat; binding.is_retail=False; binding.buyer=Buyer.objects.create(name='Rebound synthetic buyer'); binding.save()
        self.event('1500',chat=-777,kind='supergroup'); request.refresh_from_db()
        self.assertIsNone(request.final_price)
        self.assertTrue(CustomerRequestMessage.objects.filter(event_key__startswith='request:price:binding:').exists())

    def empty_account_order(self,request,number='10064'):
        self.event(checklist('● Пустой аккаунт · 83 руб | #'+number,'83').replace('🇷🇺','🇹🇷'),
            sender=55,chat=-100123,kind='supergroup',reply=request.supplier_message_id)
        return DigitalOrder.objects.latest('pk')

    def account_card(self):
        return ('📌 Регион: 🇹🇷 Турция\n💰 Цена покупки: 83 руб\nДата покупки: '+timezone.now().date().isoformat()+
            '\n\nДанные аккаунта:\nАккаунт PlayStation.\nПочта PS: sample@example.invalid\nПароль PS: PansSynthetic\n'
            'Резервные коды:\nAbcDef\nGhiJkl\n----------------\n'
            'Код двух-факторной аутентификации 2FA: SYNTHETICBASE32\nПароль Почта: MailSynthetic\n'
            'Дата рождения PSN: 25.12.2000\nРезервная почта.\nПочта: backup@example.invalid\nПароль: BackupSynthetic\n\n'
            '🔔 По подписке: @YanPtach')

    def test_account_card_without_ready_phrase_completes_known_account_order(self):
        request=self.sent_request('Пустой аккаунт Турция'); order=self.empty_account_order(request)
        checklist_id=order.messages.get(kind='checklist').message_id
        self.event(self.account_card(),sender=55,chat=-100123,kind='supergroup',reply=checklist_id)
        order.refresh_from_db(); request.refresh_from_db()
        self.assertTrue(order.goods_received); self.assertEqual(order.state,'ready'); self.assertEqual(request.result_status,'ready')
        result=decrypt(request.encrypted_result); text='\n'.join(result['parts'])
        for value in ('Почта PlayStation','PansSynthetic','Резервные коды','2FA','MailSynthetic','25.12.2000','backup@example.invalid','BackupSynthetic'):
            self.assertIn(value,text)
        for hidden in ('83 руб','YanPtach','Цена покупки'): self.assertNotIn(hidden,text)
        self.assertEqual(DigitalOrder.objects.count(),1)

    def test_second_supplier_reply_replaces_cancelled_order_before_sale(self):
        from .services import confirm_order

        request = self.sent_request('Пустой аккаунт Турция')
        original = self.empty_account_order(request)
        first_reply = original.messages.get(kind='checklist').message_id
        self.event(self.account_card(), sender=55, chat=-100123, kind='supergroup', reply=first_reply)
        request.refresh_from_db()
        self.assertTrue(service.can_create_sale(request))

        replacement = self.empty_account_order(request, '10065')
        second_reply = replacement.messages.get(kind='checklist').message_id
        self.event(self.account_card().replace('PansSynthetic', 'CorrectSynthetic'),
                   sender=55, chat=-100123, kind='supergroup', reply=second_reply)
        request.refresh_from_db()
        original.refresh_from_db()
        self.assertEqual(request.digital_order_id, original.pk)
        self.assertFalse(service.can_create_sale(request))
        with self.assertRaisesMessage(ValidationError, 'ответил двумя номерами'):
            confirm_order(actor=self.user, order_id=original.pk, revision=original.revision)

        self.event('Заказ #10064 отменён', sender=55, chat=-100123, kind='supergroup')
        request.refresh_from_db()
        self.assertEqual(request.digital_order_id, replacement.pk)
        self.assertEqual(request.state, 'ready')
        self.assertTrue(service.can_create_sale(request))
        self.assertIn('CorrectSynthetic', str(decrypt(request.encrypted_result)))
        self.assertFalse(request.deliveries.filter(kind__in=['customer_result', 'customer_cancel']).exists())

    def test_completed_sale_gets_corrected_delivery_once_without_another_sale(self):
        from django.urls import reverse
        from sales.models import Sale
        from .ingestion import expected_balance
        from .request_replacement import apply_replacement
        from .services import cancel_digital_sale
        from .supplier_accounting import post_replacement_purchase

        request = self.retail_request(text='Пустой аккаунт Турция', price='500')
        self.drain()
        request.refresh_from_db()
        original = self.empty_account_order(request)
        self.event(self.account_card(), sender=55, chat=-100123, kind='supergroup',
                   reply=original.messages.get(kind='checklist').message_id)
        self.callback(request, 'confirm')
        self.drain()
        request.refresh_from_db()
        self.assertEqual(request.result_status, 'delivered')
        sale_id = request.digital_order.sale_id
        sales_count = Sale.objects.count()

        replacement = self.empty_account_order(request, '10065')
        self.event(self.account_card().replace('PansSynthetic', 'CorrectSynthetic'),
                   sender=55, chat=-100123, kind='supergroup',
                   reply=replacement.messages.get(kind='checklist').message_id)
        self.assertIn(request.number, service.menu_payload()['text'])
        self.assertIn('#10065', service.order_card(request)['text'])
        self.assertIsNone(request.deliveries.filter(event_key__contains=':replacement:').first())
        movements = list(BalanceMovement.objects.values_list('pk', 'delta'))
        supplier_balance = self.supplier.balance
        expected_supplier_balance = expected_balance(self.supplier)
        self.callback(request, 'replace', replacement.pk)
        self.assertIn('Замена ожидает выдачи', service.menu_payload()['text'])
        self.drain()
        self.assertFalse(apply_replacement(request_id=request.pk, order_id=replacement.pk, actor=self.user))
        request.refresh_from_db()
        replacement.refresh_from_db()
        self.assertEqual(request.digital_order.sale_id, sale_id)
        self.assertEqual(request.replacement_order_id, replacement.pk)
        self.assertEqual(replacement.state, DigitalOrder.State.REPLACEMENT)
        self.assertEqual(request.result_status, 'delivered')
        menu = service.menu_payload()
        self.assertNotIn(request.number, menu['text'])
        self.assertEqual(menu['reply_markup']['inline_keyboard'], [])
        self.assertEqual(Sale.objects.count(), sales_count)
        posting = BalanceMovement.objects.get(replacement_purchase__order=replacement)
        self.assertEqual((posting.kind, posting.delta, posting.sale_id), ('replacement', Decimal('-83'), sale_id))
        self.assertEqual(post_replacement_purchase(order_id=replacement.pk, actor=self.user), posting)
        self.assertEqual(list(BalanceMovement.objects.exclude(pk=posting.pk).values_list('pk', 'delta')), movements)
        self.assertEqual(self.supplier.balance, supplier_balance - Decimal('83'))
        self.assertEqual(expected_balance(self.supplier), expected_supplier_balance)
        self.assertEqual(request.deliveries.filter(kind='customer_receipt').count(), 1)
        sent = request.deliveries.get(kind='customer_result', event_key__contains=':replacement:')
        self.assertEqual(sent.state, 'sent')
        self.assertIn('CorrectSynthetic', decrypt(sent.encrypted_payload)['text'])
        self.assertNotIn('PansSynthetic', decrypt(sent.encrypted_payload)['text'])

        web = self.client_class()
        web.force_login(self.user)
        dashboard = web.get(reverse('digital_sales:dashboard'), {'q': '10065', 'buyer': 'retail', 'state': 'completed'})
        self.assertEqual([row.pk for row in dashboard.context['orders']], [replacement.pk])
        self.assertContains(dashboard, request.digital_order.sale.visible_id)
        order_page = web.get(reverse('digital_sales:order', args=[replacement.pk]))
        self.assertEqual(order_page.context['sale_order'].pk, original.pk)
        self.assertContains(order_page, 'Розничный покупатель')
        self.assertContains(order_page, 'Списание за закупку по замене')

        cancel_digital_sale(actor=self.user, sale_id=sale_id, comment='Возврат покупателю')
        self.assertEqual(self.supplier.balance, supplier_balance - Decimal('83'))
        self.assertEqual(expected_balance(self.supplier), expected_supplier_balance)

    def test_account_card_without_reply_matches_unique_purchase_cost_region_time(self):
        request=self.sent_request('Пустой аккаунт Турция'); order=self.empty_account_order(request)
        self.event(self.account_card(),sender=55,chat=-100123,kind='supergroup')
        order.refresh_from_db(); self.assertTrue(order.goods_received); self.assertEqual(DigitalOrder.objects.count(),1)

    def test_account_card_support_footer_is_not_part_of_backup_password(self):
        request=self.sent_request('Пустой аккаунт Турция'); order=self.empty_account_order(request)
        text=self.account_card().replace('🔔 По подписке:','📞 Поддержка:')
        self.event(text,sender=55,chat=-100123,kind='supergroup')
        request.refresh_from_db(); order.refresh_from_db()
        self.assertTrue(order.goods_received)
        result='\n'.join(decrypt(request.encrypted_result)['parts'])
        self.assertIn('Пароль резервной почты: BackupSynthetic',result); self.assertNotIn('Поддержка',result)

    def test_audited_manual_account_restoration_allows_sale_only_after_full_validation(self):
        from .ingestion import store_manual_goods,confirm_fulfillment
        request=self.sent_request('Пустой аккаунт Турция'); order=self.empty_account_order(request)
        store_manual_goods(order,self.account_card(),self.user)
        order=confirm_fulfillment(actor=self.user,order_id=order.pk,revision=order.revision)
        request.refresh_from_db(); matching.refresh(request,actor=self.user); request.refresh_from_db()
        self.assertTrue(service.can_create_sale(request)); self.assertIsNone(request.digital_order.sale_id)

    def test_account_card_with_unknown_reference_never_uses_price_fallback(self):
        request=self.sent_request('Пустой аккаунт Турция'); order=self.empty_account_order(request)
        self.event('Заказ #99999\n'+self.account_card(),sender=55,chat=-100123,kind='supergroup')
        order.refresh_from_db(); self.assertFalse(order.goods_received)
        self.assertEqual(DigitalOrder.objects.count(),1)

    def test_complete_account_credentials_prove_account_only_fulfillment_without_status_edit(self):
        request=self.sent_request('Пустой аккаунт Турция')
        text=checklist('● Пустой аккаунт · 83 руб | #10064','83').replace('🇷🇺','🇹🇷')
        self.event(text.replace('✅ Выполнено','🕐 В очереди'),sender=55,chat=-100123,kind='supergroup',reply=request.supplier_message_id)
        order=DigitalOrder.objects.latest('pk'); checklist_id=order.messages.get(kind='checklist').message_id
        self.event(self.account_card(),sender=55,chat=-100123,kind='supergroup',reply=checklist_id)
        order.refresh_from_db(); self.assertTrue(order.goods_received); self.assertTrue(order.checklist_received)
        self.event(text,sender=55,chat=-100123,kind='supergroup')
        order.refresh_from_db(); self.assertTrue(order.goods_received); self.assertEqual(order.state,'ready')

    def test_account_credentials_arriving_before_referenced_checklist_are_reconciled_automatically(self):
        from .models import SupplierMessage,SupplierPurchase,Notification
        request=self.sent_request('Пустой аккаунт Турция')
        self.event(self.account_card(),sender=55,chat=-100123,kind='supergroup',reply=5000)
        data=SupplierMessage.objects.latest('pk')
        self.assertIsNone(data.order_id)
        text=checklist('● Пустой аккаунт · 83 руб | #10064','83').replace('🇷🇺','🇹🇷')
        self.event(text,sender=55,chat=-100123,kind='supergroup',reply=request.supplier_message_id,edit_id=5000)
        request.refresh_from_db(); data.refresh_from_db(); order=request.digital_order
        self.assertEqual(data.order_id,order.pk); self.assertTrue(order.goods_received)
        self.assertEqual(order.state,'ready'); self.assertEqual(request.result_status,'ready')
        self.assertTrue(service.can_create_sale(request))
        result='\n'.join(decrypt(request.encrypted_result)['parts'])
        for field in ('Почта PlayStation','Пароль PlayStation','Резервные коды','2FA','Пароль почты','Дата рождения PSN','Резервная почта','Пароль резервной почты'):
            self.assertIn(field+':',result)
        self.assertFalse(BalanceMovement.objects.filter(kind__in=['sale','reversal']).exists()); self.assertIsNone(order.sale_id)
        self.assertEqual(SupplierPurchase.objects.filter(order=order).count(),1)
        self.assertFalse(Notification.objects.filter(event_key=f'account_unmatched:{data.pk}',state='queued').exists())

    def test_unknown_reply_never_falls_back_to_another_pending_account_with_same_cost(self):
        first=self.sent_request('Пустой аккаунт Турция'); old=self.empty_account_order(first,'10063')
        request=self.sent_request('Пустой аккаунт Турция')
        self.event(self.account_card(),sender=55,chat=-100123,kind='supergroup',reply=5000)
        from .models import SupplierMessage
        data=SupplierMessage.objects.latest('pk'); self.assertIsNone(data.order_id)
        old.refresh_from_db(); self.assertFalse(old.goods_received)
        text=checklist('● Пустой аккаунт · 83 руб | #10064','83').replace('🇷🇺','🇹🇷')
        self.event(text,sender=55,chat=-100123,kind='supergroup',reply=request.supplier_message_id,edit_id=5000)
        data.refresh_from_db(); request.refresh_from_db(); old.refresh_from_db()
        self.assertEqual(data.order_id,request.digital_order_id); self.assertTrue(request.digital_order.goods_received)
        self.assertFalse(old.goods_received)

    def test_account_card_reply_to_original_request_is_reconciled_after_request_links(self):
        request=self.sent_request('Пустой аккаунт Турция')
        self.event(self.account_card(),sender=55,chat=-100123,kind='supergroup',reply=request.supplier_message_id)
        self.empty_account_order(request); request.refresh_from_db()
        self.assertEqual(request.result_status,'ready'); self.assertTrue(request.digital_order.goods_received)

    def test_partial_account_data_does_not_confirm_fulfillment_until_complete_edit(self):
        request=self.sent_request('Пустой аккаунт Турция')
        update=self.event('Данные аккаунта:\nПочта PS: sample@example.invalid',sender=55,chat=-100123,kind='supergroup',reply=5000)
        text=checklist('● Пустой аккаунт · 83 руб | #10064','83').replace('🇷🇺','🇹🇷')
        self.event(text,sender=55,chat=-100123,kind='supergroup',reply=request.supplier_message_id,edit_id=5000)
        request.refresh_from_db(); self.assertFalse(request.digital_order.goods_received)
        self.event(self.account_card(),sender=55,chat=-100123,kind='supergroup',reply=5000,edit_id=update['message']['message_id'])
        request.refresh_from_db(); self.assertTrue(request.digital_order.goods_received)
        self.assertEqual(request.result_status,'ready')

    def test_account_data_does_not_confirm_pending_games_and_subscriptions_bundle(self):
        request=self.sent_request('Новый аккаунт и PS Deluxe 12 мес')
        text=checklist('● Новый аккаунт · 45 руб\n● PS Deluxe 12 мес · 844 руб | #10064','889').replace('✅ Выполнено','🕐 В очереди')
        self.event(text,sender=55,chat=-100123,kind='supergroup',reply=request.supplier_message_id)
        order=DigitalOrder.objects.latest('pk')
        self.event(self.account_card(),sender=55,chat=-100123,kind='supergroup',reply=order.messages.get(kind='checklist').message_id)
        order.refresh_from_db(); self.assertFalse(order.goods_received); self.assertFalse(order.checklist_received)

    def test_ambiguous_account_card_is_preserved_without_empty_order_or_wrong_link(self):
        for number in ('10064','10065'):
            request=self.sent_request('Пустой аккаунт Турция'); self.empty_account_order(request,number)
        self.event(self.account_card(),sender=55,chat=-100123,kind='supergroup')
        from .models import SupplierMessage
        message=SupplierMessage.objects.latest('pk')
        self.assertEqual(message.kind,'data'); self.assertIsNone(message.order_id)
        self.assertEqual(DigitalOrder.objects.count(),2)
        self.assertFalse(DigitalOrder.objects.filter(goods_received=True).exists())

    def test_plain_reply_is_not_fulfillment_but_later_account_data_is(self):
        request=self.sent_request('Пустой аккаунт Турция'); order=self.empty_account_order(request)
        checklist_id=order.messages.get(kind='checklist').message_id
        self.event('завтра сделаем',sender=55,chat=-100123,kind='supergroup',reply=checklist_id)
        order.refresh_from_db(); self.assertFalse(order.goods_received)
        self.event(self.account_card(),sender=55,chat=-100123,kind='supergroup',reply=checklist_id)
        order.refresh_from_db(); self.assertTrue(order.goods_received)

    def test_account_pre_block_preserves_utf16_boundaries_and_excludes_supplier_footer(self):
        from .request_results import credential_blocks,prepare_result
        request=self.sent_request('Пустой аккаунт Турция'); order=self.empty_account_order(request)
        text=self.account_card(); start=text.index('Аккаунт PlayStation.'); end=text.index('\n\n🔔')
        body=text[start:end]
        entity={'type':'pre','offset':len(text[:start].encode('utf-16-le'))//2,'length':len(body.encode('utf-16-le'))//2}
        blocks=credential_blocks({'entities':[entity]},text)
        self.assertEqual(blocks,[body])
        from .models import SupplierMessage
        SupplierMessage.objects.create(supplier=self.supplier,order=order,chat_id=-100123,message_id=9000,
            occurred_at=timezone.now(),kind='data',fingerprint='pre-credentials',parsed={},
            encrypted_payload=encrypt({'text':text,'credential_blocks':blocks}))
        result=prepare_result(order,request.number)
        self.assertIn('BackupSynthetic','\n'.join(result['parts'])); self.assertNotIn('YanPtach','\n'.join(result['parts']))

    def test_untrusted_account_sender_is_quarantined_without_fulfilling_order(self):
        request=self.sent_request('Пустой аккаунт Турция'); order=self.empty_account_order(request)
        self.event(self.account_card(),sender=999,chat=-100123,kind='supergroup')
        from .models import SupplierMessage
        stored=SupplierMessage.objects.latest('pk')
        self.assertTrue(stored.parsed.get('untrusted_sender')); self.assertIsNone(stored.order_id)
        order.refresh_from_db(); self.assertFalse(order.goods_received)

    def test_staff_price_override_survives_later_supplier_account_data(self):
        request=self.retail_request('Пустой аккаунт Турция',price='1500')
        service.approve(request.pk,request.revision,self.user,access=self.access); self.drain(); request.refresh_from_db()
        order=self.empty_account_order(request); order.refresh_from_db(); self.assertEqual(order.price,Decimal('1500'))
        self.callback(request,'price'); self.event('1700',sender=123,chat=123,kind='private')
        self.event(self.account_card(),sender=55,chat=-100123,kind='supergroup')
        order.refresh_from_db(); self.assertEqual(order.price,Decimal('1700')); self.assertEqual(order.cost,Decimal('83'))

    def test_xbox_order_delivers_primary_and_backup_credentials(self):
        request=self.retail_request('Игра Xbox на новый аккаунт')
        service.approve(request.pk,request.revision,self.user,access=self.access); self.drain(); request.refresh_from_db()
        order=self.supplier_order(request,rows='● Новый аккаунт · 45 руб\n● Игра Xbox · 844 руб | #6099',total='889')
        self.event('✅ @GameBAT_Store | Ваш заказ #6099 | 889 руб ✅\n'
            '• Игра Xbox (США) — Synthetic Game 🆕 Новый акк\nДанные аккаунта ниже\n'
            'Логин -- primary@example.invalid\nПароль -- Primary_123!\n\n'
            'Резервная почта.\nПочта: backup@example.invalid\nПароль: Backup_456!',
            sender=55,chat=-100123,kind='supergroup')
        request.refresh_from_db(); self.assertEqual(request.result_status,'ready')
        self.callback(request,'price'); self.event('999',sender=123,chat=123,kind='private'); self.callback(request,'confirm')
        payload=decrypt(CustomerRequestMessage.objects.get(request=request,kind='customer_result').encrypted_payload)
        for field in ('Логин: primary@example.invalid','Пароль: Primary_123!',
            'Резервная почта: backup@example.invalid','Пароль резервной почты: Backup_456!'):
            self.assertIn(field,payload['text'])
        for hidden in ('889','6099','GameBAT_Store'): self.assertNotIn(hidden,payload['text'])
        self.assertEqual(payload['entities'][0]['type'], 'pre')
        self.assertIn('\n\nРезервная почта: backup@example.invalid',payload['text'])

    def test_new_account_cannot_be_sold_with_only_backup_or_no_credentials(self):
        for index,data in enumerate(('', '\nРезервная почта.\nПочта: backup@example.invalid\nПароль: Backup_456!')):
            request=self.retail_request('Новый аккаунт Xbox')
            service.approve(request.pk,request.revision,self.user,access=self.access); self.drain(); request.refresh_from_db()
            number=str(6099+index)
            order=self.supplier_order(request,rows='● Новый аккаунт · 45 руб\n● Игра Xbox · 844 руб | #'+number,total='889')
            self.event('✅ Ваш заказ #'+number+' готов!'+data,sender=55,chat=-100123,kind='supergroup')
            request.refresh_from_db(); self.assertEqual(request.result_status,'review')
            self.assertNotIn(':confirm',str(service.controls(request)['reply_markup']))
            self.callback(request,'confirm'); order.refresh_from_db(); self.assertIsNone(order.sale_id)

    def test_supplementary_backup_data_is_merged_for_one_new_account(self):
        from .request_results import prepare_result
        request=self.sent_request('Новый аккаунт Xbox')
        order=self.supplier_order(request,rows='● Новый аккаунт · 45 руб\n● Игра Xbox · 844 руб | #6099',total='889')
        source=self.event('✅ Ваш заказ #6099 готов!\nЛогин -- main@example.invalid\nПароль -- Main_123!',sender=55,chat=-100123,kind='supergroup')
        self.event('Резервная почта.\nПочта: backup@example.invalid\nПароль: Backup_456!',
            sender=55,chat=-100123,kind='supergroup',reply=source['message']['message_id'])
        result=prepare_result(order,request.number)
        text='\n'.join(result['parts'])
        self.assertIn('main@example.invalid',text); self.assertIn('backup@example.invalid',text)
        self.assertNotIn('Аккаунт 2',text)

    def test_supergroup_original_link_opens_source_message_without_start(self):
        request=self.retail_request()
        request.original_chat_id=-1004370435782; request.original_message_id=11
        self.assertEqual(service.original_link(request),'https://t.me/c/4370435782/11')
        header=service.header(request)
        self.assertIn('https://t.me/c/4370435782/11',header['text'])
        self.assertNotIn('?start=',str(header))

    def test_basic_group_has_honest_callback_instead_of_bot_deep_link(self):
        request=self.request()
        request.original_chat_id=-1001234567
        self.assertIsNone(service.original_link(request))
        self.assertNotIn('?start=',str(service.header(request)))
        self.assertIn('Показать запрос',str(service.header(request)['reply_markup']))

    def test_original_callback_shows_exact_request_without_start_or_state_change(self):
        request=self.request('Synthetic original text')
        revision=request.revision
        outgoing=request.deliveries.filter(kind='supplier_order').count()
        self.callback(request,'original')
        row=CustomerRequestMessage.objects.filter(kind='notice',event_key__startswith='request:original:').get()
        self.assertTrue(decrypt(row.encrypted_payload)['text'].endswith('Synthetic original text'))
        request.refresh_from_db(); self.assertEqual(request.revision,revision)
        self.assertEqual(request.deliveries.filter(kind='supplier_order').count(),outgoing)

    def test_original_callback_still_checks_staff_access(self):
        request=self.request()
        self.event('',sender=987,chat=987,kind='private',data=service.button(request,'Original','original')['callback_data'])
        row=CustomerRequestMessage.objects.filter(chat_id=987).get()
        self.assertNotIn('PS Deluxe',decrypt(row.encrypted_payload)['text'])

    def retail_request(self,text='PS Deluxe 12 мес',*,price='999',legacy=False):
        self.retail_chat,_=BuyerBalanceChat.objects.get_or_create(chat_id=-777,
            defaults={'title':'Розница Подписки','is_retail':True})
        self.event('/new_order',chat=-777,kind='supergroup')
        self.event(text,chat=-777,kind='supergroup')
        request=CustomerRequest.objects.latest('pk')
        if legacy:
            request.state='review'; request.save(update_fields=['state'])
            from .request_models import CustomerRequestPrompt
            prompt=CustomerRequestPrompt.objects.get(price_request=request); prompt.active=False; prompt.save()
        elif price is not None:
            self.event(price,chat=-777,kind='supergroup'); request.refresh_from_db()
        return request

    def test_retail_accepts_same_author_without_creating_buyer_or_balance(self):
        buyers=Buyer.objects.count()
        request=self.retail_request()
        self.assertTrue(request.is_retail); self.assertIsNone(request.buyer_id)
        self.assertEqual(request.buyer_name,'Розница Подписки')
        self.assertEqual(Buyer.objects.count(),buyers)
        self.assertFalse(BalanceMovement.objects.exists())
        self.assertFalse(BalanceChatPublication.objects.filter(chat=self.retail_chat).exists())
        self.assertIn('Розница',service.menu_payload()['reply_markup']['inline_keyboard'][0][0]['text'])

    def test_retail_manual_sale_completes_once_and_delivers_reply_and_receipt_without_balance(self):
        request=self.retail_request()
        service.approve(request.pk,request.revision,self.user,access=self.access); self.drain(); request.refresh_from_db()
        order=self.supplier_order(request)
        self.event('✅ Ваш заказ #6099 готов!\n• PS Deluxe — 🇷🇺 СНГ, 12 мес.',sender=55,chat=-100123,kind='supergroup')
        self.callback(request,'price'); self.event('999',sender=123,chat=123,kind='private')
        update=self.callback(request,'confirm'); accept_update(update,owner=self.owner)
        self.callback(request,'confirm')
        request.refresh_from_db(); order.refresh_from_db()
        self.assertTrue(order.is_retail); self.assertIsNone(order.buyer_id)
        self.assertTrue(order.sale.is_completed); self.assertEqual(order.sale.cash_received_amount,Decimal('999'))
        self.assertEqual(request.state,'completed')
        self.assertFalse(BalanceMovement.objects.filter(buyer__isnull=False).exists())
        self.assertEqual(BalanceMovement.objects.filter(supplier=self.supplier,sale=order.sale).count(),1)
        self.assertFalse(BalanceChatPublication.objects.exists())
        self.assertEqual(CustomerRequestMessage.objects.filter(request=request,kind='customer_receipt').count(),1)
        receipt=decrypt(CustomerRequestMessage.objects.get(request=request,kind='customer_receipt').encrypted_payload)
        self.assertIn('Сумма продажи: 999,00 ₽',receipt['text']); self.assertNotIn('баланс',receipt['text'].lower())
        self.assertEqual(receipt['reply_parameters']['message_id'],request.original_message_id)
        self.drain(); request.refresh_from_db()
        self.assertEqual(request.result_status,'delivered')

    def ready_retail_request(self):
        request=self.retail_request()
        service.approve(request.pk,request.revision,self.user,access=self.access); self.drain(); request.refresh_from_db()
        self.supplier_order(request)
        self.event('✅ Ваш заказ #6099 готов!\n• PS Deluxe — 🇷🇺 СНГ, 12 мес.',sender=55,chat=-100123,kind='supergroup')
        request.refresh_from_db()
        return request

    def test_queued_result_is_checked_again_before_customer_send(self):
        request=self.ready_retail_request()
        self.callback(request,'confirm')
        row=CustomerRequestMessage.objects.get(request=request,kind='customer_result')
        row.encrypted_payload=encrypt({'text':'✅ Заказ\nЛогин: example\nПродавец: PRIVATEVENDOR'})
        row.save(update_fields=['encrypted_payload'])
        self.client.call.reset_mock(); self.drain()
        row.refresh_from_db(); request.refresh_from_db()
        self.assertEqual(row.state,'revoked')
        self.assertEqual(row.error_category,'public_result_blocked')
        self.assertEqual(request.result_status,'delivery_review')
        self.assertNotIn('PRIVATEVENDOR',str(self.client.call.call_args_list))

    def test_sale_clears_opened_controls_and_returns_staff_to_menu_after_delivery(self):
        request=self.ready_retail_request()
        self.callback(request,'open'); self.drain()
        opened=[row.message_id for row in CustomerRequestMessage.objects.filter(request=request,kind='notice',state='sent')
            if delivery.card_type(decrypt(row.encrypted_payload))=='controls']
        self.assertTrue(opened)
        self.callback(request,'confirm')
        completion=CustomerRequestMessage.objects.get(request=request,kind='staff_complete')
        self.assertEqual(completion.chat_id,123); self.assertEqual(completion.state,'waiting')
        self.assertFalse(CustomerRequestMessage.objects.filter(event_key__contains=':completed_menu:').exists())
        self.client.call.reset_mock(); self.drain(); request.refresh_from_db(); completion.refresh_from_db()
        self.assertEqual(request.result_status,'delivered'); self.assertEqual(completion.state,'sent')
        self.assertIn('Продажа создана. Данные отправлены заказчику.',decrypt(completion.encrypted_payload)['text'])
        for message_id in opened:
            edits=[call.args[1] for call in self.client.call.call_args_list
                if call.args[0]=='editMessageText' and call.args[1].get('message_id')==message_id]
            self.assertTrue(edits); self.assertTrue(all(payload['reply_markup']['inline_keyboard']==[] for payload in edits))
        menus=CustomerRequestMessage.objects.filter(event_key__contains=':completed_menu:')
        self.assertEqual(list(menus.values_list('chat_id','state')),[(123,'sent')])
        delivery.delivery_status(request); service.await_staff_completion(request,CustomerRequestStaff.objects.get(access=self.access))
        self.assertEqual(CustomerRequestMessage.objects.filter(kind='staff_complete').count(),1)
        self.assertEqual(menus.count(),1)
        self.assertFalse(CustomerRequestMessage.objects.filter(kind__in=['staff_complete','staff_menu'],chat_id__lt=0).exists())

    def test_uncertain_customer_delivery_never_claims_data_sent_or_opens_completion_menu(self):
        request=self.ready_retail_request(); self.callback(request,'confirm')
        def send(method,payload):
            if method=='sendMessage' and payload['chat_id']==-777:
                raise TelegramError('timeout',uncertain=True)
            return {'message_id':9000+CustomerRequestMessage.objects.filter(state='sent').count()}
        self.client.call.side_effect=send; self.drain(); request.refresh_from_db()
        self.assertEqual(request.result_status,'delivery_uncertain')
        self.assertEqual(CustomerRequestMessage.objects.get(request=request,kind='staff_complete').state,'waiting')
        self.assertFalse(CustomerRequestMessage.objects.filter(event_key__contains=':completed_menu:').exists())
        self.assertEqual(service.controls(request)['reply_markup']['inline_keyboard'],[])

    def test_sale_controls_explain_supplier_review_instead_of_silently_hiding_button(self):
        request=self.ready_retail_request(); order=request.digital_order
        order.review_reason='Изменился состав закупки'; order.state='review'; order.save()
        request.refresh_from_db()
        controls=service.controls(request)
        self.assertIn('Изменился состав закупки',controls['text'])
        self.assertNotIn('Создать продажу',str(controls['reply_markup']))

    def test_retail_automatic_price_uses_retail_markup_and_new_account_fee(self):
        from digital_prices.models import Product,RetailMarkup,RetailPricingSettings,CatalogState
        CatalogState.objects.update_or_create(pk=1,defaults={'revision':7,'source_at':timezone.now()})
        product=Product.objects.create(external_id='retail_deluxe',source_name='PS Deluxe 12 мес',source_type='ps',
            currency='RUB',purchase_cost='844',markup='100',rule='ps_plus_subscription',region='sng',
            last_seen_at=timezone.now(),confirmed_at=timezone.now())
        RetailMarkup.objects.create(product=product,markup='256',edited_by=self.user)
        RetailPricingSettings.objects.update_or_create(pk=1,defaults={'new_account_fee':'150','edited_by':self.user})
        request=self.retail_request('Новый аккаунт, PS Deluxe 12 мес',legacy=True)
        service.approve(request.pk,request.revision,self.user,access=self.access); self.drain(); request.refresh_from_db()
        order=self.supplier_order(request,rows='● Новый аккаунт · 45 руб\n● PS Deluxe 12 Мес. · 844 руб | #6099',total='889')
        self.event('✅ Ваш заказ #6099 готов!\n• PS Deluxe — 🇷🇺 СНГ, 12 мес. 🆕 Новый акк\n'
            'Аккаунт PlayStation. Почта PS: retail@example.invalid Пароль PS: Synthetic_retail!',sender=55,chat=-100123,kind='supergroup')
        order.refresh_from_db(); request.refresh_from_db()
        self.assertEqual(order.price,Decimal('1250')); self.assertEqual(order.price_source,'auto')
        self.assertEqual(order.price_calculation['profile'],'retail')
        self.assertIsNone(order.sale_id)
        self.assertFalse(request.deliveries.filter(kind='customer_result').exists())
        self.assertIn(':confirm',str(service.controls(request)['reply_markup']))
        self.callback(request,'confirm'); order.refresh_from_db()
        self.assertTrue(order.sale.is_completed); self.assertEqual(order.sale.total_amount,Decimal('1250'))
        self.assertFalse(BalanceMovement.objects.filter(buyer__isnull=False).exists())

    def test_retail_menu_and_cancellation_do_not_publish_balance(self):
        request=self.retail_request(price=None)
        delivery.ensure_menus(); self.callback(request,'cancel'); self.drain()
        self.assertTrue(CustomerRequestMessage.objects.filter(kind='customer_menu',chat_id=-777,state='sent').exists())
        self.assertTrue(CustomerRequestMessage.objects.filter(kind='customer_cancel',chat_id=-777,state='sent').exists())
        self.assertFalse(BalanceChatPublication.objects.filter(chat_id=-777).exists())

    def test_changed_retail_binding_blocks_queued_messages(self):
        self.retail_request()
        self.retail_chat.is_retail=False; self.retail_chat.save()
        self.drain()
        self.assertFalse(any(call.args[1]['chat_id']==-777 for call in self.client.call.call_args_list))

    def test_retail_cannot_be_assigned_to_wholesale_buyer_order(self):
        request=self.retail_request()
        service.approve(request.pk,request.revision,self.user,access=self.access)
        order=DigitalOrder.objects.create(supplier=self.supplier,buyer=self.buyer)
        with self.assertRaises(ValidationError): matching.attach(request,order,method='staff',actor=self.user)
        request.refresh_from_db(); self.assertIsNone(request.digital_order_id)

    def test_retail_chat_and_request_cannot_have_buyer_wallet(self):
        from django.db import IntegrityError,transaction
        self.retail_request()
        with self.assertRaises(IntegrityError),transaction.atomic():
            self.retail_chat.buyer=self.buyer; self.retail_chat.save()
        request=CustomerRequest.objects.latest('pk')
        with self.assertRaises(IntegrityError),transaction.atomic():
            request.buyer=self.buyer; request.save()

    def test_owner_cannot_bind_wallet_to_retail_chat(self):
        from .chat_balances import bind_chat_as_owner
        self.retail_request()
        client=Mock(); client.call.return_value={'username':DigitalBot.objects.get(pk=1).username,'id':999}
        with patch('digital_sales.chat_balances._rights',return_value={'status':'administrator'}):
            with self.assertRaisesMessage(ValidationError,'Розничный чат не использует баланс'):
                bind_chat_as_owner(actor=self.user,client=client,chat_id=-777,buyer_id=self.buyer.pk)
        self.retail_chat.refresh_from_db(); self.assertIsNone(self.retail_chat.buyer_id)

    def test_compact_menu_preserves_common_customer_names_and_fits_phone(self):
        from types import SimpleNamespace
        request=self.request()
        for name,short in [('Подписки Играть','Играть'),('Подписки GNS','GNS'),('Подписки PlayBox','PlayBox')]:
            request.buyer_name=name
            label=service.compact_menu_label(request,[SimpleNamespace(number='10009')],'В работе')
            self.assertEqual(label,f'D{request.pk} {short} #10009 ⏳')
        request.buyer_name='🎮'*80; request.pk=123456789
        label=service.compact_menu_label(request,[SimpleNamespace(number='12345678901234567890')]*10,'Отправка требует проверки')
        self.assertLessEqual(len(label.encode('utf-16-le'))//2,32)

    def test_completed_sale_receipt_is_a_snapshot_and_is_not_duplicated(self):
        from .customer_receipts import enqueue_sale_receipt
        from .services import move_balance
        request=self.sent_request(); order=self.supplier_order(request)
        self.event('✅ Ваш заказ #6099 готов!',sender=55,chat=-100123,kind='supergroup')
        self.callback(request,'price'); self.event('999',sender=123,chat=123,kind='private'); self.callback(request,'confirm')
        order.refresh_from_db()
        receipt=BalanceChatPublication.objects.get(event_key=f'buyer:{self.buyer.pk}:sale:{order.sale_id}')
        before=receipt.text
        move_balance(actor=self.user,buyer_id=self.buyer.pk,amount='100',kind='topup',reason='Synthetic deposit')
        enqueue_sale_receipt(self.buyer,sale=order.sale)
        receipt.refresh_from_db()
        self.assertEqual(receipt.text,before)
        self.assertEqual(BalanceChatPublication.objects.filter(event_key=f'buyer:{self.buyer.pk}:sale:{order.sale_id}').count(),1)
        for hidden in ('6099','844','PanYan','Пароль'): self.assertNotIn(hidden,receipt.text)
        self.assertIn('\n-999,00\u00a0₽',receipt.text)
        payload=decrypt(CustomerRequestMessage.objects.get(kind='customer_result').encrypted_payload)
        self.assertEqual(payload['reply_parameters'],{'message_id':request.original_message_id,'allow_sending_without_reply':True})

    def test_review_has_cancel_and_cancel_is_idempotent_without_supplier_send(self):
        request=self.legacy_review_request()
        actions=[button['callback_data'].split(':')[3] for row in service.order_card(request)['reply_markup']['inline_keyboard'] for button in row]
        self.assertIn('cancel',actions)
        self.callback(request,'cancel'); self.callback(request,'cancel')
        request.refresh_from_db()
        self.assertEqual(request.state,'cancelled')
        self.assertEqual(CustomerRequestMessage.objects.filter(kind='customer_cancel').count(),1)
        self.assertFalse(CustomerRequestMessage.objects.filter(kind='supplier_order').exists())
        self.assertEqual(self.buyer.balance,Decimal('0'))

    def test_create_sale_is_hidden_until_fulfillment_and_safe_result(self):
        request=self.sent_request(); self.supplier_order(request)
        request.refresh_from_db()
        self.assertNotIn(':confirm',str(service.controls(request)['reply_markup']))
        self.event('✅ Ваш заказ #6099 готов!\n• PS Deluxe — 🇷🇺 СНГ, 12 мес.',sender=55,chat=-100123,kind='supergroup')
        request.refresh_from_db()
        self.assertIn(':confirm',str(service.controls(request)['reply_markup']))
        request.result_status='review'; request.encrypted_result=''
        self.assertNotIn(':confirm',str(service.controls(request)['reply_markup']))

    def test_menu_includes_supplier_number_and_waiting_then_completed_status(self):
        request=self.sent_request()
        self.event(checklist('● PS Deluxe 12 Мес. · 844 руб | #6099').replace('✅ Выполнено','🕐 В очереди'),
            sender=55,chat=-100123,kind='supergroup',reply=request.supplier_message_id)
        self.event('/menu',sender=123,chat=123,kind='private')
        text=decrypt(CustomerRequestMessage.objects.filter(kind='staff_menu').latest('pk').encrypted_payload)['reply_markup']['inline_keyboard'][0][0]['text']
        self.assertLessEqual(len(text),32); self.assertIn('#6099',text); self.assertIn('🕓',text)
        menu_text=decrypt(CustomerRequestMessage.objects.filter(kind='staff_menu').latest('pk').encrypted_payload)['text']
        self.assertIn(self.buyer.name[:35],menu_text); self.assertIn('В очереди',menu_text)

    def test_sent_request_cannot_be_cancelled_by_old_button(self):
        request=self.sent_request()
        self.callback(request,'cancel')
        request.refresh_from_db()
        self.assertEqual(request.state,'sent')
        self.assertFalse(CustomerRequestMessage.objects.filter(kind='customer_cancel').exists())

    def test_cancelled_request_cannot_be_reopened_by_edit_or_old_accept_button(self):
        request=self.legacy_review_request(); self.callback(request,'cancel'); self.callback(request,'send')
        self.event('Changed description',edit_id=request.original_message_id)
        request.refresh_from_db()
        self.assertEqual(request.state,'cancelled')
        self.assertFalse(CustomerRequestMessage.objects.filter(kind='supplier_order').exists())
        self.event('/menu',sender=123,chat=123,kind='private')
        keyboard=decrypt(CustomerRequestMessage.objects.filter(kind='staff_menu').latest('pk').encrypted_payload)['reply_markup']['inline_keyboard']
        self.assertNotIn(f'dr:{request.pk}:',str(keyboard))
        self.assertEqual(keyboard,[])

    def test_backend_rejects_premature_confirmation_even_with_manual_price(self):
        request=self.sent_request(); order=self.supplier_order(request)
        self.callback(request,'price'); self.event('999',sender=123,chat=123,kind='private')
        self.callback(request,'confirm'); order.refresh_from_db()
        self.assertIsNone(order.sale_id); self.assertEqual(self.buyer.balance,Decimal('0'))

    def test_menu_is_updated_when_supplier_confirms_completion(self):
        request=self.sent_request(); self.supplier_order(request)
        self.event('/menu',sender=123,chat=123,kind='private'); self.drain()
        original=CustomerRequestMessage.objects.filter(kind='staff_menu').latest('pk')
        self.event('✅ Ваш заказ #6099 готов!',sender=55,chat=-100123,kind='supergroup')
        self.drain()
        edits=[call.args[1] for call in self.client.call.call_args_list if call.args[0]=='editMessageText' and call.args[1]['message_id']==original.message_id]
        self.assertIn('✅',str(edits[-1]['reply_markup']))
        self.assertIn('Выполнен',edits[-1]['text'])
        self.assertIn('#6099',str(edits[-1]['reply_markup']))

    def test_old_sent_cards_and_queued_notice_use_current_readiness_rules(self):
        request=self.sent_request(); self.supplier_order(request); request.refresh_from_db(); self.drain()
        legacy={'text':'Old card','reply_markup':{'inline_keyboard':[[service.button(request,'Создать продажу','confirm')]]}}
        service.enqueue('notice','legacy-copy',123,request=request,access=self.access,payload=legacy)
        delivery.refresh_existing_cards(); delivery.refresh_existing_cards()
        self.drain()
        for call in self.client.call.call_args_list:
            if call.args[1].get('text','').startswith(('Old card','Заказ №')):
                self.assertNotIn(':confirm',str(call.args[1].get('reply_markup')))

    def setUp(self):
        self.enterContext(patch('digital_sales.crypto.cipher',return_value=Fernet(Fernet.generate_key())))
        SystemProduct.objects.get_or_create(kind='DIGITAL_PRODUCT')
        self.owner=uuid.uuid4()
        DigitalBot.objects.create(enabled=True,lease_owner=self.owner,lease_until=timezone.now()+timedelta(minutes=3))
        self.supplier=Supplier.objects.create(name='Synthetic supplier',chat_ids=[-100123],sender_ids=[55])
        CustomerRequestConfig.objects.create(enabled=True,supplier=self.supplier,supplier_chat_id=-100123)
        self.buyer=Buyer.objects.create(name='Synthetic customer')
        self.chat=BuyerBalanceChat.objects.create(chat_id=-999,title='Synthetic group',buyer=self.buyer)
        self.user=get_user_model().objects.create_superuser(username='request-staff')
        bot=StaffBot.objects.create(enabled=True)
        self.access=StaffBotAccess.objects.create(bot=bot,user=self.user,allowed=True,telegram_user_id=123)
        CustomerRequestStaff.objects.create(access=self.access,private_chat_id=123)
        self.sequence=0
        self.client=Mock(); self.client.call.side_effect=lambda method,payload:{'message_id':1000+CustomerRequestMessage.objects.filter(state='sent').count()}

    def event(self,text,*,sender=88,chat=-999,kind='group',reply=None,data=None,edit_id=None,entities=None):
        self.sequence+=1
        source={'message_id':edit_id or self.sequence,'date':int(timezone.now().timestamp()),
            'chat':{'id':chat,'type':kind},'from':{'id':sender,'first_name':'Synthetic'},'text':text}
        if reply: source['reply_to_message']={'message_id':reply}
        if entities is not None: source['entities']=entities
        if data:
            update={'update_id':self.sequence,'callback_query':{'id':str(self.sequence),'data':data,'from':{'id':sender},'message':source}}
        else: update={'update_id':self.sequence,'edited_message' if edit_id else 'message':source}
        accept_update(update,owner=self.owner)
        return update

    def request(self,text='PS Deluxe 12 мес'):
        self.event('/new_order'); self.event(text)
        return CustomerRequest.objects.latest('pk')

    def legacy_review_request(self,text='PS Deluxe 12 мес'):
        """Снимок старой заявки до внедрения автоотправки, без выдуманной доставки."""
        with patch.object(service,'send_automatically',side_effect=lambda request_id,revision:
                service.notify_staff(CustomerRequest.objects.get(pk=request_id))):
            return self.request(text)

    def drain(self):
        for unused in range(100):
            if not CustomerRequestMessage.objects.filter(state='queued',next_at__isnull=True).exists(): break
            delivery.publish_one(self.client,self.owner)

    def sent_request(self,text='PS Deluxe 12 мес'):
        request=self.request(text)
        service.approve(request.pk,request.revision,self.user,access=self.access)
        self.drain(); request.refresh_from_db()
        return request

    def callback(self,request,action,arg=''):
        request.refresh_from_db()
        return self.event('',sender=123,chat=123,kind='private',data=service.button(request,'Action',action,arg)['callback_data'])

    def supplier_order(self,request=None,*,reply=True,rows='● PS Deluxe 12 Мес. · 844 руб | #6099',total='844'):
        event=self.event(checklist(rows,total),sender=55,chat=-100123,kind='supergroup',reply=request.supplier_message_id if request and reply else None)
        return DigitalOrder.objects.latest('pk')

    def test_prompt_accepts_only_same_author_and_duplicate_update_is_ignored(self):
        self.event('/new_order')
        self.event('Other user',sender=89)
        self.assertFalse(CustomerRequest.objects.exists())
        update=self.event('PS Deluxe 12 мес')
        accept_update(update,owner=self.owner)
        self.assertEqual(CustomerRequest.objects.count(),1)
        request=CustomerRequest.objects.get()
        self.assertEqual(request.buyer_id,self.buyer.pk)
        self.assertNotIn('PS Deluxe',request.encrypted_text)
        self.assertEqual(CustomerRequestMessage.objects.filter(kind='customer_ack').count(),1)

    def test_each_employee_gets_two_initial_cards_and_original_fallback(self):
        other=get_user_model().objects.create_superuser(username='second-staff')
        access=StaffBotAccess.objects.create(bot=self.access.bot,user=other,allowed=True,telegram_user_id=124)
        CustomerRequestStaff.objects.create(access=access,private_chat_id=124)
        request=self.request()
        self.assertEqual(CustomerRequestMessage.objects.filter(kind='staff_header').count(),2)
        self.assertEqual(CustomerRequestMessage.objects.filter(kind='staff_order').count(),2)
        self.assertIsNone(service.original_link(request))
        self.assertIn(':original',str(service.header(request)['reply_markup']))
        self.assertNotIn('PS Deluxe',service.header(request)['text'])

    def test_approve_and_repeat_create_only_one_supplier_send(self):
        request=self.sent_request()
        service.approve(request.pk,1,self.user,access=self.access)
        self.drain()
        sends=[payload for method,payload in (call.args for call in self.client.call.call_args_list)
               if method=='sendMessage' and payload['chat_id']==-100123]
        self.assertEqual(len(sends),1)
        self.assertEqual(sends[0]['text'],'Номер заказа: '+request.number+'\n\nPS Deluxe 12 мес')

    def test_reply_links_buyer_and_no_customer_result_before_sale(self):
        request=self.sent_request()
        order=self.supplier_order(request)
        request.refresh_from_db(); order.refresh_from_db()
        self.assertEqual(request.digital_order_id,order.pk)
        self.assertEqual(request.match_method,'reply')
        self.assertEqual(order.buyer_id,self.buyer.pk)
        self.assertFalse(CustomerRequestMessage.objects.filter(kind='customer_result').exists())

    def test_unique_composition_matches_without_reply(self):
        request=self.sent_request()
        order=self.supplier_order(request,reply=False)
        request.refresh_from_db()
        self.assertEqual(request.digital_order_id,order.pk)
        self.assertEqual(request.match_method,'composition')

    def test_ambiguous_composition_never_guesses(self):
        first=self.sent_request(); second=self.sent_request()
        self.supplier_order(reply=False)
        first.refresh_from_db(); second.refresh_from_db()
        self.assertIsNone(first.digital_order_id); self.assertIsNone(second.digital_order_id)

    def test_different_duration_or_extra_game_is_not_same_composition(self):
        request=self.sent_request('PS Deluxe 12 мес и UFC 6')
        order=self.supplier_order(reply=False)
        self.assertFalse(matching.composition_matches(request,order))
        request.encrypted_text=encrypt({'text':'PS Deluxe 1 мес'})
        for message in CustomerRequestMessage.objects.filter(request=request,kind='supplier_order'):
            message.encrypted_payload=encrypt({'text':'PS Deluxe 1 мес'}); message.save()
        self.assertFalse(matching.composition_matches(request,order))

    def test_revoked_staff_cannot_send_queued_order(self):
        request=self.legacy_review_request(); service.approve(request.pk,request.revision,self.user,access=self.access)
        self.access.allowed=False; self.access.save()
        self.drain()
        self.assertFalse(any(call.args[1]['chat_id']==-100123 for call in self.client.call.call_args_list))
        self.assertEqual(CustomerRequestMessage.objects.get(kind='supplier_order').state,'revoked')

    def test_timeout_is_uncertain_and_restart_does_not_resend(self):
        request=self.request(); service.approve(request.pk,request.revision,self.user,access=self.access)
        def call(method,payload):
            if payload['chat_id']==-100123: raise TelegramError('timeout',uncertain=True)
            return {'message_id':1000}
        self.client.call.side_effect=call
        self.drain(); delivery.recover(self.owner); self.drain()
        request.refresh_from_db()
        self.assertEqual(request.state,'send_uncertain')
        self.assertEqual(sum(call.args[1]['chat_id']==-100123 for call in self.client.call.call_args_list),1)

    def test_recover_interrupted_send_never_requeues_it(self):
        request=self.request(); service.approve(request.pk,request.revision,self.user,access=self.access)
        row=CustomerRequestMessage.objects.get(kind='supplier_order'); row.state='sending'; row.owner=self.owner; row.save()
        delivery.recover(self.owner); delivery.recover(self.owner)
        row.refresh_from_db(); request.refresh_from_db()
        self.assertEqual(row.state,'uncertain'); self.assertEqual(request.state,'send_uncertain')

    def test_changed_binding_cancels_customer_messages(self):
        self.request()
        self.chat.buyer=Buyer.objects.create(name='Other buyer'); self.chat.save()
        self.drain()
        self.assertFalse(any(call.args[1]['chat_id']==-999 for call in self.client.call.call_args_list))

    def test_unauthorized_private_user_cannot_open_original(self):
        request=self.request()
        self.event('/start request_'+str(request.pk),sender=987,chat=987,kind='private')
        messages=CustomerRequestMessage.objects.filter(chat_id=987)
        self.assertEqual(messages.count(),1)
        self.assertNotIn('PS Deluxe',decrypt(messages.get().encrypted_payload)['text'])

    def test_legacy_manual_send_requires_approval_after_edit(self):
        request=self.legacy_review_request(); service.approve(request.pk,request.revision,self.user,access=self.access)
        self.event('PS Extra 12 мес',edit_id=request.original_message_id)
        self.drain(); request.refresh_from_db()
        self.assertEqual(request.state,'review')
        self.assertFalse(any(call.args[1]['chat_id']==-100123 for call in self.client.call.call_args_list))

    def test_manual_price_completes_once_and_releases_sanitized_result_without_confirmation(self):
        request=self.sent_request()
        order=self.supplier_order(request)
        self.event('✅ @GameBAT_Store | Ваш заказ #6099 готов! ✅\n• PS Deluxe — 🇷🇺 СНГ, 12 мес.\nПо вопросам @YanPtach',sender=55,chat=-100123,kind='supergroup')
        self.callback(request,'price')
        update=self.event('999',sender=123,chat=123,kind='private')
        request.refresh_from_db(); order.refresh_from_db()
        self.assertEqual(order.price,Decimal('999'))
        self.assertEqual(request.state,'completed')
        self.assertTrue(order.sale.is_completed)
        self.assertEqual(self.buyer.balance,Decimal('-999'))
        accept_update(update,owner=self.owner)
        self.callback(request,'confirm')
        self.assertEqual(BalanceMovement.objects.filter(buyer=self.buyer).count(),1)
        receipts=BalanceChatPublication.objects.filter(event_key__contains='sale:')
        self.assertEqual(receipts.count(),1)
        self.assertIn(request.number,receipts.get().text)
        self.assertIn('Сумма продажи: 999,00 ₽',receipts.get().text)
        self.assertIn('\n-999,00\u00a0₽',receipts.get().text)
        results=CustomerRequestMessage.objects.filter(kind='customer_result')
        self.assertEqual(results.count(),1)
        text=decrypt(results.get().encrypted_payload)['text']
        self.assertEqual(decrypt(results.get().encrypted_payload)['reply_parameters']['message_id'],request.original_message_id)
        self.assertIn(request.number,text)
        for private in ('6099','844','YanPtach','GameBAT_Store','supplier'): self.assertNotIn(private,text)

    def test_personal_price_completes_and_queues_delivery_without_confirmation(self):
        from digital_prices.models import Product,BuyerMarkup,CatalogState
        CatalogState.objects.update_or_create(pk=1,defaults={'revision':7,'source_at':timezone.now()})
        product=Product.objects.create(external_id='synthetic_deluxe',source_name='PS Deluxe 12 мес',source_type='ps',
            currency='RUB',purchase_cost='844',markup='100',rule='ps_plus_subscription',region='sng',
            last_seen_at=timezone.now(),confirmed_at=timezone.now())
        BuyerMarkup.objects.create(buyer=self.buyer,product=product,markup='256',edited_by=self.user)
        request=self.sent_request()
        order=self.supplier_order(request)
        self.assertIsNone(order.sale_id)
        update=self.event('✅ Ваш заказ #6099 готов!\n• PS Deluxe — 🇷🇺 СНГ, 12 мес.',sender=55,chat=-100123,kind='supergroup')
        accept_update(update,owner=self.owner)
        order.refresh_from_db(); request.refresh_from_db()
        self.assertEqual(order.price,Decimal('1100')); self.assertEqual(order.price_source,'auto')
        self.assertTrue(order.sale.is_completed)
        self.assertEqual(self.buyer.balance,Decimal('-1100'))
        self.assertEqual(request.deliveries.filter(kind='customer_result',state='queued',chat_id=self.chat.pk).count(),1)
        self.assertEqual(order.audit.filter(kind='customer_request_auto_sale').count(),1)

    def test_price_saved_in_crm_before_supplier_data_completes_on_receipt(self):
        from .services import save_customer_draft

        request=self.sent_request('Пустой аккаунт Турция')
        order=self.empty_account_order(request)
        order=save_customer_draft(actor=self.user,order_id=order.pk,revision=order.revision,
            buyer_id=self.buyer.pk,price='500')
        self.assertIsNone(order.sale_id)
        self.assertFalse(request.deliveries.filter(kind='customer_result').exists())
        self.event(self.account_card(),sender=55,chat=-100123,kind='supergroup',
            reply=order.messages.get(kind='checklist').message_id)
        order.refresh_from_db(); request.refresh_from_db()
        self.assertEqual(request.state,'completed')
        self.assertEqual(order.sale.total_amount,Decimal('500'))
        self.assertIn('PansSynthetic',decrypt(request.deliveries.get(kind='customer_result').encrypted_payload)['text'])

    def test_manual_price_cannot_auto_complete_when_buyer_chat_binding_changed(self):
        from .services import save_customer_draft

        request=self.sent_request()
        order=self.supplier_order(request)
        self.event('✅ Ваш заказ #6099 готов!\n• PS Deluxe — 🇷🇺 СНГ, 12 мес.',sender=55,chat=-100123,kind='supergroup')
        order.refresh_from_db()
        self.chat.buyer=Buyer.objects.create(name='Other buyer')
        self.chat.save(update_fields=['buyer'])
        order=save_customer_draft(actor=self.user,order_id=order.pk,revision=order.revision,
            buyer_id=self.buyer.pk,price='999')
        self.assertEqual(order.price,Decimal('999'))
        self.assertIsNone(order.sale_id)
        self.assertFalse(request.deliveries.filter(kind='customer_result').exists())

    def test_credentials_released_only_after_sale_without_supplier_header(self):
        request=self.sent_request()
        order=self.supplier_order(request)
        self.event('✅ @GameBAT_Store | Ваш заказ #6099 | 844 руб ✅\n'
            '• PS Deluxe — 🇷🇺 СНГ, 12 мес.\nДанные аккаунта ниже\n'
            'Аккаунт PlayStation. Почта PS: example@example.invalid Пароль PS: Synthetic_123!',
            sender=55,chat=-100123,kind='supergroup')
        self.assertFalse(CustomerRequestMessage.objects.filter(kind='customer_result').exists())
        self.callback(request,'price'); self.event('999',sender=123,chat=123,kind='private')
        text=decrypt(CustomerRequestMessage.objects.get(kind='customer_result').encrypted_payload)['text']
        self.assertIn('Synthetic_123!',text); self.assertIn(request.number,text)
        for private in ('GameBAT_Store','6099','844','руб','PanYan'): self.assertNotIn(private,text)

    def test_rate_limit_retries_definite_refusal_only(self):
        request=self.request(); service.approve(request.pk,request.revision,self.user,access=self.access)
        self.client.call.side_effect=lambda method,payload: (_ for _ in ()).throw(TelegramError('rate_limited')) if payload['chat_id']==-100123 else {'message_id':1000}
        self.drain()
        row=CustomerRequestMessage.objects.get(kind='supplier_order')
        self.assertEqual(row.state,'queued'); self.assertIsNotNone(row.next_at)
        row.next_at=None; row.save()
        self.client.call.side_effect=lambda method,payload:{'message_id':1001}
        self.drain(); request.refresh_from_db()
        self.assertEqual(request.state,'sent')

    def test_unknown_owner_cannot_claim_or_send(self):
        self.request(); delivery.publish_one(self.client,uuid.uuid4())
        self.client.call.assert_not_called()

    def test_open_saved_original_produces_visible_reply_even_after_initial_delivery(self):
        request=self.request(); self.drain()
        self.event('/start request_'+str(request.pk),sender=123,chat=123,kind='private')
        row=CustomerRequestMessage.objects.filter(kind='notice',chat_id=123).last()
        self.assertIn('PS Deluxe 12 мес',decrypt(row.encrypted_payload)['text'])

    def test_unrelated_old_edit_cannot_fill_pending_prompt(self):
        self.event('/new_order')
        self.event('Old unrelated message',edit_id=799)
        self.assertFalse(CustomerRequest.objects.exists())

    def test_group_button_and_commands_do_not_submit_supplier_order(self):
        delivery.ensure_menus(); delivery.ensure_menus()
        self.assertEqual(CustomerRequestMessage.objects.filter(kind='customer_menu').count(),1)
        payload=decrypt(CustomerRequestMessage.objects.get(kind='customer_menu').encrypted_payload)
        self.assertEqual(payload['reply_markup']['keyboard'][0][0]['text'],'Новый заказ')
        delivery.configure_commands(self.client)
        self.assertEqual([call.args[0] for call in self.client.call.call_args_list],['setMyCommands','setMyCommands','setChatMenuButton'])
        self.assertFalse(CustomerRequestMessage.objects.filter(kind='supplier_order').exists())

    def test_staff_sessions_use_existing_crm_grants_only(self):
        CustomerRequestStaff.objects.all().delete()
        service.ensure_staff(); service.ensure_staff()
        self.assertEqual(CustomerRequestStaff.objects.count(),1)
        self.assertEqual(CustomerRequestStaff.objects.get().access_id,self.access.pk)
        self.access.allowed=False; self.access.save()
        self.assertRaisesMessage(PermissionDenied,'Нет доступа',service.staff_access,123,secrets=True)

    def test_unknown_result_cannot_create_sale_or_debit_buyer(self):
        from .models import SupplierMessage
        request=self.sent_request(); order=self.supplier_order(request)
        self.event('✅ Ваш заказ #6099 готов!',sender=55,chat=-100123,kind='supergroup')
        SupplierMessage.objects.create(supplier=self.supplier,order=order,chat_id=-100123,message_id=8888,
            occurred_at=timezone.now(),kind='data',fingerprint='unknown-result',parsed={},
            encrypted_payload=encrypt({'text':'SYNTHETIC_UNLABELLED_ACCOUNT_DATA'}))
        self.callback(request,'price'); self.event('999',sender=123,chat=123,kind='private')
        self.callback(request,'confirm'); order.refresh_from_db()
        self.assertIsNone(order.sale_id)
        self.assertEqual(self.buyer.balance,Decimal('0'))
        self.assertFalse(CustomerRequestMessage.objects.filter(kind='customer_result').exists())

    def test_failed_link_does_not_reserve_another_buyers_order(self):
        request=self.sent_request()
        order=DigitalOrder.objects.create(supplier=self.supplier,buyer=Buyer.objects.create(name='Different buyer'))
        with self.assertRaises(ValidationError): matching.attach(request,order,method='staff',actor=self.user)
        request.refresh_from_db()
        self.assertIsNone(request.digital_order_id)


class CustomerResultTests(SimpleTestCase):
    def test_xbox_separators_preserve_primary_and_backup_fields(self):
        for separator in (':','--','-','—','–','=','==','->'):
            with self.subTest(separator=separator):
                fields=account_values('Логин '+separator+' main@example.invalid\nПароль '+separator+' A-b_c:9!\n\n'
                    'Резервная почта.\nПочта: backup@example.invalid\nПароль: Other_123!')
                self.assertEqual(fields,('Логин: main@example.invalid','Пароль: A-b_c:9!',
                    'Резервная почта: backup@example.invalid','Пароль резервной почты: Other_123!'))

    def test_unrecognized_primary_field_cannot_be_silently_skipped(self):
        with self.assertRaises(ValidationError):
            account_values('Логин >>> main@example.invalid\nПароль: Primary_123!\nРезервная почта.\n'
                'Почта: backup@example.invalid\nПароль: Backup_456!')

    def test_account_paragraph_preserves_credentials_without_supplier_header(self):
        values=account_values('Аккаунт PlayStation. Почта PS: sample@example.invalid Пароль PS: Secret_123! '
            'Резервные коды: Abcdef GhiJkl __________________ Код двух-факторной аутентификации 2FA: ABCDEFGHIJKLMNOP '
            'Пароль Почта: Mail_123 Дата рождения PSN: 01.01.1990 '
            'Резервная почта. Почта: backup@example.invalid Пароль: Backup_456')
        self.assertIn('Пароль PlayStation: Secret_123!',values)
        self.assertIn('Резервные коды: Abcdef GhiJkl',values)
        self.assertIn('Пароль резервной почты: Backup_456',values)

    def test_supplier_cost_link_or_support_cannot_be_customer_result(self):
        for body in ('Почта PS: sample@example.invalid Пароль PS: 500 руб',
                     'Почта PS: sample@example.invalid Пароль PS: https://yanstore.invalid/',
                     'Почта PS: sample@example.invalid Пароль PS: Secret\nПо вопросам @YanPtach'):
            with self.assertRaises(ValidationError): account_values(body)
