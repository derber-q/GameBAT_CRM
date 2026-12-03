"""Индивидуальные условия складской закупки без изменения опубликованного прайса."""
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import DecimalValidator

from partners.models import Supplier
from price.models import ProcurementPriceList, ProcurementPriceListItem, ProcurementSupplierOffer
from price.procurement_suppliers import manual_price, prepare_supplier_choices, pricing_snapshot, supplier_base_price
from catalog.supplier_exclusions import exclusion_keys


def prepare_stock_supplier_choices(items, price_list):
    items = prepare_supplier_choices(items, price_list)
    suppliers = list(Supplier.objects.all())
    excluded = exclusion_keys((item.product_kind, item.product_id) for item in items)
    for item in items:
        offers = {choice['supplier'].pk: choice for choice in item.supplier_choices}
        item.stock_supplier_choices = [{
            **offers.get(supplier.pk, {}), 'supplier': supplier,
            'has_price': supplier.pk in offers,
            'excluded': (item.product_kind, item.product_id, supplier.pk) in excluded,
            'selected': supplier.pk == item.selected_supplier_id,
        } for supplier in suppliers]
    return items


def resolve_stock_choice(item, price_list, line):
    """Одинаковый расчёт формы, предпросмотра и окончательного сохранения."""
    baseline = line.get('stock_pricing_initial')
    if baseline is not None and baseline != pricing_snapshot(item):
        raise ValidationError('Расчёт прайса уже изменён. Вернитесь к форме и проверьте цены.')
    supplier_id = str(line.get('stock_supplier_id', item.selected_supplier_id))
    choice = next((choice for choice in item.stock_supplier_choices
                   if str(choice['supplier'].pk) == supplier_id), None)
    if choice is None:
        raise ValidationError('Выберите существующего поставщика.')
    if choice['excluded']:
        raise ValidationError('Поставщик исключён из подбора этого товара. Выберите другого поставщика.')
    raw_price = line.get('stock_manual_price_aed')
    manual = raw_price is not None
    if manual:
        amount = manual_price(raw_price)
    elif choice['has_price']:
        amount = choice['price_aed']
    else:
        raise ValidationError('У поставщика нет цены в этой версии. Включите «Указать свою цену» и введите цену AED.')
    unchanged = choice['supplier'].pk == item.selected_supplier_id and amount == item.supplier_price_aed
    base = item.base_price_rub if unchanged and not manual else supplier_base_price(item, price_list, amount)
    cost = base + item.delivery_rub
    DecimalValidator(max_digits=20, decimal_places=2)(cost)
    return {'supplier': choice['supplier'], 'price_aed': amount, 'base_price_rub': base,
            'stock_unit_cost': cost, 'custom': manual or not unchanged}


def stock_order_sources(*, actor, price_list, sources, lines):
    """Новая партия получает свой снимок, иначе две цены столкнутся в строке рейса.

    Заказ остаётся связан с исходной версией. Техническая версия хранит только
    изменённые строки, как существующий механизм дополнительных товаров рейса.
    Вызывается внутри транзакции создания заказа, до любых распределений.
    """
    if not actor.has_perms(('orders.create_order', 'price.view_supplier_prices')):
        raise PermissionDenied('Недостаточно прав для выбора условий складской закупки.')
    prepare_stock_supplier_choices(sources.values(), price_list)
    choices = {int(line['price_list_item_id']): resolve_stock_choice(
        sources[int(line['price_list_item_id'])], price_list, line)
        for line in lines if int(line['price_list_item_id']) in sources}
    changed = {pk: choice for pk, choice in choices.items() if choice['custom']}
    if not changed:
        return sources
    fields = {field.attname: getattr(price_list, field.attname)
              for field in price_list._meta.concrete_fields
              if field.name not in ('id', 'public_token', 'created_at', 'created_by', 'is_trip_addition')}
    isolated = ProcurementPriceList.objects.create(**fields, created_by=actor, is_trip_addition=True)
    result = dict(sources)
    for pk, choice in changed.items():
        source = sources[pk]
        fields = {field.attname: getattr(source, field.attname) for field in source._meta.concrete_fields
                  if field.name not in ('id', 'price_list', 'selected_supplier')}
        fields.update(supplier_price_aed=choice['price_aed'], base_price_rub=choice['base_price_rub'],
                      prepayment_price_rub=choice['stock_unit_cost'], postpayment_price_rub=choice['stock_unit_cost'],
                      markup_rub=Decimal('0'), original_markup_rub=Decimal('0'), postpayment_surcharge_rub=Decimal('0'),
                      prepayment_rounding_extra_rub=Decimal('0'), postpayment_rounding_extra_rub=Decimal('0'))
        copied = ProcurementPriceListItem(price_list=isolated, selected_supplier=choice['supplier'], **fields)
        copied.full_clean(); copied.save()
        # Эффективные цены этой версии сохраняются для последующих переносов.
        prices = {offer['supplier'].pk: offer['price_aed'] for offer in source.supplier_choices}
        prices[choice['supplier'].pk] = choice['price_aed']
        ProcurementSupplierOffer.objects.bulk_create([ProcurementSupplierOffer(
            price_list_item=copied, supplier_id=supplier_id, price_aed=amount)
            for supplier_id, amount in prices.items()])
        result[pk] = copied
    return result
