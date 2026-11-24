"""Доказанное сопоставление ответа собственного магазина с прежними Telegram-закупками."""
from decimal import Decimal
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from digital_prices.api import APIError
from .api_import import active_config,_observe,_positions,conflict,unidentified_expenses
from .api_contract import order_snapshot
from .api_models import ExternalPurchase,MessageOrderLink
from .models import Supplier,DigitalOrder,OrderReference,SupplierPurchase,AuditEvent,BalanceMovement


@sensitive_variables()
def prepare(intent,response,supplier_id):
    config=active_config(supplier_id)
    if not config: return None
    Supplier.objects.select_for_update().get(pk=supplier_id)
    snapshot=order_snapshot(response)
    external,valid=_observe(config,response,snapshot)
    if not valid or external.intent_id!=intent.pk: raise APIError('intent_identity_conflict')
    if snapshot['items'] and unidentified_expenses(supplier_id).exists() and not external.conflicts.filter(
            kind='unidentified_legacy_expense',resolution_code='separate').exists():
        raise APIError('purchase_identity_ambiguous')
    positions=_positions(external,snapshot)
    if positions is None: raise APIError('purchase_identity_conflict')
    context={'external':external,'positions':{row.purchase_id:row for row in positions},'targets':{}}
    # Без подтверждённой семантики прежняя защита конфликта остаётся в силе.
    if not config.numbers_verified: return context
    numbers={row['purchase_id'] for row in snapshot['items']}
    groups={}
    for ref in OrderReference.objects.filter(supplier_id=supplier_id,number__in=numbers).select_related('order'):
        groups.setdefault(ref.order_id,ref.order)
    for order in groups.values():
        own_line=getattr(order,'purchaseline',None)
        if own_line and own_line.intent_id==intent.pk: continue
        refs=set(order.references.values_list('number',flat=True))
        if not refs or not refs<=numbers: raise APIError('purchase_group_incomplete')
        rows=[row for row in snapshot['items'] if row['purchase_id'] in refs]
        expected=sum((row['cost'] for row in rows),Decimal(0))
        if (order.processing_stopped or order.cost!=expected or order.source=='api_v2' or order.is_retail
                or order.buyer_id not in (None,intent.cart.buyer_id)):
            raise APIError('purchase_already_imported')
        receipt=SupplierPurchase.objects.filter(order=order,superseded_by__isnull=True).first()
        if receipt and receipt.amount!=expected: raise APIError('purchase_already_imported')
        client_total=sum((line.client_price for line in intent.lines.filter(line_id__in=[row['line_id'] for row in rows])),Decimal(0))
        if order.price is not None and order.price!=client_total: raise APIError('purchase_customer_conflict')
        if order.sale_id and (len(refs)!=1 or order.sale.is_cancelled or order.sale.total_amount!=client_total):
            raise APIError('purchase_already_imported')
        if order.sale_id and order.sale.is_completed and any(row['status'] not in ('completed','active') or row['result'] is None for row in rows):
            raise APIError('purchase_status_conflict')
        if not receipt:
            if order.sale_id: raise APIError('purchase_expense_missing')
            receipt=SupplierPurchase.objects.create(order=order,amount=expected,occurred_at=timezone.now())
        for number in refs:
            context['targets'][number]={'order':order,'group':len(refs)>1,'receipt':receipt}
    return context


def adopt(context,line,purchase_id,confirmed_cost,actor):
    """Возвращает только доказанную запись; агрегированный расход группы не дробится."""
    if not context or purchase_id not in context['targets']: return None,None
    target=context['targets'][purchase_id]
    original=target['order']
    if target['group']:
        # Новый внутренний разрез позиций покрывается прежним общим расходом.
        # Сумма SupplierPurchase и история сообщения сохраняются.
        order=DigitalOrder.objects.create(supplier=original.supplier,buyer_id=line.intent.cart.buyer_id,
            source='api_v2',state='goods',price=line.client_price,cost=confirmed_cost,
            items=[{'name':line.snapshot['name'],'cost':str(confirmed_cost),'number':purchase_id}],
            checklist_received=True,edited_by=actor)
        reference=original.references.get(number=purchase_id)
        reference.order=order
        reference.save(update_fields=['order'])
        for message in original.messages.all():
            MessageOrderLink.objects.get_or_create(message=message,order=order)
        if not original.processing_stopped:
            original.ignored_at=timezone.now()
            original.ignored_by=actor
            original.state='cancelled'
            original.comment='\n'.join(filter(None,[original.comment,'Группа сопоставлена с позициями собственного API-заказа; общий расход сохранён.']))
            original.save(update_fields=['ignored_at','ignored_by','state','comment'])
            AuditEvent.objects.create(order=original,actor=actor,kind='api_group_adopted',
                detail=f'intent={line.intent_id}; общий расход не изменён')
    else:
        order=original
        order.source='api_v2'
        order.buyer_id=line.intent.cart.buyer_id
        order.price=line.client_price
        order.checklist_received=True
        order.save(update_fields=['source','buyer','price','checklist_received'])
    AuditEvent.objects.create(order=order,actor=actor,kind='api_shop_adopted',
        detail=f'intent={line.intent_id}; purchase_id={purchase_id}; original={original.pk}')
    return order,target['receipt']


def record(context,line,receipt):
    if not context: return
    purchase=context['positions'][line.purchase_id]
    if purchase.digital_order_id not in (None,line.digital_order_id):
        # Разрешено только доказанное разложение исходной группы в этой транзакции.
        original=context['targets'].get(line.purchase_id)
        if not original or original['order'].pk!=purchase.digital_order_id: raise APIError('purchase_identity_conflict')
    if receipt is None:
        receipt=purchase.accounted_purchase or SupplierPurchase.objects.filter(order=line.digital_order,superseded_by__isnull=True).first()
    if receipt is None: raise APIError('purchase_expense_missing')
    purchase.digital_order=line.digital_order
    purchase.shop_line=line
    purchase.accounted_purchase=receipt
    purchase.accounted_amount=line.confirmed_cost
    purchase.identity_confirmed=True
    purchase.match_method='shop'
    purchase.save(update_fields=['digital_order','shop_line','accounted_purchase','accounted_amount','identity_confirmed','match_method'])
    from .api_import import link_pending_messages
    config=active_config(purchase.supplier_id)
    if config: link_pending_messages(config,purchase.external_order)


def adopt_completed_sale(line):
    """Уже оплаченная ручная Sale не проводится и не выдаётся повторно."""
    from digital_shop.models import BalanceHold
    sale=line.digital_order.sale
    if not sale or not sale.is_completed: return False
    movement=BalanceMovement.objects.filter(supplier_id=line.digital_order.supplier_id,sale=sale,kind='sale').first()
    if line.confirmed_cost and (not movement or movement.delta!=-line.confirmed_cost):
        raise APIError('purchase_payment_conflict')
    line.supplier_movement=movement
    line.settled_at=sale.completed_at
    hold=BalanceHold.objects.select_for_update().get(intent=line.intent)
    if hold.state!='active' or hold.remaining<line.client_price: raise APIError('purchase_hold_conflict')
    hold.remaining-=line.client_price
    if not hold.remaining: hold.state='settled'
    hold.save(update_fields=['remaining','state'])
    return True


def known_external_id(intent):
    from .api_import import available
    if not available(): return ''
    from .api_models import ExternalOrder
    order=ExternalOrder.objects.filter(intent=intent,client_order_id=intent.client_order_id).first()
    return order.external_id if order else ''


def requested_intents():
    from .api_import import available
    from .api_models import ExternalOrder
    if not available(): return []
    return ExternalOrder.objects.filter(owner_refresh_requested=True,
        intent__error_category__in=['unknown_order_status','unknown_status','partial_unconfirmed']).values_list('intent_id',flat=True)


def acknowledge_refresh(intent):
    from .api_models import ExternalOrder
    for row in ExternalOrder.objects.filter(intent=intent,owner_refresh_requested=True):
        row.owner_refresh_requested=False
        row.save(update_fields=['owner_refresh_requested'])
