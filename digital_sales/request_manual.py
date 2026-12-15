"""Ручная проверка исключительных заявок; финансы и выдача остаются штатными."""
import hashlib
import json
import re
from datetime import timedelta
from decimal import Decimal
from django.core.exceptions import ValidationError,PermissionDenied
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from core.db_retry import retry_database_lock
from digital_shop.public import CustomerResult,checked
from .crypto import encrypt,decrypt
from .models import DigitalOrder,Supplier,AuditEvent
from .request_models import CustomerRequest,CustomerRequestStaff,ManualRequestDraft
from . import request_service as service
from .parser import money

PERMISSIONS=(*service.PERMISSIONS,'digital_sales.view_digital_secrets',
    'digital_sales.complete_digital_sales','sales.mark_sale_paid')


def actor_for(access):
    from telegram_bots.access import check_access
    from .services import require
    actor=check_access(access)
    if not service.config():raise ValidationError('Обработка заявок цифрового бота выключена.')
    return require(actor,*PERMISSIONS)


def eligible(request):
    order=request.digital_order
    if (request.state in ('completed','cancelled','changed') or not request.sent_at
            or not request.supplier_message_id or not order or order.sale_id
            or order.source!='telegram' or order.processing_stopped
            or order.buyer_id!=request.buyer_id or order.is_retail!=request.is_retail
            or order.supplier_id!=request.supplier_id or service.can_create_sale(request)):
        return False
    if any(event.kind=='cancelled' or event.parsed.get('cancelled') for event in order.messages.all()):
        return False
    return any(event.kind in ('pending','checklist','goods') and not event.forwarded
        and not event.parsed.get('unverified_forward') and event.sender_id in order.supplier.sender_ids
        and event.chat_id==request.supplier_chat_id and event.chat_id in order.supplier.chat_ids for event in order.messages.all())


def requests_for(access):
    actor_for(access)
    rows=CustomerRequest.objects.exclude(state__in=['completed','cancelled','changed']).filter(
        digital_order__isnull=False,digital_order__sale__isnull=True,sent_at__isnull=False,
        supplier_message_id__isnull=False).select_related('digital_order__supplier').prefetch_related(
        'digital_order__messages','digital_order__references').order_by('-pk')
    return [row for row in rows if eligible(row)]


def signature(request):
    events=[(row.pk,row.fingerprint,row.kind,row.attachment_state,
        hashlib.sha256(row.encrypted_payload.encode()).hexdigest()) for row in request.digital_order.messages.order_by('pk')]
    data=[events,request.fingerprint,request.buyer_id,request.is_retail,request.chat_id,
        list(request.digital_order.references.order_by('number').values_list('number',flat=True))]
    return hashlib.sha256(json.dumps(data,sort_keys=True,default=str).encode()).hexdigest()


@retry_database_lock
@transaction.atomic
def open_draft(request_id,access):
    actor_for(access)
    request=CustomerRequest.objects.select_for_update().select_related('digital_order__supplier').get(pk=request_id)
    service.check_binding(request)
    if not eligible(request):raise ValidationError('Ручное оформление этого заказа сейчас недоступно. Обновите список.')
    for previous in ManualRequestDraft.objects.filter(access=access,state='open'):
        previous.state='cancelled';previous.save(update_fields=['state','updated_at'])
    for session in CustomerRequestStaff.objects.filter(access=access):
        session.price_request=None;session.expires_at=None;session.save(update_fields=['price_request','expires_at'])
    order=request.digital_order
    return ManualRequestDraft.objects.create(access=access,request=request,request_revision=request.revision,
        order_revision=order.revision,source_signature=signature(request),
        cost=order.cost if order.checklist_received or order.cost>0 else None,price=order.price,
        expires_at=timezone.now()+timedelta(minutes=30))


def checked_draft(pk,revision,access,*,lock=True):
    actor=actor_for(access)
    query=ManualRequestDraft.objects.select_related('request__digital_order__supplier','access')
    if lock:query=query.select_for_update()
    draft=query.get(pk=pk,access=access)
    if draft.state=='completed':return draft,actor
    if draft.state!='open' or draft.expires_at<=timezone.now():
        raise ValidationError('Ручной черновик закрыт или истёк. Откройте заказ заново.')
    request=draft.request
    service.check_binding(request)
    if (draft.revision!=revision or draft.request_revision!=request.revision
            or draft.order_revision!=request.digital_order.revision or draft.source_signature!=signature(request)):
        raise ValidationError('Заказ или сообщения изменились. Откройте ручную карточку заново и проверьте данные.')
    if not eligible(request):raise ValidationError('Заказ уже оформлен, остановлен или доступен для обычного оформления.')
    return draft,actor


@retry_database_lock
@transaction.atomic
def set_amount(pk,revision,access,field,value):
    draft,_=checked_draft(pk,revision,access)
    if draft.state!='open' or field not in ('cost','price'):raise ValidationError('Черновик недоступен для изменения.')
    amount=money(value,positive=field=='price')
    if amount<0:raise ValidationError('Себестоимость не может быть отрицательной.')
    setattr(draft,field,amount)
    draft.stage='card';draft.revision+=1;draft.encrypted_result='';draft.result_mode=''
    draft.save()
    return draft


@sensitive_variables()
def supplier_data(request):
    from .request_results import prepare_result
    safe=None
    try:
        result=prepare_result(request.digital_order,request.number)
        if result.get('source_ids'):safe=result
    except ValidationError:
        pass
    parts=[];seen=set()
    for event in request.digital_order.messages.filter(kind__in=['goods','data']).order_by('-pk'):
        key=(event.chat_id,event.message_id)
        if key in seen:continue
        seen.add(key)
        payload=decrypt(event.encrypted_payload)
        text=payload.get('text','').strip()
        if text:
            chunks=[];current=[];size=0
            for character in text:
                units=len(character.encode('utf-16-le'))//2
                if size+units>3300:
                    chunks.append(''.join(current));current=[];size=0
                current.append(character);size+=units
            if current:chunks.append(''.join(current))
            parts.extend(chunks)
        if payload.get('file') or payload.get('attachments'):
            parts.append('Есть вложение поставщика. Автоматически пересылать его нельзя; укажите клиентские данные текстом или выберите «Заказ выполнен».')
    return safe,parts


@retry_database_lock
@transaction.atomic
def choose_result(pk,revision,access):
    draft,_=checked_draft(pk,revision,access)
    if draft.state!='open' or draft.cost is None or draft.price is None:
        raise ValidationError('Укажите себестоимость и положительную итоговую цену перед созданием продажи.')
    safe,_=supplier_data(draft.request)
    draft.encrypted_result=encrypt(safe) if safe else ''
    draft.result_mode='supplier' if safe else ''
    draft.stage='choice';draft.revision+=1;draft.save()
    return draft


@sensitive_variables()
def client_result(request,text):
    from .request_results import MONEY,validate_account_provider
    validate_account_provider(text)
    value=checked(str(text).strip())
    if not value:raise ValidationError('Сообщение для покупателя не должно быть пустым.')
    if any(ord(character)<32 and character not in '\n\r\t' for character in value):
        raise ValidationError('Удалите управляющие символы из сообщения для покупателя.')
    if MONEY.search(value):raise ValidationError('В данных найдены денежные суммы или контакт поставщика. Пришлите только данные для покупателя.')
    for number in request.digital_order.references.values_list('number',flat=True):
        if re.search(r'(?:#|заказ\s*№?\s*)'+re.escape(number)+r'(?!\d)',value,re.I):
            raise ValidationError('Удалите внутренний номер заказа поставщика из клиентского сообщения.')
    result=CustomerResult('✅ Заказ №'+request.number,tuple(value.splitlines()))
    return {'parts':result.parts(),'source_ids':[],'manual':True}


@retry_database_lock
@transaction.atomic
@sensitive_variables()
def finish(pk,revision,access,*,mode,text=''):
    # Единый порядок блокировок поставщика и заказа сохраняет сериализацию денег.
    identity=ManualRequestDraft.objects.select_related('request__digital_order').get(pk=pk,access=access)
    Supplier.objects.select_for_update().get(pk=identity.request.digital_order.supplier_id)
    CustomerRequest.objects.select_for_update().get(pk=identity.request_id)
    DigitalOrder.objects.select_for_update().get(pk=identity.request.digital_order_id)
    draft,actor=checked_draft(pk,revision,access)
    if draft.state=='completed':return draft.sale
    if draft.cost is None or draft.price is None or draft.stage not in ('choice','input_result'):
        raise ValidationError('Сначала проверьте суммы и выберите данные для покупателя.')
    request=draft.request;order=request.digital_order
    if request.result_status=='supplier_error' and mode!='manual':
        raise ValidationError('Отправьте правильные данные аккаунта одним сообщением.')
    if mode=='supplier':
        if not draft.encrypted_result or draft.result_mode!='supplier':raise ValidationError('Безопасные данные поставщика не распознаны. Введите данные вручную.')
        result=decrypt(draft.encrypted_result)
    elif mode=='manual':result=client_result(request,text)
    elif mode=='completed':result={'parts':[f'✅ Заказ №{request.number}\nЗаказ выполнен.'],'source_ids':[],'manual':True}
    else:raise ValidationError('Выберите способ выдачи.')
    for part in result['parts']:checked(part)
    from .services import normalized_items,allocate_price,save_draft,confirm_order
    from .ingestion import correct_checklist
    rows=normalized_items(order.items) if order.items else [
        {'name':'Цифровая услуга','cost':'0','number':number} for number in order.references.values_list('number',flat=True)]
    if not rows:raise ValidationError('У принятого заказа не найден номер поставщика. Сначала проверьте связь в CRM.')
    for row,cost in zip(rows,allocate_price(draft.cost,[money(row['cost']) for row in rows]),strict=True):row['cost']=str(cost)
    order=correct_checklist(actor=actor,order_id=order.pk,revision=order.revision,items=rows,
        reason='Ручное оформление сотрудником в цифровом боте',goods_confirmed=True)
    # Цена ручного черновика фиксируется независимо от пересчёта каталога.
    order=save_draft(actor=actor,order_id=order.pk,revision=order.revision,buyer_id=request.buyer_id,
        is_retail=request.is_retail,price=draft.price)
    draft.order_revision=order.revision;draft.encrypted_result=encrypt(result)
    draft.result_mode=mode;draft.state='approving';draft.save()
    sale=confirm_order(actor=actor,order_id=order.pk,revision=order.revision,complete_immediately=True)
    draft.state='completed';draft.sale=sale;draft.revision+=1;draft.save()
    AuditEvent.objects.create(order=order,actor=actor,kind='request_manual_sale',
        detail=f'request={request.pk}; draft={draft.pk}; mode={mode}; sale={sale.pk}')
    return sale


@sensitive_variables()
def approved_result(request,sale):
    """Выдача только в той же транзакции, где сотрудник подтвердил ручную продажу."""
    draft=ManualRequestDraft.objects.filter(request=request,state='approving').select_related('access').first()
    if draft is None:return None
    actor=actor_for(draft.access)
    order=request.digital_order
    if (actor.pk!=sale.created_by_id or draft.expires_at<=timezone.now() or draft.order_revision>=order.revision
            or request.revision!=draft.request_revision or draft.source_signature!=signature(request)
            or sale.creation_key!=order.creation_key
            or order.cost!=draft.cost or sale.total_amount!=draft.price or order.sale_id!=sale.pk):
        raise PermissionDenied('Ручная выдача не соответствует подтверждённой продаже.')
    result=decrypt(draft.encrypted_result)
    for part in result['parts']:checked(part)
    return result
