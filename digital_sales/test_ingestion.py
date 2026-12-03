from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from .models import (DigitalBot, Supplier, DigitalOrder, SupplierMessage, BalanceObservation,
                     SupplierPurchase, Buyer, Notification, AuditEvent)
from .ingestion import accept_update, expected_balance
from .test_parser import checklist
from .services import manual_sale
import uuid


class IngestionTests(TestCase):
    def test_compact_ready_before_checklist_and_repeated_message_keep_one_order(self):
        ready=self.event('✅ @GameBAT_Store | #6099 готов | Показать ✅')
        order=accept_update(ready)
        self.assertTrue(order.goods_received); self.assertFalse(order.checklist_received)
        repeated=accept_update(ready)
        self.assertIsNone(repeated)  # Уже подтверждённый update не обрабатывается повторно.
        self.assertEqual(DigitalOrder.objects.count(),1)
        result=accept_update(self.event(checklist()))
        self.assertEqual(result.pk,order.pk); self.assertEqual(result.state,'ready')
        self.assertEqual(SupplierPurchase.objects.count(),1); self.assertEqual(DigitalOrder.objects.count(),1)

    def test_compact_ready_group_must_match_confirmed_composition(self):
        order=accept_update(self.event(checklist('● A · 100 руб | #6099\n● B · 200 руб | #6100','300')))
        result=accept_update(self.event('✅ @GameBAT_Store | #6099+2 готовы | Показать ✅'))
        self.assertEqual(result.pk,order.pk); self.assertFalse(result.goods_received)
        self.assertEqual(result.state,'review')

    def test_compact_recovery_does_not_trust_wrong_number_sender_or_obsolete_version(self):
        from .crypto import encrypt
        from .recovery import recover_lifecycle_message
        from django.core.exceptions import ValidationError
        user=get_user_model().objects.create_superuser(username='recover-ready')
        order=accept_update(self.event(checklist()))
        source=order.messages.get()
        message=SupplierMessage.objects.create(supplier=source.supplier,order=order,chat_id=source.chat_id,
            message_id=source.message_id+100,kind='data',sender_id=source.sender_id,occurred_at=timezone.now(),
            encrypted_payload=encrypt({'text':'✅ @GameBAT_Store | #6098 готов | Показать ✅'}),fingerprint='ready-wrong')
        with self.assertRaises(ValidationError): recover_lifecycle_message(actor=user,message_id=message.pk)
        message.encrypted_payload=encrypt({'text':'✅ @GameBAT_Store | #6099 готов | Показать ✅'})
        message.sender_id=999999; message.save()
        with self.assertRaises(ValidationError): recover_lifecycle_message(actor=user,message_id=message.pk)
        message.sender_id=source.sender_id; message.save()
        SupplierMessage.objects.create(supplier=source.supplier,order=order,chat_id=source.chat_id,
            message_id=message.message_id,edit_version=1,kind='data',sender_id=source.sender_id,occurred_at=timezone.now(),
            encrypted_payload=encrypt({'text':'Ошибка, пока в работе'}),fingerprint='ready-obsolete')
        with self.assertRaises(ValidationError): recover_lifecycle_message(actor=user,message_id=message.pk)
        order.refresh_from_db(); self.assertFalse(order.goods_received)

    def test_recovery_links_legacy_empty_cancellation_to_already_ignored_original(self):
        from .services import ignore_incoming_order
        from .recovery import recover_lifecycle_message
        user = get_user_model().objects.create_superuser(username='recover-cancellation')
        original = accept_update(self.event(checklist()))
        ignore_incoming_order(actor=user, order_id=original.pk, revision=original.revision)
        with patch('digital_sales.ingestion.parse', return_value=None):
            empty = accept_update(self.event('❌ @GameBAT_Store | Заказ #6099 отменён'))
        message = SupplierMessage.objects.get(order=empty)
        result = recover_lifecycle_message(actor=user, message_id=message.pk)
        self.assertEqual(result.pk, original.pk)
        empty.refresh_from_db()
        message.refresh_from_db()
        self.assertTrue(empty.processing_stopped)
        self.assertEqual(message.order_id, original.pk)
        self.assertEqual(message.kind, 'cancelled')
        self.assertEqual(DigitalOrder.objects.count(), 2)
        self.assertEqual(SupplierPurchase.objects.count(), 1)

    def test_recovery_clears_only_waiting_warning_without_confirming_purchase(self):
        from .recovery import recover_lifecycle_message
        user = get_user_model().objects.create_superuser(username='recover-waiting')
        order = accept_update(self.event(checklist().replace('✅ Выполнено', '⏳ В работе')))
        order.state, order.review_reason = 'review', 'Нет выполненного статуса'
        order.save(update_fields=['state', 'review_reason'])
        result = recover_lifecycle_message(actor=user, message_id=order.messages.get().pk)
        self.assertEqual(result.state, 'goods')
        self.assertEqual(result.review_reason, '')
        self.assertFalse(result.checklist_received)
        self.assertFalse(SupplierPurchase.objects.exists())

    def test_partial_cancellation_of_group_requires_review(self):
        order = accept_update(self.event(checklist('● A · 100 руб | #6099\n● B · 200 руб | #6100', '300')))
        result = accept_update(self.event('❌ @GameBAT_Store | Заказ #6099 отменён'))
        self.assertEqual(result.pk, order.pk)
        self.assertEqual(result.state, 'review')
        self.assertIn('части группы', result.review_reason)
        self.assertFalse(result.processing_stopped)

    def test_cancellation_links_original_order_without_empty_review_or_money(self):
        from .models import BalanceMovement
        order = accept_update(self.event(checklist()))
        movements = list(BalanceMovement.objects.values_list('pk', 'delta'))
        result = accept_update(self.event('❌ @GameBAT_Store | Заказ #6099 отменён\n💰 Сумма заказа возвращена на баланс'))
        self.assertEqual(result.pk, order.pk)
        self.assertEqual(DigitalOrder.objects.count(), 1)
        self.assertEqual(result.state, 'cancelled')
        self.assertEqual(result.cost, Decimal('844'))
        self.assertEqual(SupplierPurchase.objects.get(order=order).amount, Decimal('844'))
        self.assertEqual(list(BalanceMovement.objects.values_list('pk', 'delta')), movements)
        self.assertEqual(expected_balance(self.supplier), self.supplier.balance)

    def test_queue_and_work_are_normal_waiting_without_confirmed_purchase(self):
        for index, status in enumerate(('🕐 В очереди', '⏳ В работе', '⏳ Ожидается')):
            original = self.event(checklist().replace('✅ Выполнено', status).replace('#6099', f'#{6000+index}'))
            order = accept_update(original)
            self.assertEqual(order.state, 'goods')
            self.assertEqual(order.review_reason, '')
            self.assertFalse(order.checklist_received)
            self.assertFalse(SupplierPurchase.objects.filter(order=order).exists())

    def test_edited_cancellation_does_not_report_changed_purchase(self):
        original = self.event(checklist())
        order = accept_update(original)
        result = accept_update({'update_id': 2, 'edited_message': dict(original['message'],
            text=checklist().replace('✅ Выполнено', '❌ Отмена'), edit_date=int(timezone.now().timestamp())+10)})
        self.assertEqual(result.pk, order.pk)
        self.assertEqual(result.state, 'cancelled')
        self.assertEqual(result.cost, Decimal('844'))
        self.assertEqual(SupplierPurchase.objects.count(), 1)

    def test_cancellation_after_sale_requires_review_without_automatic_reversal(self):
        user = get_user_model().objects.create_superuser(username='cancel-after-sale')
        buyer = Buyer.objects.create(name='Synthetic buyer')
        sale = manual_sale(actor=user, supplier_id=self.supplier.pk, buyer_id=buyer.pk,
            items=[{'name':'Confirmed', 'cost':'10', 'number':'6099'}], numbers=['6099'],
            price='20', creation_key=uuid.uuid4())
        result = accept_update(self.event('❌ @GameBAT_Store | Заказ #6099 отменён'))
        self.assertEqual(result.sale_id, sale.pk)
        self.assertFalse(result.processing_stopped)
        sale.refresh_from_db()
        self.assertFalse(sale.is_cancelled)
        self.assertIn('отмен', result.review_reason.lower())

    def test_distinct_edits_in_one_second_are_not_silently_discarded(self):
        stamp = int(timezone.now().timestamp())+10
        original = self.event('⏳ Заказ #6099 принят в работу! ⏳', edit_date=stamp)
        order = accept_update(original)
        edited = {'update_id':2, 'edited_message':dict(original['message'], text=checklist(), edit_date=stamp)}
        result = accept_update(edited)
        self.assertIsNotNone(result)
        self.assertEqual(result.pk, order.pk)
        self.assertEqual(result.cost, Decimal('844'))
        self.assertTrue(result.checklist_received)
        self.assertEqual(result.review_reason, '')
        self.assertEqual(SupplierMessage.objects.filter(order=order).count(), 2)
        self.assertTrue(AuditEvent.objects.filter(kind='message_edit_collision').exists())
        self.assertEqual(SupplierPurchase.objects.filter(order=order).count(), 1)
        self.assertEqual(accept_update(edited), None)  # Тот же update уже подтверждён.

    def test_accepted_then_checklist_edit_is_expected_progression(self):
        original = self.event('⏳ Заказ #6099 принят в работу! ⏳')
        order = accept_update(original)
        self.assertEqual(list(order.references.values_list('number', flat=True)), ['6099'])
        self.assertFalse(SupplierPurchase.objects.exists())
        self.assertFalse(order.checklist_received)
        self.assertEqual(order.review_reason, '')
        result = accept_update({'update_id': 2, 'edited_message': dict(original['message'],
            text=checklist(), edit_date=int(timezone.now().timestamp())+10)})
        self.assertEqual(result.pk, order.pk)
        self.assertEqual(result.cost, Decimal('844'))
        self.assertTrue(result.checklist_received)
        self.assertFalse(result.goods_received)
        self.assertEqual(result.review_reason, '')
        self.assertEqual(SupplierPurchase.objects.filter(order=order).count(), 1)

    def test_legacy_unparsed_accepted_message_can_progress_to_valid_checklist(self):
        with patch('digital_sales.ingestion.parse', return_value=None):
            original = self.event('⏳ Заказ #6099 принят в работу! ⏳')
            order = accept_update(original)
        self.assertEqual(order.state, 'review')
        result = accept_update({'update_id': 2, 'edited_message': dict(original['message'],
            text=checklist(), edit_date=int(timezone.now().timestamp())+10)})
        self.assertEqual(result.pk, order.pk)
        self.assertEqual(result.review_reason, '')
        self.assertTrue(result.checklist_received)
        self.assertFalse(result.goods_received)

    def test_accepted_order_number_change_still_requires_review(self):
        original = self.event('⏳ Заказ #1234 принят в работу! ⏳')
        order = accept_update(original)
        result = accept_update({'update_id': 2, 'edited_message': dict(original['message'],
            text=checklist(), edit_date=int(timezone.now().timestamp())+10)})
        self.assertEqual(result.pk, order.pk)
        self.assertEqual(result.state, 'review')
        self.assertTrue(result.review_reason)

    def test_grouped_pending_progresses_to_checklist_and_fulfillment_without_stale_review(self):
        original=self.event('⏳ Заказ #6099+1 принят в работу! ⏳')
        order=accept_update(original)
        self.assertFalse(order.review_reason)
        text=checklist('● PS Deluxe 12 мес · 100 руб | #6099\n● Synthetic Game · 200 руб | #7011','300')
        waiting=text.replace('Статус: ✅ Выполнено','Статус: 🕐 В очереди')
        for update_id,body in ((2,waiting),(3,text)):
            order=accept_update({'update_id':update_id,'edited_message':dict(original['message'],text=body,edit_date=update_id)})
        ready=dict(original['message'],message_id=900,text='✅ Ваш заказ #6099+1 готов! ✅')
        order=accept_update({'update_id':4,'message':ready})
        self.assertEqual(order.state,'ready'); self.assertFalse(order.review_reason)
        self.assertTrue(order.goods_received); self.assertEqual(order.references.count(),2)

    def test_grouped_pending_with_wrong_group_size_still_requires_review(self):
        original=self.event('⏳ Заказ #6099+1 принят в работу! ⏳'); accept_update(original)
        order=accept_update({'update_id':2,'edited_message':dict(original['message'],text=checklist(),edit_date=2)})
        self.assertTrue(order.review_reason)

    def test_legacy_grouped_pending_is_resolved_by_matching_checklist(self):
        with patch('digital_sales.ingestion.parse',return_value=None):
            original=self.event('⏳ Заказ #6099+1 принят в работу! ⏳'); accept_update(original)
        text=checklist('● PS Deluxe 12 мес · 100 руб | #6099\n● Synthetic Game · 200 руб | #7011','300')
        order=accept_update({'update_id':2,'edited_message':dict(original['message'],text=text,edit_date=2)})
        self.assertFalse(order.review_reason); self.assertTrue(order.checklist_received)

    def test_unrecognized_order_is_preserved_for_review_without_purchase(self):
        from .crypto import decrypt
        text = 'Чеклист заказа\n● Synthetic product — цена уточняется\nСтатус: ожидается'
        order = accept_update(self.event(text))
        self.assertIsNotNone(order)
        self.assertEqual(order.state, 'review')
        self.assertFalse(order.checklist_received)
        self.assertFalse(SupplierPurchase.objects.exists())
        message = SupplierMessage.objects.get(order=order)
        self.assertEqual(decrypt(message.encrypted_payload)['text'], text)
        self.assertEqual(accept_update(self.event(text)).pk, order.pk)
        self.assertEqual(DigitalOrder.objects.count(), 1)

    def test_invalid_checklist_amount_does_not_block_following_updates(self):
        too_large = '1000000000000000000'
        order = accept_update(self.event(checklist('● Invalid · ' + too_large + ' руб | #9911', too_large)))
        self.assertEqual(order.state, 'review')
        self.assertFalse(SupplierPurchase.objects.exists())
        valid = accept_update(self.event(checklist()))
        self.assertNotEqual(valid.pk, order.pk)
        self.assertEqual(valid.cost, Decimal('844'))
        self.bot.refresh_from_db()
        self.assertEqual(self.bot.next_update_id, 3)

    def test_staff_can_recover_verified_supplier_forward_without_duplicate_purchase(self):
        from telegram_bots.models import StaffBot, StaffBotAccess
        user = get_user_model().objects.create_superuser(username='forward-recovery')
        bot = StaffBot.objects.create(enabled=True)
        access = StaffBotAccess.objects.create(bot=bot, user=user, allowed=True, telegram_user_id=77)
        origin = {'type': 'user', 'date': int(timezone.now().timestamp()),
                  'sender_user': {'id': 55, 'is_bot': True}}
        source = {'id': 77, 'is_bot': False}
        result = accept_update(self.event(checklist(), **{'from': source, 'forward_origin': origin}))
        self.assertIsNotNone(result)
        self.assertEqual(result.cost, Decimal('844'))
        self.assertTrue(result.checklist_received)
        recovered = accept_update(self.event('✅ Ваш заказ #6099 готов!',
            **{'from': source, 'forward_origin': origin}))
        self.assertEqual(recovered.pk, result.pk)
        self.assertEqual(recovered.state, 'ready')
        duplicate = accept_update(self.event(checklist(), **{'from': source, 'forward_origin': origin}))
        self.assertEqual(duplicate.pk, result.pk)
        self.assertEqual(SupplierPurchase.objects.filter(order=result).count(), 1)
        access.allowed = False
        access.save(update_fields=['allowed'])
        self.assertIsNone(accept_update(self.event(checklist().replace('#6099', '#7000'),
            **{'from': source, 'forward_origin': origin})))

    def test_forward_recovery_rejects_unknown_origin_staff_or_destination(self):
        from telegram_bots.models import StaffBot, StaffBotAccess
        user = get_user_model().objects.create_superuser(username='forward-rejected')
        bot = StaffBot.objects.create(enabled=True)
        StaffBotAccess.objects.create(bot=bot, user=user, allowed=True, telegram_user_id=77)
        origin = {'type': 'user', 'date': int(timezone.now().timestamp()), 'sender_user': {'id': 55}}
        cases = [
            {'from': {'id': 78}, 'forward_origin': origin},
            {'from': {'id': 77}, 'forward_origin': {**origin, 'sender_user': {'id': 99}}},
            {'from': {'id': 77}, 'forward_origin': {'type': 'hidden_user', 'date': origin['date']}},
            {'from': {'id': 77}, 'forward_origin': origin, 'chat': {'id': -999, 'type': 'supergroup'}},
            {'from': {'id': 77}},
        ]
        for fields in cases:
            self.assertIsNone(accept_update(self.event(checklist(), **fields)))
        self.assertFalse(DigitalOrder.objects.exists())
        self.assertFalse(SupplierPurchase.objects.exists())

    def test_supplier_group_migration_is_applied_before_next_order_update(self):
        from digital_shop.models import ChatEvent
        accept_update(self.event('', chat={'id': -123, 'type': 'group'}, migrate_to_chat_id=-100456))
        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.chat_ids, [-100456])
        self.assertFalse(ChatEvent.objects.exists())
        order = accept_update(self.event(checklist(), chat={'id': -100456, 'type': 'supergroup'}))
        self.assertIsNotNone(order)
        self.assertEqual(order.cost, Decimal('844'))
        self.assertEqual(SupplierPurchase.objects.get(order=order).amount, Decimal('844'))

    def test_supplier_migration_from_new_group_is_idempotent(self):
        from .models import AuditEvent
        for _ in range(2):
            accept_update(self.event('', chat={'id': -100456, 'type': 'supergroup'}, migrate_from_chat_id=-123))
        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.chat_ids, [-100456])
        self.assertEqual(AuditEvent.objects.filter(kind='supplier_chat_migrated').count(), 1)

    def test_supplier_migration_conflict_does_not_acknowledge_or_change_binding(self):
        from django.core.exceptions import ValidationError
        Supplier.objects.create(name='Other supplier', chat_ids=[-100456], sender_ids=[66])
        with self.assertRaises(ValidationError):
            accept_update(self.event('', chat={'id': -123, 'type': 'group'}, migrate_to_chat_id=-100456))
        self.supplier.refresh_from_db()
        self.bot.refresh_from_db()
        self.assertEqual(self.supplier.chat_ids, [-123])
        self.assertEqual(self.bot.next_update_id, 0)

    def unassigned_checklist(self, text):
        from .crypto import encrypt
        from .parser import parse
        event = self.event(text)
        return SupplierMessage.objects.create(supplier=self.supplier, chat_id=-123,
            message_id=event['message']['message_id'], sender_id=55, kind='checklist',
            occurred_at=timezone.now(), fingerprint=f'unassigned-{self.sequence}',
            encrypted_payload=encrypt({'text': text, 'attachments': []}), parsed=parse(text))

    def test_reply_edited_from_data_to_new_checklist_uses_explicit_order_numbers(self):
        old = accept_update(self.event(checklist('● Previous · 10 руб | #100', '10')))
        placeholder = self.event('Состав уточняется', reply_to_message={'message_id': 1})
        self.assertEqual(accept_update(placeholder).pk, old.pk)
        edited = dict(placeholder['message'], text=checklist(), edit_date=1795012713)
        result = accept_update({'update_id': 3, 'edited_message': edited})
        self.assertIsNotNone(result)
        self.assertNotEqual(result.pk, old.pk)
        self.assertEqual(result.cost, Decimal('844'))
        self.assertTrue(result.checklist_received)
        self.assertEqual(result.review_reason, '')
        self.assertEqual(SupplierPurchase.objects.get(order=result).amount, Decimal('844'))
        old.refresh_from_db()
        self.assertEqual(old.cost, Decimal('10'))
        self.assertEqual(old.review_reason, '')

    def test_ready_order_receives_checklist_edited_from_unrelated_reply(self):
        old = accept_update(self.event(checklist('● Previous · 10 руб | #100', '10')))
        placeholder = self.event('Состав уточняется', reply_to_message={'message_id': 1})
        accept_update(placeholder)
        order = accept_update(self.event('✅ Ваш заказ #6099 готов!'))
        edited = dict(placeholder['message'], text=checklist(), edit_date=1795012713)
        result = accept_update({'update_id': 4, 'edited_message': edited})
        self.assertIsNotNone(result)
        self.assertEqual(result.pk, order.pk)
        self.assertEqual(result.state, 'ready')
        self.assertEqual(result.cost, Decimal('844'))
        self.assertEqual(result.review_reason, '')
        self.assertEqual(DigitalOrder.objects.count(), 2)
        old.refresh_from_db()
        self.assertEqual(old.review_reason, '')

    def test_attached_valid_checklist_populates_cost_but_still_requires_review(self):
        from .ingestion import attach_message, resolve_order
        user = get_user_model().objects.create_superuser(username='attach-checklist')
        order = accept_update(self.event('✅ Ваш заказ #6099 готов!'))
        # Имитируем сохранённый, но не связанный с заказом чек-лист.
        message = self.unassigned_checklist(checklist())
        result = attach_message(actor=user, order_id=order.pk, message_id=message.pk,
            revision=order.revision, reason='Проверен номер поставщика')
        self.assertEqual(result.items, message.parsed['items'])
        self.assertEqual(result.cost, Decimal('844'))
        self.assertTrue(result.checklist_received)
        self.assertEqual(result.state, 'review')
        self.assertTrue(result.review_reason)
        purchase = SupplierPurchase.objects.get(order=order)
        self.assertEqual(purchase.amount, Decimal('844'))
        self.assertEqual(purchase.message_id, message.pk)
        self.assertEqual(purchase.occurred_at, message.occurred_at)
        result = resolve_order(actor=user, order_id=result.pk, revision=result.revision,
            reason='Состав и сумма проверены')
        self.assertEqual(result.state, 'ready')
        self.assertEqual(SupplierPurchase.objects.filter(order=order).count(), 1)

    def test_pending_checklist_edit_after_old_reply_can_complete_without_manual_repair(self):
        old = accept_update(self.event(checklist('● Previous · 10 руб | #100', '10')))
        placeholder = self.event('Состав уточняется', reply_to_message={'message_id': 1})
        accept_update(placeholder)
        pending = checklist().replace('Статус: ✅ Выполнено', 'Статус: ⏳ Ожидается')
        edited = dict(placeholder['message'], text=pending, edit_date=1795007377)
        order = accept_update({'update_id': 3, 'edited_message': edited})
        self.assertIsNotNone(order)
        self.assertNotEqual(order.pk, old.pk)
        self.assertFalse(order.checklist_received)
        self.sequence = 3
        accept_update(self.event('✅ Ваш заказ #6099 готов!'))
        edited = dict(placeholder['message'], text=checklist(), edit_date=1795012713)
        result = accept_update({'update_id': 5, 'edited_message': edited})
        self.assertEqual(result.pk, order.pk)
        self.assertEqual(result.state, 'ready')
        self.assertEqual(result.review_reason, '')
        self.assertEqual(SupplierPurchase.objects.filter(order=order).count(), 1)

    def test_attaching_invalid_or_unrelated_checklist_cannot_confirm_zero_cost_order(self):
        from .ingestion import attach_message
        user = get_user_model().objects.create_superuser(username='attach-invalid')
        order = accept_update(self.event('✅ Ваш заказ #6099 готов!'))
        for text in (checklist().replace('#6099', '#9999'), checklist(total='900')):
            message = self.unassigned_checklist(text)
            order = attach_message(actor=user, order_id=order.pk, message_id=message.pk,
                revision=order.revision, reason='Проверка источника')
            self.assertFalse(order.checklist_received)
            self.assertEqual(order.state, 'review')
            self.assertFalse(SupplierPurchase.objects.filter(order=order).exists())

    def test_attaching_checklist_cannot_reprice_existing_sale(self):
        from .ingestion import attach_message
        user = get_user_model().objects.create_superuser(username='attach-sold')
        buyer = Buyer.objects.create(name='Synthetic buyer')
        sale = manual_sale(actor=user, supplier_id=self.supplier.pk, buyer_id=buyer.pk,
            items=[{'name': 'Confirmed product', 'cost': '10', 'number': '6099'}],
            numbers=['6099'], price='20', creation_key=uuid.uuid4())
        order = sale.digital_order
        message = self.unassigned_checklist(checklist())
        result = attach_message(actor=user, order_id=order.pk, message_id=message.pk,
            revision=order.revision, reason='Проверка позднего чек-листа')
        self.assertEqual(result.cost, Decimal('10'))
        self.assertEqual(SupplierPurchase.objects.get(order=order).amount, Decimal('10'))
        self.assertEqual(sale.custom_items.get().unit_cost_snapshot, Decimal('10'))

    def test_account_creation_fee_is_not_an_extra_delivered_bundle(self):
        rows = '● Новый аккаунт · 45 руб\n● PS Deluxe · 100 руб | #7617\n● PS Ea Play · 200 руб | #7618'
        order = accept_update(self.event(checklist(rows, '345', '1000')))
        result = accept_update(self.event('✅ Ваш заказ #7617+1 готов!', reply_to_message={'message_id':1}))
        self.assertEqual(result.pk, order.pk)
        self.assertEqual(result.state, 'ready')
        self.assertTrue(result.goods_received)
        self.assertEqual(SupplierPurchase.objects.filter(order=order).count(), 1)
        self.assertEqual(result.cost, Decimal('345'))

    def test_edit_with_replaced_references_does_not_create_another_order(self):
        original = self.event(checklist())
        order = accept_update(original)
        edited = dict(original['message'],text=checklist().replace('#6099','#9999'),edit_date=int(timezone.now().timestamp())+20)
        result = accept_update({'update_id':2,'edited_message':edited})
        self.assertEqual(result.pk, order.pk)
        self.assertEqual(DigitalOrder.objects.count(),1)
        self.assertEqual(SupplierPurchase.objects.count(),1)
        self.assertTrue(result.review_reason)

    def setUp(self):
        from catalog.models import SystemProduct
        SystemProduct.objects.get_or_create(kind='DIGITAL_PRODUCT')
        self.cipher = patch('digital_sales.crypto.cipher', return_value=Fernet(Fernet.generate_key()))
        self.cipher.start()
        self.addCleanup(self.cipher.stop)
        self.bot = DigitalBot.objects.create(enabled=True)
        self.supplier = Supplier.objects.create(name='Test', chat_ids=[-123], sender_ids=[55])
        self.sequence = 0

    def event(self, text, **fields):
        self.sequence += 1
        message = {'message_id': self.sequence, 'date': int(timezone.now().timestamp()) + self.sequence,
                   'chat': {'id': -123, 'type': 'supergroup'}, 'from': {'id': 55, 'is_bot': True}, 'text': text}
        message.update(fields)
        return {'update_id': self.sequence, 'message': message}

    def test_checklist_and_ready_one_order_original_encrypted(self):
        order = accept_update(self.event(checklist()))
        self.assertEqual(order.state, 'goods')
        self.assertFalse(Notification.objects.exists())
        result = accept_update(self.event('✅ Ваш заказ #6099 готов!\npassword: SYNTHETIC_SECRET'))
        self.assertEqual(result.pk, order.pk)
        self.assertEqual(result.state, 'ready')
        self.assertNotIn('SYNTHETIC_SECRET', SupplierMessage.objects.last().encrypted_payload)
        self.assertEqual(SupplierPurchase.objects.count(), 1)
        self.assertEqual(self.supplier.balance, Decimal('12521'))
        self.assertEqual(expected_balance(self.supplier), Decimal('11677'))

    def test_status_only_edit_clears_old_warning_without_manual_review(self):
        pending = checklist().replace('Статус: ✅ Выполнено', 'Статус: ⏳ Ожидается').replace('Оплата: ✅ Получена', 'Оплата: ⏳ Ожидается')
        original = self.event(pending)
        order = accept_update(original)
        self.assertEqual(order.state, 'goods')
        source = dict(original['message'], text=checklist().replace('Оплата: ✅ Получена', 'Оплата: ⏳ Ожидается'),
                      edit_date=int(timezone.now().timestamp()) + 10)
        accept_update({'update_id': 2, 'edited_message': source})
        self.sequence = 2
        order = accept_update(self.event('✅ Ваш заказ #6099 готов!'))
        self.assertEqual(order.state, 'ready')
        self.assertEqual(order.review_reason, '')
        self.assertTrue(order.checklist_received)
        self.assertEqual(SupplierPurchase.objects.filter(order=order).count(), 1)

    def test_negative_supplier_snapshot_sets_negative_opening(self):
        accept_update(self.event('Баланс: -1250,50 руб'))
        self.assertEqual(self.supplier.balance, Decimal('-1250.50'))
        observation = BalanceObservation.objects.get()
        self.assertEqual(observation.balance, Decimal('-1250.50'))
        self.assertEqual(observation.difference, Decimal('0'))

    def test_readiness_first_and_group_not_arithmetic(self):
        order = accept_update(self.event('✅ Ваш заказ #6128+2 ✅'))
        rows = '● A · 2317 руб | #6126\n● B · 418 руб | #6127\n● C · 2923 руб | #6128'
        result = accept_update(self.event(checklist(rows, '5658', '5939')))
        self.assertEqual(result.pk, order.pk)
        self.assertEqual(result.state, 'ready')
        self.assertEqual(set(result.references.values_list('number', flat=True)), {'6126', '6127', '6128'})

    def test_repeated_updates_and_messages_do_not_duplicate(self):
        event = self.event(checklist())
        accept_update(event)
        accept_update(event)
        accept_update(self.event(checklist()))
        self.assertEqual(DigitalOrder.objects.count(), 1)
        self.assertEqual(SupplierMessage.objects.count(), 1)
        self.assertEqual(BalanceObservation.objects.count(), 1)

    def test_reply_to_checklist_is_not_proof_of_readiness(self):
        order = accept_update(self.event(checklist()))
        result = accept_update(self.event('Завтра сделаем', reply_to_message={'message_id': 1}))
        self.assertEqual(result.pk, order.pk)
        self.assertEqual(result.state, 'goods')
        self.assertFalse(result.goods_received)
        self.assertFalse(Notification.objects.exists())

    def test_new_checklist_reply_to_sold_order_uses_its_own_numbers(self):
        user = get_user_model().objects.create_superuser(username='reply-sold-order')
        buyer = Buyer.objects.create(name='Synthetic buyer')
        sale = manual_sale(actor=user, supplier_id=self.supplier.pk, buyer_id=buyer.pk,
            items=[{'name': 'Previous product', 'cost': '10', 'number': '100'}],
            numbers=['100'], price='20', creation_key=uuid.uuid4())
        old = sale.digital_order
        accept_update(self.event('✅ Ваш заказ #100 готов!'))
        result = accept_update(self.event(checklist(), reply_to_message={'message_id': 1}))
        self.assertIsNotNone(result)
        self.assertNotEqual(result.pk, old.pk)
        self.assertEqual(result.cost, Decimal('844'))
        self.assertEqual(list(result.references.values_list('number', flat=True)), ['6099'])
        old.refresh_from_db()
        self.assertEqual(old.review_reason, '')
        self.assertEqual(old.cost, Decimal('10'))
        self.assertEqual(old.sale_id, sale.pk)

    def test_new_checklist_reply_does_not_reuse_an_unfinished_order(self):
        old = accept_update(self.event(checklist('● Previous · 10 руб | #100', '10')))
        result = accept_update(self.event(checklist(), reply_to_message={'message_id': 1}))
        self.assertNotEqual(result.pk, old.pk)
        self.assertEqual(result.cost, Decimal('844'))
        old.refresh_from_db()
        self.assertEqual(old.review_reason, '')
        self.assertEqual(old.cost, Decimal('10'))

    def test_readiness_and_checklist_with_unrelated_reply_fill_one_new_order(self):
        old = accept_update(self.event(checklist('● Previous · 10 руб | #100', '10')))
        order = accept_update(self.event('✅ Ваш заказ #6099 готов!', reply_to_message={'message_id': 1}))
        self.assertNotEqual(order.pk, old.pk)
        result = accept_update(self.event(checklist(), reply_to_message={'message_id': 1}))
        self.assertEqual(result.pk, order.pk)
        self.assertEqual(result.state, 'ready')
        self.assertTrue(result.checklist_received)
        self.assertTrue(result.goods_received)
        self.assertEqual(result.cost, Decimal('844'))
        self.assertEqual(SupplierPurchase.objects.get(order=result).amount, Decimal('844'))
        old.refresh_from_db()
        self.assertFalse(old.goods_received)
        self.assertEqual(old.review_reason, '')

    def test_known_number_with_reply_to_another_order_is_not_a_group_overlap(self):
        old = accept_update(self.event(checklist('● Previous · 10 руб | #100', '10')))
        order = accept_update(self.event('✅ Ваш заказ #6099 готов!'))
        result = accept_update(self.event(checklist(), reply_to_message={'message_id': 1}))
        self.assertIsNotNone(result)
        self.assertEqual(result.pk, order.pk)
        self.assertEqual(result.state, 'ready')
        self.assertEqual(result.cost, Decimal('844'))
        old.refresh_from_db()
        self.assertEqual(old.review_reason, '')

    def test_unknown_chat_sender_and_free_text_are_not_orders(self):
        for event in [self.event(checklist(), chat={'id': -999, 'type': 'supergroup'}),
                      self.event(checklist(), **{'from': {'id': 99}}), self.event('Здравствуйте, 400 рублей')]:
            accept_update(event)
        self.assertFalse(DigitalOrder.objects.exists())
        self.assertFalse(SupplierMessage.objects.exists())

    def test_mismatch_and_unknown_forward_require_review(self):
        order = accept_update(self.event(checklist(total='900')))
        self.assertEqual(order.state, 'review')
        self.assertFalse(SupplierPurchase.objects.exists())
        text = checklist().replace('#6099', '#7000')
        forwarded = accept_update(self.event(text, forward_origin={'type': 'hidden_user', 'date': int(timezone.now().timestamp())}))
        self.assertEqual(forwarded.state, 'review')

    def test_delayed_balance_does_not_reset_history_or_money(self):
        accept_update(self.event('Баланс: 12521 руб'))
        order = accept_update(self.event(checklist()))
        old = accept_update(self.event('Баланс: 999 руб', date=int((timezone.now() - timedelta(days=2)).timestamp())))
        self.assertIsNone(old)
        observation = BalanceObservation.objects.last()
        self.assertTrue(observation.uncertain)
        self.assertIsNone(observation.expected)
        self.assertEqual(self.supplier.balance, Decimal('12521'))

    def test_real_mismatch_no_guessed_cause(self):
        accept_update(self.event('Баланс: 11677 руб'))
        rows = '● A · 2317 руб | #6126\n● B · 418 руб | #6127\n● C · 2923 руб | #6128'
        accept_update(self.event(checklist(rows, '5658', '5939')))
        observation = BalanceObservation.objects.last()
        self.assertEqual(observation.expected, Decimal('6019'))
        self.assertEqual(observation.difference, Decimal('-80'))

    def test_manual_order_is_not_duplicated_or_repriced(self):
        user = get_user_model().objects.create_superuser(username='manual-test')
        buyer = Buyer.objects.create(name='Test')
        sale = manual_sale(actor=user, supplier_id=self.supplier.pk, buyer_id=buyer.pk,
                           items=[{'name': 'Synthetic Game', 'cost': '844', 'number': '6099'}],
                           numbers=['6099'], price='1000', creation_key=uuid.uuid4())
        order = accept_update(self.event(checklist()))
        self.assertEqual(order.sale_id, sale.pk)
        self.assertEqual(DigitalOrder.objects.count(), 1)
        self.assertEqual(SupplierPurchase.objects.count(), 1)
        accept_update(self.event(checklist(total='900')))
        sale.refresh_from_db()
        self.assertEqual(sale.total_amount, Decimal('1000'))

    def test_group_overlap_does_not_merge_confirmed_sale(self):
        user = get_user_model().objects.create_superuser(username='overlap')
        buyer = Buyer.objects.create(name='Test')
        manual_sale(actor=user, supplier_id=self.supplier.pk, buyer_id=buyer.pk,
                    items=[{'name': 'A', 'cost': '10'}], numbers=['100'], price='20', creation_key=uuid.uuid4())
        result = accept_update(self.event(checklist('● A · 10 руб | #100\n● B · 20 руб | #101', '30')))
        self.assertIsNone(result)
        self.assertIn('пересекается', DigitalOrder.objects.first().review_reason)
        self.assertIsNone(SupplierMessage.objects.last().order_id)

    def test_manual_without_number_can_be_linked_without_dropping_history(self):
        from .ingestion import link_orders
        user = get_user_model().objects.create_superuser(username='link-manual')
        buyer = Buyer.objects.create(name='Test')
        sale = manual_sale(actor=user, supplier_id=self.supplier.pk, buyer_id=buyer.pk,
            items=[{'name': 'Synthetic Game', 'cost': '844'}], price='1000', creation_key=uuid.uuid4())
        source = accept_update(self.event(checklist()))
        result = link_orders(actor=user, source_id=source.pk, target_id=sale.digital_order.pk,
                             revision=source.revision, reason='Сверены оригиналы')
        self.assertEqual(result.sale_id, sale.pk)
        self.assertEqual(SupplierPurchase.objects.count(), 2)
        self.assertEqual(SupplierPurchase.objects.filter(superseded_by__isnull=True).count(), 1)

    def test_manual_correction_and_review_of_unverified_forward(self):
        from .ingestion import correct_checklist
        user = get_user_model().objects.create_superuser(username='verify-forward')
        order = accept_update(self.event(checklist(), forward_origin={'type': 'hidden_user', 'date': int(timezone.now().timestamp())}))
        self.assertFalse(SupplierPurchase.objects.exists())
        corrected = correct_checklist(actor=user, order_id=order.pk, revision=order.revision,
            items=[{'name': 'Verified synthetic', 'cost': '844', 'number': '6099'}],
            reason='Проверены источник и сумма', goods_confirmed=True)
        self.assertEqual(corrected.state, 'ready')
        self.assertEqual(SupplierPurchase.objects.count(), 1)
