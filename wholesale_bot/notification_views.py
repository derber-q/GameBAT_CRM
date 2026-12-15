"""Оповещения сотрудников о новых заказах и отчётах оптового бота."""

from django.db import OperationalError
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from core.decorators import permission_required_all, permission_required_any
from .models import Customer, OrderAttention


def pending_attention():
    return OrderAttention.objects.filter(acknowledged_at__isnull=True, sale__cancelled_at__isnull=True)


def pending_authorizations():
    return Customer.objects.filter(status=Customer.Status.PENDING, requested_at__isnull=False)


def attention_count(user):
    orders = pending_attention().count() if user.has_perm('sales.view_sales') else 0
    requests = pending_authorizations().count() if user.has_perm('wholesale_bot.manage_wholesale_customers') else 0
    return orders + requests


def _snapshot(user):
    can_view_sales = user.has_perm('sales.view_sales')
    allowed = can_view_sales and user.has_perm('sales.advance_order_status')
    can_view_detail = user.has_perm('sales.view_sale_detail')
    rows = pending_attention().select_related('sale').order_by('started_at', 'pk') if can_view_sales else ()
    orders = [{
        'id': row.pk,
        'order_id': row.sale.visible_id,
        'label': row.label,
        'started_at': row.started_at.isoformat(),
        'detail_url': reverse('sales:detail', args=[row.sale_id]) if can_view_detail else '',
        'ack_url': reverse('wholesale_bot:acknowledge', args=[row.pk]) if allowed else '',
    } for row in rows]
    if user.has_perm('wholesale_bot.manage_wholesale_customers'):
        dashboard = reverse('wholesale_bot:dashboard')
        for customer in pending_authorizations().order_by('requested_at', 'pk'):
            name = ' '.join(filter(None, (customer.first_name, customer.last_name)))
            if customer.username:
                name = f'{name} (@{customer.username})' if name else f'@{customer.username}'
            orders.append({
                'id': f'auth-{customer.pk}-{customer.revision}',
                'order_id': f'заявка {customer.pk}',
                'label': f'Заявка на авторизацию · {name or customer.telegram_id}',
                'started_at': customer.requested_at.isoformat(),
                'detail_url': f'{dashboard}?status=pending&customer={customer.pk}',
                'detail_label': 'Открыть заявку',
            })
    return {'server_now': timezone.now().isoformat(), 'repeat_seconds': 300,
            'orders': orders, 'count': len(orders), 'can_acknowledge': allowed}


@require_GET
@never_cache
@permission_required_any('sales.view_sales', 'wholesale_bot.manage_wholesale_customers')
def pending(request):
    return render(request, 'wholesale_bot/pending_orders.html', _snapshot(request.user))


@require_GET
@never_cache
@permission_required_any('sales.view_sales', 'wholesale_bot.manage_wholesale_customers')
def status(request):
    try:
        return JsonResponse(_snapshot(request.user))
    except OperationalError:
        return JsonResponse({'error': 'Не удалось обновить уведомления. Повторяем соединение.'}, status=503)


@require_POST
@never_cache
@permission_required_all('sales.view_sales', 'sales.advance_order_status')
def acknowledge(request, attention_id):
    try:
        OrderAttention.objects.filter(pk=attention_id, acknowledged_at__isnull=True, sale__cancelled_at__isnull=True).update(
            acknowledged_at=timezone.now(), acknowledged_by=request.user,
        )
        if not OrderAttention.objects.filter(pk=attention_id).exists():
            raise Http404('Оповещение не найдено.')
        return JsonResponse(_snapshot(request.user))
    except OperationalError:
        return JsonResponse({'error': 'База занята. Повторите подтверждение.'}, status=503)
