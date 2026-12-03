"""Подготовка заказа из расширения не проводит продажу и не меняет наличие."""
from decimal import Decimal, InvalidOperation
import re
from django.core.exceptions import ValidationError
from django.db import transaction
from integrations.models import AvitoListingConnection
from .models import AvitoBrowserOrder


def composition(data, *, allow_partial=False):
    items = data.get('items')
    if items is None:
        titles = data.get('titles', [])
        if not isinstance(titles, list):
            raise ValidationError('Некорректный список товаров Avito.')
        items = [{'title': title, 'quantity': 1, 'listing_id': ''} for title in titles]
    if not isinstance(items, list) or not 1 <= len(items) <= 100:
        raise ValidationError('Не удалось прочитать полный состав заказа Avito.')
    result=[]
    for item in items:
        if not isinstance(item, dict):raise ValidationError('Некорректная позиция заказа Avito.')
        title=item.get('title'); quantity=item.get('quantity', 1); listing=item.get('listing_id', '')
        if (not isinstance(title,str) or not 1<=len(title.strip())<=500
                or type(quantity) is not int or not 1<=quantity<=10000
                or not isinstance(listing,str) or listing and (
                    not re.fullmatch(r'[0-9]{1,19}',listing) or not 0<int(listing)<=9223372036854775807)):
            raise ValidationError('Некорректные название, количество или номер объявления Avito.')
        result.append({'title':title.strip(),'quantity':quantity,'listing_id':listing})
    count=data.get('expected_count')
    if count is not None and (type(count) is not int or not 1<=count<=1000000
                             or not allow_partial and sum(x['quantity'] for x in result)!=count):
        raise ValidationError('Прочитан не весь состав заказа Avito. Обновите расширение и повторно откройте форму из заказа.')
    return result


def order_id(value):
    # ID Avito длиннее безопасного JS Number — всегда только строка.
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,64}', value):
        raise ValidationError('Некорректный номер заказа Avito.')
    return value


@transaction.atomic
def prepare_order(data, actor, *, preview=False):
    key = order_id(data.get('order_id'))
    if 'отмен' in str(data.get('status', '')).lower():
        raise ValidationError('Отменённый заказ нельзя импортировать как новую продажу.')
    # Печать кода не требует чтения состава, но её превью не считается полным заказом.
    items = composition(data, allow_partial=preview)
    count = data.get('expected_count')
    titles = [item['title'] for item in items]
    carrier = str(data.get('carrier', '')).strip()
    if len(carrier) > 100:
        raise ValidationError('Слишком длинное название службы доставки.')
    raw = data.get('amount')
    try:
        amount = Decimal(str(raw)) if raw else None
        if amount is not None and (not amount.is_finite() or amount < 0 or amount > Decimal('999999999999999999.99') or amount.as_tuple().exponent < -2):
            raise ValueError
    except (InvalidOperation, ValueError):
        raise ValidationError('Некорректная сумма заказа.') from None
    order, created = AvitoBrowserOrder.objects.select_for_update().get_or_create(external_id=key, defaults={
        'titles':titles, 'items':items, 'expected_count':count,
        'carrier':carrier, 'displayed_amount':amount, 'created_by':actor})
    # Повторное открытие непроведённого заказа исправляет прежние три превью.
    # Связанную продажу и её исторические строки расширение не переписывает.
    if not created and not preview and not order.sale_id:
        expected_count = count if count is not None else order.expected_count
        if expected_count is not None and sum(item['quantity'] for item in items)!=expected_count:
            raise ValidationError('Прочитан не весь состав заказа Avito. Повторно откройте форму из обновлённого расширения.')
    if not created and not preview and not order.sale_id and (data.get('items') is not None or not order.items):
        order.items=items; order.titles=titles; order.carrier=carrier; order.displayed_amount=amount
        order.expected_count=count if count is not None else order.expected_count
        order.save(update_fields=['items','titles','carrier','displayed_amount','expected_count'])
    return order


def matched_composition(order):
    rows, unresolved = {}, []
    for item in order.items or [{'title':title,'quantity':1,'listing_id':''} for title in order.titles]:
        matches_query=AvitoListingConnection.objects.select_related('profile__cd', 'profile__tech')
        if item.get('listing_id'):
            matches_query=matches_query.filter(remote_listing__avito_item_id=int(item['listing_id']))
        else:
            matches_query=matches_query.filter(remote_listing__title__iexact=item['title'])
        matches=list(matches_query[:2])
        if len(matches) != 1:
            unresolved.append(item)
            continue
        profile = matches[0].profile
        product = profile.product
        if product.is_archived:
            unresolved.append(item)
        else:
            key=(profile.product_kind,product.pk)
            if key in rows:
                rows[key]['quantity']+=item['quantity']
                continue
            rows[key]=dict(product_type=profile.product_kind, product_id=product.pk, quantity=item['quantity'],
                             label=f'{profile.product_kind.upper()} — {product.name}',
                             prices={'retail':str(product.avito_price) if product.avito_price is not None else None})
    return list(rows.values()), unresolved


def initial_lines(order):
    return matched_composition(order)[0]


def validate_sale_composition(order, lines, *, confirmed=False):
    units=sum(item['quantity'] for item in order.items) if order.items else len(order.titles)
    if order.expected_count is not None and units!=order.expected_count:
        raise ValidationError('В CRM сохранено только превью заказа. Повторно откройте форму из обновлённого расширения Avito.')
    expected,unresolved=matched_composition(order)
    quantities={}
    for line in lines:
        try:
            key=(line['product_type'],int(line['product_id']))
            quantities[key]=quantities.get(key,0)+int(line['quantity'])
        except (KeyError,TypeError,ValueError):
            raise ValidationError('Проверьте состав продажи Avito.') from None
    if any(quantities.get((row['product_type'],row['product_id']),0)<row['quantity'] for row in expected):
        raise ValidationError('В продаже отсутствуют товары или часть количества заказа Avito. Проверьте весь состав.')
    if sum(quantities.values())<units:
        raise ValidationError(f'В заказе Avito {units} шт. В продажу перенесены не все товары.')
    if unresolved and not confirmed:
        raise ValidationError('Не сопоставлены некоторые объявления Avito. Добавьте товары вручную и подтвердите проверку состава.')
