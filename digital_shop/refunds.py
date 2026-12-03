"""Однократный возврат отменённой поставщиком закупки и освобождение резерва."""
import uuid

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from digital_sales.models import BalanceMovement, DigitalOrder
from .models import PurchaseLine, BalanceHold, ConfirmedRefund, AuditEvent
from .services import write_lock


@transaction.atomic
def refund_cancelled_line(*, actor, line_id, reason):
    """Внутренний сервис для проверенного API-ответа и авторизованной ручной сверки.

    Отмена у поставщика означает возврат, отдельная квитанция не нужна.
    Права проверяются вызывающим обработчиком до входа в этот сервис.
    """
    write_lock()
    line = PurchaseLine.objects.select_for_update().select_related('intent', 'digital_order').get(pk=line_id)
    previous = ConfirmedRefund.objects.filter(line=line).first()
    if previous:
        return previous
    if (line.status != 'cancelled' or line.settled_at or line.confirmed_cost is None
            or not line.digital_order_id or line.digital_order.sale_id):
        raise ValidationError('Требуется отменённая внешняя позиция без выполненной клиентской продажи.')
    movement = None
    if line.confirmed_cost:
        charge = line.supplier_movement
        if (charge is None or charge.supplier_id != line.digital_order.supplier_id
                or charge.kind != 'sale' or charge.delta != -line.confirmed_cost):
            raise ValidationError('Исходное списание не совпадает с отменённой закупкой.')
        movement = BalanceMovement.objects.create(supplier_id=charge.supplier_id, delta=line.confirmed_cost,
            kind='reversal', reversal_of=charge, actor=actor, reason=reason,
            operation_key=uuid.uuid5(line.intent_id, 'refund:' + line.line_id))
    refund = ConfirmedRefund.objects.create(line=line, amount=line.confirmed_cost,
        movement=movement, actor=actor, reason=reason)
    hold = BalanceHold.objects.select_for_update().get(intent=line.intent)
    if hold.state != 'active' or hold.remaining < line.client_price:
        raise ValidationError('Резерв требует сверки.')
    hold.remaining -= line.client_price
    if not hold.remaining:
        hold.state = 'settled'
    hold.save(update_fields=['remaining', 'state'])
    line.status, line.settled_at = 'refunded', timezone.now()
    line.save(update_fields=['status', 'settled_at'])
    order = line.digital_order
    order.state, order.revision = DigitalOrder.State.CANCELLED, order.revision + 1
    order.save(update_fields=['state', 'revision', 'updated_at'])
    if not line.intent.lines.filter(settled_at__isnull=True).exists():
        line.intent.state, line.intent.finished_at, line.intent.encrypted_body = 'done', timezone.now(), ''
        line.intent.save(update_fields=['state', 'finished_at', 'encrypted_body'])
    AuditEvent.objects.create(actor=actor, intent=line.intent, kind='refund_confirmed', detail={'line': line.pk})
    return refund
