"""Подписанные снимки партий и защита штатных операций от повторной отправки."""
from uuid import uuid4
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from .models import CDConsignmentStock, TechConsignmentStock, ConsignmentActionReceipt
from .services import return_from_consignment, record_consignment_sale, update_consignment_reward, _positive_quantity
from .grouping import matching_stocks, lot_snapshot, allocate_fifo

SALT = 'consignment.row.action.v1'


def stock_queryset(kind):
    if kind == 'cd':
        return CDConsignmentStock.objects.select_related('cd__platform', 'warehouse', 'platform')
    if kind == 'tech':
        return TechConsignmentStock.objects.select_related('tech__product_type', 'warehouse', 'platform')
    raise ValidationError('Неизвестный тип товара.')


def action_token(stock, kind, user, *, stocks=None):
    snapshot = {
        'key': str(uuid4()), 'user': user.pk, 'kind': kind, 'stock': stock.pk,
        'quantity': stock.quantity, 'reward': str(stock.receivable_per_unit),
        'cost': str(stock.unit_cost),
    }
    if stocks is not None:
        snapshot['lots'] = lot_snapshot(stocks, kind)
    return signing.dumps(snapshot, salt=SALT)


def _claim_stocks(*, actor, kind, stock_id, token, action):
    """Квитанция и проверка всего снимка выполняются в транзакции вызывающего сервиса."""
    try:
        snapshot = signing.loads(token, salt=SALT, max_age=86400)
    except signing.BadSignature as exc:
        raise ValidationError('Данные строки устарели. Обновите список и повторите действие.') from exc
    if (snapshot['user'], snapshot['kind'], snapshot['stock']) != (actor.pk, kind, stock_id):
        raise ValidationError('Подтверждение относится к другой строке или пользователю.')
    # Первая запись сериализует изменения в SQLite; повтор ключа откатывает всё.
    ConsignmentActionReceipt.objects.create(
        key=snapshot['key'], created_by=actor, product_kind=kind, stock_id=stock_id, action=action,
    )
    stock = stock_queryset(kind).select_for_update().filter(pk=stock_id).first()
    if stock is None or (stock.cd if kind == 'cd' else stock.tech).is_archived:
        raise ValidationError('Позиция на реализации не найдена или находится в архиве.')
    if 'lots' in snapshot:
        stocks = list(matching_stocks(stock, kind).select_for_update())
        if lot_snapshot(stocks, kind) != snapshot['lots']:
            raise ValidationError('Состав партий, количество или цена изменились. Проверьте обновлённую строку.')
        return stocks
    if (stock.quantity != snapshot['quantity'] or str(stock.receivable_per_unit) != snapshot['reward']
            or str(stock.unit_cost) != snapshot.get('cost')):
        raise ValidationError('Количество или вознаграждение уже изменились. Проверьте обновлённую строку и подтвердите заново.')
    return [stock]


@transaction.atomic
def update_group_reward(*, actor, kind, stock_id, token, value):
    stocks = _claim_stocks(actor=actor, kind=kind, stock_id=stock_id, token=token, action='reward')
    for stock in stocks:
        update_consignment_reward(actor=actor, product_type=kind, stock_id=stock.pk, value=value)


@transaction.atomic
def perform_row_action(*, actor, kind, stock_id, token, action, quantity,
                       warehouse_id=None, payment_method=None):
    if action not in ('return', 'sold'):
        raise ValidationError('Неизвестная операция.')
    stocks = _claim_stocks(actor=actor, kind=kind, stock_id=stock_id, token=token, action=action)
    quantity = _positive_quantity(quantity)
    lines = allocate_fifo(stocks, kind, quantity)
    stock = stocks[0]
    product = stock.cd if kind == 'cd' else stock.tech
    if action == 'return':
        if not warehouse_id:
            raise ValidationError('Выберите склад возврата.')
        for line in lines:
            return_from_consignment(
                actor=actor, warehouse_id=stock.warehouse_id, target_warehouse_id=warehouse_id,
                platform_id=stock.platform_id, product_type=kind, product_id=product.pk,
                stock_id=line['stock_id'], quantity=line['quantity'],
            )
        return stock
    return record_consignment_sale(
        actor=actor, product_type=kind, stock_id=stock.pk, quantity=quantity, payment_method=payment_method,
        stock_lines=lines,
    )
