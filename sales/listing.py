"""Общие выборки списков и данные интерфейса; переходы выполняет sales.services."""
from itertools import chain, islice

from django.core.paginator import Paginator
from .models import Sale
from .services import can_mark_paid, next_order_status
from .market_controls import with_market_controls, market_context

WHOLESALE_TYPES = ('wholesale', 'wholesale_pickup', 'wholesale_delivery')
CHANNELS = ((Sale.SaleType.YANDEX_MARKET, 'Яндекс Маркет'), (Sale.SaleType.WHOLESALE, 'Опт'),
            (Sale.SaleType.AVITO, 'Авито'), (Sale.SaleType.RETAIL, 'Розница'), (Sale.SaleType.DIGITAL, 'Цифровые продажи'))


def sales_queryset():
    return with_market_controls(Sale.objects.select_related(
        'warehouse', 'created_by', 'cancelled_by', 'consignment_platform', 'partner', 'trip_operation',
    ).prefetch_related('cd_items', 'tech_items', 'custom_items', 'consignment_items'))


def _items_preview(sale):
    if sale.sale_type in WHOLESALE_TYPES:
        return [], False
    groups = [sorted(sale._related_items(name), key=lambda item: item.pk) for name in (
        'cd_items', 'tech_items', 'custom_items', 'consignment_items',
    )]
    # У старых продаж реализации могут быть складские строки-зеркала.
    if sale.sale_type == Sale.SaleType.CONSIGNMENT and groups[-1]:
        groups = groups[-1:]
    items = list(islice(chain.from_iterable(groups), 5))
    return [{'name': item.product_name_snapshot, 'quantity': item.quantity} for item in items[:4]], len(items) > 4


def status_context(sale, user, editable=True):
    market = market_context(sale, user, editable=editable)
    order = next_order_status(sale) if not market and editable and (
        user.is_superuser or user.has_perm('sales.advance_order_status')) else None
    payment = editable and can_mark_paid(sale) and (
        user.is_superuser or user.has_perm('sales.mark_sale_paid'))
    if sale.sale_type == Sale.SaleType.DIGITAL:
        order = None
        payment = payment and user.has_perm('digital_sales.complete_digital_sales')
    items, has_more_items = _items_preview(sale)
    return {
        'sale': sale, 'version': sale.updated_at.isoformat(), 'next_order': order,
        'next_order_label': Sale.OrderStatus(order).label if order else '',
        'can_mark_paid': payment, 'items_preview': items, 'has_more_items': has_more_items,
        'market': market,
        'is_wholesale': sale.sale_type in WHOLESALE_TYPES,
    }


def list_groups(request, state):
    queryset = sales_queryset()
    if state == 'cancelled':
        queryset = queryset.filter(cancelled_at__isnull=False)
    else:
        queryset = queryset.filter(cancelled_at__isnull=True)
        # Дата completed_at сама по себе не определяет завершённость: нужны
        # оба состояния, а отменённые уже исключены отдельным фильтром выше.
        terminal = dict(order_status=Sale.OrderStatus.DELIVERED, payment_status=Sale.PaymentStatus.PAID)
        queryset = queryset.filter(**terminal) if state == 'completed' else queryset.exclude(**terminal)
    groups = []
    kinds = Sale.SaleType.choices if state == 'cancelled' else [*CHANNELS]
    if state == 'incomplete':
        labels = dict(CHANNELS)
        kinds = [(kind, labels[kind]) for kind in (Sale.SaleType.WHOLESALE, Sale.SaleType.AVITO,
            Sale.SaleType.YANDEX_MARKET, Sale.SaleType.RETAIL, Sale.SaleType.DIGITAL)]
    if state == 'completed':
        kinds.append((Sale.SaleType.CONSIGNMENT, 'Реализация'))
    for kind, label in kinds:
        page_key = f'page_{kind}'
        sale_types = WHOLESALE_TYPES if kind == Sale.SaleType.WHOLESALE else (kind,)
        page = Paginator(queryset.filter(sale_type__in=sale_types), 50).get_page(request.GET.get(page_key))
        if state != 'cancelled' and not page.paginator.count:
            continue
        def page_url(number):
            params = request.GET.copy()
            params[page_key] = number
            return '?' + params.urlencode()
        groups.append({
            'kind': kind, 'label': label, 'sale_types': sale_types, 'page': page,
            'page_parameter': page_key, 'page_anchor': f'group-{kind}',
            'column_count': (9 if kind == Sale.SaleType.WHOLESALE else 8) + {
                'completed': 1, 'cancelled': 2,
            }.get(state, 0),
            'rows': [status_context(sale, request.user, state == 'incomplete') for sale in page],
            'previous_url': page_url(page.previous_page_number()) if page.has_previous() else '',
            'next_url': page_url(page.next_page_number()) if page.has_next() else '',
        })
    return groups
