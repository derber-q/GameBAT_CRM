"""Внутреннее подтверждение внимания сотрудника без изменения статусов заказа."""
import logging

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.urls import reverse
from django.utils import timezone

from yandex_market.services import audit
from .models import MarketOrderAttention

logger = logging.getLogger('gamebat.business')
REPEAT_SECONDS = 180


def can_acknowledge(user):
    return user.is_active and user.has_perm('sales.view_sales') and user.has_perm('yandex_market.manage_orders')


def pending_attention():
    cancellation = MarketOrderAttention.objects.filter(order_id=OuterRef('order_id')).exclude(
        kind=MarketOrderAttention.Kind.NEW)
    return MarketOrderAttention.objects.filter(acknowledged_at__isnull=True).exclude(
        Exists(cancellation), kind=MarketOrderAttention.Kind.NEW).select_related(
        'order__sale', 'order__integration').order_by('notification_started_at', 'pk')


def require_staff_acknowledgement(order, *, kind=MarketOrderAttention.Kind.NEW):
    if not order.sale_id or order.fake:
        raise ValidationError('Оповещение создаётся только для действительной продажи Маркета.')
    record, created = MarketOrderAttention.objects.get_or_create(order=order, kind=kind)
    if created:
        audit(order.integration, None, 'staff_acknowledgement_required', order.order_id, sale_id=order.sale_id, kind=kind)
        logger.info('Оповещение Маркета: order_id=%s sale_id=%s kind=%s', order.order_id, order.sale_id, kind)
    return record


def attention_snapshot(user):
    if not user.is_active or not user.has_perm('sales.view_sales'):
        raise PermissionDenied
    allowed = can_acknowledge(user)
    orders = [{'id': row.pk, 'order_id': str(row.order.order_id), 'sale_id': row.order.sale_id,
               'kind': row.kind, 'label': row.label, 'ack_label': row.ack_label,
               'started_at': row.notification_started_at.isoformat(),
               'detail_url': reverse('sales:detail', args=[row.order.sale_id])
                   if user.has_perm('sales.view_sale_detail') else '',
               'ack_url': reverse('sales:market_acknowledge', args=[row.pk]) if allowed else ''}
              for row in pending_attention()]
    return {'server_now': timezone.now().isoformat(), 'repeat_seconds': REPEAT_SECONDS,
            'count': len(orders), 'orders': orders, 'can_acknowledge': allowed}


@transaction.atomic
def acknowledge_order(*, actor, attention_id):
    if not can_acknowledge(actor):
        raise PermissionDenied
    # Первая запись сериализует конкурирующие подтверждения также на SQLite.
    changed = MarketOrderAttention.objects.filter(pk=attention_id, acknowledged_at__isnull=True).update(
        acknowledged_at=timezone.now(), acknowledged_by=actor)
    record = MarketOrderAttention.objects.select_related('order__integration', 'acknowledged_by').get(pk=attention_id)
    if changed:
        audit(record.order.integration, actor, 'staff_order_acknowledged', record.order.order_id,
              sale_id=record.order.sale_id, kind=record.kind, acknowledged_at=record.acknowledged_at.isoformat())
        logger.info('Оповещение Маркета подтверждено: order_id=%s sale_id=%s user_id=%s kind=%s',
                    record.order.order_id, record.order.sale_id, actor.pk, record.kind)
    return record
