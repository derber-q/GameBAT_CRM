"""Общие суммы сверки: история закупок сохраняется после отмены заказа."""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum

from core.db_retry import retry_database_lock
from .models import AuditEvent, BalanceMovement, DigitalOrder, Supplier, SupplierPurchase


def credit_total(supplier, **filters):
    """Сторно пополнения уменьшает внесения; возвраты продаж считаются отдельно."""
    purchase_kinds = ('sale', 'replacement')
    return supplier.movements.exclude(kind__in=purchase_kinds).exclude(
        kind='reversal', reversal_of__kind__in=purchase_kinds).filter(**filters).aggregate(
            value=Sum('delta'))['value'] or Decimal(0)


def purchase_total(supplier, **filters):
    """Отмена освобождает расход один раз, без удаления исходного SupplierPurchase.

    У API-магазина отмена создаёт ConfirmedRefund: его нельзя
    одновременно получить исключением закупки и отдельным возвратом.
    """
    stopped = Q(order__state='cancelled') | Q(order__ignored_at__isnull=False)
    held_supplier_charge = Q(order__sale__digital_movements__kind='replacement')
    return SupplierPurchase.objects.filter(order__supplier=supplier,
        superseded_by__isnull=True).exclude(stopped & ~Q(order__source='api_v2') & ~held_supplier_charge).filter(
            **filters).aggregate(value=Sum('amount'))['value'] or Decimal(0)


@retry_database_lock
@transaction.atomic
def post_replacement_purchase(*, order_id, actor=None):
    """Проводим уже подтверждённую закупку в журнале счёта поставщика."""
    supplier_id = DigitalOrder.objects.values_list('supplier_id', flat=True).get(pk=order_id)
    Supplier.objects.select_for_update().get(pk=supplier_id)
    order = DigitalOrder.objects.select_for_update().get(pk=order_id)
    request = getattr(order, 'replacement_request', None)
    if (order.state != DigitalOrder.State.REPLACEMENT or order.source != 'telegram'
            or not order.checklist_received or not request or request.digital_order.supplier_id != supplier_id
            or not request.digital_order.sale_id or order.sale_id):
        raise ValidationError('Закупка по замене должна быть подтверждена и связана с оформленной продажей.')
    purchase = SupplierPurchase.objects.select_for_update().filter(order=order, superseded_by__isnull=True).first()
    if not purchase or purchase.amount != order.cost or purchase.amount < 0:
        raise ValidationError('Нет подтверждённой суммы закупки по замене.')
    if not purchase.amount:
        return None
    movement, created = BalanceMovement.objects.get_or_create(replacement_purchase=purchase, defaults={
        'supplier_id': supplier_id, 'sale_id': request.digital_order.sale_id,
        'kind': 'replacement', 'delta': -purchase.amount, 'actor': actor,
        'reason': f'Закупка по замене, цифровой заказ №{order.pk}, продажа {request.digital_order.sale.visible_id}',
    })
    if (movement.supplier_id != supplier_id or movement.sale_id != request.digital_order.sale_id
            or movement.delta != -purchase.amount or movement.kind != 'replacement'):
        raise ValidationError('Проведённое списание не соответствует закупке по замене.')
    if created:
        AuditEvent.objects.create(order=order, actor=actor, kind='supplier_replacement_posted',
            detail=f'purchase={purchase.pk}; movement={movement.pk}')
    return movement
