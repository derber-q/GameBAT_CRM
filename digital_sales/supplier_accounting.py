"""Общие суммы сверки: история закупок сохраняется после отмены заказа."""
from decimal import Decimal

from django.db.models import Q, Sum

from .models import SupplierPurchase


def credit_total(supplier, **filters):
    """Сторно пополнения уменьшает внесения; возвраты продаж считаются отдельно."""
    return supplier.movements.exclude(kind='sale').exclude(
        kind='reversal', reversal_of__kind='sale').filter(**filters).aggregate(
            value=Sum('delta'))['value'] or Decimal(0)


def purchase_total(supplier, **filters):
    """Отмена освобождает расход один раз, без удаления исходного SupplierPurchase.

    У API-магазина отмена создаёт ConfirmedRefund: его нельзя
    одновременно получить исключением закупки и отдельным возвратом.
    """
    stopped = Q(order__state='cancelled') | Q(order__ignored_at__isnull=False)
    return SupplierPurchase.objects.filter(order__supplier=supplier,
        superseded_by__isnull=True).exclude(stopped & ~Q(order__source='api_v2')).filter(
            **filters).aggregate(value=Sum('amount'))['value'] or Decimal(0)
