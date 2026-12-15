"""Подготовка и сохранение вознаграждений по активным партиям реализации."""

from django.core.exceptions import ValidationError
from django.db import transaction

from consignment.services import update_consignment_reward


PERMISSION = 'consignment.change_consignment_reward'


def snapshot(product, *, lock=False):
    stocks = product.consignment_stocks.filter(quantity__gt=0).select_related('platform')
    if lock:
        stocks = stocks.select_for_update()
    platforms = {}
    for stock in stocks.order_by('platform_id', 'pk'):
        platform = platforms.setdefault(stock.platform_id, {
            'name': stock.platform.name,
            'lots': [],
        })
        platform['lots'].append([stock.pk, str(stock.receivable_per_unit)])
    return sorted(platforms.values(), key=lambda row: row['name'].casefold())


def is_playbox(platform):
    return platform['name'].strip().casefold() == 'playbox'


def describe(platforms):
    lines = []
    for index, platform in enumerate(platforms, 1):
        prices = ', '.join(dict.fromkeys(price for _, price in platform['lots']))
        lines.append(f"{index}. {platform['name']} — {prices} ₽")
    return '\n'.join(lines)


@transaction.atomic
def save(*, user, model, state, amounts, expected_wholesale=None):
    if not user.has_perm(PERMISSION):
        raise ValidationError('Нет права изменять вознаграждение на реализации.')
    product = model.objects.active().select_for_update().filter(pk=state.product_id).first()
    platforms = state.rewards['platforms']
    if product is None or snapshot(product, lock=True) != platforms:
        raise ValidationError('Состав партий или вознаграждения изменились. Откройте товар заново.')
    if expected_wholesale is not None and product.wholesale_price != expected_wholesale:
        raise ValidationError('Оптовая цена изменилась. Откройте товар заново.')
    for platform, amount in zip(platforms, amounts, strict=True):
        for stock_id, _ in platform['lots']:
            update_consignment_reward(
                actor=user, product_type=state.product_kind, stock_id=stock_id, value=amount,
            )
