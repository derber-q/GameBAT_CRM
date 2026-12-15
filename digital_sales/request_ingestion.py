"""Приём новой заявки в той же транзакции, что offset единственного цифрового бота."""
import hashlib
import re
from datetime import timedelta
from django.core.exceptions import ValidationError,PermissionDenied
from django.utils import timezone
from django.db.models import Q
from django.views.decorators.debug import sensitive_variables
from .crypto import encrypt,decrypt
from .models import BuyerBalanceChat,DigitalBot,AuditEvent,DigitalOrder
from .request_models import CustomerRequest,CustomerRequestRevision,CustomerRequestPrompt,CustomerRequestStaff,CustomerRequestMessage
from . import request_service as service


def notice(chat_id,key,text,access=None):
    return service.enqueue('notice',key,chat_id,access=access,payload={'text':text})


def menu(session,key):
    service.enqueue('staff_menu',key,session.private_chat_id,access=session.access,
        payload=service.menu_payload())


def ask_retail_price(request,prompt,key,*,kind='customer_price_prompt'):
    service.enqueue(kind,key,request.chat_id,request=request,
        payload={'text':f'Заказ №{request.number} создан.\n\nУкажите конечную цену для покупателя в рублях '
            '(не себестоимость). Например: 9990.',
            'reply_parameters':{'message_id':request.original_message_id,'allow_sending_without_reply':True},
            'reply_markup':{'force_reply':True,'selective':True},
            'prompt_id':prompt.pk,'command_update_id':prompt.command_update_id})


@sensitive_variables()
def private(source,sender,callback,update_id):
    from .request_manual_bot import handle as handle_manual
    if handle_manual(source,sender,callback,update_id):return True
    chat_id=source['chat']['id']
    text=source.get('text','') if not callback else ''
    data=callback.get('data','') if callback else ''
    relevant=bool(callback and data.startswith('dr:') or re.match(r'^/(?:start|menu|cancel)(?:@\w+)?(?:\s|$)',text))
    session=CustomerRequestStaff.objects.filter(private_chat_id=chat_id,active=True).select_related('access').first()
    if not relevant and not (session and session.price_request_id and session.expires_at and session.expires_at>timezone.now()):
        return False
    try:
        access,user=service.staff_access(sender['id'],secrets=True)
        session,_=CustomerRequestStaff.objects.get_or_create(access=access,defaults={'private_chat_id':chat_id})
        session.active=True; session.private_chat_id=chat_id
        if not callback and text.startswith(('/start','/menu','/cancel')):
            session.price_request=None; session.expires_at=None; session.save()
            match=re.fullmatch(r'/start(?:@\w+)?\s+request_(\d{1,19})',text)
            if match:
                request=CustomerRequest.objects.get(pk=int(match[1]))
                service.open_request(request,session,update_id)
            else:
                menu(session,f'request:menu:{update_id}')
                # После первого /start сотрудник получает пропущенные незакрытые заявки.
                for request in CustomerRequest.objects.exclude(state__in=['completed','cancelled']).order_by('-pk')[:20]:
                    service.notify_staff(request,only=session)
            return True
        if not callback:
            request=CustomerRequest.objects.select_for_update().get(pk=session.price_request_id)
            if request.revision!=session.price_revision:
                session.price_request=None; session.expires_at=None; session.save()
                raise ValidationError('Заказ изменился. Нажмите «Изменить цену» в актуальной карточке.')
            service.check_binding(request)
            if not request.digital_order_id:
                request=service.save_request_price(actor=user,request_id=request.pk,revision=request.revision,price=text)
                service.enqueue('notice',f'request:price_saved:{update_id}',chat_id,request=request,access=access,
                    payload=service.order_card(request))
            else:
                from .services import save_customer_draft
                order=request.digital_order
                order=save_customer_draft(actor=user,order_id=order.pk,revision=order.revision,buyer_id=request.buyer_id,
                    is_retail=request.is_retail,price=text)
                request.refresh_from_db()
                if not order.sale_id and request.order_revision!=order.revision:
                    request.order_revision=order.revision
                    request.revision+=1; request.save(update_fields=['revision','order_revision','updated_at'])
            session.price_request=None; session.expires_at=None; session.save()
            service.notify_staff(request)
            return True
        parts=data.split(':')
        if (len(parts) not in (4,5) or not all(value.isascii() and value.isdecimal() and 0<len(value)<=19 for value in parts[1:3])):
            raise ValidationError('Откройте актуальную карточку заявки.')
        request=CustomerRequest.objects.select_for_update().select_related('digital_order').get(pk=int(parts[1]))
        action=parts[3]
        if action=='open':
            service.open_request(request,session,update_id)
            return True
        if action=='original':
            service.show_original(request,session,update_id)
            return True
        if request.revision!=int(parts[2]):
            service.notify_staff(request,only=session)
            raise ValidationError('Заявка уже изменилась. Обновлена актуальная карточка.')
        if action=='send':
            service.approve(request.pk,request.revision,user,access=access)
        elif action=='cancel':
            service.cancel_request(request.pk,request.revision,user)
        elif action=='candidates':
            from .request_matching import candidates_for
            orders=candidates_for(request)
            rows=[[service.button(request,f'CRM №{order.pk} · '+', '.join('#'+ref.number for ref in order.references.all()),'link',order.pk)] for order in orders[:15]]
            service.enqueue('notice',f'request:candidates:{update_id}',chat_id,access=access,
                payload={'text':f'Заказ №{request.number}. Выберите соответствующий заказ поставщика.\nПроверьте состав и время.',
                         'reply_markup':{'inline_keyboard':rows}})
        elif action=='link' and len(parts)==5 and parts[4].isascii() and parts[4].isdecimal():
            from .request_matching import attach
            attach(request,DigitalOrder.objects.select_for_update().get(pk=int(parts[4])),method='staff',actor=user)
        elif action=='replace' and len(parts)==5 and parts[4].isascii() and parts[4].isdecimal() and len(parts[4])<=19:
            from .request_replacement import apply_replacement
            apply_replacement(request_id=request.pk, order_id=int(parts[4]), actor=user)
        elif action=='ack_change':
            if request.state!='changed': raise ValidationError('Изменение заявки не ожидает проверки.')
            request.state='linked' if request.digital_order_id else 'sent'
            request.revision+=1; request.save(update_fields=['state','revision','updated_at'])
            AuditEvent.objects.create(actor=user,kind='request_change_checked',detail=f'request={request.pk}')
            if request.digital_order_id and not request.is_retail:
                from .request_matching import refresh
                refresh(request,actor=user)
            else:
                service.notify_staff(request)
        elif action=='price':
            service.check_binding(request)
            if not service.can_price_before_send(request) and (not request.digital_order_id or request.digital_order.sale_id):
                raise ValidationError('Укажите цену в новой розничной заявке или в связанном заказе до создания продажи.')
            session.price_request=request; session.price_revision=request.revision
            session.expires_at=timezone.now()+timedelta(minutes=15); session.save()
            notice(chat_id,f'request:price_prompt:{update_id}',f'Заказ №{request.number}. Пришлите итоговую цену в рублях одним сообщением. /cancel — отменить ввод.',access)
        elif action=='confirm':
            service.check_binding(request)
            if request.state in ('changed','cancelled'): raise ValidationError('Заявка изменена или отменена. Откройте актуальную карточку.')
            if (not request.digital_order_id or request.digital_order.buyer_id!=request.buyer_id
                    or request.digital_order.is_retail!=request.is_retail):
                raise ValidationError('Заказ не связан с этим покупателем.')
            from .request_results import prepare_result
            from .services import confirm_order
            order=request.digital_order
            if not order.sale_id and order.revision!=request.order_revision:
                from .request_matching import refresh
                refresh(request,actor=user,allow_auto_complete=False)
                raise ValidationError('Данные или цена изменились. Проверьте обновлённую карточку и подтвердите ещё раз.')
            # Проверяем выдачу до проведения денег. Повтор уже завершённой Sale идемпотентен.
            if not order.sale_id:
                if not service.can_create_sale(request):
                    raise ValidationError('Создать продажу можно после выполнения заказа и получения проверенных данных или сообщения о выполнении услуги.')
                result=prepare_result(order,request.number)
                request.encrypted_result=encrypt(result); request.save(update_fields=['encrypted_result'])
            confirm_order(actor=user,order_id=order.pk,revision=order.revision,complete_immediately=True)
            request.refresh_from_db(); service.notify_staff(request)
            service.await_staff_completion(request,session)
        else: raise ValidationError('Неизвестное действие заявки.')
    except PermissionDenied:
        notice(chat_id,f'request:denied:{update_id}','Нет доступа. Используется действующая авторизация CRM-бота.')
    except (CustomerRequest.DoesNotExist,DigitalOrder.DoesNotExist):
        notice(chat_id,f'request:not_found:{update_id}','Заявка не найдена. Откройте /menu.')
    except ValidationError as exc:
        notice(chat_id,f'request:validation:{update_id}','; '.join(exc.messages),session.access if session else None)
    return True


@sensitive_variables()
def ingest(update):
    if not service.config(): return False
    callback=update.get('callback_query')
    source=callback.get('message') if isinstance(callback,dict) else update.get('edited_message') or update.get('message')
    if not isinstance(source,dict): return False
    chat=source.get('chat') or {}; sender=(callback.get('from') if callback else source.get('from')) or {}
    if (type(chat.get('id')) is not int or type(sender.get('id')) is not int or sender['id']<=0 or sender.get('is_bot')): return False
    if chat.get('type')=='private' and chat['id']==sender['id']:
        return private(source,sender,callback,update['update_id'])
    if callback or chat.get('type') not in ('group','supergroup'): return False
    binding=BuyerBalanceChat.objects.select_related('buyer').filter(pk=chat['id']).filter(Q(buyer__isnull=False)|Q(is_retail=True)).first()
    if not binding: return False
    text=source.get('text')
    # Telegram присылает текст сообщения с изображением в caption. Медиа не пересылаем.
    if not isinstance(text,str):text=source.get('caption')
    if not isinstance(text,str): return False
    command=text.strip().split(' ',1)[0]
    addressed=command.split('@',1)[1] if command.startswith('/') and '@' in command else ''
    if addressed and addressed.casefold()!=DigitalBot.objects.get(pk=1).username.casefold(): return False
    new_order=bool(re.fullmatch(r'/new_order(?:@[A-Za-z0-9_]+)?',command)) or text.strip().casefold()=='новый заказ'
    if new_order and not update.get('edited_message'):
        waiting=CustomerRequestPrompt.objects.select_related('price_request').filter(chat=binding,sender_id=sender['id'],
            active=True,price_request__state='awaiting_price').first()
        if waiting and (waiting.price_request.buyer_id!=binding.buyer_id or waiting.price_request.is_retail!=binding.is_retail):
            waiting.active=False; waiting.save(update_fields=['active']); waiting=None
        if waiting:
            waiting.command_update_id=update['update_id']; waiting.prompt_message_id=None
            waiting.expires_at=timezone.now()+timedelta(minutes=30); waiting.save()
            ask_retail_price(waiting.price_request,waiting,f'request:price:resume:{update["update_id"]}')
            return True
        prompt,_=CustomerRequestPrompt.objects.update_or_create(chat=binding,sender_id=sender['id'],defaults={
            'active':True,'price_request':None,'command_update_id':update['update_id'],'prompt_message_id':None,'expires_at':timezone.now()+timedelta(minutes=30)})
        service.enqueue('prompt',f'request:prompt:{update["update_id"]}',chat['id'],buyer_id=binding.buyer_id,
            payload={'text':'Опишите заказ и дайте все нужные данные одним сообщением.',
                'reply_parameters':{'message_id':source['message_id'],'allow_sending_without_reply':True},
                'reply_markup':{'force_reply':True,'selective':True},'prompt_id':prompt.pk,'command_update_id':update['update_id']})
        return True
    existing=CustomerRequest.objects.filter(original_chat_id=chat['id'],original_message_id=source.get('message_id')).first()
    if existing:
        if existing.state=='cancelled': return True
        if not update.get('edited_message') or existing.sender_id!=sender['id']: return True
        fingerprint=hashlib.sha256(text.encode()).hexdigest()
        if existing.fingerprint==fingerprint: return True
        if len(text.encode('utf-16-le'))//2>3800: return True
        existing.encrypted_text=encrypt({'text':text}); existing.fingerprint=fingerprint; existing.revision+=1
        if existing.state not in ('review','completed','awaiting_price'): existing.state='changed'
        outgoing=CustomerRequestMessage.objects.filter(request=existing,kind='supplier_order',state='queued').first()
        automatic=bool(outgoing and decrypt(outgoing.encrypted_payload).get(service.AUTOMATIC_SEND_KEY) is True)
        if outgoing and not outgoing.message_id:
            outgoing.state='revoked'; outgoing.save(update_fields=['state'])
            existing.state='review'
        existing.save()
        CustomerRequestRevision.objects.get_or_create(request=existing,fingerprint=fingerprint,defaults={'encrypted_text':existing.encrypted_text})
        if automatic:
            service.send_automatically(existing.pk,existing.revision)
        else:
            service.notify_staff(existing)
        return True
    if update.get('edited_message'): return False
    prompt=CustomerRequestPrompt.objects.select_for_update().filter(chat=binding,sender_id=sender['id'],active=True,expires_at__gt=timezone.now()).first()
    if not prompt or text.lstrip().startswith('/'): return False
    reply=source.get('reply_to_message') or {}
    allowed_replies={prompt.prompt_message_id}
    if prompt.price_request_id: allowed_replies.add(prompt.price_request.original_message_id)
    if reply and reply.get('message_id') not in allowed_replies: return False
    if prompt.price_request_id:
        request=CustomerRequest.objects.select_for_update().get(pk=prompt.price_request_id)
        if request.state!='awaiting_price' or not request.is_retail or request.sender_id!=sender['id']:
            prompt.active=False; prompt.save(update_fields=['active'])
            return True
        try:
            service.check_binding(request)
        except ValidationError:
            prompt.active=False; prompt.save(update_fields=['active'])
            service.enqueue('notice',f'request:price:binding:{update["update_id"]}',chat['id'],buyer_id=binding.buyer_id,
                payload={'text':'Настройки чата изменились. Ввод цены остановлен; обратитесь к сотруднику.'})
            return True
        try:
            match=re.fullmatch(r'\s*(\d[\d\s\u00a0]*(?:[.,]\d{1,2})?)\s*(?:руб(?:\.|лей)?|₽)?\s*',text,re.I)
            if not match: raise ValidationError('Укажите сумму цифрами.')
            from .parser import money
            price=money(match[1],positive=True)
        except ValidationError:
            service.enqueue('notice',f'request:price:invalid:{update["update_id"]}',chat['id'],request=request,
                payload={'text':f'Заказ №{request.number}. Укажите положительную конечную цену в рублях, например 9990 или 9990,50.'})
            return True
        request.final_price=price; request.final_price_message_id=source['message_id']; request.state='review'; request.revision+=1
        request.save(update_fields=['final_price','final_price_message_id','state','revision','updated_at'])
        prompt.active=False; prompt.price_request=None; prompt.save(update_fields=['active','price_request'])
        service.enqueue('customer_price_ack',f'request:{request.pk}:price_ack',chat['id'],request=request,
            payload={'text':f'Заказ №{request.number} принят на обработку.\nКонечная цена для покупателя: {price:.2f} ₽',
                'reply_parameters':{'message_id':request.original_message_id,'allow_sending_without_reply':True}})
        AuditEvent.objects.create(kind='request_final_price_received',detail=f'request={request.pk}; message={source["message_id"]}')
        service.send_automatically(request.pk,request.revision)
        return True
    if not text.strip() or len(text.encode('utf-16-le'))//2>3800:
        service.enqueue('notice',f'request:too_long:{update["update_id"]}',chat['id'],buyer_id=binding.buyer_id,
            payload={'text':'Пришлите описание текстом одним сообщением до 3800 символов.'})
        return True
    request=CustomerRequest.objects.create(chat=binding,buyer=binding.buyer,is_retail=binding.is_retail,
        buyer_name=binding.title if binding.is_retail else binding.buyer.name,
        state='awaiting_price' if binding.is_retail else 'review',
        sender_id=sender['id'],sender_name=' '.join(filter(None,[sender.get('first_name',''),sender.get('last_name','')]))[:255] or str(sender['id']),
        sender_username=str(sender.get('username',''))[:64],original_chat_id=chat['id'],original_chat_username=str(chat.get('username',''))[:64],
        original_message_id=source['message_id'],original_update_id=update['update_id'],encrypted_text=encrypt({'text':text}),
        fingerprint=hashlib.sha256(text.encode()).hexdigest())
    CustomerRequestRevision.objects.create(request=request,fingerprint=request.fingerprint,encrypted_text=request.encrypted_text)
    if binding.is_retail:
        prompt.price_request=request; prompt.prompt_message_id=None
        prompt.expires_at=timezone.now()+timedelta(minutes=30); prompt.save()
        ask_retail_price(request,prompt,f'request:{request.pk}:ack',kind='customer_ack')
    else:
        prompt.active=False; prompt.save(update_fields=['active'])
        service.enqueue('customer_ack',f'request:{request.pk}:ack',chat['id'],request=request,buyer_id=binding.buyer_id,
            payload={'text':f'Заказ №{request.number} принят.', 'reply_parameters':{'message_id':source['message_id'],'allow_sending_without_reply':True}})
    AuditEvent.objects.create(kind='customer_request_received',detail=f'request={request.pk}; buyer={request.buyer_id}')
    if binding.is_retail:
        service.notify_staff(request)
    else:
        service.send_automatically(request.pk,request.revision)
    return True
