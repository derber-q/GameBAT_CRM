"""Текущая сверка отдельно от неизменяемого снимка при получении сообщения."""
from datetime import datetime,timezone as dt_timezone
from decimal import Decimal
from django.db.models import Sum
from .models import SupplierPurchase

ZERO=Decimal('0.00')


def observation_time(observation):
    message=observation.message
    stamp=message.parsed.get('source_edit_date')
    if (not message.forwarded and type(stamp) is int and 0<stamp<253402300799
            and stamp<=message.received_at.timestamp()+300):
        return max(message.occurred_at,datetime.fromtimestamp(stamp,tz=dt_timezone.utc))
    return message.occurred_at


def supplier_balance_status(supplier):
    """Ожидание — ещё не проведённая стоимость активных закупок, а не повтор всех затрат."""
    from digital_shop.models import PurchaseLine,ConfirmedRefund
    movements=supplier.movements
    internal=movements.aggregate(total=Sum('delta'))['total'] or ZERO
    posted={row['sale_id']:-row['total'] for row in movements.filter(sale__isnull=False).exclude(kind='replacement')
        .values('sale_id').annotate(total=Sum('delta'))}
    api_posted={}
    for line in PurchaseLine.objects.filter(digital_order__supplier=supplier,supplier_movement__isnull=False).select_related('supplier_movement'):
        movement=line.supplier_movement
        if movement.supplier_id==supplier.pk:
            api_posted[line.digital_order_id]=movement
    purchases=SupplierPurchase.objects.filter(order__supplier=supplier,superseded_by__isnull=True).select_related(
        'order','replacement_movement')
    pending=closed=ZERO
    for purchase in purchases:
        order=purchase.order
        charged=posted.get(order.sale_id,ZERO) if order.sale_id else ZERO
        replacement_movement = getattr(purchase, 'replacement_movement', None)
        if replacement_movement:
            charged -= replacement_movement.delta
        api=api_posted.get(order.pk)
        if api and (api.sale_id is None or api.sale_id!=order.sale_id): charged-=api.delta
        remaining=max(ZERO,purchase.amount-charged)
        if order.processing_stopped and order.state != order.State.REPLACEMENT:
            if not order.sale_id: closed+=remaining
        else:
            pending+=remaining
    expected=internal-pending
    observations=list(supplier.observations.select_related('message').defer('message__encrypted_payload'))
    latest=max(observations,key=lambda row:(observation_time(row),row.pk),default=None)
    at=observation_time(latest) if latest else None
    difference=latest.balance-expected if latest else None
    status='missing'
    if latest:
        message=latest.message
        trusted_edit=not message.forwarded and at>message.occurred_at
        uncertain=(message.parsed.get('unverified_forward') or
            message.forwarded and message.parsed.get('unverified_forward') is not False or
            latest.uncertain and not trusted_edit)
        if uncertain: status='uncertain'
        elif difference==ZERO: status='matched'
        elif (purchases.filter(occurred_at__gt=at).exists()
                or movements.exclude(kind__in=('sale', 'replacement')).filter(created_at__gt=at).exists()
                or ConfirmedRefund.objects.filter(line__digital_order__supplier=supplier,created_at__gt=at).exists()):
            status='outdated'
        else: status='mismatch'
    return {'supplier':supplier,'internal':internal,'expected':expected,'pending':pending,'closed_purchases':closed,
        'latest':latest,'latest_at':at,'difference':difference,'status':status}
