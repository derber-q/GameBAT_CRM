"""Выдача готовых аккаунтов без фразы «заказ готов»: сначала связь и полные реквизиты."""
import re
import hashlib,json
from datetime import timedelta,datetime,timezone as dt_timezone,date
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from .models import SupplierMessage,OrderReference,DigitalOrder,AuditEvent,SupplierPurchase,Notification
from .parser import MONEY,money
from .request_results import LABEL,account_only,prepare_result,bare_account_pair
from .crypto import encrypt,decrypt


def looks_account_data(text):
    return isinstance(text,str) and bool(re.search(r'данные\s+аккаунта',text,re.I) or LABEL.search(text) or bare_account_pair(text))


@sensitive_variables()
def quarantine_account_source(source,supplier):
    text=source.get('text',source.get('caption',''))
    if not isinstance(text,str) or len(text)>32768 or not looks_account_data(text): return
    message_id=source.get('message_id'); sender=(source.get('from') or {}).get('id'); chat=source['chat']['id']
    if type(message_id) is not int or message_id<=0: return
    origin=source.get('forward_origin') or {}
    payload={'text':text,'forward_origin':origin,'attachments':[],'untrusted_sender_id':sender}
    digest=hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    if SupplierMessage.objects.filter(supplier=supplier,chat_id=chat,fingerprint=digest).exists(): return
    previous=SupplierMessage.objects.filter(chat_id=chat,message_id=message_id).order_by('-edit_version').first()
    version=previous.edit_version+1 if previous else 0
    message=SupplierMessage.objects.create(supplier=supplier,chat_id=chat,message_id=message_id,sender_id=sender,
        edit_version=version,occurred_at=timezone.now(),forwarded=bool(origin),kind='data',fingerprint=digest,
        encrypted_payload=encrypt(payload),parsed={'kind':'data','numbers':[],'balance':None,'unverified_forward':True,'untrusted_sender':True})
    AuditEvent.objects.create(message=message,kind='account_sender_review',detail='Данные сохранены без назначения заказу: требуется проверка отправителя')
    from .notifications import enqueue_alert
    enqueue_alert(f'account_sender:{message.pk}',f'Получены данные аккаунта от неподтверждённого отправителя. '
        f'Оригинал сохранён без проведения заказа (сообщение {message.pk}). Проверьте отправителя в настройках.')


@sensitive_variables()
def account_match_hints(source,text):
    reply=source.get('reply_to_message') or {}
    external=source.get('external_reply') or {}
    reply_id=reply.get('message_id')
    if not reply_id and (external.get('chat') or {}).get('id')==source['chat']['id']: reply_id=external.get('message_id')
    if type(reply_id) is not int or not 0<reply_id<2**63: reply_id=None
    headers=[]
    for body in (text,reply.get('text'),(source.get('quote') or {}).get('text')):
        if not isinstance(body,str): continue
        first=LABEL.search(body); headers.append(body[:first.start()] if first else body)
    refs=set(re.findall(r'[#№]\s*(\d{1,20})','\n'.join(headers)))
    return reply_id,refs


@sensitive_variables()
def account_numbers(source,supplier,text):
    chat_id=source['chat']['id']; ids=set()
    reply_id,refs=account_match_hints(source,text)
    if len(refs)>100: return []
    if reply_id:
        ids.update(SupplierMessage.objects.filter(supplier=supplier,chat_id=chat_id,message_id=reply_id,
            order__isnull=False).values_list('order_id',flat=True))
        from .request_models import CustomerRequest
        ids.update(CustomerRequest.objects.filter(supplier=supplier,supplier_chat_id=chat_id,
            supplier_message_id=reply_id,digital_order__isnull=False).values_list('digital_order_id',flat=True))
    first=LABEL.search(text); header=text[:first.start()] if first else text
    if refs:
        references=list(OrderReference.objects.filter(supplier=supplier,number__in=refs).values_list('number','order_id'))
        if {number for number,_ in references}!=refs: return []
        ids.update(order_id for _,order_id in references)
    if len(ids)==1:
        return list(OrderReference.objects.filter(order_id=next(iter(ids))).values_list('number',flat=True))
    if ids: return []
    # Не подменяем неизвестный reply другим аккаунтом той же стоимости: ждём его чек-лист.
    if reply_id: return []
    # Отдельная карточка покупки: только уникальный аккаунт с той же закупочной ценой, регионом и временем.
    price=re.search(r'цена\s+покупки\s*:\s*'+MONEY,header,re.I)
    from .auto_pricing import regions,context
    countries=regions(header)
    stamp=source.get('date')
    if not price or len(countries)!=1 or type(stamp) is not int or not 0<stamp<253402300799: return []
    at=datetime.fromtimestamp(stamp,tz=dt_timezone.utc); candidates=[]
    bought=re.search(r'дата\s+покупки\s*:\s*(\d{4}-\d{2}-\d{2})',header,re.I)
    try: bought_date=date.fromisoformat(bought[1]) if bought else None
    except ValueError: return []
    for order in DigitalOrder.objects.filter(supplier=supplier,sale__isnull=True,goods_received=False,
            created_at__gte=at-timedelta(days=3),created_at__lte=at+timedelta(minutes=3)):
        if order.processing_stopped or order.review_reason or not account_only(order.items) or order.cost!=money(price[1]): continue
        if bought_date and bought_date not in (order.created_at.date(),timezone.localtime(order.created_at).date()): continue
        hints,_=context(order)
        if countries<={line.split(':',1)[1] for line in hints if line.startswith('_region:')}:
            candidates.append(order)
    return list(candidates[0].references.values_list('number',flat=True)) if len(candidates)==1 else []


@sensitive_variables()
def accept_complete_account(message,order):
    if (message.parsed.get('unverified_forward') or order.sale_id or order.processing_stopped
            or order.review_reason): return False
    from .auto_pricing import context
    _,new_accounts=context(order)
    if not new_accounts and not account_only(order.items): return False
    checklist=None
    if not order.checklist_received:
        # Для отдельного аккаунта полные реквизиты доказывают выполнение даже без смены статуса.
        # Для пакета с играми/подписками реквизиты не подтверждают выполнение остальных услуг.
        if order.source not in ('telegram','manual') or not account_only(order.items): return False
        checklist=order.messages.filter(kind='checklist').order_by('-pk').first()
        if (not checklist or checklist.parsed.get('unverified_forward') or checklist.parsed.get('cancelled')
                or set(checklist.parsed.get('issues',[]))-{'Нет выполненного статуса'}
                or not checklist.parsed.get('numbers') or checklist.parsed.get('items')!=order.items
                or checklist.parsed.get('total') is None or money(checklist.parsed['total'])!=order.cost): return False
    try: result=prepare_result(order,f'CRM-{order.pk}')
    except ValidationError: return False
    labels={line.partition(':')[0] for part in result['parts'] for line in part.splitlines()}
    if not (labels & {'Логин','Почта','Почта PlayStation'} and labels & {'Пароль','Пароль PlayStation'}): return False
    if checklist:
        purchase,_=SupplierPurchase.objects.get_or_create(order=order,defaults={'message':checklist,'amount':order.cost,'occurred_at':checklist.occurred_at})
        if purchase.amount!=order.cost or purchase.superseded_by_id: return False
        order.checklist_received=True; order.save(update_fields=['checklist_received'])
        AuditEvent.objects.create(order=order,message=message,kind='account_checklist_completed',
            detail='Полные реквизиты подтверждают выполнение отдельного аккаунта; состав и стоимость чек-листа проверены')
    order.goods_received=True; order.save(update_fields=['goods_received'])
    AuditEvent.objects.create(order=order,message=message,kind='account_data_fulfilled',detail='Полные данные аккаунта связаны с выполненным чек-листом')
    return True


@sensitive_variables()
def reconcile_account_messages(order,trigger):
    """Повторяем связь сохранённой выдачи, когда её чек-лист/заявка стали известны."""
    if order.sale_id or order.processing_stopped or order.review_reason or not order.items or order.source=='api_v2': return False
    from .ingestion import _apply
    references=set(order.references.values_list('number',flat=True))
    if not references: return False
    linked=False
    for message in SupplierMessage.objects.select_for_update().filter(supplier=order.supplier,chat_id=trigger.chat_id,
            kind='data',order__isnull=True,parsed__unverified_forward=False).order_by('-pk'):
        if message.parsed.get('account_references_overflow'): continue
        if SupplierMessage.objects.filter(supplier=order.supplier,chat_id=message.chat_id,message_id=message.message_id,pk__gt=message.pk).exists(): continue
        payload=decrypt(message.encrypted_payload); text=payload.get('text','')
        if not looks_account_data(text): continue
        reply_id=message.parsed.get('account_reply_to_message_id') or message.parsed.get('reply_to_message_id')
        source={'chat':{'id':message.chat_id},'date':int(message.occurred_at.timestamp()),
            'reply_to_message':{'message_id':reply_id} if reply_id else {},
            'quote':{'text':' '.join('#'+str(value) for value in message.parsed.get('account_references',[]))}}
        numbers=account_numbers(source,order.supplier,text)
        if set(numbers)!=references: continue
        message.parsed={**message.parsed,'numbers':numbers,'matched_after_source':trigger.pk}
        message.save(update_fields=['parsed'])
        _apply(message,message.parsed,order=order)
        AuditEvent.objects.create(order=order,message=message,kind='account_orphan_linked',detail=f'Источник появился позднее выдачи; trigger={trigger.pk}')
        for notice in Notification.objects.filter(event_key=f'account_unmatched:{message.pk}',state='queued'):
            notice.state='revoked'; notice.save(update_fields=['state'])
        linked=True
    return linked
