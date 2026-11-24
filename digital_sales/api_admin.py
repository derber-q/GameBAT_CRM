"""Явные административные действия сверки; без отправки закупок поставщику."""
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from core.db_retry import retry_database_lock
from .api_import import available,apply_order
from .api_models import PurchaseSyncConfig,ExternalOrder,ExternalPurchase,ApiConflict
from .models import Supplier,DigitalOrder,SupplierPurchase,OrderReference,AuditEvent
from .services import require,record_id
from .crypto import decrypt


def administrator(actor,*,financial=False):
    permissions=['digital_sales.configure_digital_bot','digital_sales.view_digital_reconciliation']
    if financial: permissions+=['digital_sales.adjust_digital_balances']
    if not available(): raise ValidationError('Модуль синхронизации не установлен или отключён.')
    return require(actor,*permissions)


@retry_database_lock
@transaction.atomic
def configure(*,actor,supplier_id,enabled,numbers_verified,evidence,revision=None):
    actor=administrator(actor)
    if enabled: require(actor,'digital_sales.create_digital_sales','sales.create_sale')
    supplier=Supplier.objects.select_for_update().get(pk=record_id(supplier_id))
    config,created=PurchaseSyncConfig.objects.select_for_update().get_or_create(supplier=supplier)
    if not created and revision is None: raise ValidationError('Обновите форму настроек перед сохранением.')
    if revision is not None and str(config.revision)!=str(revision): raise ValidationError('Настройки уже изменены. Обновите страницу.')
    if numbers_verified and not 10<=len(str(evidence).strip())<=500:
        raise ValidationError('Укажите проверяемое подтверждение семантики номеров (10–500 символов).')
    if PurchaseSyncConfig.objects.exclude(pk=config.pk).filter(enabled=True).exists():
        raise ValidationError('Общий API-ключ уже используется другим поставщиком. Нужна отдельная сверка привязки.')
    config.enabled,config.numbers_verified=bool(enabled),bool(numbers_verified)
    config.identity_evidence=str(evidence).strip()[:500]
    config.actor=actor
    config.revision+=1
    config.next_at=timezone.now()
    if not enabled: config.lease_owner=config.lease_until=None
    config.save()
    AuditEvent.objects.create(actor=actor,kind='api_sync_configured',
        detail=f'supplier={supplier.pk}; enabled={config.enabled}; numbers_verified={config.numbers_verified}; {config.identity_evidence}'[:500])
    return config


@retry_database_lock
@transaction.atomic
def request_rescan(*,actor,config_id,external_id=None,full=False):
    actor=administrator(actor)
    config=PurchaseSyncConfig.objects.select_for_update().get(pk=record_id(config_id))
    if external_id:
        row=ExternalOrder.objects.get(pk=record_id(external_id),supplier=config.supplier)
        row.next_at=timezone.now()
        row.poll_priority=0
        row.save(update_fields=['next_at','poll_priority'])
    if full:
        config.page=1
        config.phase=0
        config.lease_owner=config.lease_until=None
    config.next_at=timezone.now()
    config.save(update_fields=['next_at','page','phase','lease_owner','lease_until'])
    AuditEvent.objects.create(actor=actor,kind='api_rescan_requested',detail=f'supplier={config.supplier_id}; external={external_id}; full={bool(full)}')


@retry_database_lock
@transaction.atomic
@sensitive_variables()
def manual_match(*,actor,external_id,order_id,fingerprint,reason):
    actor=administrator(actor)
    require(actor,'digital_sales.create_digital_sales','sales.create_sale')
    if not 10<=len(str(reason).strip())<=500: raise ValidationError('Укажите основание сопоставления (10–500 символов).')
    source=ExternalOrder.objects.get(pk=record_id(external_id))
    Supplier.objects.select_for_update().get(pk=source.supplier_id)
    external=ExternalOrder.objects.select_for_update().get(pk=source.pk)
    if external.fingerprint!=fingerprint: raise ValidationError('Ответ API изменился. Проверьте актуальные сведения.')
    if external.intent_id: raise ValidationError('Собственным заказом магазина управляет его исполнитель.')
    target=DigitalOrder.objects.select_for_update().get(pk=record_id(order_id),supplier=external.supplier)
    if (target.processing_stopped and not target.sale_id) or target.source=='api_v2':
        raise ValidationError('Выберите действующий входящий заказ без созданной продажи.')
    positions=list(external.purchases.select_related('accounted_purchase'))
    if not positions: raise ValidationError('В ответе нет закупленных позиций.')
    old_ids={row.digital_order_id for row in positions if row.digital_order_id and row.digital_order_id!=target.pk}
    for old in DigitalOrder.objects.select_for_update().filter(pk__in=old_ids):
        if old.source!='api_import' or old.sale_id or old.buyer_id or old.price is not None:
            raise ValidationError('Прежняя связь уже используется. Нужна отдельная проверка.')
        if old.api_purchases.exclude(external_order=external).exists():
            raise ValidationError('Нельзя перенести часть уже связанной группы.')
    target_receipt=SupplierPurchase.objects.filter(order=target,superseded_by__isnull=True).first()
    receipts={row.accounted_purchase_id for row in positions if row.accounted_purchase_id}
    if target_receipt and receipts-{target_receipt.pk}:
        raise ValidationError('Оба источника уже учтены финансово. Корректировка журнала выполняется отдельно.')
    if target.sale_id:
        total=sum((row.cost for row in positions),Decimal(0))
        if SupplierPurchase.objects.filter(order_id__in=old_ids).exists() or target.cost!=total or target_receipt is None or target_receipt.amount!=total:
            raise ValidationError('Историческая Sale связывается только с тем же подтверждённым расходом без исправления суммы.')
    for row in positions:
        row.digital_order,row.identity_confirmed,row.match_method=target,True,'manual'
        if target.sale_id:
            row.accounted_purchase,row.accounted_amount=target_receipt,row.cost
        row.save(update_fields=['digital_order','identity_confirmed','match_method','accounted_purchase','accounted_amount'])
    for ref in OrderReference.objects.filter(order_id__in=old_ids):
        ref.order=target
        ref.save(update_fields=['order'])
    for old in DigitalOrder.objects.filter(pk__in=old_ids):
        for issue in external.conflicts.filter(digital_order=old):
            issue.digital_order=target
            issue.save(update_fields=['digital_order'])
        for event in old.messages.all():
            from .api_models import MessageOrderLink
            MessageOrderLink.objects.get_or_create(message=event,order=target)
        old.state='cancelled'; old.ignored_at=timezone.now(); old.ignored_by=actor
        old.comment='\n'.join(filter(None,[old.comment,f'Источники сопоставлены с заказом №{target.pk}: {reason}']))[:5000]
        old.save(update_fields=['state','ignored_at','ignored_by','comment'])
        AuditEvent.objects.create(order=old,actor=actor,kind='api_group_adopted',detail=f'Ручная привязка external={external.pk}; target={target.pk}')
    for issue in external.conflicts.filter(kind='identity_not_verified',resolved_at__isnull=True):
        issue.resolved_at,issue.resolved_by,issue.resolution=timezone.now(),actor,reason
        issue.resolution_code='linked'
        issue.save(update_fields=['resolved_at','resolved_by','resolution','resolution_code'])
    for issue in external.conflicts.filter(kind='unidentified_legacy_expense',resolved_at__isnull=True):
        if target_receipt and target_receipt.pk in issue.detail.get('receipt_ids',[]):
            issue.resolved_at,issue.resolved_by,issue.resolution=timezone.now(),actor,reason
            issue.resolution_code='linked'
            issue.save(update_fields=['resolved_at','resolved_by','resolution','resolution_code'])
    config=PurchaseSyncConfig.objects.get(supplier=external.supplier)
    if not config.enabled: raise ValidationError('Сначала разрешите синхронизацию поставщика.')
    observation=external.observations.get(fingerprint=external.fingerprint)
    result=apply_order(config.pk,decrypt(observation.encrypted_payload))
    AuditEvent.objects.create(order=target,actor=actor,kind='api_manually_matched',detail=f'external={external.pk}; {reason}'[:500])
    return result


@retry_database_lock
@transaction.atomic
def keep_existing(*,actor,conflict_id,reason):
    actor=administrator(actor,financial=True)
    if not 10<=len(str(reason).strip())<=500: raise ValidationError('Укажите результат сверки (10–500 символов).')
    source=ApiConflict.objects.select_related('external_order').get(pk=record_id(conflict_id))
    Supplier.objects.select_for_update().get(pk=source.external_order.supplier_id)
    issue=ApiConflict.objects.select_for_update().get(pk=source.pk)
    if issue.resolved_at: return issue
    issue.resolved_at,issue.resolved_by,issue.resolution=timezone.now(),actor,str(reason).strip()
    issue.resolution_code='keep'
    issue.save(update_fields=['resolved_at','resolved_by','resolution','resolution_code'])
    ids=[issue.digital_order_id] if issue.digital_order_id else issue.external_order.purchases.values_list('digital_order_id',flat=True)
    from .ingestion import _refresh
    for order in DigitalOrder.objects.filter(pk__in=ids):
        order.review_reason='; '.join(part for part in order.review_reason.split('; ') if part!='Расхождение API: '+issue.kind)
        order.save(update_fields=['review_reason'])
        _refresh(order)
    AuditEvent.objects.create(order=issue.digital_order,actor=actor,kind='api_conflict_decided',
        detail=f'conflict={issue.pk}; существующий учёт сохранён; {reason}'[:500])
    return issue


@retry_database_lock
@transaction.atomic
@sensitive_variables()
def accept_api_cost(*,actor,conflict_id,fingerprint,reason):
    """Единичная ручная коррекция до Sale; общий/исторический расход не дробится."""
    actor=administrator(actor,financial=True)
    require(actor,'digital_sales.create_digital_sales','sales.create_sale')
    if not 10<=len(str(reason).strip())<=500: raise ValidationError('Укажите проверяемое основание коррекции.')
    source=ApiConflict.objects.select_related('external_order').get(pk=record_id(conflict_id))
    Supplier.objects.select_for_update().get(pk=source.external_order.supplier_id)
    issue=ApiConflict.objects.select_for_update().select_related('external_order','digital_order').get(pk=source.pk)
    if issue.resolved_at:
        if issue.resolution_code=='accept_cost': return issue
        raise ValidationError('Для этого расхождения уже сохранено другое решение. Обновите страницу.')
    if issue.kind not in ('cost_mismatch','telegram_cost_mismatch') or not issue.digital_order_id:
        raise ValidationError('Для этого расхождения финансовая коррекция недопустима.')
    order=DigitalOrder.objects.select_for_update().get(pk=issue.digital_order_id)
    if order.sale_id or order.processing_stopped or order.source=='api_v2':
        raise ValidationError('Историческая Sale и покупки автономного магазина не пересчитываются.')
    external=issue.external_order
    if external.fingerprint!=fingerprint: raise ValidationError('Ответ API изменился. Обновите сверку.')
    from .api_contract import order_snapshot
    snapshot=order_snapshot(decrypt(external.observations.get(fingerprint=external.fingerprint).encrypted_payload))
    if snapshot['issues']: raise ValidationError('Сначала устраните неполный или противоречивый ответ API.')
    positions=list(order.api_purchases.select_related('accounted_purchase'))
    if not positions or any(row.external_order_id!=external.pk or row.shop_line_id for row in positions):
        raise ValidationError('Общая закупка покрывает другие источники; требуется отдельная финансовая операция.')
    receipt=SupplierPurchase.objects.select_for_update().filter(order=order,superseded_by__isnull=True).first()
    if not receipt or receipt.api_coverage.exclude(digital_order=order).exists():
        raise ValidationError('Общий расход других заказов нельзя менять этой кнопкой.')
    before=receipt.amount
    total=sum((row.cost for row in positions),Decimal(0))
    names={row.get('number'):row['name'] for row in order.items if row.get('number')}
    order.items=[{'name':names.get(row.purchase_id,f'Закупка #{row.purchase_id}'),'cost':str(row.cost),'number':row.purchase_id} for row in positions]
    order.cost=total
    order.checklist_received=True
    order.save(update_fields=['items','cost','checklist_received','updated_at'])
    receipt.amount=total
    receipt.save(update_fields=['amount'])
    for row in positions:
        row.accounted_purchase,row.accounted_amount=receipt,row.cost
        row.save(update_fields=['accounted_purchase','accounted_amount'])
    issue.resolved_at,issue.resolved_by=timezone.now(),actor
    issue.resolution=f'Принята себестоимость API: {before} -> {total}; {reason}'[:500]
    issue.resolution_code='accept_cost'
    issue.save(update_fields=['resolved_at','resolved_by','resolution','resolution_code'])
    order.review_reason='; '.join(part for part in order.review_reason.split('; ') if part!='Расхождение API: '+issue.kind)
    order.save(update_fields=['review_reason'])
    from .ingestion import _refresh
    _refresh(order)
    AuditEvent.objects.create(order=order,actor=actor,kind='api_cost_corrected',detail=issue.resolution)
    return issue


@retry_database_lock
@transaction.atomic
def confirm_distinct(*,actor,conflict_id,fingerprint,reason):
    actor=administrator(actor,financial=True)
    require(actor,'digital_sales.create_digital_sales','sales.create_sale')
    if not 10<=len(str(reason).strip())<=500: raise ValidationError('Укажите доказательство, что это отдельная новая закупка.')
    source=ApiConflict.objects.select_related('external_order').get(pk=record_id(conflict_id))
    Supplier.objects.select_for_update().get(pk=source.external_order.supplier_id)
    issue=ApiConflict.objects.select_for_update().select_related('external_order').get(pk=source.pk)
    if issue.kind!='unidentified_legacy_expense': raise ValidationError('Неподходящий вид расхождения.')
    if issue.external_order.fingerprint!=fingerprint: raise ValidationError('Ответ API изменился. Обновите страницу.')
    if issue.resolution_code=='separate': return issue
    previous=issue.resolution
    issue.resolution_code='separate'
    issue.resolved_at,issue.resolved_by,issue.resolution=timezone.now(),actor,str(reason).strip()
    issue.save(update_fields=['resolved_at','resolved_by','resolution','resolution_code'])
    if issue.digital_order_id:
        order=issue.digital_order
        order.review_reason='; '.join(part for part in order.review_reason.split('; ') if part!='Расхождение API: '+issue.kind)
        order.save(update_fields=['review_reason'])
    config=PurchaseSyncConfig.objects.get(supplier=issue.external_order.supplier)
    observation=issue.external_order.observations.get(fingerprint=fingerprint)
    apply_order(config.pk,decrypt(observation.encrypted_payload))
    if issue.external_order.intent_id:
        require(actor,'digital_shop.manage_shop')
        from digital_shop.models import PurchaseIntent
        intent=PurchaseIntent.objects.select_for_update().get(pk=issue.external_order.intent_id)
        if intent.state=='review' and intent.error_category=='purchase_identity_ambiguous':
            intent.state='processing'
            intent.external_order_id=issue.external_order.external_id
            intent.error_category=''
            intent.next_at=timezone.now()
            intent.save(update_fields=['state','external_order_id','error_category','next_at'])
    AuditEvent.objects.create(order=issue.digital_order,actor=actor,kind='api_distinct_confirmed',
        detail=f'conflict={issue.pk}; прежнее решение={previous[:100]}; отдельная закупка: {reason}'[:500])
    return issue
