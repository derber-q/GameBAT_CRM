"""Ответ к исходной заявке имеет приоритет; состав/время не объединяют денежные записи."""
import re
from datetime import timedelta
from django.core.exceptions import ValidationError,PermissionDenied
from django.db import transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from .auto_pricing import normalized,identity,regions,context
from .crypto import decrypt,encrypt
from .models import DigitalOrder,SupplierMessage,AuditEvent,Notification
from .request_models import CustomerRequest,CustomerRequestMessage
from . import request_service as service


def canonical(text):
    value=normalized(text)
    value=re.sub(r'(?<=[a-zа-я])(?=\d)|(?<=\d)(?=[a-zа-я])',' ',value)
    for pattern,replacement in (
        (r'\bделюкс\b','deluxe'),(r'\bэкстра\b','extra'),(r'\bэссеншиал\b','essential'),
        (r'\b(?:еа|ea)\s*(?:плей|play)\b|\bеа\b','ea play'),(r'\bгта\b|\bgta\b','grand theft auto'),
        (r'\bufc\s+vi\b','ufc 6'),(r'\bgrand theft auto vi\b','grand theft auto 6'),
        (r'\bгод\b|\bна год\b','12 мес'),(r'\bпс\b','ps')):
        value=re.sub(pattern,replacement,value)
    return value


def plans(text):
    value=canonical(text)
    months={int(v) for v in re.findall(r'(\d+)\s*мес',value)}
    result=set()
    for plan in ('deluxe','extra','essential','premium','ea play','game pass ultimate','game pass core'):
        if plan in value:
            duration=next(iter(months)) if len(months)==1 else None
            result.add((plan,duration))
    return result


@sensitive_variables()
def composition_matches(request,order):
    original=decrypt(request.encrypted_text)['text']
    # Сопоставляется описание утверждённого сообщения, а не изменённая заявка после отправки.
    sent=CustomerRequestMessage.objects.filter(request=request,kind='supplier_order').first()
    if sent and sent.encrypted_payload:
        original=decrypt(sent.encrypted_payload)['text']
    expected=canonical(original)
    if re.search(r'[×xх]\s*[2-9]|\b[2-9]\d*\s*шт|\b(?:две|два|три|четыре)\b',expected): return False
    wanted_plans=plans(original)
    wanted_regions=regions(original)
    if re.search(r'укр\b',expected): wanted_regions.add('sng')
    hints,accounts=context(order)
    actual_text='\n'.join([row['name'] for row in order.items]+hints)
    known_games=r'grand theft auto\s+\d+|ufc\s+\d+'
    if set(re.findall(known_games,expected))!=set(re.findall(known_games,canonical(actual_text))): return False
    actual_plans=plans(actual_text)
    if wanted_plans!=actual_plans: return False
    for plan,duration in actual_plans:
        if sum(1 for row in order.items if plan in canonical(row['name']))>1: return False
    if wanted_regions and not wanted_regions<=regions(actual_text):
        # Заголовок чек-листа передаёт регион внутренним маркером.
        actual_regions={line.split(':',1)[1] for line in hints if line.startswith('_region:')}
        if not wanted_regions<=actual_regions: return False
    expected_new=bool(re.search(r'нов(?:ый|ом|ого)\s+акк',original,re.I))
    if expected_new!=bool(accounts): return False
    titles=[]
    for row in order.items:
        name=canonical(row['name'])
        if name.startswith('новый акк') or plans(name): continue
        # Название игры берётся из готовности, когда чек-лист содержит только «Игра PS · номинал».
        if re.fullmatch(r'игра ps \d+',name):
            matches=[line for line in hints if re.search(r'игра\s+ps',line,re.I) and not re.search(r'\d+\s+вал',line,re.I)]
            if len(matches)!=1: return False
            name=canonical(matches[0].split(',',1)[-1])
        tokens=[token for token in name.split() if token not in {'игра','ps','playstation','edition','standard','издание','стандартное','новый','акк'}]
        if not tokens or not all(token in expected.split() for token in tokens): return False
        titles.append(name)
    if not wanted_plans and not titles: return False
    # Две разные игры с одинаковой краткой подписью не считаются доказанным составом.
    return len(titles)==len(set(titles))


def candidates_for(request):
    start=request.sent_at or request.sending_at or request.created_at
    return list(DigitalOrder.objects.filter(supplier_id=request.supplier_id,sale__isnull=True,
        customer_request__isnull=True,created_at__gte=start-timedelta(minutes=3),
        created_at__lte=start+timedelta(days=3)).exclude(source='api_v2').exclude(state='cancelled').prefetch_related('references').order_by('-pk')[:60])


def profile_compatible(request,order):
    if order.buyer_id is None and not order.is_retail: return True
    return order.buyer_id==request.buyer_id and order.is_retail==request.is_retail


def _processing_actor(request,actor=None,*,permissions=()):
    """Автоматическая отправка не приписывает сотруднику ручное одобрение.

    Для выбора покупателя/цены всё равно нужны действующие права прежних
    сервисов. Используем актуальную привязку CRM-бота, а не системного superuser.
    """
    from .services import require
    actor=actor or request.approved_by
    if actor is None:
        sent=request.deliveries.filter(kind='supplier_order').first()
        if sent and decrypt(sent.encrypted_payload).get(service.AUTOMATIC_SEND_KEY) is True:
            from telegram_bots.models import StaffBotAccess
            accesses=StaffBotAccess.objects.filter(allowed=True,revoked_at__isnull=True,
                telegram_user_id__isnull=False).order_by('pk')
            for access in accesses:
                try:
                    _,actor=service.staff_access(access.telegram_user_id,secrets=True)
                    actor=require(actor,*permissions)
                    break
                except PermissionDenied:
                    actor=None
                    continue
    return require(actor,*service.PERMISSIONS,*permissions)


def _complete_wholesale(request,order,*,actor=None):
    if (request.is_retail or not request.buyer_id or order.price is None or order.price <= 0
            or not service.can_create_sale(request)):
        return False
    from .services import confirm_order
    try:
        with transaction.atomic():
            service.check_binding(request)
            actor=_processing_actor(request,actor,permissions=(
                'digital_sales.complete_digital_sales','digital_sales.view_digital_secrets','sales.mark_sale_paid'))
            sale=confirm_order(actor=actor,order_id=order.pk,revision=order.revision,complete_immediately=True)
            AuditEvent.objects.create(order=order,actor=actor,kind='customer_request_auto_sale',
                detail=f'request={request.pk}; sale={sale.pk}')
    except (ValidationError,PermissionDenied):
        # Не откатываем полученные данные и цену, если проведение требует проверки.
        return False
    request.refresh_from_db()
    return True


def refresh(request,*,actor=None,allow_auto_complete=True):
    order=DigitalOrder.objects.select_for_update().get(pk=request.digital_order_id)
    if request.state in ('completed','cancelled') or order.sale_id or order.processing_stopped: return request
    if not profile_compatible(request,order):
        raise ValidationError('Заказ поставщика уже назначен другому покупателю.')
    processing_actor=_processing_actor(request,actor)
    from .services import select_buyer
    order=select_buyer(actor=processing_actor,order_id=order.pk,revision=order.revision,buyer_id=request.buyer_id,is_retail=request.is_retail)
    if request.is_retail and request.final_price is not None and order.price_source!='manual':
        from .services import save_draft
        order=save_draft(actor=processing_actor,order_id=order.pk,revision=order.revision,buyer_id=None,
            is_retail=True,price=request.final_price)
    request.order_revision=order.revision
    if request.state!='changed': request.state='ready' if order.goods_received else 'linked'
    if order.goods_received:
        from .request_results import prepare_result
        try:
            request.encrypted_result=encrypt(prepare_result(order,request.number)); request.result_status='ready'
        except ValidationError as error:
            request.encrypted_result=''
            request.result_status='supplier_error' if getattr(error,'code',None)=='supplier_account_error' else 'review'
    request.revision+=1; request.save()
    request.digital_order=order
    for message in Notification.objects.filter(order=order,state='queued'):
        message.state='revoked'; message.save(update_fields=['state'])
    if not allow_auto_complete or not _complete_wholesale(request,order,actor=actor):
        service.notify_staff(request)
    return request


@transaction.atomic
def attach(request,order,*,method,actor=None,allow_auto_complete=True):
    if request.state=='cancelled': raise ValidationError('Заявка отменена.')
    if request.state=='completed': return request
    service.check_binding(request)
    if request.digital_order_id not in (None,order.pk): raise ValidationError('Заявка уже связана с другим заказом.')
    if not profile_compatible(request,order):
        raise ValidationError('Заказ поставщика уже назначен другому покупателю.')
    processing_actor=_processing_actor(request,actor)
    if (order.supplier_id!=request.supplier_id or order.source=='api_v2' or order.sale_id or order.processing_stopped
            or CustomerRequest.objects.filter(digital_order=order).exclude(pk=request.pk).exists()):
        raise ValidationError('Этот заказ поставщика нельзя назначить заявке.')
    request.digital_order=order; request.match_method=method; request.save(update_fields=['digital_order','match_method','updated_at'])
    AuditEvent.objects.create(order=order,actor=processing_actor,kind='customer_request_linked',detail=f'request={request.pk}; method={method}')
    return refresh(request,actor=actor,allow_auto_complete=allow_auto_complete)


def cancel_from_supplier(order, event):
    """Переносим подтверждённую отмену в связанную заявку в транзакции приёма."""
    parsed = event.parsed
    if (order.state != DigitalOrder.State.CANCELLED or order.sale_id or order.ignored_at
            or event.order_id != order.pk or event.supplier_id != order.supplier_id
            or parsed.get('unverified_forward')
            or not (event.kind == 'cancelled' or parsed.get('cancelled'))):
        return
    requests = CustomerRequest.objects.select_for_update().filter(supplier_id=order.supplier_id)
    request = requests.filter(digital_order=order).first()
    reply = parsed.get('reply_to_message_id')
    if not request and reply:
        # Отмена может быть первым ответом. Связываем только по точному ответу в том же чате.
        matches = list(requests.filter(digital_order__isnull=True, supplier_chat_id=event.chat_id,
            supplier_message_id=reply, state__in=['sent', 'send_uncertain', 'changed'])[:2])
        if len(matches) == 1:
            request = matches[0]
            request.digital_order = order
            request.match_method = 'reply'
    if not request or request.state in ('completed', 'cancelled'):
        return
    request.state = 'cancelled'
    request.order_revision = order.revision
    request.revision += 1
    request.encrypted_result = request.result_status = ''
    request.save(update_fields=['state', 'order_revision', 'revision', 'encrypted_result', 'result_status',
                                'digital_order', 'match_method', 'updated_at'])
    AuditEvent.objects.create(order=order, message=event, kind='customer_request_supplier_cancelled',
                              detail=f'request={request.pk}')
    from .request_replacement import alternatives, observe_replacement
    if alternatives(request).exists():
        if observe_replacement(request):
            return
    else:
        service.enqueue_customer_cancellation(request)
    service.notify_staff(request)


def _observe(order,event):
    if not service.config() or not order: return
    linked=CustomerRequest.objects.select_for_update().filter(digital_order=order).first()
    if linked:
        if linked.state!='completed': refresh(linked)
        return
    from .request_replacement import observe_replacement, requests_with_alternatives
    if order.source == 'telegram':
        related = list(requests_with_alternatives(order.supplier, order_id=order.pk)[:2])
        if related:
            if len(related) == 1:
                request = related[0]
                if not observe_replacement(request):
                    request = CustomerRequest.objects.select_for_update().get(pk=request.pk)
                    _, created = AuditEvent.objects.get_or_create(order=order, kind='supplier_replacement_pending',
                        detail=f'request={request.pk}')
                    if created:
                        request.revision += 1
                        request.save(update_fields=['revision', 'updated_at'])
                        service.notify_staff(request)
            return
    pending=CustomerRequest.objects.select_for_update().filter(supplier_id=order.supplier_id,
        supplier_chat_id=event.chat_id,digital_order__isnull=True,state__in=['sending','sent','send_uncertain','changed'])
    reply=event.parsed.get('reply_to_message_id')
    direct=list(pending.filter(supplier_message_id=reply)) if reply else []
    if len(direct)==1:
        attach(direct[0],order,method='reply')
        return
    now=event.occurred_at
    candidates=[]
    for request in pending:
        start=request.sent_at or request.sending_at
        if start and start-timedelta(minutes=3)<=now<=start+timedelta(days=3) and composition_matches(request,order):
            candidates.append(request)
    if len(candidates)==1:
        attach(candidates[0],order,method='composition')
    elif len(candidates)>1:
        AuditEvent.objects.create(order=order,kind='request_match_ambiguous',detail='requests='+','.join(str(row.pk) for row in candidates))
        for request in candidates: service.notify_staff(request)


def observe(order,event):
    try:
        with transaction.atomic(): _observe(order,event)
    except (ValidationError,PermissionDenied):
        # Оригинал поставщика и его финансовый учёт сохраняются независимо от новой заявки.
        AuditEvent.objects.create(order=order,kind='request_matching_review',detail='Требуется проверка связи или прав сотрудника')
