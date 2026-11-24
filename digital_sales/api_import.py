"""Наблюдение внешних закупок и безопасное покрытие прежних расходов."""
import json
import hashlib
from datetime import timedelta
from decimal import Decimal
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from core.db_retry import retry_database_lock
from digital_prices.api import APIError
from digital_prices.provider import wire
from .api_contract import order_snapshot, digest, SUCCESS
from .api_models import PurchaseSyncConfig, ExternalOrder, ExternalPurchase, ApiObservation, ApiConflict, MessageOrderLink
from .models import Supplier, DigitalOrder, OrderReference, SupplierPurchase, AuditEvent
from .crypto import encrypt
from .parser import money


def available():
    return bool(getattr(settings,'DIGITAL_PURCHASE_SYNC_AVAILABLE',False))


def active_config(supplier_id):
    return PurchaseSyncConfig.objects.filter(supplier_id=supplier_id,enabled=True).first() if available() else None


def has_open_conflict(order):
    if not available(): return False
    from django.db.models import Q
    external_ids=order.api_purchases.values_list('external_order_id',flat=True)
    if order.source=='api_v2':
        return ApiConflict.objects.filter(resolved_at__isnull=True,digital_order=order).exists()
    return ApiConflict.objects.filter(Q(resolved_at__isnull=True)|Q(kind='unidentified_legacy_expense',resolution_code='keep')).filter(
        Q(digital_order=order)|Q(digital_order__isnull=True,external_order_id__in=external_ids)).exists()


def unidentified_expenses(supplier_id):
    from django.db.models import Prefetch
    candidates=SupplierPurchase.objects.filter(order__supplier_id=supplier_id,superseded_by__isnull=True,
        order__references__isnull=True).only('pk','amount').prefetch_related(Prefetch('api_coverage',
            queryset=ExternalPurchase.objects.only('accounted_purchase_id','accounted_amount')))
    unknown=[]
    # SQLite SUM(NUMERIC) может дать 0.30000000000000004: сравниваем денежные доли в Decimal.
    for receipt in candidates:
        amounts=[row.accounted_amount for row in receipt.api_coverage.all()]
        if not amounts or any(value is None for value in amounts) or sum(amounts,Decimal(0))!=receipt.amount:
            unknown.append(receipt.pk)
    return SupplierPurchase.objects.filter(pk__in=unknown)


def accounted_cost(order):
    """Доля прежних расходов, покрывающая заказ; не создаёт вторую квитанцию группы."""
    if not available(): return None
    rows=list(order.api_purchases.values('accounted_purchase_id','accounted_amount'))
    if not rows or not any(row['accounted_purchase_id'] for row in rows): return None
    if any(not row['accounted_purchase_id'] or row['accounted_amount'] is None for row in rows):
        from django.core.exceptions import ValidationError
        raise ValidationError('Финансовое покрытие группы подтверждено не полностью. Требуется сверка API.')
    return sum((row['accounted_amount'] for row in rows),Decimal(0))


def _resolve_current(external,snapshot,config):
    transient={'unknown_order_status','unknown_item_status','partial_unconfirmed','missing_items','amount_mismatch'}
    current=set(snapshot['issues'])
    for issue in external.conflicts.filter(resolved_at__isnull=True):
        resolved=issue.kind in transient and issue.kind not in current
        if issue.kind in ('identity_not_verified','telegram_identity_not_verified') and config.numbers_verified: resolved=True
        if issue.kind=='incomplete_group_identity' and issue.digital_order_id:
            resolved=set(issue.digital_order.references.values_list('number',flat=True))==set(issue.digital_order.api_purchases.values_list('purchase_id',flat=True))
        if issue.kind in ('status_mismatch','telegram_status_mismatch') and snapshot['complete']: resolved=True
        if issue.kind=='unidentified_legacy_expense' and not unidentified_expenses(external.supplier_id).exists(): resolved=True
        if issue.kind=='cost_mismatch' and issue.digital_order_id:
            costs=list(issue.digital_order.api_purchases.values_list('cost',flat=True))
            resolved=bool(costs) and sum(costs,Decimal(0))==issue.digital_order.cost
        if not resolved: continue
        issue.resolved_at=timezone.now()
        issue.resolution='Устранено новым согласованным состоянием источников'
        issue.resolution_code='source_updated'
        issue.save(update_fields=['resolved_at','resolution','resolution_code'])
        targets=DigitalOrder.objects.filter(pk=issue.digital_order_id) if issue.digital_order_id else DigitalOrder.objects.filter(api_purchases__external_order=external).distinct()
        for target in targets:
            target.review_reason='; '.join(part for part in target.review_reason.split('; ') if part!='Расхождение API: '+issue.kind)
            target.save(update_fields=['review_reason'])
            from .ingestion import _refresh
            _refresh(target)
        AuditEvent.objects.create(order=issue.digital_order,kind='api_conflict_resolved',detail=f'external={external.pk}; conflict={issue.pk}; источники согласованы')


def conflict(external, kind, detail, order=None):
    fingerprint=digest({'kind':kind,'order':order.pk if order else None,'detail':detail})
    row,created=ApiConflict.objects.get_or_create(external_order=external,fingerprint=fingerprint,
        defaults={'kind':kind,'detail':detail,'digital_order':order})
    if row.resolution_code=='source_updated':
        row.resolved_at=row.resolved_by=None
        row.resolution=row.resolution_code=''
        row.save(update_fields=['resolved_at','resolved_by','resolution','resolution_code'])
        created=True
    if created:
        AuditEvent.objects.create(order=order,kind='api_conflict',detail=f'external={external.pk}; conflict={row.pk}; kind={kind}')
        from .notifications import enqueue_alert
        enqueue_alert(f'api_conflict:{row.pk}',f'Закупка API №{external.pk}: требуется сверка ({kind}).')
    if order and not row.resolved_at and ('Расхождение API: '+kind) not in order.review_reason:
        from .ingestion import _issue
        _issue(order,'Расхождение API: '+kind)
    return row


@sensitive_variables()
def _observe(config, payload, snapshot):
    if ExternalOrder.objects.filter(external_id=snapshot['order_id']).exclude(supplier=config.supplier).exists():
        raise APIError('supplier_identity_conflict')
    external,_=ExternalOrder.objects.get_or_create(supplier=config.supplier,external_id=snapshot['order_id'])
    fingerprint=digest(payload)
    changed=external.fingerprint!=fingerprint
    ApiObservation.objects.get_or_create(external_order=external,fingerprint=fingerprint,
        defaults={'encrypted_payload':encrypt(json.loads(wire(payload),parse_float=str))})
    if external.fingerprint!=fingerprint:
        AuditEvent.objects.create(kind='api_snapshot_received',detail=f'external={external.pk}; fingerprint={fingerprint}')
    if external.client_order_id and snapshot['client_order_id']!=external.client_order_id:
        conflict(external,'client_identity_changed',{'previous':external.client_order_id,'current':snapshot['client_order_id']})
        external.error_category='client_identity_changed'
        external.next_at=timezone.now()+timedelta(minutes=5)
        external.save(update_fields=['error_category','next_at'])
        return external,False
    external.client_order_id=snapshot['client_order_id']
    if snapshot['occurred_at'] is not None: external.occurred_at=snapshot['occurred_at']
    external.status=snapshot['status']
    external.charged_total,external.quoted_total=snapshot['charged_total'],snapshot['quoted_total']
    external.fingerprint=fingerprint
    external.last_success_at=timezone.now()
    external.error_category=''
    external.next_at=timezone.now()+timedelta(seconds=3600 if snapshot['status'] in ('completed','finished','failed') else 60)
    external.poll_priority=30 if snapshot['status'] in ('completed','finished','failed') else 10
    from digital_shop.models import PurchaseIntent
    intents=PurchaseIntent.objects.filter(cart__buyer__isnull=False).filter(external_order_id=external.external_id)
    own=list(intents[:2])
    if snapshot['client_order_id']:
        by_client=PurchaseIntent.objects.filter(client_order_id=snapshot['client_order_id']).first()
        if by_client and all(row.pk!=by_client.pk for row in own): own.append(by_client)
    if len(own)>1 or own and own[0].external_order_id not in ('',external.external_id):
        conflict(external,'intent_identity_conflict',{'order_id':snapshot['order_id'],'client_order_id':snapshot['client_order_id']})
        external.error_category='intent_identity_conflict'
        external.next_at=timezone.now()+timedelta(minutes=5)
        external.save(update_fields=['error_category','next_at'])
        return external,False
    if own:
        if own[0].client_order_id!=snapshot['client_order_id'] or ExternalOrder.objects.filter(intent=own[0]).exclude(pk=external.pk).exists():
            conflict(external,'intent_identity_conflict',{'order_id':snapshot['order_id'],'client_order_id':snapshot['client_order_id']})
            external.error_category='intent_identity_conflict'
            external.next_at=timezone.now()+timedelta(minutes=5)
            external.save(update_fields=['error_category','next_at'])
            return external,False
        external.intent=own[0]
        if changed and own[0].state=='review' and own[0].error_category in ('unknown_order_status','unknown_status','partial_unconfirmed'):
            external.owner_refresh_requested=True
        if (changed or not own[0].external_order_id) and own[0].state in ('processing','uncertain','review'):
            own[0].next_at=timezone.now()
            own[0].save(update_fields=['next_at'])
    external.save()
    return external,True


@sensitive_variables()
def _positions(external, snapshot):
    positions=[]
    for item in snapshot['items']:
        purchase=ExternalPurchase.objects.filter(supplier=external.supplier,purchase_id=item['purchase_id']).first()
        if purchase and (purchase.external_order_id!=external.pk or purchase.line_id!=item['line_id']):
            conflict(external,'purchase_identity_conflict',{'purchase_id':item['purchase_id']})
            return None
        if purchase is None:
            purchase=ExternalPurchase(supplier=external.supplier,external_order=external,
                purchase_id=item['purchase_id'],line_id=item['line_id'])
        purchase.cost,purchase.quantity,purchase.status,purchase.paid=item['cost'],item['quantity'],item['status'],item['paid']
        if item['result'] is not None: purchase.encrypted_result=encrypt(item['result'])
        purchase.save()
        positions.append(purchase)
    disappeared=set(external.purchases.values_list('purchase_id',flat=True))-{row['purchase_id'] for row in snapshot['items']}
    if disappeared:
        conflict(external,'missing_previous_purchases',{'purchase_ids':sorted(disappeared)})
        return None
    return positions


def _bind(config,external,positions):
    unknown=[]
    for purchase in positions:
        if purchase.digital_order_id:
            continue
        reference=OrderReference.objects.filter(supplier=external.supplier,number=purchase.purchase_id).first() if config.numbers_verified else None
        if reference:
            purchase.digital_order=reference.order
            purchase.identity_confirmed=True
            purchase.match_method='number'
            purchase.save(update_fields=['digital_order','identity_confirmed','match_method'])
        else:
            unknown.append(purchase)
    if unknown and not config.numbers_verified:
        conflict(external,'identity_not_verified',{'purchase_ids':[row.purchase_id for row in unknown]})
        return
    if unknown:
        order=DigitalOrder.objects.create(supplier=external.supplier,source='api_import')
        for purchase in unknown:
            purchase.digital_order,purchase.identity_confirmed=order,True
            purchase.match_method='number'
            purchase.save(update_fields=['digital_order','identity_confirmed','match_method'])
            OrderReference.objects.create(supplier=external.supplier,order=order,number=purchase.purchase_id)


def _update_manual(external,order,snapshot):
    from .ingestion import _refresh
    purchases=list(order.api_purchases.select_related('external_order','accounted_purchase').order_by('pk'))
    before=(order.items,order.cost,order.checklist_received,order.goods_received,order.review_reason)
    refs=set(order.references.values_list('number',flat=True))
    numbers={row.purchase_id for row in purchases}
    if refs and refs!=numbers and not all(row.match_method=='manual' for row in purchases):
        conflict(external,'incomplete_group_identity',{'references':sorted(refs),'purchases':sorted(numbers)},order)
        return
    if order.source=='api_v2': return
    total=sum((row.cost for row in purchases),Decimal(0))
    # Подтверждённые суммы не исправляются обнаружением нового источника.
    receipt=SupplierPurchase.objects.filter(order=order,superseded_by__isnull=True).first()
    covered=all(row.accounted_purchase_id and row.accounted_amount is not None for row in purchases)
    partial_coverage=any(row.accounted_purchase_id for row in purchases) and not covered
    if partial_coverage:
        conflict(external,'expense_coverage_conflict',{},order)
        return
    recorded=sum((row.accounted_amount for row in purchases),Decimal(0)) if covered else receipt.amount if receipt else None
    if receipt is None and not covered and unidentified_expenses(order.supplier_id).exists():
        approved=external.conflicts.filter(kind='unidentified_legacy_expense',digital_order=order,resolution_code='separate').exists()
        if not approved:
            conflict(external,'unidentified_legacy_expense',{'receipt_ids':list(unidentified_expenses(order.supplier_id).values_list('pk',flat=True)[:30])},order)
            return
    if (recorded is not None and recorded!=total) or (order.checklist_received and order.cost!=total) or (order.sale_id and order.cost!=total):
        conflict(external,'cost_mismatch',{'crm':str(order.cost),'api':str(total)},order)
        return
    if order.sale_id:
        return
    if order.processing_stopped:
        conflict(external,'stopped_order',{},order)
        return
    if order.goods_received and any(row.status not in SUCCESS for row in purchases):
        conflict(external,'status_mismatch',{'crm':'goods_received','api':sorted({row.status for row in purchases})},order)
        return
    from django.db.models import Q
    pending=ApiConflict.objects.filter(resolved_at__isnull=True).filter(
        Q(digital_order=order)|Q(digital_order__isnull=True,external_order_id__in=[row.external_order_id for row in purchases]))
    if pending.exists():
        from .ingestion import _issue
        for issue in pending:
            if ('Расхождение API: '+issue.kind) not in order.review_reason:
                _issue(order,'Расхождение API: '+issue.kind)
        return
    old_names={str(row.get('number')):row['name'] for row in order.items if row.get('number')}
    if not order.checklist_received:
        order.items=[{'name':old_names.get(row.purchase_id,f'Закупка #{row.purchase_id} (строка {row.line_id})')[:255],
            'cost':str(row.cost),'number':row.purchase_id} for row in purchases]
        order.cost=total
        order.checklist_received=True
    ready=all(row.status in SUCCESS and row.encrypted_result and row.external_order.status in ('completed','finished') for row in purchases)
    order.goods_received=bool(ready)
    # Убираем только технические причины отсутствия данных, которые покрыты теми же номерами.
    resolved={'Нет выполненного статуса','Нет подтверждения оплаты поставщику',
        'Формат сообщения о заказе не распознан; оригинал сохранён. Проверьте состав вручную.'}
    order.review_reason='; '.join(part for part in order.review_reason.split('; ') if part and part not in resolved)
    order.save(update_fields=['items','cost','checklist_received','goods_received','review_reason','updated_at'])
    if receipt is None and not covered:
        receipt=SupplierPurchase.objects.create(order=order,amount=total,occurred_at=external.occurred_at or timezone.now())
    for purchase in purchases:
        if covered: continue
        if purchase.accounted_purchase_id not in (None,receipt.pk):
            conflict(external,'expense_coverage_conflict',{'purchase_id':purchase.purchase_id},order)
            return
        purchase.accounted_purchase=receipt
        purchase.accounted_amount=purchase.cost
        purchase.save(update_fields=['accounted_purchase','accounted_amount'])
    if before!=(order.items,order.cost,order.checklist_received,order.goods_received,order.review_reason):
        _refresh(order)


@retry_database_lock
@transaction.atomic
@sensitive_variables()
def apply_order(config_id,payload):
    if not available(): raise APIError('sync_disabled')
    config=PurchaseSyncConfig.objects.get(pk=config_id)
    if not config.enabled: raise APIError('sync_disabled')
    from .services import require
    require(config.actor,'digital_sales.configure_digital_bot','digital_sales.view_digital_reconciliation',
        'digital_sales.create_digital_sales','sales.create_sale')
    Supplier.objects.select_for_update().get(pk=config.supplier_id)
    snapshot=order_snapshot(payload)
    external,valid=_observe(config,payload,snapshot)
    if not valid: return external
    positions=_positions(external,snapshot)
    if positions is None: return external
    _resolve_current(external,snapshot,config)
    if external.intent_id:
        # Исполнитель автономного магазина остаётся единственным владельцем денег/выдачи.
        for kind in snapshot['issues']: conflict(external,kind,{'status':snapshot['status']})
        if snapshot['items'] and unidentified_expenses(external.supplier_id).exists():
            conflict(external,'unidentified_legacy_expense',{'receipt_ids':list(unidentified_expenses(external.supplier_id).values_list('pk',flat=True)[:30])})
        from digital_shop.models import PurchaseLine
        for purchase in positions:
            line=PurchaseLine.objects.filter(intent=external.intent,line_id=purchase.line_id).select_related('digital_order').first()
            if line and line.digital_order_id:
                if line.confirmed_cost is not None and line.confirmed_cost!=purchase.cost:
                    conflict(external,'cost_mismatch',{'accounted':str(line.confirmed_cost),'api':str(purchase.cost)},line.digital_order)
                if line.digital_order.goods_received and purchase.status not in SUCCESS:
                    conflict(external,'status_mismatch',{'crm':'goods_received','api':purchase.status},line.digital_order)
        link_pending_messages(config,external)
        return external
    _bind(config,external,positions)
    for kind in snapshot['issues']:
        conflict(external,kind,{'status':snapshot['status']})
    for order_id in {row.digital_order_id for row in positions if row.digital_order_id}:
        order=DigitalOrder.objects.select_for_update().get(pk=order_id)
        _update_manual(external,order,snapshot)
        AuditEvent.objects.create(order=order,kind='api_observed',detail=f'external={external.pk}; fingerprint={external.fingerprint}')
    link_pending_messages(config,external)
    return external


@sensitive_variables()
def store_invalid(external,payload,category):
    serialized=json.dumps(payload,sort_keys=True,ensure_ascii=False,default=str)
    fingerprint=hashlib.sha256(serialized.encode()).hexdigest()
    ApiObservation.objects.get_or_create(external_order=external,fingerprint=fingerprint,
        defaults={'encrypted_payload':encrypt(json.loads(serialized))})
    AuditEvent.objects.create(kind='api_invalid_snapshot',detail=f'external={external.pk}; category={category}')


def link_pending_messages(config,external):
    if not config.numbers_verified: return
    numbers=set(external.purchases.filter(identity_confirmed=True,digital_order__isnull=False).values_list('purchase_id',flat=True))
    if not numbers: return
    from .models import SupplierMessage
    from .ingestion import _apply
    for event in SupplierMessage.objects.filter(supplier=external.supplier,order__isnull=True).exclude(kind='balance'):
        reported=set(event.parsed.get('numbers',[]))
        if reported and reported<=numbers:
            target=_apply(event,event.parsed)
            if target:
                AuditEvent.objects.create(order=target,message=event,kind='api_pending_message_linked',
                    detail='Семантика номеров подтверждена; оригинал связан без повторного расхода')


def telegram_group(message,parsed,ids):
    """Групповое сообщение связывает несколько API-позиций без второй общей закупки."""
    config=active_config(message.supplier_id)
    if not config or not config.numbers_verified: return None
    positions=list(ExternalPurchase.objects.filter(supplier=message.supplier,purchase_id__in=parsed.get('numbers',[]),
        identity_confirmed=True,digital_order_id__in=ids).select_related('external_order'))
    if {row.purchase_id for row in positions}!=set(parsed.get('numbers',[])) or {row.digital_order_id for row in positions}!=ids:
        return None
    orders=list(DigitalOrder.objects.filter(pk__in=ids).order_by('pk'))
    if any(order.source not in ('api_import','api_v2') for order in orders): return None
    for order in orders: MessageOrderLink.objects.get_or_create(message=message,order=order)
    return orders[0]


def telegram_observation(message,parsed,order):
    if not active_config(message.supplier_id): return False
    purchases=list(ExternalPurchase.objects.filter(supplier=message.supplier,
        digital_order=order).select_related('external_order'))
    if not purchases: return False
    if parsed.get('unverified_forward'):
        conflict(purchases[0].external_order,'telegram_unverified_source',{'numbers':parsed.get('numbers',[])},order)
        return True
    linked=list(message.order_links.values_list('order_id',flat=True)) or [order.pk]
    covered=list(ExternalPurchase.objects.filter(digital_order_id__in=linked).select_related('external_order'))
    if parsed['kind']=='checklist':
        numbers=set(parsed.get('numbers',[]))
        manual=all(row.match_method=='manual' for row in covered)
        aliases=set(OrderReference.objects.filter(order_id__in=linked).values_list('number',flat=True)) if manual else set()
        scope=covered if manual else [row for row in covered if row.purchase_id in numbers]
        if not scope or numbers-{row.purchase_id for row in covered} and not (manual and numbers and numbers<=aliases):
            conflict(purchases[0].external_order,'telegram_group_mismatch',{'numbers':sorted(numbers)},order)
        elif money(parsed.get('total') or 0)!=sum((row.cost for row in scope),Decimal(0)):
            conflict(purchases[0].external_order,'telegram_cost_mismatch',{'telegram':str(parsed.get('total')),
                'api':str(sum((row.cost for row in scope),Decimal(0)))},order)
        elif order.source=='api_import' and not order.sale_id:
            # Названия из того же подтверждённого чек-листа уточняют технические подписи API.
            names={row.get('number'):row['name'] for row in parsed.get('items',[]) if row.get('number')}
            for target in DigitalOrder.objects.filter(pk__in=linked,source='api_import',sale__isnull=True):
                target.items=parsed['items'] if len(linked)==1 and len(scope)==len(covered) else [{**row,'name':names.get(row.get('number'),row['name'])} for row in target.items]
                target.save(update_fields=['items','updated_at'])
            order.refresh_from_db()
    elif parsed['kind']=='goods':
        if parsed.get('group_count',1)>1 and parsed['group_count']!=len(covered):
            conflict(purchases[0].external_order,'telegram_group_mismatch',{'count':parsed['group_count'],'known':len(covered)},order)
        elif any(row.status not in SUCCESS for row in covered):
            conflict(purchases[0].external_order,'telegram_status_mismatch',{'telegram':'goods','api':sorted({row.status for row in covered})},order)
    elif parsed['kind']=='cancelled' or parsed.get('cancelled'):
        conflict(purchases[0].external_order,'telegram_cancellation',{'numbers':parsed.get('numbers',[])},order)
    AuditEvent.objects.create(order=order,message=message,kind='api_telegram_linked',detail=f'external={purchases[0].external_order_id}')
    return True


def uncertain_reference(message,parsed,ids):
    config=active_config(message.supplier_id)
    if not config or config.numbers_verified: return False
    ambiguous=DigitalOrder.objects.filter(pk__in=ids,source__in=['api_v2','api_import'])
    for order in ambiguous:
        if order.api_purchases.filter(match_method='manual').exists(): continue
        for external in ExternalOrder.objects.filter(purchases__digital_order=order).distinct():
            conflict(external,'telegram_identity_not_verified',{'numbers':parsed.get('numbers',[])},order)
        AuditEvent.objects.create(message=message,kind='api_identity_unverified',
            detail='Сообщение сохранено без привязки: равенство номера Telegram и purchase_id не подтверждено')
        return True
    return False


def expand_reply_group(message,parsed):
    config=active_config(message.supplier_id)
    if not config or not config.numbers_verified or parsed.get('kind')!='goods' or parsed.get('group_count',1)<=1:
        return
    previous=message.__class__.objects.filter(supplier=message.supplier,chat_id=message.chat_id,
        message_id=parsed.get('reply_to_message_id')).order_by('-pk').first()
    if not previous or previous.parsed.get('kind')!='checklist' or previous.parsed.get('unverified_forward'):
        return
    numbers=set(previous.parsed.get('numbers',[]))
    if (len(numbers)!=parsed['group_count'] or not set(parsed.get('numbers',[]))<=numbers
            or any(issue!='Нет выполненного статуса' for issue in previous.parsed.get('issues',[]))):
        return
    confirmed=set(ExternalPurchase.objects.filter(supplier=message.supplier,purchase_id__in=numbers,
        identity_confirmed=True).values_list('purchase_id',flat=True))
    if confirmed==numbers:
        parsed['reported_numbers']=parsed['numbers']
        parsed['numbers']=sorted(numbers)
        parsed['group_reference_message_id']=previous.pk
        message.parsed=parsed
        message.save(update_fields=['parsed'])
