"""Ручной подбор закупки на склад из сохранённой версии импортного прайса."""
import json
import re
from django import forms
from django.db.models import Q, Sum

from catalog.nomenclature_grouping import nomenclature_product_groups
from catalog.supplier_exclusions import exclusion_keys
from price.models import ProcurementPriceList
from warehouse.models import CDWarehouseStock, TechWarehouseStock
from .arrival_models import TripArrival, TripCostRow
from .models import CustomerProcurementOrder, CustomerProcurementOrderItem, SupplierOrderBatch
from .stock_pricing import prepare_stock_supplier_choices, resolve_stock_choice


def stock_order_post_data(post):
    """Большой каталог передаётся одним JSON-полем, а не тысячами POST-полей."""
    if 'stock_rows' not in post:
        return post
    try:
        packed = json.loads(post['stock_rows'])
    except (ValueError, TypeError) as exc:
        raise forms.ValidationError('Не удалось прочитать выбранные товары. Повторите отправку формы.') from exc
    if not isinstance(packed, dict) or len(packed) > 30000 or any(
        not re.fullmatch(r'(?:quantity|stock_supplier|stock_manual|stock_price|stock_initial)_[0-9]{1,20}', key)
        or not isinstance(value, str) or len(value) > 128 for key, value in packed.items()
    ):
        raise forms.ValidationError('Некорректные данные выбранных товаров.')
    result = post.copy()
    # При компактной отправке источником строк является только проверенный JSON.
    for key in list(result):
        if key.startswith(('quantity_', 'stock_supplier_', 'stock_manual_', 'stock_price_', 'stock_initial_')):
            del result[key]
    result.update(packed)
    return result


class StockSupplierSelect(forms.Select):
    """Расчётные данные каждой опции передаются без округления через float."""
    def __init__(self, item, **kwargs):
        self.item = item
        super().__init__(**kwargs)

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        choice = next(choice for choice in self.item.stock_supplier_choices if str(choice['supplier'].pk) == str(value))
        option['attrs'].update({
            'data-price-aed': format(choice['price_aed'], 'f') if choice['has_price'] else '',
            'data-unit-kopecks': str(int((choice['base_price_rub'] + self.item.delivery_rub) * 100)) if choice['has_price'] else '',
        })
        if choice['excluded']:
            option['attrs']['disabled'] = True
        return option


class StockOrderPriceListForm(forms.Form):
    price_list = forms.ModelChoiceField(
        label="Версия импортного прайса", queryset=ProcurementPriceList.objects.filter(is_trip_addition=False),
        empty_label=None,
    )


class StockOrderCreateForm(forms.Form):
    recipient = forms.CharField(label="Название закупки", max_length=255, required=False,
                               help_text="Если оставить пустым, заказ будет называться «На склад».")
    comment = forms.CharField(label="Комментарий", required=False, widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, items, price_list=None, target_trip=None, show_supplier_details=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.items = items
        self.price_list = price_list or (items[0].price_list if items else None)
        if target_trip is not None:
            self.fields['trip_revision'] = forms.IntegerField(
                min_value=0, initial=target_trip.revision, widget=forms.HiddenInput)
        for item in items:
            self.fields[f"quantity_{item.pk}"] = forms.IntegerField(
                label=f"Количество: {item.product_name_snapshot}", min_value=0, max_value=2147483647,
                required=False, initial=0, widget=forms.NumberInput(attrs={
                    "class": "compact-input", "step": "1", "inputmode": "numeric",
                    "aria-label": f"Количество: {item.product_name_snapshot}",
                    "data-stock-order-quantity": "", "data-unit-kopecks": int(item.stock_unit_cost * 100),
                }),
            )
            self.fields[f'stock_supplier_{item.pk}'] = forms.ChoiceField(
                required=False, initial=str(item.selected_supplier_id),
                choices=[(str(choice['supplier'].pk),
                    f"{choice['supplier'].name if show_supplier_details else choice['supplier'].safe_label} · "
                    + (f"{choice['price_label']} AED" if choice['has_price'] else 'нет цены')
                    + (' · исключён' if choice['excluded'] else '')) for choice in item.stock_supplier_choices],
                widget=StockSupplierSelect(item, attrs={'class': 'procurement-supplier-select',
                    'data-stock-supplier': '', 'aria-label': f'Поставщик: {item.product_name_snapshot}'}))
            self.fields[f'stock_manual_{item.pk}'] = forms.BooleanField(required=False,
                widget=forms.CheckboxInput(attrs={'data-stock-manual-toggle': ''}))
            self.fields[f'stock_price_{item.pk}'] = forms.CharField(required=False, max_length=32,
                widget=forms.TextInput(attrs={'class': 'compact-input', 'inputmode': 'decimal',
                    'data-stock-manual-price': '', 'aria-label': f'Моя цена AED: {item.product_name_snapshot}'}))
            self.fields[f'stock_initial_{item.pk}'] = forms.CharField(required=False, initial=item.pricing_initial,
                widget=forms.HiddenInput)

    def clean(self):
        data = super().clean()
        # Поля чужой версии или уже архивированного товара не должны теряться молча.
        for name in self.data:
            if name.startswith("quantity_") and name not in self.fields and self.data.get(name) not in ("", "0"):
                raise forms.ValidationError("Одна из выбранных позиций недоступна в этом прайсе. Обновите состав.")
        self.priced_lines = []
        for item in self.items:
            quantity = data.get(f'quantity_{item.pk}')
            if not quantity:
                continue
            line = {'price_list_item_id': item.pk, 'prepayment_quantity': quantity, 'postpayment_quantity': 0,
                'stock_supplier_id': data.get(f'stock_supplier_{item.pk}') or str(item.selected_supplier_id),
                'stock_pricing_initial': data.get(f'stock_initial_{item.pk}') or item.pricing_initial}
            if data.get(f'stock_manual_{item.pk}'):
                line['stock_manual_price_aed'] = data.get(f'stock_price_{item.pk}', '')
            try:
                choice = resolve_stock_choice(item, self.price_list, line)
            except forms.ValidationError as exc:
                self.add_error(f'stock_supplier_{item.pk}', exc)
            else:
                if 'stock_manual_price_aed' in line:
                    line['stock_manual_price_aed'] = format(choice['price_aed'], 'f')
                self.priced_lines.append(line)
        if not self.errors and not any(data.get(f"quantity_{item.pk}") for item in self.items):
            raise forms.ValidationError("Укажите количество хотя бы одного товара.")
        return data

    def order_lines(self):
        return self.priced_lines


def stock_order_items(price_list):
    items = list(price_list.items.select_related(
        "selected_supplier", "cd__platform", "cd__game_series", "tech__brand", "tech__product_type",
    ).prefetch_related('supplier_offers__supplier', 'supplier_price_overrides').filter(
        Q(cd__is_archived=False) | Q(tech__is_archived=False)))
    excluded = exclusion_keys((item.product_kind, item.product_id) for item in items)
    allowed = [item for item in items if (item.product_kind, item.product_id, item.selected_supplier_id) not in excluded]
    price_list.excluded_item_count = len(items) - len(allowed)
    return prepare_stock_supplier_choices(allowed, price_list)


def previous_trip_stock_quantities(target_trip=None):
    """До прибытия — текущий план на склад; после — состав действующего прибытия."""
    trips = SupplierOrderBatch.objects.trips()
    if target_trip is not None:
        trips = trips.filter(Q(created_at__lt=target_trip.created_at) |
            Q(created_at=target_trip.created_at, pk__lt=target_trip.pk))
    trip = trips.first()
    if trip is None:
        return None, {}
    arrival = TripArrival.current.filter(trip=trip, arrived_at__isnull=False).first()
    if arrival is not None:
        # Исходный заказ намеренно сохраняет план. Недопоставка и уменьшения
        # связанных приходов учитываются в actual_quantity, включая честный ноль.
        rows = TripCostRow.objects.filter(
            arrival=arrival, order__purpose=CustomerProcurementOrder.Purpose.STOCK,
        ).values('product_kind', 'cd_id', 'tech_id').annotate(total=Sum('actual_quantity'))
    else:
        rows = CustomerProcurementOrderItem.objects.filter(
            order__trip=trip, order__purpose=CustomerProcurementOrder.Purpose.STOCK,
        ).values('product_kind', 'cd_id', 'tech_id').annotate(
            total=Sum('prepayment_quantity') + Sum('postpayment_quantity'),
        )
    return trip, {(row['product_kind'], row[f"{row['product_kind']}_id"]): row['total'] for row in rows}


def stock_order_groups(items, form, *, previous_trip_quantities=None):
    previous_trip_quantities = previous_trip_quantities or {}
    totals = {}
    for kind, model in (("cd", CDWarehouseStock), ("tech", TechWarehouseStock)):
        ids = [item.product_id for item in items if item.product_kind == kind]
        for row in model.objects.filter(**{f"{kind}_id__in": ids}).values(f"{kind}_id").annotate(total=Sum("quantity")):
            totals[(kind, row[f"{kind}_id"])] = row["total"]
    groups = nomenclature_product_groups(
        [item for item in items if item.product_kind == "tech"],
        [item for item in items if item.product_kind == "cd"], product_of=lambda item: item.product,
    )
    return [{"name": name, "rows": [{
        "item": item, "stock": totals.get((item.product_kind, item.product_id), 0),
        "previous_trip_quantity": previous_trip_quantities.get((item.product_kind, item.product_id), 0),
        "current_cost": item.product.cost, "quantity": form[f"quantity_{item.pk}"],
        'supplier': form[f'stock_supplier_{item.pk}'], 'manual_toggle': form[f'stock_manual_{item.pk}'],
        'manual_price': form[f'stock_price_{item.pk}'], 'pricing_initial': form[f'stock_initial_{item.pk}'],
        'delivery_kopecks': int(item.delivery_rub * 100),
    } for item in group]} for _kind, name, group in groups]
