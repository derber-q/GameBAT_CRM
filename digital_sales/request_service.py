"""Состояния заявок и права сотрудников; сеть выполняет только request_delivery."""
import re
from datetime import timedelta
from html import escape
from django.core.exceptions import ValidationError,PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from core.db_retry import retry_database_lock
from telegram_bots.access import check_access,BotDenied
from telegram_bots.models import StaffBotAccess
from .crypto import encrypt,decrypt
from .models import DigitalBot,BuyerBalanceChat,DigitalOrder,AuditEvent
from .request_models import CustomerRequestConfig,CustomerRequest,CustomerRequestStaff,CustomerRequestMessage

PERMISSIONS=('digital_sales.telegram_digital_sales','digital_sales.create_digital_sales','sales.create_sale')
AUTOMATIC_SEND_KEY='_automatic_supplier_order'


def config():
    row=CustomerRequestConfig.objects.select_related('supplier').filter(pk=1,enabled=True).first()
    return row if row and row.supplier_id and row.supplier_chat_id in row.supplier.chat_ids else None


def staff_access(sender_id,*,secrets=False):
    for access in StaffBotAccess.objects.filter(telegram_user_id=sender_id,allowed=True,revoked_at__isnull=True):
        try: user=check_access(access)
        except BotDenied: continue
        if user.has_perms(PERMISSIONS) and (not secrets or user.has_perm('digital_sales.view_digital_secrets')):
            return access,user
    raise PermissionDenied('Нет доступа сотрудника цифровых продаж.')


def check_binding(request):
    if not BuyerBalanceChat.objects.filter(pk=request.chat_id,buyer_id=request.buyer_id,is_retail=request.is_retail).exists():
        raise ValidationError('Привязка чата покупателя изменилась. Требуется проверка.')


def can_price_before_send(request):
    return bool(request.is_retail and request.state in ('awaiting_price','review') and not request.digital_order_id
        and not request.supplier_message_id and not request.sent_at
        and not request.deliveries.filter(kind='supplier_order',state__in=['queued','sending','sent','uncertain']).exists())


@retry_database_lock
@transaction.atomic
def save_request_price(*,actor,request_id,revision,price):
    from .services import require
    from .parser import money
    from .request_models import CustomerRequestPrompt
    actor=require(actor,*PERMISSIONS)
    request=CustomerRequest.objects.select_for_update().get(pk=request_id)
    check_binding(request)
    if request.revision!=revision: raise ValidationError('Заявка изменилась. Откройте актуальную карточку.')
    if not can_price_before_send(request): raise ValidationError('Цена этой заявки уже меняется в карточке заказа поставщика.')
    request.final_price=money(price,positive=True); request.final_price_message_id=None
    request.state='review'; request.revision+=1
    request.save(update_fields=['final_price','final_price_message_id','state','revision','updated_at'])
    for prompt in CustomerRequestPrompt.objects.filter(price_request=request,active=True):
        prompt.active=False; prompt.price_request=None; prompt.save(update_fields=['active','price_request'])
    for row in request.deliveries.filter(kind__in=['customer_ack','customer_price_prompt'],state='queued'):
        if row.kind=='customer_ack':
            row.encrypted_payload=encrypt({'text':f'Заказ №{request.number} принят.',
                'reply_parameters':{'message_id':request.original_message_id,'allow_sending_without_reply':True}})
            row.save(update_fields=['encrypted_payload'])
        else:
            row.state='revoked'; row.save(update_fields=['state'])
    AuditEvent.objects.create(actor=actor,kind='request_staff_price_saved',detail=f'request={request.pk}; revision={request.revision}')
    return send_automatically(request.pk,request.revision)


def enqueue(kind,key,chat_id,*,request=None,access=None,buyer_id=None,payload=None,part=0):
    return CustomerRequestMessage.objects.get_or_create(event_key=key,defaults={
        'kind':kind,'request':request,'access':access,'buyer_id':buyer_id,'chat_id':chat_id,'part':part,
        'encrypted_payload':encrypt(payload) if payload is not None else ''})[0]


def enqueue_customer_cancellation(request):
    return enqueue('customer_cancel', f'request:{request.pk}:cancelled', request.chat_id,
                   request=request, buyer_id=request.buyer_id, payload={'text': f'Заказ №{request.number} отменён.'})


def ensure_staff():
    """Те же числовые привязки CRM; новые коды авторизации не требуются."""
    for access in StaffBotAccess.objects.filter(allowed=True,revoked_at__isnull=True,telegram_user_id__isnull=False):
        try: eligible,_=staff_access(access.telegram_user_id,secrets=True)
        except PermissionDenied: continue
        if eligible.pk==access.pk:
            CustomerRequestStaff.objects.get_or_create(access=access,defaults={'private_chat_id':access.telegram_user_id})


@sensitive_variables()
def supplier_status(request):
    if request.state=='cancelled': return 'Отменена'
    order=request.digital_order
    if order is None:
        return {'review':'Новая','awaiting_price':'Ожидается цена','sending':'Отправляется','send_uncertain':'Отправка требует проверки',
            'sent':'Ожидается ответ PanYan','changed':'Изменена покупателем'}.get(request.state,'Ожидается ответ PanYan')
    if order.state==DigitalOrder.State.CANCELLED: return 'Отменён'
    if order.processing_stopped: return 'Остановлен'
    if order.goods_received: return 'Выполнен'
    latest=order.messages.filter(kind__in=['checklist','pending','goods','cancelled']).order_by('-occurred_at','-pk').first()
    if latest:
        if latest.kind=='cancelled' or latest.parsed.get('cancelled'): return 'Отмена требует проверки'
        if latest.kind=='pending': return 'В работе'
        if latest.kind=='checklist' and latest.parsed.get('waiting'):
            text=decrypt(latest.encrypted_payload).get('text','')
            match=re.search(r'статус\s*:\s*[^\w\n]*(в очереди|в работе|ожидается)\s*$',text,re.I|re.M)
            return match[1].capitalize() if match else 'Ожидается выполнение'
    return 'Ожидается выполнение'


def compact_menu_label(request,references,status):
    name='Розница' if request.is_retail else re.sub(r'^подписки\s+','', ' '.join(request.buyer_name.split()),flags=re.I)[:8]
    number=str(request.pk)
    own='D'+number if len(number)<=6 else 'D…'+number[-5:]
    primary=references[0].number if references else ''
    supplier=('#'+primary if len(primary)<=7 else '#…'+primary[-6:]) if primary else '#—'
    if len(references)>1: supplier+=f'+{len(references)-1}'
    icon={'Новая':'🆕','Ожидается цена':'💵','Отправляется':'📤','Ожидается ответ PanYan':'📨','Изменена покупателем':'✏️',
        'Отправка требует проверки':'⚠️','В очереди':'🕓','В работе':'⏳','Выполнен':'✅',
        'Отменён':'❌','Отменена':'❌','Остановлен':'⏸','Отмена требует проверки':'⚠️',
        'Требуется проверка замены':'⚠️'}.get(status,'⏳')
    while name and len(f'{own} {name} {supplier} {icon}'.encode('utf-16-le'))//2>32:
        name=name[:-1]
    return ' '.join(part for part in (own,name,supplier,icon) if part)


def menu_payload():
    requests=CustomerRequest.objects.select_related('digital_order', 'replacement_order').prefetch_related(
        'digital_order__references', 'replacement_order__references')
    active=requests.exclude(state__in=['completed','cancelled']).order_by('-pk')[:20]
    from .request_replacement import requests_with_alternatives
    current=config()
    extra=requests.none()
    if current:
        conflicts=requests_with_alternatives(current.supplier).filter(state__in=['completed','cancelled'])
        pending_replacement=Q(state='completed', replacement_order__isnull=False) & ~Q(result_status='delivered')
        extra=requests.filter(Q(pk__in=conflicts.values('pk')) | pending_replacement).order_by('-pk')[:5]
    rows=[]; descriptions=[]
    for request in [*active, *extra]:
        order=request.replacement_order or request.digital_order
        references=list(order.references.all()) if order else []
        numbers=', '.join('#'+ref.number for ref in references[:3])
        if len(references)>3: numbers+=f' и ещё {len(references)-3}'
        supplier='PanYan '+numbers if numbers else 'PanYan: номер ожидается'
        status=supplier_status(request)
        if supplier_alternatives(request):
            supplier += ' · есть другой номер'
            status='Требуется проверка замены'
        elif request.replacement_order_id:
            status='Замена ожидает выдачи'
        label=compact_menu_label(request,references,status)
        rows.append([button(request,label,'open')])
        # Полная строка в тексте остаётся видимой, когда Telegram обрезает длинную кнопку на телефоне.
        descriptions.append(f'№{request.number} · {request.buyer_name[:35]}\n{supplier} · {status}')
    return {'text':('Заявки покупателей. Выберите заказ.\n\n'+'\n\n'.join(descriptions)) if descriptions else 'Новых заявок покупателей нет.',
        'reply_markup':{'inline_keyboard':rows}}


def can_create_sale(request):
    from .request_replacement import alternatives
    order=request.digital_order
    return bool(request.state not in ('cancelled','changed') and order and not order.sale_id
        and order.state==DigitalOrder.State.READY and order.goods_received and order.checklist_received
        and not order.review_reason and not order.processing_stopped
        and order.buyer_id==request.buyer_id and order.is_retail==request.is_retail
        and request.result_status=='ready' and request.encrypted_result
        and not alternatives(request).exists()
        and order.messages.filter(kind__in=['goods','data']).filter(
            Q(parsed__unverified_forward=False)|Q(parsed__unverified_forward__isnull=True)).exists())


def refresh_menu(session,key):
    latest=CustomerRequestMessage.objects.filter(access=session.access,kind__in=['staff_menu','staff_refresh'],
        request__isnull=True,state='sent',message_id__isnull=False).order_by('-pk').first()
    if not latest: return
    enqueue('staff_refresh',key,session.private_chat_id,access=session.access,
        payload={'target':latest.message_id,'card':'menu'})


def close_sale_cards(request):
    """Обновляем также копии карточек, открытые сотрудником из меню."""
    from .request_delivery import card_type
    seen=set()
    rows=request.deliveries.filter(state='sent',access__isnull=False,message_id__isnull=False,
        kind__in=['staff_controls','staff_order','notice']).select_related('access')
    for row in rows:
        card={'staff_controls':'controls','staff_order':'order'}.get(row.kind)
        if not card: card=card_type(decrypt(row.encrypted_payload))
        if card not in ('order','controls'): continue
        target=(row.chat_id,row.message_id)
        if target in seen: continue
        seen.add(target)
        enqueue('staff_refresh',f'request:{request.pk}:sale_closed:{row.access_id}:{row.message_id}',row.chat_id,
            request=request,access=row.access,payload={'target':row.message_id,'card':card})


def finish_staff_flow(request):
    if request.result_status!='delivered': return
    for row in request.deliveries.select_for_update().filter(kind='staff_complete',state='waiting').select_related('access'):
        row.state='queued'; row.save(update_fields=['state'])
        enqueue('staff_menu',f'request:{request.pk}:completed_menu:{row.access_id}',row.chat_id,access=row.access)


def await_staff_completion(request,session):
    CustomerRequestMessage.objects.get_or_create(
        event_key=f'request:{request.pk}:completed_notice:{session.access_id}',defaults={
            'request':request,'access':session.access,'chat_id':session.private_chat_id,'kind':'staff_complete','state':'waiting',
            'encrypted_payload':encrypt({'text':f'✅ Заказ №{request.number}\nПродажа создана. Данные отправлены заказчику.'})})
    finish_staff_flow(request)


def notify_staff(request,*,only=None):
    show_result=request.encrypted_result and not supplier_alternatives(request)
    sessions=CustomerRequestStaff.objects.filter(active=True).select_related('access')
    if only is not None: sessions=sessions.filter(pk=only.pk)
    for session in sessions:
        try: access,_=staff_access(session.private_chat_id,secrets=True)
        except PermissionDenied: continue
        if access.pk!=session.access_id: continue
        base=f'request:{request.pk}:staff:{access.pk}'
        for previous in CustomerRequestMessage.objects.filter(request=request,access=access,state='queued',
                kind__in=['staff_order','staff_result','staff_controls']):
            suffix={'staff_order':'order','staff_result':'result','staff_controls':'controls'}[previous.kind]
            expected=base+f':{suffix}:{request.revision}'+(f':{previous.part}' if suffix=='result' else '')
            if previous.event_key!=expected:
                previous.state='superseded'; previous.save(update_fields=['state'])
        enqueue('staff_header',base+':header',session.private_chat_id,request=request,access=access)
        enqueue('staff_order',base+f':order:{request.revision}',session.private_chat_id,request=request,access=access)
        if request.digital_order_id:
            if show_result:
                from digital_shop.public import result_payload
                result=decrypt(request.encrypted_result)
                for part,text in enumerate(result['parts']):
                    enqueue('staff_result',base+f':result:{request.revision}:{part}',session.private_chat_id,
                        request=request,access=access,payload=result_payload(text),part=part)
            enqueue('staff_controls',base+f':controls:{request.revision}',session.private_chat_id,request=request,access=access)
        refresh_menu(session,base+f':menu:{request.revision}')


@sensitive_variables()
def open_request(request,session,update_id):
    """Явное открытие всегда показывает оригинал, даже если прежняя карточка далеко в истории."""
    payloads=[header(request),order_card(request)]
    if request.digital_order_id:
        if request.encrypted_result and not supplier_alternatives(request):
            from digital_shop.public import result_payload
            payloads.extend(result_payload(text) for text in decrypt(request.encrypted_result)['parts'])
        payloads.append(controls(request))
    for part,payload in enumerate(payloads):
        enqueue('notice',f'request:open:{update_id}:{part}',session.private_chat_id,
            request=request,access=session.access,payload=payload)


def button(request,text,action,arg=''):
    data=f'dr:{request.pk}:{request.revision}:{action}'+(':'+str(arg) if arg!='' else '')
    if len(data.encode())>64: raise ValidationError('Слишком длинный идентификатор действия.')
    return {'text':text,'callback_data':data}


def original_link(request):
    if re.fullmatch(r'[A-Za-z0-9_]{5,64}',request.original_chat_username):
        return f'https://t.me/{request.original_chat_username}/{request.original_message_id}'
    if request.original_chat_id < -1000000000000:
        return f'https://t.me/c/{-request.original_chat_id-1000000000000}/{request.original_message_id}'
    return None


def header(request):
    profile=(f'https://t.me/{request.sender_username}' if re.fullmatch(r'[A-Za-z0-9_]{5,64}',request.sender_username)
             else f'tg://user?id={request.sender_id}')
    link=original_link(request)
    source=(f'<a href="{escape(link,quote=True)}">Открыть оригинал</a>' if link else
        'сохранённый запрос — кнопка ниже')
    payload={'parse_mode':'HTML','text':f'Площадка: {escape(request.buyer_name)}\n'
        f'Сообщение заказа: {source}\n'
        f'Профиль отправителя: <a href="{escape(profile,quote=True)}">{escape(request.sender_name)}</a>\n'
        f'Номер заказа: <code>{request.number}</code>'}
    if not link:
        payload['text']+='\nУ этой группы нет прямых ссылок на сообщения.'
        payload['reply_markup']={'inline_keyboard':[[button(request,'Показать запрос','original')]]}
    else:
        payload['reply_markup']={'inline_keyboard':[]}
    return payload


@sensitive_variables()
def show_original(request,session,update_id):
    enqueue('notice',f'request:original:{update_id}',session.private_chat_id,request=request,access=session.access,
        payload={'text':f'Заказ №{request.number} · {request.buyer_name[:60]}\n\n'+decrypt(request.encrypted_text)['text']})


def supplier_alternatives(request):
    from .request_replacement import alternatives
    return list(alternatives(request)[:5])


@sensitive_variables()
def order_card(request):
    body=decrypt(request.encrypted_text)['text']
    text=f'Номер заказа: {request.number}\n\n{body}'
    if request.final_price is not None: text+=f'\n\nКонечная цена для покупателя: {request.final_price} ₽'
    rows=[]
    if request.state=='review': rows=[[button(request,'Принять и отправить','send')],
        [button(request,'Отменить','cancel')]]
    elif request.state=='awaiting_price':
        text+='\n\nОжидается конечная цена. Её может указать автор в розничном чате или сотрудник кнопкой ниже.'
        rows=[[button(request,'Отменить','cancel')]]
    elif request.state=='cancelled':
        if request.digital_order_id and request.digital_order.state == DigitalOrder.State.CANCELLED:
            text += '\n\nЗаказ отменён поставщиком.'
        else:
            text+=('\n\nОбработка ошибочной заявки прекращена. История отправки поставщику сохранена.'
                if request.sent_at or request.supplier_message_id else '\n\nЗаявка отменена. Поставщику не отправлена.')
    elif request.state=='sending': text+='\n\nЗаказ принят и отправляется поставщику.'
    elif request.state=='send_uncertain': text+='\n\nОтправка требует проверки; повторная заявка автоматически не отправляется.'
    elif request.state=='sent': text+='\n\nЗаказ отправлен. Ожидается ответ поставщика.'
    elif request.state=='changed': text+='\n\nПокупатель изменил сообщение после отправки. Проверьте изменения в оригинале.'
    if request.state in ('sent','send_uncertain','changed') and not request.digital_order_id:
        rows.append([button(request,'Связать заказ','candidates')])
    if request.state=='changed': rows.append([button(request,'Изменения проверены','ack_change')])
    if can_price_before_send(request):
        rows.insert(0,[button(request,'Изменить цену' if request.final_price is not None else 'Указать цену','price')])
    if request.replacement_order_id:
        refs=', '.join('#'+ref.number for ref in request.replacement_order.references.all())
        text+=f'\n\nИсправленная выдача поставщика: {refs}. Продажа сохранена.'
    options=supplier_alternatives(request)
    if options:
        refs=', '.join(f'#{ref.number} (CRM №{order.pk})'
            for order in options for ref in order.references.all())
        text+=f'\n\nПо этой заявке поставщик прислал другой номер: {refs}.'
        if request.digital_order.sale_id:
            text+=' Проверьте отмену первой выдачи и данные замены.'
            if request.state == 'completed' and len(options) == 1 and options[0].state == DigitalOrder.State.READY:
                rows.append([button(request,'Отправить исправленные данные','replace',options[0].pk)])
        else:
            text+=' Оформление приостановлено до подтверждения отмены первого номера.'
    return {'text':text,'reply_markup':{'inline_keyboard':rows}}


def controls(request):
    order=request.digital_order
    if order is None: return order_card(request)
    if request.state == 'cancelled':
        return {'text': f'Заказ №{request.number} отменён.', 'reply_markup': {'inline_keyboard': []}}
    if order.sale_id:
        status={'delivered':'Данные отправлены заказчику.',
            'delivery_uncertain':'Результат отправки неизвестен. Проверьте чат покупателя перед повторной выдачей.',
            'delivery_error':'Выдача не доставлена. Проверьте доступ бота к чату покупателя.',
            'delivery_review':'Выдача остановлена: изменились привязка чата или состояние продажи.'}.get(request.result_status,'Выдача поставлена в очередь.')
        sale_text = 'Продажа создана.'
        if order.sale.is_cancelled:
            sale_text = 'Продажа отменена.'
        elif order.sale.is_completed:
            sale_text = f'Продажа {order.sale.visible_id} завершена и оплачена.'
        return {'text':f'Заказ №{request.number}\n{sale_text} {status}',
            'reply_markup':{'inline_keyboard':[]}}
    automatic=' · рассчитана автоматически' if order.price_source=='auto' else ' · указана вручную' if order.price is not None else ''
    text=f'Заказ №{request.number}\nПокупатель: {request.buyer_name}\nЦена: {order.price if order.price is not None else "не определена"} ₽{automatic}'
    if order.processing_stopped: text+='\nОбработка заказа остановлена. Проверьте отмену в CRM.'
    elif order.review_reason: text+='\nТребуется проверка: '+order.review_reason
    elif request.state=='changed': text+='\nПокупатель изменил заказ. Проверьте изменения перед продажей.'
    elif request.result_status=='supplier_error':
        text+='\nОшибка со стороны PanYan: в данных аккаунта обнаружено yanstore. Выдача и создание продажи остановлены. Отправьте правильные данные.'
    elif request.result_status=='review': text+='\nРезультат требует проверки перед выдачей.'
    elif not order.goods_received: text+='\nОжидается подтверждение выполнения.'
    if order.price_calculation.get('reason') and order.price is None: text+='\n'+order.price_calculation['reason'][:300]
    text+='\nСостав:\n'+'\n'.join('• '+row['name'][:120] for row in order.items[:15])
    rows=[[button(request,'Изменить цену','price')]]
    if request.result_status=='supplier_error':
        rows.insert(0,[{'text':'Отправить правильные данные','callback_data':f'dm:correct:{request.pk}'}])
    if can_create_sale(request): rows.append([button(request,'Создать продажу','confirm')])
    return {'text':text,'reply_markup':{'inline_keyboard':rows}}


@retry_database_lock
@transaction.atomic
def cancel_request(request_id,revision,actor):
    from .services import require
    actor=require(actor,*PERMISSIONS)
    request=CustomerRequest.objects.select_for_update().get(pk=request_id)
    if request.state=='cancelled': return request
    if request.revision!=revision: raise ValidationError('Заявка изменилась. Откройте актуальную карточку.')
    if (request.state not in ('review','awaiting_price') or request.digital_order_id or request.supplier_message_id or request.sent_at
            or request.deliveries.filter(kind='supplier_order',state__in=['sending','sent','uncertain']).exists()):
        raise ValidationError('Заявка уже передана поставщику или отправляется. Отклонить её здесь нельзя.')
    check_binding(request)
    request.state='cancelled'; request.revision+=1; request.save(update_fields=['state','revision','updated_at'])
    from .request_models import CustomerRequestPrompt
    for prompt in CustomerRequestPrompt.objects.filter(price_request=request,active=True):
        prompt.active=False; prompt.save(update_fields=['active'])
    for row in request.deliveries.filter(kind='supplier_order',state='queued'):
        row.state='revoked'; row.save(update_fields=['state'])
    enqueue_customer_cancellation(request)
    AuditEvent.objects.create(actor=actor,kind='customer_request_cancelled',detail=f'request={request.pk}')
    notify_staff(request)
    return request


@sensitive_variables()
def _queue_supplier_order(request,revision,*,actor=None,access=None,automatic=False):
    """Общее основание единственной отправки; вызывается под блокировкой заявки."""
    if request.state=='awaiting_price': raise ValidationError('Сначала автор заявки должен указать конечную цену в розничном чате.')
    if request.state!='review': return request
    if request.revision!=revision: raise ValidationError('Заявка изменилась. Откройте актуальную карточку.')
    if request.digital_order_id or request.supplier_message_id or request.sent_at:
        raise ValidationError('Заказ уже передан поставщику. Повторная отправка запрещена.')
    if automatic and request.is_retail and (request.final_price is None or request.final_price<=0):
        raise ValidationError('Сначала укажите положительную конечную цену розничного заказа.')
    previous=request.deliveries.filter(kind='supplier_order').first()
    if previous and (previous.message_id or previous.state in ('sending','sent','uncertain')):
        raise ValidationError('Результат предыдущей отправки требует проверки. Повторная отправка запрещена.')
    check_binding(request)
    current=config()
    if not current: raise ValidationError('Отправка поставщику не настроена.')
    request.state='sending'; request.supplier=current.supplier; request.supplier_chat_id=current.supplier_chat_id
    request.approved_by=actor; request.sending_at=timezone.now(); request.revision+=1
    request.save()
    payload={'text':f'Номер заказа: {request.number}\n\n'+decrypt(request.encrypted_text)['text']}
    if automatic: payload[AUTOMATIC_SEND_KEY]=True
    message=enqueue('supplier_order',f'request:{request.pk}:supplier',request.supplier_chat_id,request=request,access=access,payload=payload)
    if message.state in ('error','revoked') and not message.message_id:
        message.access=access; message.chat_id=request.supplier_chat_id
        message.encrypted_payload=encrypt(payload); message.state='queued'; message.error_category=''
        message.attempts=0; message.next_at=None
        message.save()
    AuditEvent.objects.create(actor=actor,
        kind='customer_request_auto_queued' if automatic else 'customer_request_approved',detail=f'request={request.pk}')
    notify_staff(request)
    return request


@retry_database_lock
@transaction.atomic
def send_automatically(request_id,revision):
    """Новая заявка из привязанного чата не ждёт действий сотрудника в личном боте.

    Признак автоматической отправки хранится в зашифрованном outbox и не уходит
    поставщику. Старые заявки при запуске worker автоматически не одобряются.
    """
    request=CustomerRequest.objects.select_for_update().get(pk=request_id)
    return _queue_supplier_order(request,revision,automatic=True)


@retry_database_lock
@transaction.atomic
def approve(request_id,revision,actor,*,access=None):
    """Ручное действие для старых заявок и проверенного отказа доставки."""
    from .services import require
    actor=require(actor,*PERMISSIONS)
    if access is None: access=StaffBotAccess.objects.filter(user=actor,allowed=True,revoked_at__isnull=True,telegram_user_id__isnull=False).first()
    if access is None or check_access(access).pk!=actor.pk: raise PermissionDenied('Доступ CRM-бота отозван.')
    request=CustomerRequest.objects.select_for_update().get(pk=request_id)
    return _queue_supplier_order(request,revision,actor=actor,access=access)


@sensitive_variables()
def queue_release(request,sale):
    check_binding(request)
    if request.state=='cancelled': raise ValidationError('Заявка отменена.')
    if (not sale.is_completed or request.digital_order.sale_id!=sale.pk or request.digital_order.buyer_id!=request.buyer_id
            or request.digital_order.is_retail!=request.is_retail):
        raise ValidationError('Продажа не соответствует заявке покупателя.')
    if request.state=='completed': return
    from .request_results import prepare_result
    from .request_manual import approved_result
    result=approved_result(request,sale) or prepare_result(request.digital_order,request.number)
    request.encrypted_result=encrypt(result)
    request.state='completed'; request.result_status='ready'; request.revision+=1
    request.save(update_fields=['encrypted_result','state','result_status','revision','updated_at'])
    close_sale_cards(request)
    enqueue_result(request, result)
    if request.is_retail:
        from .customer_receipts import receipt_parts
        for part,text in enumerate(receipt_parts(sale=sale,balance=None,at=timezone.now(),customer_number=request.number)):
            enqueue('customer_receipt',f'request:{request.pk}:receipt:{part}',request.chat_id,request=request,
                payload={'text':text,'reply_parameters':{'message_id':request.original_message_id,'allow_sending_without_reply':True}},part=part)
    notify_staff(request)


@sensitive_variables()
def enqueue_result(request, result, *, replacement_id=None):
    from digital_shop.public import result_payload
    key = f'replacement:{replacement_id}' if replacement_id else 'customer_result'
    for part,text in enumerate(result['parts']):
        if replacement_id:
            heading, separator, body = text.partition('\n')
            text = f'{heading} · Исправленные данные{separator}{body}'
        enqueue('customer_result',f'request:{request.pk}:{key}:{part}',request.chat_id,
            request=request,buyer_id=request.buyer_id,payload={**result_payload(text),
                'reply_parameters':{'message_id':request.original_message_id,'allow_sending_without_reply':True}},part=part)


def completed_source(order,sale):
    request=CustomerRequest.objects.select_for_update().filter(digital_order=order).first()
    if not request: return None
    queue_release(request,sale)
    return request
