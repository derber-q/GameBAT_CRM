"""Повторная обработка сохранённых служебных событий без повторного offset Telegram."""
from django.core.exceptions import ValidationError
from django.db import transaction
from core.db_retry import retry_database_lock
from .crypto import decrypt
from .models import Supplier, SupplierMessage, DigitalOrder, OrderReference, SupplierPurchase, AuditEvent
from .parser import parse
from .services import require, record_id, ignore_incoming_order
from .ingestion import _apply, _refresh, _waiting_checklist, _same_checklist_snapshot, _clear_resolved_status_warnings, _goods_matches


@retry_database_lock
@transaction.atomic
def recover_lifecycle_message(*, actor, message_id):
    actor = require(actor, 'digital_sales.create_digital_sales', 'digital_sales.cancel_digital_sales', 'sales.create_sale')
    source = SupplierMessage.objects.get(pk=record_id(message_id))
    Supplier.objects.select_for_update().get(pk=source.supplier_id)
    message = SupplierMessage.objects.select_for_update().get(pk=source.pk)
    parsed = parse(decrypt(message.encrypted_payload).get('text', '')) or {}
    cancelled = parsed.get('kind') == 'cancelled' or parsed.get('cancelled')
    ready = parsed.get('kind') == 'goods'
    if not cancelled and not ready and not _waiting_checklist(parsed):
        raise ValidationError('Повторная обработка доступна только распознанной отмене, готовности или ожидающему чек-листу.')
    old = DigitalOrder.objects.select_for_update().get(pk=message.order_id) if message.order_id else None
    if old and (old.sale_id or old.source != 'telegram'):
        raise ValidationError('Снимки существующей продажи и API-заказа не меняются повторной обработкой.')
    if ready:
        require(actor, 'digital_sales.view_digital_secrets')
        latest = SupplierMessage.objects.filter(supplier=message.supplier, chat_id=message.chat_id,
            message_id=message.message_id).order_by('-edit_version', '-pk').first()
        verified = (not message.forwarded and message.sender_id in message.supplier.sender_ids
                    and message.chat_id in message.supplier.chat_ids)
        if (not old or old.processing_stopped or not old.checklist_received or not verified
                or message.parsed.get('unverified_forward') or latest.pk != message.pk
                or not set(parsed.get('numbers', [])) <= set(old.references.values_list('number', flat=True))
                or not _goods_matches(old, parsed)):
            raise ValidationError('Готовность должна быть актуальным ответом доверенного поставщика и совпадать с номерами и составом действующего заказа.')
    if not cancelled and not ready and (not old or old.processing_stopped or not _same_checklist_snapshot(message.parsed, parsed)):
        raise ValidationError('Ожидающий чек-лист должен совпадать с сохранённым составом действующего заказа.')
    retired = None
    if cancelled:
        targets = set(OrderReference.objects.filter(supplier=message.supplier,
            number__in=parsed['numbers']).values_list('order_id', flat=True))
        if len(targets) > 1:
            raise ValidationError('Номера отмены пересекают несколько заказов.')
        if old and targets and old.pk not in targets:
            if old.items or old.cost or old.references.exists() or SupplierPurchase.objects.filter(order=old).exists() or old.messages.count() != 1:
                raise ValidationError('Автоматически исключается только пустая служебная карточка без закупки и номеров.')
            target = next(iter(targets))
            ignore_incoming_order(actor=actor, order_id=old.pk, revision=old.revision)
            old.refresh_from_db()
            old.review_reason = f'Служебная карточка отмены; исходный заказ CRM №{target}'
            old.comment = '\n'.join(filter(None, [old.comment, old.review_reason]))
            old.save(update_fields=['review_reason', 'comment', 'updated_at'])
            retired = old.pk
            message.order = None
            message.save(update_fields=['order'])
    metadata = {key: message.parsed[key] for key in ('reply_to_message_id', 'unverified_forward', 'source_edit_date') if key in message.parsed}
    message.parsed = {**parsed, **metadata}
    message.kind = parsed['kind']
    message.save(update_fields=['parsed', 'kind'])
    order = _apply(message, message.parsed)
    if order and not cancelled:
        _clear_resolved_status_warnings(order, message.parsed)
        _refresh(order)
        if ready:
            from .request_matching import observe
            observe(order, message)
    AuditEvent.objects.create(order=order, message=message, actor=actor, kind='supplier_lifecycle_recovered',
        detail=f'Оригинал повторно распознан: {message.kind}; исключена служебная карточка={retired or "нет"}. Деньги не изменены.')
    return order
