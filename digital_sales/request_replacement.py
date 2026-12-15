"""Подтверждённая замена ответа поставщика в рамках одной заявки покупателя."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.views.decorators.debug import sensitive_variables

from core.db_retry import retry_database_lock
from .crypto import decrypt, encrypt
from .models import AuditEvent, DigitalOrder, Supplier, SupplierMessage
from .request_models import CustomerRequest


def _trusted(supplier):
    return SupplierMessage.objects.filter(supplier=supplier, chat_id__in=supplier.chat_ids,
        sender_id__in=supplier.sender_ids, forwarded=False, parsed__unverified_forward=False)


def _alternative_events(supplier):
    return _trusted(supplier).filter(kind__in=('pending', 'checklist', 'goods'),
        order__source='telegram', order__sale__isnull=True, order__ignored_at__isnull=True,
        order__customer_request__isnull=True, order__references__isnull=False,
    ).exclude(order__state__in=(DigitalOrder.State.CANCELLED, DigitalOrder.State.REPLACEMENT))


def alternatives(request):
    if not request.digital_order_id or not request.supplier_message_id:
        return DigitalOrder.objects.none()
    events = _alternative_events(request.supplier).filter(chat_id=request.supplier_chat_id,
        parsed__reply_to_message_id=request.supplier_message_id)
    return DigitalOrder.objects.filter(pk__in=events.values('order_id')).prefetch_related('references')


def requests_with_alternatives(supplier, *, order_id=None):
    events = _alternative_events(supplier).filter(chat_id=OuterRef('supplier_chat_id'),
        parsed__reply_to_message_id=OuterRef('supplier_message_id'))
    if order_id is not None:
        events = events.filter(order_id=order_id)
    return CustomerRequest.objects.filter(supplier=supplier, digital_order__isnull=False,
        supplier_message_id__isnull=False).filter(Exists(events))


def sale_blocked(order):
    if order.source != 'telegram':
        return False
    request = CustomerRequest.objects.filter(digital_order=order).first()
    if request:
        return alternatives(request).exists()
    return requests_with_alternatives(order.supplier, order_id=order.pk).exists()


def _has_cancellation(order):
    numbers = set(order.references.values_list('number', flat=True))
    for row in _trusted(order.supplier).filter(order=order):
        parsed = row.parsed
        cancelled = row.kind == 'cancelled' or parsed.get('cancelled')
        refs = set(parsed.get('numbers', ()))
        if cancelled and refs and refs <= numbers and parsed.get('group_count', len(refs)) == len(numbers):
            return True
    return False


@retry_database_lock
@transaction.atomic
@sensitive_variables()
def apply_replacement(*, request_id, order_id, actor=None):
    """До продажи заменяем источник, после продажи повторяем только выдачу."""
    from . import request_service as service
    from .ingestion import _item_signature
    from .request_matching import attach, composition_matches, profile_compatible, refresh, _processing_actor
    from .request_results import prepare_result
    from .services import require
    from .supplier_accounting import post_replacement_purchase

    identity = CustomerRequest.objects.get(pk=request_id)
    Supplier.objects.select_for_update().get(pk=identity.supplier_id)
    request = CustomerRequest.objects.select_for_update().get(pk=request_id)
    if request.replacement_order_id == order_id or request.digital_order_id == order_id:
        return False
    if actor is not None:
        actor = require(actor, *service.PERMISSIONS, 'digital_sales.complete_digital_sales',
                        'digital_sales.view_digital_secrets', 'sales.mark_sale_paid')
    service.check_binding(request)
    options = list(alternatives(request).values_list('pk', flat=True)[:2])
    if options != [order_id] or request.state == 'changed':
        raise ValidationError('Для заявки не найдена единственная однозначная замена поставщика.')
    old = DigitalOrder.objects.select_for_update().get(pk=request.digital_order_id)
    order = DigitalOrder.objects.select_for_update().get(pk=order_id)
    if actor is None and not _has_cancellation(old):
        raise ValidationError('Отмена первого номера поставщиком не подтверждена.')
    same_items = (old.cost == order.cost and _item_signature(old.items) == _item_signature(order.items)
                  if old.items else composition_matches(request, order))
    if (order.state != DigitalOrder.State.READY or not order.checklist_received or not order.goods_received
            or order.review_reason or not profile_compatible(request, order) or not same_items):
        raise ValidationError('Замена ещё не готова либо её состав или сумма отличаются.')
    result = prepare_result(order, request.number)
    if result['source_ids'] and _trusted(order.supplier).filter(order=order,
            pk__in=result['source_ids']).count() != len(result['source_ids']):
        raise ValidationError('Данные замены получены из неподтверждённого источника.')
    if not result['source_ids'] and not _trusted(order.supplier).filter(order=order, kind='goods').exists():
        raise ValidationError('У замены нет проверяемой выдачи или подтверждения выполнения.')

    if not old.sale_id:
        if old.state != DigitalOrder.State.CANCELLED or request.replacement_order_id:
            raise ValidationError('Первый заказ должен быть отменён до оформления замены.')
        for notice in request.deliveries.filter(kind='customer_cancel', state='queued'):
            notice.state = 'revoked'
            notice.save(update_fields=['state'])
        request.digital_order = None
        request.state = 'sent'
        request.encrypted_result = request.result_status = ''
        preserve_price = old.price_source == 'manual' and old.price is not None
        attach(request, order, method='replacement', actor=actor, allow_auto_complete=not preserve_price)
        if preserve_price:
            from .services import save_draft
            price_actor = _processing_actor(request, actor)
            save_draft(actor=price_actor, order_id=order.pk, revision=request.order_revision,
                buyer_id=request.buyer_id, is_retail=request.is_retail, price=old.price)
            refresh(request, actor=price_actor)
    else:
        if (request.state != 'completed' or not old.sale.is_completed or old.sale.is_cancelled
                or old.buyer_id != request.buyer_id or old.is_retail != request.is_retail
                or request.deliveries.filter(kind='customer_result', state__in=['sending', 'uncertain']).exists()):
            raise ValidationError('Замену можно отправить только по завершённой продаже с известным состоянием выдачи.')
        order.state = DigitalOrder.State.REPLACEMENT
        order.revision += 1
        order.save(update_fields=['state', 'revision', 'updated_at'])
        request.replacement_order = order
        previous = decrypt(request.encrypted_result) if request.encrypted_result else {}
        if previous.get('parts') != result['parts'] or request.result_status != 'delivered':
            for notice in request.deliveries.filter(kind='customer_result').exclude(state='sent'):
                notice.state = 'superseded'
                notice.save(update_fields=['state'])
            request.result_status = 'ready'
            service.enqueue_result(request, result, replacement_id=order.pk)
        request.encrypted_result = encrypt(result)
        request.revision += 1
        request.save(update_fields=['replacement_order', 'encrypted_result', 'result_status', 'revision', 'updated_at'])
        post_replacement_purchase(order_id=order.pk, actor=actor)
        service.notify_staff(request)
    AuditEvent.objects.create(order=order, actor=actor, kind='supplier_replacement_applied',
        detail=f'request={request.pk}; previous_order={old.pk}; sale={old.sale_id or "—"}')
    return True


def observe_replacement(request):
    options = list(alternatives(request).values_list('pk', flat=True)[:2])
    if len(options) != 1:
        return False
    try:
        return apply_replacement(request_id=request.pk, order_id=options[0])
    except (ValidationError, PermissionDenied):
        # Входящее сообщение и закупка сохраняются, конфликт виден сотруднику.
        return False
