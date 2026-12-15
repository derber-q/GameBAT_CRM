"""Личный диалог завершения зависшего заказа; в группе команды не исполняются."""
import re
import uuid
from django.core.exceptions import ValidationError,PermissionDenied
from django.views.decorators.debug import sensitive_variables
from telegram_bots.access import BotDenied
from .crypto import decrypt
from .request_models import CustomerRequest,CustomerRequestStaff,ManualRequestDraft
from . import request_service as service,request_manual as manual

COMMAND='/manual_sale'


def button(draft,text,action):
    return {'text':text,'callback_data':f'dm:{draft.pk.hex}:{draft.revision}:{action}'}


def send(access,update,part,payload,request=None):
    return service.enqueue('notice',f'manual:{update}:{part}',access.telegram_user_id,
        request=request,access=access,payload=payload)


def listing(access,page=0):
    requests=manual.requests_for(access)
    size=10;page=min(max(0,page),max(0,(len(requests)-1)//size))
    rows=[]
    for request in requests[page*size:(page+1)*size]:
        refs=', '.join('#'+ref.number for ref in request.digital_order.references.all())
        rows.append([{'text':f'{request.number} · {request.buyer_name[:25]} · {refs}'[:100],
            'callback_data':f'dm:open:{request.pk}'}])
    navigation=[]
    if page:navigation.append({'text':'← Назад','callback_data':f'dm:list:{page-1}'})
    if (page+1)*size<len(requests):navigation.append({'text':'Далее →','callback_data':f'dm:list:{page+1}'})
    if navigation:rows.append(navigation)
    return {'text':('Завершение зависших заказов\nВыберите отправленный и принятый заказ, который требует ручной проверки.'
        f'\nСтраница {page+1}. Подходящих заказов: {len(requests)}.' if requests else
        'Зависших заказов нет. Здесь появляются только уже принятые поставщиком заказы без продажи и без обычной кнопки создания продажи. Создать новый заказ здесь нельзя.'),
        'reply_markup':{'inline_keyboard':rows}}


def card(draft):
    request=draft.request;order=request.digital_order
    safe,parts=manual.supplier_data(request)
    text=(f'Завершение зависшего заказа · {request.number}\nПокупатель: {request.buyer_name}\n'
        f'Себестоимость от поставщика: {order.cost_label}\n'
        f'Себестоимость для продажи: {draft.cost if draft.cost is not None else "укажите"} ₽\n'
        f'Цена покупателя: {draft.price if draft.price is not None else "не указана"} ₽\n'
        f'Данные поставщика: {"получены" if parts else "нет"}'
        + (' · безопасный формат распознан' if safe else ' · требуется выбор сообщения' if parts else '')
        +'\nДо финального подтверждения продажа и списания не создаются.')
    rows=[[button(draft,'Изменить себестоимость','cost')],
        [button(draft,'Изменить итоговую стоимость' if draft.price is not None else 'Указать итоговую стоимость','price')]]
    if draft.price is not None and draft.cost is not None:rows.append([button(draft,'Создать продажу','create')])
    rows.append([button(draft,'Закрыть черновик','cancel')])
    return {'text':text,'reply_markup':{'inline_keyboard':rows}}


@sensitive_variables()
def show_card(draft,access,update):
    send(access,update,'card',card(draft),draft.request)
    _,parts=manual.supplier_data(draft.request)
    for index,text in enumerate(parts):
        send(access,update,f'source:{index}',{'text':'Данные поставщика · только для сотрудника\n\n'+text},draft.request)


def choice(draft):
    rows=[]
    if draft.encrypted_result:
        rows.append([button(draft,'Да, отправить эти данные и создать продажу','use')])
        rows.append([button(draft,'Нет, указать другие данные','custom')])
        text='Подтверждаете отправку показанных данных покупателю? Продажа будет оплачена и завершена.'
    else:
        rows.append([button(draft,'Указать данные','custom')])
        text='Выберите, что передать покупателю. Продажа будет создана после этого выбора или ввода данных.'
    rows.extend([[button(draft,'Заказ выполнен — без дополнительных данных','done')],
        [button(draft,'Вернуться к суммам','back')]])
    return {'text':text,'reply_markup':{'inline_keyboard':rows}}


def clear_inputs(access):
    for draft in ManualRequestDraft.objects.filter(access=access,state='open'):
        draft.state='cancelled';draft.save(update_fields=['state','updated_at'])


@sensitive_variables()
def handle(source,sender,callback,update_id):
    if source.get('chat',{}).get('type')!='private' or source['chat'].get('id')!=sender.get('id'):
        return False
    text=source.get('text','') if not callback else ''
    text=text if isinstance(text,str) else ''
    data=callback.get('data','') if callback else ''
    data=data if isinstance(data,str) else ''
    command=bool(re.fullmatch(r'/manual_sale(?:@\w+)?',text.strip()))
    related=command or data.startswith('dm:')
    access=None
    if not related:
        # Обычные сообщения не поглощаются вне явно открытого ручного ввода.
        access=CustomerRequestStaff.objects.filter(private_chat_id=sender['id'],active=True).first()
        access=access.access if access else None
        if not access:return False
        if text.startswith(('/menu','/start','/cancel')):
            clear_inputs(access);return False
        if callback:
            clear_inputs(access);return False
        related=ManualRequestDraft.objects.filter(access=access,state='open',
            stage__in=['input_cost','input_price','input_result']).exists()
    if not related:return False
    try:
        access,_=service.staff_access(sender['id'],secrets=True)
        manual.actor_for(access)
        if command or data.startswith('dm:list:'):
            raw_page=data.split(':')[-1] if data else '0'
            if not raw_page.isascii() or not raw_page.isdecimal() or len(raw_page)>8:raise ValueError
            page=int(raw_page)
            clear_inputs(access)
            send(access,update_id,'list',listing(access,page));return True
        if data.startswith(('dm:open:','dm:correct:')):
            request_id=data.split(':')[-1]
            if not request_id.isascii() or not request_id.isdecimal() or len(request_id)>19:raise ValueError
            draft=manual.open_draft(int(request_id),access)
            if data.startswith('dm:correct:'):
                if draft.request.result_status!='supplier_error':
                    raise ValidationError('Откройте актуальную карточку: данные заказа уже изменились.')
                if draft.price is None or draft.cost is None:
                    show_card(draft,access,update_id)
                    raise ValidationError('Сначала укажите итоговую цену покупателя и себестоимость.')
                draft.stage='input_result';draft.revision+=1;draft.save()
                send(access,update_id,'correct_data',{'text':
                    'Ошибка со стороны PanYan. Пришлите правильные данные аккаунта одним сообщением. '
                    'После отправки будет создана и завершена продажа, данные будут переданы покупателю. '
                    '/cancel — отменить ввод.'},draft.request)
                return True
            show_card(draft,access,update_id);return True
        if not callback:
            draft=ManualRequestDraft.objects.filter(access=access,state='open',
                stage__in=['input_cost','input_price','input_result']).latest('created_at')
            if draft.stage=='input_result':
                sale=manual.finish(draft.pk,draft.revision,access,mode='manual',text=text)
                send(access,update_id,'completed',{'text':f'✅ Продажа {sale.visible_id} создана и завершена. Сообщение для покупателя поставлено в очередь.'},draft.request)
            else:
                draft=manual.set_amount(draft.pk,draft.revision,access,draft.stage.removeprefix('input_'),text)
                send(access,update_id,'card',card(draft),draft.request)
            return True
        _,key,revision,action=data.split(':')
        if len(key)!=32 or not revision.isascii() or not revision.isdecimal() or len(revision)>10:raise ValueError
        draft,_=manual.checked_draft(uuid.UUID(hex=key),int(revision),access)
        if draft.state=='completed':
            send(access,update_id,'completed',{'text':f'Продажа {draft.sale.visible_id} уже создана.'},draft.request);return True
        if action in ('cost','price','custom','back','cancel'):
            if action=='custom' and draft.stage!='choice':raise ValidationError('Сначала нажмите «Создать продажу» и проверьте суммы.')
            draft.stage={'cost':'input_cost','price':'input_price','custom':'input_result','back':'card','cancel':'card'}[action]
            if action=='cancel':draft.state='cancelled'
            draft.revision+=1;draft.save()
            if action=='back':show_card(draft,access,update_id)
            elif action=='cancel':send(access,update_id,'closed',{'text':'Черновик закрыт. Продажа не создана.'})
            else:
                prompt={'cost':'Пришлите себестоимость в рублях. Допустим 0.',
                    'price':'Пришлите положительную итоговую стоимость для покупателя в рублях.',
                    'custom':'Пришлите одним текстовым сообщением данные для покупателя. После отправки сообщения продажа будет создана и данные поставлены в очередь выдачи. Не включайте поставщика, закупочные суммы или служебные ссылки.'}[action]
                send(access,update_id,'prompt',{'text':prompt+'\n/cancel — отменить ввод.'},draft.request)
        elif action=='create':
            draft=manual.choose_result(draft.pk,draft.revision,access)
            if draft.encrypted_result:
                for index,part in enumerate(decrypt(draft.encrypted_result)['parts']):
                    send(access,update_id,f'preview:{index}',{'text':'Будет отправлено покупателю:\n\n'+part},draft.request)
            send(access,update_id,'choice',choice(draft),draft.request)
        elif action in ('use','done'):
            sale=manual.finish(draft.pk,draft.revision,access,mode='supplier' if action=='use' else 'completed')
            send(access,update_id,'completed',{'text':f'✅ Продажа {sale.visible_id} создана и завершена. Выдача покупателю поставлена в очередь.'},draft.request)
        else:raise ValidationError('Неизвестное действие ручного оформления.')
    except (PermissionDenied,BotDenied):
        # Ошибка авторизации не раскрывает приватную карточку.
        service.enqueue('notice',f'manual:{update_id}:denied',sender['id'],payload={'text':'Нет доступа к ручному оформлению. Используется авторизация сотрудника CRM.'})
    except (ValueError,ManualRequestDraft.DoesNotExist,CustomerRequest.DoesNotExist):
        if access:send(access,update_id,'missing',{'text':'Черновик не найден. Откройте /manual_sale заново.'})
    except ValidationError as error:
        if access:send(access,update_id,'validation',{'text':' '.join(error.messages)})
    return True
