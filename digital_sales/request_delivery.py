"""Одна долговечная очередь в существующем worker; неизвестный результат не повторяем."""
from datetime import timedelta
from time import monotonic
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q,Case,When,Value,IntegerField
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from telegram_bots.client import TelegramError
from telegram_bots.access import BotDenied
from .models import DigitalBot, BuyerBalanceChat, AuditEvent
from .request_models import CustomerRequestMessage, CustomerRequestPrompt
from .crypto import decrypt
from . import request_service as service

# Повторяем только приглашение к вводу: оно не создаёт заказ и не содержит выдачу.
PROMPT_KINDS = ('prompt', 'customer_price_prompt', 'customer_ack')
PROMPT_RETRY_ERRORS = ('network', 'timeout', 'invalid_response', 'interrupted')


def input_prompt(row):
    # customer_ack без prompt_id — простая квитанция партнёру, её не повторяем.
    return row.kind in ('prompt','customer_price_prompt') or (row.kind=='customer_ack'
        and decrypt(row.encrypted_payload).get('prompt_id') is not None)


def prompt_current(row):
    payload = decrypt(row.encrypted_payload)
    return CustomerRequestPrompt.objects.filter(pk=payload.get('prompt_id'), chat_id=row.chat_id,
        command_update_id=payload.get('command_update_id'), active=True, expires_at__gt=timezone.now()).exists()


def owned(owner):
    return DigitalBot.objects.filter(pk=1,lease_owner=owner,lease_until__gt=timezone.now()).exists()


@transaction.atomic
def recover(owner):
    if not owned(owner): return
    for row in CustomerRequestMessage.objects.select_for_update().filter(state='sending'):
        row.state='uncertain'; row.error_category='interrupted'; row.save(update_fields=['state','error_category'])
        if row.kind=='supplier_order':
            request=row.request
            request.state='send_uncertain'; request.revision+=1; request.save()
            service.notify_staff(request)
        elif row.kind in ('customer_result','customer_receipt'):
            delivery_status(row.request)
    for row in CustomerRequestMessage.objects.select_for_update().filter(state='uncertain',
            kind__in=PROMPT_KINDS, error_category__in=PROMPT_RETRY_ERRORS, attempts__lt=5):
        if not input_prompt(row):continue
        row.state = 'queued' if prompt_current(row) else 'revoked'
        row.next_at = timezone.now()+timedelta(seconds=15) if row.state=='queued' else None
        row.save(update_fields=['state','next_at'])
    for row in CustomerRequestMessage.objects.select_for_update().filter(state='uncertain',
            kind='staff_balance', error_category__in=PROMPT_RETRY_ERRORS, attempts__lt=5):
        row.state='queued';row.next_at=timezone.now()+timedelta(seconds=15)
        row.save(update_fields=['state','next_at'])


def delivery_status(request):
    rows=list(CustomerRequestMessage.objects.filter(request=request,kind__in=['customer_result','customer_receipt'])
        .exclude(state='superseded').values_list('state',flat=True))
    if rows and all(state=='sent' for state in rows): status='delivered'
    elif 'uncertain' in rows: status='delivery_uncertain'
    elif 'error' in rows: status='delivery_error'
    elif 'revoked' in rows: status='delivery_review'
    else: return
    if request.result_status!=status:
        request.result_status=status; request.revision+=1; request.save(update_fields=['result_status','revision','updated_at'])
        service.notify_staff(request)
    service.finish_staff_flow(request)
    if status != 'delivery_uncertain':
        from .request_replacement import observe_replacement
        observe_replacement(request)


def ensure_menus():
    current=service.config()
    if not current: return
    for chat in BuyerBalanceChat.objects.select_related('buyer').all():
        if not (chat.buyer_id or chat.is_retail) or chat.pk==current.supplier_chat_id: continue
        profile='retail' if chat.is_retail else chat.buyer_id
        service.enqueue('customer_menu',f'request:menu:v1:{chat.pk}:{profile}',chat.pk,buyer_id=chat.buyer_id,
            payload={'text':'Для оформления заказа нажмите «Новый заказ».',
                'reply_markup':{'keyboard':[[{'text':'Новый заказ'}]],'resize_keyboard':True,'is_persistent':True}})


def configure_commands(client):
    client.call('setMyCommands',{'scope':{'type':'all_private_chats'},'commands':[
        {'command':'menu','description':'Меню заявок'},
        {'command':'manual_sale','description':'Завершить зависший заказ'}]})
    client.call('setMyCommands',{'scope':{'type':'all_group_chats'},'commands':[
        {'command':'new_order','description':'Новый заказ'},{'command':'shop','description':'Цифровой магазин'}]})
    client.call('setChatMenuButton',{'menu_button':{'type':'commands'}})


def card_type(payload):
    actions={button.get('callback_data','').split(':')[3] for buttons in payload.get('reply_markup',{}).get('inline_keyboard',[])
        for button in buttons if button.get('callback_data','').startswith('dr:') and len(button['callback_data'].split(':'))>=4}
    if actions & {'send','cancel','candidates','ack_change'}: return 'order'
    if actions & {'price','confirm'}: return 'controls'
    if 'original' in actions or (payload.get('parse_mode')=='HTML' and 'Сообщение заказа:' in payload.get('text','')): return 'header'
    if payload.get('text','').startswith('Номер заказа: D-'): return 'order'
    return None


@transaction.atomic
@sensitive_variables()
def refresh_existing_cards():
    """Однократно обновляем карточки после установки исправленных ссылок на оригинал."""
    for row in CustomerRequestMessage.objects.filter(state='sent',message_id__isnull=False,access__isnull=False,
            request__isnull=False,kind__in=['staff_header','staff_order','staff_controls','notice']).select_related('request','access'):
        card={'staff_header':'header','staff_order':'order','staff_controls':'controls'}.get(row.kind)
        if not card: card=card_type(decrypt(row.encrypted_payload))
        if row.request.state in ('completed','cancelled') and card!='header': continue
        if card:
            service.enqueue('staff_refresh',f'request:links1:{row.access_id}:{row.chat_id}:{row.message_id}',row.chat_id,
                request=row.request,access=row.access,payload={'target':row.message_id,'card':card})
    from .request_models import CustomerRequestStaff
    for session in CustomerRequestStaff.objects.filter(active=True).select_related('access'):
        service.refresh_menu(session,f'request:menu:ui4:{session.access_id}')


def validate(row):
    if row.kind=='staff_balance':
        from .supplier_operations import validate_staff_notice
        validate_staff_notice(row)
        return
    if not service.config(): raise ValidationError('disabled')
    if row.kind=='supplier_order' and not row.request_id: raise PermissionDenied
    if row.kind.startswith('staff_') and not row.access_id: raise PermissionDenied
    if row.access_id:
        access,user=service.staff_access(row.access.telegram_user_id,secrets=True)
        if access.pk!=row.access_id: raise PermissionDenied
        if row.kind!='supplier_order' and row.chat_id!=access.telegram_user_id: raise PermissionDenied
    if row.buyer_id and not BuyerBalanceChat.objects.filter(pk=row.chat_id,buyer_id=row.buyer_id).exists():
        raise ValidationError('binding_changed')
    if row.chat_id<0 and not row.buyer_id and row.kind!='supplier_order':
        if not BuyerBalanceChat.objects.filter(pk=row.chat_id,buyer__isnull=True,is_retail=True).exists():
            raise ValidationError('retail_binding_changed')
    if row.request_id:
        service.check_binding(row.request)
        if row.kind=='supplier_order':
            current=service.config()
            automatic=decrypt(row.encrypted_payload).get(service.AUTOMATIC_SEND_KEY) is True
            # Системная отправка имеет собственное зашифрованное основание;
            # ручная по-прежнему требует действующей авторизации сотрудника.
            if (automatic and (row.access_id or row.request.approved_by_id is not None)
                    or not automatic and not row.access_id):
                raise PermissionDenied
            if (row.request.state!='sending' or row.request.supplier_message_id or row.request.sent_at
                    or row.chat_id!=current.supplier_chat_id or row.request.supplier_chat_id!=row.chat_id
                    or row.request.supplier_id!=current.supplier_id
                    or automatic and row.request.is_retail and (row.request.final_price is None or row.request.final_price<=0)):
                raise ValidationError('supplier_changed')
        elif row.kind in ('customer_result','customer_receipt'):
            order=row.request.digital_order
            if row.request.state!='completed' or not order.sale_id or not order.sale.is_completed or order.sale.is_cancelled:
                raise ValidationError('sale_not_completed')
            if row.kind == 'customer_result':
                from .request_results import validate_account_provider
                validate_account_provider(decrypt(row.encrypted_payload).get('text',''))
                from .request_replacement import alternatives
                if alternatives(row.request).exists():
                    raise ValidationError('supplier_replacement_pending')


@transaction.atomic
@sensitive_variables()
def claim(owner):
    if not owned(owner): return None
    rows=CustomerRequestMessage.objects.select_for_update().filter(state='queued')
    if not service.config(): rows=rows.filter(kind='staff_balance')
    row=rows.filter(
        Q(next_at__isnull=True)|Q(next_at__lte=timezone.now())).order_by(Case(
            When(kind__in=('prompt','customer_price_prompt','customer_ack','customer_price_ack'),then=Value(0)),
            When(kind__in=('supplier_order','customer_result','customer_receipt'),then=Value(1)),
            default=Value(2),output_field=IntegerField()),'pk').first()
    if not row: return None
    try: validate(row)
    except (PermissionDenied,ValidationError,BotDenied):
        row.state='revoked'; row.error_category='access_or_binding'; row.save(update_fields=['state','error_category'])
        if row.kind=='supplier_order' and row.request_id and row.request.state=='sending':
            request=row.request; request.state='review'; request.revision+=1; request.save(); service.notify_staff(request)
        elif row.kind in ('customer_result','customer_receipt'): delivery_status(row.request)
        return None
    payload=decrypt(row.encrypted_payload) if row.encrypted_payload else {}
    if row.kind in ('customer_result','staff_result'):
        from digital_shop.public import result_payload
        try:
            formatted=result_payload(payload.get('text'))
        except ValidationError:
            row.state='revoked';row.error_category='public_result_blocked'
            row.save(update_fields=['state','error_category'])
            AuditEvent.objects.create(kind='customer_result_blocked',detail=f'message={row.pk}')
            if row.kind=='customer_result': delivery_status(row.request)
            return None
        # Форматирование из очереди не может добавить скрытые ссылки/чужие entities.
        if 'reply_parameters' in payload:
            formatted['reply_parameters']=payload['reply_parameters']
        payload=formatted
    payload.pop(service.AUTOMATIC_SEND_KEY,None)
    prompt_id=payload.pop('prompt_id',None); generation=payload.pop('command_update_id',None)
    if input_prompt(row) and not prompt_current(row):
        row.state='revoked';row.save(update_fields=['state'])
        return None
    if row.kind=='staff_header': payload=service.header(row.request)
    elif row.kind=='staff_order': payload=service.order_card(row.request)
    elif row.kind=='staff_controls': payload=service.controls(row.request)
    elif row.kind=='staff_menu': payload=service.menu_payload()
    elif row.kind=='notice' and row.request_id:
        card=card_type(payload)
        if card=='controls': payload=service.controls(row.request)
        elif card=='order': payload=service.order_card(row.request)
        elif card=='header': payload=service.header(row.request)
    target=None
    if row.kind=='staff_refresh':
        target=payload['target']; card=payload['card']
        if card=='menu': payload=service.menu_payload()
        elif card=='header': payload=service.header(row.request)
        elif card=='order': payload=service.order_card(row.request)
        else: payload=service.controls(row.request)
    payload['chat_id']=row.chat_id
    method='editMessageText' if target else 'sendMessage'
    if target: payload['message_id']=target
    if row.kind in ('staff_header','staff_order','staff_controls','staff_result'):
        previous=CustomerRequestMessage.objects.filter(request=row.request,access=row.access,kind=row.kind,
            part=row.part,state='sent',message_id__isnull=False).order_by('-pk').first()
        if previous:
            method='editMessageText'; payload['message_id']=previous.message_id
    row.state='sending'; row.owner=owner; row.attempts+=1; row.save(update_fields=['state','owner','attempts'])
    return row.pk,method,payload,prompt_id,generation


@sensitive_variables()
def publish_one(client,owner):
    if not service.config() and not CustomerRequestMessage.objects.filter(kind='staff_balance',state='queued').exists(): return
    claimed=claim(owner)
    if not claimed: return
    pk,method,payload,prompt_id,generation=claimed
    error=None; message_id=None
    try:
        result=client.call(method,payload)
        if not isinstance(result,dict) or type(result.get('message_id')) is not int or result['message_id']<=0:
            raise TelegramError('invalid_response',uncertain=method=='sendMessage')
        message_id=result['message_id']
    except TelegramError as exc: error=exc
    with transaction.atomic():
        if not owned(owner): return  # Восстановление пометит неизвестный результат, не повторяя отправку.
        row=CustomerRequestMessage.objects.select_for_update().get(pk=pk)
        if row.state!='sending' or row.owner!=owner: return
        request=row.request
        if error:
            row.error_category=error.category[:40]
            row.state='uncertain' if error.uncertain else 'error'
            if not error.uncertain and error.category=='rate_limited' and row.attempts<5:
                row.state='queued'; row.next_at=timezone.now()+timedelta(seconds=60)
            if input_prompt(row) and error.category in PROMPT_RETRY_ERRORS and row.attempts<5:
                row.state='queued' if prompt_current(row) else 'revoked'
                row.next_at=timezone.now()+timedelta(seconds=min(120,15*2**(row.attempts-1))) if row.state=='queued' else None
            if row.kind=='staff_balance' and error.category in PROMPT_RETRY_ERRORS and row.attempts<5:
                row.state='queued';row.next_at=timezone.now()+timedelta(seconds=min(120,15*2**(row.attempts-1)))
            if error.category=='message_missing' and method=='editMessageText' and row.kind!='staff_refresh' and row.attempts<5:
                for previous in CustomerRequestMessage.objects.filter(request=row.request,access=row.access,
                        kind=row.kind,part=row.part,state='sent',message_id=payload['message_id']):
                    previous.state='missing'; previous.save(update_fields=['state'])
                row.state='queued'
            if row.kind=='supplier_order' and row.state!='queued':
                request.state='send_uncertain' if error.uncertain else 'review'
                request.revision+=1; request.save(); service.notify_staff(request)
            AuditEvent.objects.create(kind='customer_request_delivery_error',detail=f'message={pk}; category={row.error_category}')
        else:
            row.state='sent'; row.message_id=message_id; row.sent_at=timezone.now()
            row.error_category='';row.next_at=None
            if prompt_id:
                prompt=CustomerRequestPrompt.objects.filter(pk=prompt_id,command_update_id=generation,active=True).first()
                if prompt: prompt.prompt_message_id=message_id; prompt.save(update_fields=['prompt_message_id'])
            if row.kind=='supplier_order':
                request.supplier_message_id=message_id; request.sent_at=row.sent_at
                if request.state=='sending': request.state='sent'
                request.revision+=1; request.save(); service.notify_staff(request)
        row.save()
        if row.kind in ('customer_result','customer_receipt'): delivery_status(request)


def drain(client,owner,*,renew=lambda:None,limit=12,budget=8):
    """Короткая пачка вместо одной карточки за полный сетевой цикл; чужую аренду не используем."""
    if not owned(owner):return 0
    deadline=monotonic()+budget
    processed=0
    for _ in range(limit):
        if monotonic()>=deadline:break
        ready=CustomerRequestMessage.objects.filter(state='queued').filter(
                Q(next_at__isnull=True)|Q(next_at__lte=timezone.now()))
        if not service.config(): ready=ready.filter(kind='staff_balance')
        if not ready.exists():break
        renew()
        publish_one(client,owner)
        processed+=1
    return processed
