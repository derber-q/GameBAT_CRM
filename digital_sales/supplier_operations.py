"""Автоучёт явных квитанций поставщика; финансовые уведомления только сотрудникам."""
import uuid

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from core.db_retry import retry_database_lock
from telegram_bots.access import BotDenied
from telegram_bots.models import StaffBotAccess
from .models import AuditEvent, BalanceMovement, BalanceObservation, BuyerBalanceChat, Supplier, SupplierMessage
from .parser import money
from .services import move_balance, require
from .supplier_accounting import credit_total, purchase_total


def automation_actor(supplier_id):
    """Используем настроенного ответственного магазина/API, не произвольного администратора."""
    from digital_shop.models import ShopConfig
    from .models import PurchaseSyncConfig
    config = ShopConfig.objects.select_related('actor').filter(pk=1, supplier_id=supplier_id).first()
    actor = config.actor if config else None
    if actor is None:
        sync = PurchaseSyncConfig.objects.select_related('actor').filter(supplier_id=supplier_id).first()
        actor = sync.actor if sync else None
    return require(actor, 'digital_sales.telegram_digital_sales', 'digital_sales.view_digital_reconciliation',
        'digital_sales.topup_digital_balances', 'digital_sales.adjust_digital_balances')


def validate_staff_notice(row):
    from .request_service import staff_access
    if row.request_id or row.buyer_id or not row.access_id or row.chat_id <= 0:
        raise PermissionDenied('Финансовое уведомление допустимо только в личном чате сотрудника.')
    access, user = staff_access(row.access.telegram_user_id, secrets=True)
    if (access.pk != row.access_id or row.chat_id != access.telegram_user_id
            or not user.has_perm('digital_sales.view_digital_reconciliation')
            or BuyerBalanceChat.objects.filter(pk=row.chat_id).exists()):
        raise PermissionDenied('Нет доступа к финансовому уведомлению поставщика.')


def notify_staff(observation, *, event, status, movement=None):
    from .presentation import balance_amount
    from .request_service import enqueue, staff_access
    amount = observation.message.parsed.get('topup_amount')
    text = ('🏦 Изменение баланса поставщика\n'
        f'Поставщик: {observation.supplier.name}\n'
        f'Время сообщения: {timezone.localtime(observation.message.occurred_at):%d.%m.%Y %H:%M:%S}\n')
    if amount:
        value = money(amount)
        text += ('Списание: ' if value < 0 else 'Пополнение: +') + f'{value:.2f} ₽\n'
    text += f'Баланс по квитанции:\n{balance_amount(observation.balance)}\n{status}'
    if movement:
        from .ingestion import expected_balance
        text += f'\nБаланс CRM после операции:\n{balance_amount(expected_balance(observation.supplier))}\nОперация №{movement.pk}'
    for access in StaffBotAccess.objects.filter(allowed=True, revoked_at__isnull=True,
            telegram_user_id__gt=0).select_related('user'):
        try:
            current, user = staff_access(access.telegram_user_id, secrets=True)
        except (PermissionDenied, BotDenied):
            continue
        if (current.pk != access.pk or not user.has_perm('digital_sales.view_digital_reconciliation')
                or BuyerBalanceChat.objects.filter(pk=access.telegram_user_id).exists()):
            continue
        enqueue('staff_balance', f'supplier-receipt:{observation.pk}:{event}:staff:{access.pk}',
            access.telegram_user_id, access=access, payload={'text': text})


def register(observation):
    """Вызывается в той же транзакции, что и приём сообщения; сеть здесь запрещена."""
    if not observation.message.parsed.get('topup_receipt'):
        return None
    AuditEvent.objects.get_or_create(message=observation.message, kind='supplier_receipt_detected',
        defaults={'detail': f'observation={observation.pk}'})
    return process_observation(observation.pk)


@retry_database_lock
@transaction.atomic
def process_observation(observation_id):
    source = BalanceObservation.objects.get(pk=observation_id)
    Supplier.objects.select_for_update().get(pk=source.supplier_id)
    observation = BalanceObservation.objects.select_for_update().select_related('supplier', 'message').get(pk=source.pk)
    if observation.resolved_at:
        return observation.topup_movement
    try:
        with transaction.atomic():
            return _apply(observation)
    except (ValidationError, PermissionDenied) as exc:
        reason = '; '.join(exc.messages) if isinstance(exc, ValidationError) else 'Настроенный ответственный не имеет прав на автоматический учёт.'
        AuditEvent.objects.get_or_create(message=observation.message, kind='supplier_receipt_review',
            defaults={'detail': reason[:500]})
        notify_staff(observation, event='review', status='⚠️ Нужна проверка. Деньги автоматически не проведены.\n' + reason)
        return None


def _apply(observation):
    from .reconciliation import standalone
    message, supplier = observation.message, observation.supplier
    parsed = message.parsed
    if (not parsed.get('topup_receipt') or parsed.get('topup_issues') or not standalone(observation)
            or observation.uncertain or message.forwarded or parsed.get('unverified_forward')
            or message.chat_id not in supplier.chat_ids or message.sender_id not in supplier.sender_ids):
        raise ValidationError('Квитанция или её источник не подтверждены.')
    latest = SupplierMessage.objects.filter(supplier=supplier, chat_id=message.chat_id,
        message_id=message.message_id).order_by('-edit_version', '-pk').first()
    if latest.pk != message.pk:
        raise ValidationError('Есть новая редакция квитанции; прежняя не проводится.')
    amount = money(parsed.get('topup_amount'))
    if not amount:
        raise ValidationError('В квитанции нет ненулевой суммы операции.')
    actor = automation_actor(supplier.pk)
    previous = BalanceObservation.objects.filter(supplier=supplier, message__chat_id=message.chat_id,
        message__message_id=message.message_id, topup_movement__isnull=False).select_related('topup_movement').first()
    if previous:
        raise ValidationError('Квитанция уже проведена; изменение её текста требует ручной сверки.')
    if (observation.expected is None or observation.difference is None or observation.credits_snapshot is None
            or observation.purchases_snapshot is None or not supplier.movements.exists()):
        raise ValidationError('Нет подтверждённого исходного баланса для автоматического учёта.')
    accounted = purchase_total(supplier, occurred_at__lte=message.occurred_at)
    if accounted != observation.purchases_snapshot:
        raise ValidationError('Изменились предшествующие закупки. Проверьте квитанцию в сверке.')
    credited_since = credit_total(supplier) - observation.credits_snapshot
    unaccounted = observation.difference - credited_since
    if not unaccounted:
        observation.resolved_at = timezone.now()
        observation.resolution = 'Баланс уже совпадает; повторное движение по квитанции не создано.'
        observation.save(update_fields=['resolved_at', 'resolution'])
        AuditEvent.objects.create(message=message, actor=actor, kind='supplier_receipt_covered',
            detail=f'observation={observation.pk}')
        notify_staff(observation, event='covered', status='ℹ️ Баланс уже учтён. Повторного зачисления/списания нет.')
        return None
    if unaccounted != amount:
        raise ValidationError('Сумма квитанции не совпадает с неучтённым изменением баланса. Требуется проверка закупок и ручных операций.')
    key = uuid.uuid5(uuid.NAMESPACE_URL, f'resource:digital:receipt:{supplier.pk}:{message.chat_id}:{message.message_id}')
    movement = move_balance(actor=actor, supplier_id=supplier.pk, amount=amount,
        kind='topup' if amount > 0 else 'adjustment', operation_key=key,
        reason=f'Автоматический учёт квитанции поставщика, сообщение №{message.pk}')
    observation.topup_movement = movement
    observation.resolved_at = timezone.now()
    observation.resolution = f'Автоматически учтено {amount:+.2f} ₽, движение №{movement.pk}'
    observation.save(update_fields=['topup_movement', 'resolved_at', 'resolution'])
    AuditEvent.objects.create(message=message, actor=actor, kind='supplier_receipt_applied',
        detail=f'observation={observation.pk}; movement={movement.pk}; delta={amount}')
    notify_staff(observation, event=f'applied:{movement.pk}', status='✅ Учтено автоматически.', movement=movement)
    return movement


def process_pending(*, limit=5):
    """Повторяем только зарегистрированные новые квитанции, не переигрываем старую историю."""
    from .models import DigitalBot
    if not DigitalBot.objects.filter(pk=1, enabled=True).exists():
        return False
    detected = AuditEvent.objects.filter(kind='supplier_receipt_detected').values('message_id')
    ids = list(BalanceObservation.objects.filter(resolved_at__isnull=True,
        message_id__in=detected).order_by('message__occurred_at', 'pk').values_list('pk', flat=True)[:limit])
    for observation_id in ids:
        process_observation(observation_id)
    return bool(ids)
