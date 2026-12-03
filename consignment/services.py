"""Атомарные операции передачи, возврата и продажи товара с реализации."""
import logging
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from cash.services import credit_sale_payment
from catalog.audit import field_change, record_product_changes, stock_change
from catalog.models import CD, ProductChangeEvent, Tech
from partners.models import SalesPlatform
from sales.models import Sale, SaleCDItem, SaleConsignmentItem, SaleTechItem
from warehouse.models import CDWarehouseStock, TechWarehouseStock, Warehouse
from warehouse.storage_services import clear_storage_locations_if_zero
from warehouse.valuation import warehouse_owned_quantity, weighted_warehouse_cost
from .models import (
    CDConsignmentStock,
    ConsignmentMovement,
    ConsignmentMovementItem,
    TechConsignmentStock,
)

logger = logging.getLogger("gamebat.business")
CENT = Decimal("0.01")


def _configuration(product_type):
    if product_type == "cd":
        return CD, CDConsignmentStock, CDWarehouseStock, SaleCDItem, "cd"
    if product_type == "tech":
        return Tech, TechConsignmentStock, TechWarehouseStock, SaleTechItem, "tech"
    raise ValidationError("Выберите существующий товар из списка.")


def _positive_quantity(value):
    try:
        text = str(value).strip()
        if not text.isdecimal():
            raise ValueError
        quantity = int(text)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Количество должно быть целым числом.") from exc
    if quantity <= 0:
        raise ValidationError("Количество должно быть больше нуля.")
    return quantity


def _positive_receivable(value):
    try:
        amount = Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValidationError("Укажите корректную сумму к получению.") from exc
    if amount <= 0:
        raise ValidationError("Сумма к получению должна быть больше нуля.")
    return amount


def _nonnegative_receivable(value):
    try:
        amount = Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValidationError("Укажите корректное вознаграждение.") from exc
    if amount < 0:
        raise ValidationError("Вознаграждение не может быть отрицательным.")
    return amount


def _normalise_transfer_lines(raw_lines):
    grouped = {}
    for raw in raw_lines:
        product_type = str(raw.get("product_type", "")).lower()
        if product_type not in {"cd", "tech"}:
            raise ValidationError("Выберите существующий товар из списка.")
        try:
            product_id = int(raw["product_id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValidationError("Заполните все поля товарных позиций.") from exc
        quantity = _positive_quantity(raw.get("quantity"))
        receivable = _positive_receivable(raw.get("receivable_per_unit"))
        key = (product_type, product_id)
        if key in grouped and grouped[key]["receivable_per_unit"] != receivable:
            raise ValidationError("У повторяющихся строк одного товара должна совпадать сумма к получению.")
        if key not in grouped:
            grouped[key] = {
                "product_type": product_type,
                "product_id": product_id,
                "quantity": 0,
                "receivable_per_unit": receivable,
            }
        grouped[key]["quantity"] += quantity
    if not grouped:
        raise ValidationError("Добавьте хотя бы один товар.")
    return list(grouped.values())


@transaction.atomic
def transfer_many_to_consignment(*, actor, warehouse_id, platform_id, lines):
    """Передаёт несколько товаров на одну площадку единым документом."""
    prepared = _normalise_transfer_lines(lines)
    try:
        warehouse = Warehouse.objects.select_for_update().get(pk=warehouse_id)
        platform = SalesPlatform.objects.get(pk=platform_id)
    except (Warehouse.DoesNotExist, SalesPlatform.DoesNotExist, TypeError, ValueError) as exc:
        raise ValidationError("Выберите существующие склад и площадку.") from exc

    products = {}
    warehouse_stocks = {}
    consignment_stocks = {}
    for product_type in ("cd", "tech"):
        product_model, consignment_model, warehouse_stock_model, _, product_field = _configuration(product_type)
        ids = {line["product_id"] for line in prepared if line["product_type"] == product_type}
        products.update({
            (product_type, product.pk): product
            for product in product_model.objects.active().select_for_update().filter(pk__in=ids).order_by("pk")
        })
        warehouse_stocks.update({
            (product_type, getattr(stock, f"{product_field}_id")): stock
            for stock in warehouse_stock_model.objects.select_for_update().filter(
                warehouse=warehouse, **{f"{product_field}_id__in": ids}
            ).order_by(product_field)
        })
        consignment_stocks.update({
            (product_type, getattr(stock, f"{product_field}_id")): stock
            for stock in consignment_model.objects.select_for_update().filter(
                warehouse=warehouse, platform=platform, lot_key="", **{f"{product_field}_id__in": ids}
            ).order_by(product_field)
        })
    if len(products) != len(prepared):
        raise ValidationError("Выберите существующий товар из списка.")

    for line in prepared:
        key = (line["product_type"], line["product_id"])
        product = products[key]
        warehouse_stock = warehouse_stocks.get(key)
        if warehouse_stock is None or warehouse_stock.quantity < line["quantity"]:
            raise ValidationError(f"На складе «{warehouse.name}» недостаточно товара «{product.name}».")
        consignment_stock = consignment_stocks.get(key)
        if (
            consignment_stock is not None
            and consignment_stock.quantity > 0
            and consignment_stock.receivable_per_unit != line["receivable_per_unit"]
        ):
            raise ValidationError(
                f"Для товара «{product.name}» на этой площадке уже задана другая сумма к получению."
            )

    movement = ConsignmentMovement.objects.create(
        operation_type=ConsignmentMovement.OperationType.TRANSFER,
        platform=platform,
        warehouse=warehouse,
        created_by=actor,
    )
    movement_items = []
    for line in prepared:
        key = (line["product_type"], line["product_id"])
        product = products[key]
        warehouse_stock = warehouse_stocks[key]
        consignment_stock = consignment_stocks.get(key)
        _, consignment_model, _, _, product_field = _configuration(line["product_type"])
        if consignment_stock is None:
            consignment_stock = consignment_model(
                warehouse=warehouse,
                platform=platform,
                quantity=0,
                receivable_per_unit=line["receivable_per_unit"],
                unit_cost=product.cost,
                **{product_field: product},
            )
        elif consignment_stock.quantity == 0:
            consignment_stock.receivable_per_unit = line["receivable_per_unit"]
            consignment_stock.unit_cost = product.cost
        else:
            consignment_stock.unit_cost = weighted_warehouse_cost(
                old_quantity=consignment_stock.quantity,
                old_unit_cost=consignment_stock.unit_cost,
                incoming_quantity=line["quantity"],
                incoming_unit_cost=product.cost,
            )

        old_warehouse_quantity = warehouse_stock.quantity
        old_consignment_quantity = product.quantity_on_consignment
        warehouse_stock.quantity -= line["quantity"]
        product.quantity_on_consignment += line["quantity"]
        consignment_stock.quantity += line["quantity"]
        warehouse_stock.full_clean()
        product.full_clean(exclude=[
            field.name for field in product._meta.fields if field.name != "quantity_on_consignment"
        ])
        consignment_stock.full_clean()
        warehouse_stock.save(update_fields=("quantity",))
        product.save(update_fields=("quantity_on_consignment",))
        consignment_stock.save()
        movement_items.append(ConsignmentMovementItem(
            movement=movement,
            product_kind=line["product_type"],
            product_name_snapshot=product.name,
            product_sku_snapshot=product.sku,
            quantity=line["quantity"],
            receivable_per_unit=line["receivable_per_unit"],
            unit_cost_snapshot=product.cost,
            warehouse_quantity_before=old_warehouse_quantity,
            warehouse_quantity_after=warehouse_stock.quantity,
            consignment_quantity_before=old_consignment_quantity,
            consignment_quantity_after=product.quantity_on_consignment,
            **{product_field: product},
        ))
        record_product_changes(
            actor=actor,
            instance=product,
            source=ProductChangeEvent.Source.CRM,
            action_kind=ProductChangeEvent.ActionKind.CONSIGNMENT,
            action_object_id=movement.pk,
            action_label=movement.action_label,
            changes=[
                stock_change(
                    warehouse=warehouse,
                    old_quantity=old_warehouse_quantity,
                    new_quantity=warehouse_stock.quantity,
                ),
                field_change(
                    field_name="quantity_on_consignment",
                    field_label="На реализации",
                    old_value=old_consignment_quantity,
                    new_value=product.quantity_on_consignment,
                ),
            ],
        )
        clear_storage_locations_if_zero(
            stock=warehouse_stock,
            actor=actor,
            action_kind=ProductChangeEvent.ActionKind.CONSIGNMENT,
            action_object_id=movement.pk,
            action_label=movement.action_label,
        )
    ConsignmentMovementItem.objects.bulk_create(movement_items)
    logger.info(
        "Товары переданы на реализацию: user_id=%s movement_id=%s platform_id=%s positions=%s units=%s",
        actor.pk, movement.pk, platform.pk, len(prepared), sum(line["quantity"] for line in prepared),
    )
    return movement


def transfer_to_consignment(
    *, actor, warehouse_id, platform_id, product_type, product_id, quantity,
    receivable_per_unit=None, reward_per_unit=None,
):
    """Совместимый однострочный вызов; интерфейс использует массовую операцию."""
    amount = receivable_per_unit if receivable_per_unit is not None else reward_per_unit
    transfer_many_to_consignment(
        actor=actor,
        warehouse_id=warehouse_id,
        platform_id=platform_id,
        lines=[{
            "product_type": product_type,
            "product_id": product_id,
            "quantity": quantity,
            "receivable_per_unit": amount,
        }],
    )
    _, stock_model, _, _, product_field = _configuration(product_type)
    return stock_model.objects.get(
        warehouse_id=warehouse_id,
        platform_id=platform_id,
        lot_key="",
        **{f"{product_field}_id": product_id},
    )


@transaction.atomic
def update_consignment_reward(*, actor, product_type, stock_id, value):
    """Меняет сумму только у активной связки площадка + склад + товар и пишет Product audit."""
    amount = _nonnegative_receivable(value)
    product_model, stock_model, _, _, product_field = _configuration(product_type)
    try:
        stock = stock_model.objects.select_for_update().select_related(
            "platform", "warehouse", product_field
        ).get(pk=stock_id)
    except stock_model.DoesNotExist as exc:
        raise ValidationError("Позиция на реализации не найдена.") from exc
    if stock.quantity <= 0:
        raise ValidationError("Вознаграждение можно менять только у товара на реализации.")
    product = product_model.objects.active().select_for_update().get(pk=getattr(stock, f"{product_field}_id"))
    old_value = stock.receivable_per_unit
    if old_value == amount:
        return stock
    stock.receivable_per_unit = amount
    stock.full_clean()
    stock.save(update_fields=("receivable_per_unit",))
    record_product_changes(
        actor=actor,
        instance=product,
        source=ProductChangeEvent.Source.CRM,
        changes=[field_change(
            field_name=f"consignment_reward_{product_type}_{stock.pk}",
            field_label=f"Вознаграждение: {stock.platform.name} ({stock.warehouse.name})",
            old_value=f"{old_value:.2f}",
            new_value=f"{amount:.2f}",
        )],
    )
    logger.info(
        "Вознаграждение реализации изменено: user_id=%s platform_id=%s type=%s product_id=%s old=%s new=%s",
        actor.pk, stock.platform_id, product_type, product.pk, old_value, amount,
    )
    return stock


@transaction.atomic
def return_from_consignment(*, actor, warehouse_id, platform_id, product_type, product_id, quantity,
                            target_warehouse_id=None, stock_id=None):
    """Return a specific source lot to the chosen warehouse; legacy callers default to the source."""
    quantity = _positive_quantity(quantity)
    product_model, consignment_model, warehouse_stock_model, _, product_field = _configuration(product_type)
    try:
        warehouse = Warehouse.objects.select_for_update().get(
            pk=target_warehouse_id if target_warehouse_id is not None else warehouse_id)
        product = product_model.objects.active().select_for_update().get(pk=product_id)
        stock = consignment_model.objects.select_for_update().select_related("platform").get(
            warehouse_id=warehouse_id,
            platform_id=platform_id,
            **{f"{product_field}_id": product_id},
            **({"pk": stock_id} if stock_id is not None else {"lot_key": ""}),
        )
    except (Warehouse.DoesNotExist, product_model.DoesNotExist, consignment_model.DoesNotExist, TypeError, ValueError) as exc:
        raise ValidationError("На выбранной площадке такого товара с этого склада нет.") from exc
    if stock.quantity < quantity:
        raise ValidationError(f"На выбранной площадке находится только {stock.quantity} единиц товара.")

    warehouse_stock = warehouse_stock_model.objects.select_for_update().filter(
        warehouse=warehouse, **{product_field: product}
    ).first()
    if warehouse_stock is None:
        warehouse_stock = warehouse_stock_model(warehouse=warehouse, **{product_field: product})
    old_warehouse_quantity = warehouse_stock.quantity
    old_total_warehouse_quantity = warehouse_owned_quantity(product_type, product.pk)
    old_consignment_quantity = product.quantity_on_consignment
    old_row_quantity = stock.quantity
    old_cost = product.cost
    product.cost = weighted_warehouse_cost(
        old_quantity=old_total_warehouse_quantity,
        old_unit_cost=old_cost,
        incoming_quantity=quantity,
        incoming_unit_cost=stock.unit_cost,
    )
    stock.quantity -= quantity
    product.quantity_on_consignment -= quantity
    warehouse_stock.quantity += quantity
    warehouse_stock.full_clean()
    product.full_clean(exclude=[
        field.name for field in product._meta.fields
        if field.name not in {"quantity_on_consignment", "cost"}
    ])
    stock.full_clean()
    stock.save(update_fields=("quantity",))
    warehouse_stock.save()
    product.save(update_fields=("quantity_on_consignment", "cost"))
    movement = ConsignmentMovement.objects.create(
        operation_type=ConsignmentMovement.OperationType.RETURN,
        platform=stock.platform,
        warehouse=warehouse,
        created_by=actor,
    )
    ConsignmentMovementItem.objects.create(
        movement=movement,
        product_kind=product_type,
        product_name_snapshot=product.name,
        product_sku_snapshot=product.sku,
        quantity=quantity,
        receivable_per_unit=stock.receivable_per_unit,
        unit_cost_snapshot=stock.unit_cost,
        warehouse_quantity_before=old_warehouse_quantity,
        warehouse_quantity_after=warehouse_stock.quantity,
        consignment_quantity_before=old_consignment_quantity,
        consignment_quantity_after=product.quantity_on_consignment,
        **{product_field: product},
    )
    record_product_changes(
        actor=actor,
        instance=product,
        source=ProductChangeEvent.Source.CRM,
        action_kind=ProductChangeEvent.ActionKind.CONSIGNMENT,
        action_object_id=movement.pk,
        action_label=movement.action_label,
        changes=[
            field_change(
                field_name=f"consignment_stock_{product_type}_{stock.pk}",
                field_label=f"На реализации: {stock.platform.name} (склад-источник #{stock.warehouse_id})",
                old_value=old_row_quantity, new_value=stock.quantity,
            ),
            stock_change(
                warehouse=warehouse,
                old_quantity=old_warehouse_quantity,
                new_quantity=warehouse_stock.quantity,
            ),
            field_change(
                field_name="quantity_on_consignment",
                field_label="На реализации",
                old_value=old_consignment_quantity,
                new_value=product.quantity_on_consignment,
            ),
        ] + ([field_change(
            field_name="cost",
            field_label="Средняя себестоимость на физических складах",
            old_value=f"{old_cost:.2f}",
            new_value=f"{product.cost:.2f}",
        )] if old_cost != product.cost else []),
    )
    logger.info(
        "Товар возвращён с реализации: user_id=%s movement_id=%s type=%s product_id=%s quantity=%s",
        actor.pk, movement.pk, product_type, product_id, quantity,
    )
    return stock


def consignment_sale_platform(*, sale_type, partner):
    """Для добавления партий в обычную продажу нужен опт и действующая связь Partner → площадка."""
    if sale_type != Sale.SaleType.WHOLESALE:
        raise ValidationError('Товары с реализации можно добавлять только в оптовую продажу.')
    from partners.models import Partner
    linked = Partner.objects.select_for_update().filter(pk=getattr(partner, 'pk', None), is_archived=False).first()
    if linked is None or linked.platform_id is None:
        raise ValidationError('Выберите партнёра из базы с привязанной площадкой реализации.')
    return linked.platform_id


def consume_consignment_sale_lines(*, actor, sale, lines):
    """Списывает точные stock_id и создаёт снимки площадки/цены/стоимости. Вызывается внутри транзакции продажи; агрегат реализации меняется вместе с партией."""
    # Старое штатное проведение реализации использует отдельную фиксированную
    # площадку. В ручных продажах разрешена только площадка выбранного партнёра.
    platform_id = sale.consignment_platform_id if sale.sale_type == Sale.SaleType.CONSIGNMENT else consignment_sale_platform(
        sale_type=sale.sale_type, partner=sale.partner)
    if platform_id is None:
        raise ValidationError('Для списания реализации не выбрана площадка.')
    grouped = {}
    for raw in lines:
        product_type = str(raw.get("product_kind") or raw.get("product_type") or "").lower()
        try:
            stock_id = int(raw.get("stock_id"))
        except (TypeError, ValueError) as exc:
            raise ValidationError("Выберите товар на реализации.") from exc
        quantity = _positive_quantity(raw.get("quantity"))
        key = (product_type, stock_id)
        grouped[key] = grouped.get(key, 0) + quantity
    created = []
    for (product_type, stock_id), quantity in sorted(grouped.items()):
        product_model, stock_model, _, _, product_field = _configuration(product_type)
        try:
            stock = stock_model.objects.select_for_update().select_related(
                "warehouse", "platform", product_field,
            ).get(pk=stock_id)
        except stock_model.DoesNotExist as exc:
            raise ValidationError("Остаток товара на реализации не найден.") from exc
        if stock.platform_id != platform_id:
            raise ValidationError('Можно добавить только товары с площадки выбранного партнёра.')
        try:
            product = product_model.objects.active().select_for_update().get(
                pk=getattr(stock, f"{product_field}_id"),
            )
        except product_model.DoesNotExist as exc:
            raise ValidationError("Товар партии реализации больше не доступен.") from exc
        if stock.quantity < quantity:
            raise ValidationError(f"На реализации осталось только {stock.quantity} единиц товара «{product.name}».")
        unit_price = stock.receivable_per_unit.quantize(CENT, rounding=ROUND_HALF_UP)
        if unit_price <= 0:
            raise ValidationError(f"Для товара «{product.name}» не задана сумма к получению.")
        total = (unit_price * quantity).quantize(CENT, rounding=ROUND_HALF_UP)
        old_stock_quantity = stock.quantity
        old_consignment_quantity = product.quantity_on_consignment
        stock.quantity -= quantity
        product.quantity_on_consignment -= quantity
        stock.full_clean()
        product.full_clean(exclude=[
            field.name for field in product._meta.fields if field.name != "quantity_on_consignment"
        ])
        stock.save(update_fields=("quantity",))
        product.save(update_fields=("quantity_on_consignment",))
        created.append(SaleConsignmentItem.objects.create(
            sale=sale, product_kind=product_type, platform=stock.platform,
            source_stock_id=stock.pk, quantity=quantity, unit_price=unit_price,
            line_total=total, unit_cost_snapshot=stock.unit_cost,
            product_name_snapshot=product.name, article_snapshot=product.sku,
            platform_name_snapshot=stock.platform.name, **{product_field: product},
        ))
        record_product_changes(
            actor=actor, instance=product, source=ProductChangeEvent.Source.CRM,
            action_kind=ProductChangeEvent.ActionKind.SALE, action_object_id=sale.pk,
            action_label=f"Продажа {sale.visible_id}",
            changes=[
                field_change(
                    field_name=f"consignment_stock_{product_type}_{stock.pk}",
                    field_label=f"На реализации: {stock.platform.name} ({stock.warehouse.name})",
                    old_value=old_stock_quantity, new_value=stock.quantity,
                ),
                field_change(
                    field_name="quantity_on_consignment", field_label="Всего на реализации",
                    old_value=old_consignment_quantity, new_value=product.quantity_on_consignment,
                ),
            ],
        )
    return created


def quote_consignment_sale_lines(lines, *, sale_type, partner):
    """Блокирует партии и возвращает сумму; consume повторно проверяет те же строки."""
    platform_id = consignment_sale_platform(sale_type=sale_type, partner=partner)
    total = Decimal("0.00")
    grouped = {}
    for raw in lines:
        product_type = str(raw.get("product_kind") or raw.get("product_type") or "").lower()
        try:
            stock_id = int(raw.get("stock_id"))
        except (TypeError, ValueError) as exc:
            raise ValidationError("Выберите товар на реализации.") from exc
        grouped[(product_type, stock_id)] = grouped.get((product_type, stock_id), 0) + _positive_quantity(raw.get("quantity"))
    for (product_type, stock_id), quantity in sorted(grouped.items()):
        _, stock_model, _, _, product_field = _configuration(product_type)
        try:
            stock = stock_model.objects.select_for_update().select_related(product_field).get(pk=stock_id)
        except stock_model.DoesNotExist as exc:
            raise ValidationError("Остаток товара на реализации не найден.") from exc
        if stock.platform_id != platform_id:
            raise ValidationError('Можно добавить только товары с площадки выбранного партнёра.')
        if stock.quantity < quantity:
            raise ValidationError(f"На реализации осталось только {stock.quantity} единиц товара.")
        if stock.receivable_per_unit <= 0:
            raise ValidationError("Для товара не задана сумма к получению при продаже.")
        total += stock.receivable_per_unit * quantity
    return total.quantize(CENT, rounding=ROUND_HALF_UP)


def restore_consignment_sale_lines(*, actor, sale, delete=False):
    """Восстанавливает исходные партии строк данной продажи, а не произвольную партию того же товара. delete используется штатным редактированием после восстановления."""
    items = list(sale.consignment_items.select_for_update().order_by("product_kind", "source_stock_id"))
    for item in items:
        product_type = item.product_kind
        product_model, stock_model, _, _, product_field = _configuration(product_type)
        product = product_model.objects.select_for_update().get(pk=item.cd_id or item.tech_id)
        try:
            stock = stock_model.objects.select_for_update().select_related("platform", "warehouse").get(
                pk=item.source_stock_id,
            )
        except stock_model.DoesNotExist as exc:
            raise ValidationError("Исходная партия реализации больше не существует.") from exc
        if getattr(stock, f"{product_field}_id") != product.pk or stock.platform_id != item.platform_id:
            raise ValidationError("Исходная партия реализации не соответствует снимку продажи.")
        old_stock_quantity = stock.quantity
        old_total = product.quantity_on_consignment
        stock.quantity += item.quantity
        product.quantity_on_consignment += item.quantity
        stock.save(update_fields=("quantity",))
        product.save(update_fields=("quantity_on_consignment",))
        record_product_changes(
            actor=actor, instance=product, source=ProductChangeEvent.Source.CRM,
            action_kind=ProductChangeEvent.ActionKind.SALE, action_object_id=sale.pk,
            action_label=f"Отмена/изменение {sale.visible_id}",
            changes=[
                field_change(
                    field_name=f"consignment_stock_{product_type}_{stock.pk}",
                    field_label=f"На реализации: {stock.platform.name}",
                    old_value=old_stock_quantity, new_value=stock.quantity,
                ),
                field_change(
                    field_name="quantity_on_consignment", field_label="Всего на реализации",
                    old_value=old_total, new_value=product.quantity_on_consignment,
                ),
            ],
        )
    if delete:
        SaleConsignmentItem.objects.filter(sale=sale).delete()
    return items


@transaction.atomic
def record_consignment_sale(*, actor, product_type, stock_id, quantity, payment_method, stock_lines=None):
    """Одна продажа, отдельный исторический снимок каждой списанной партии."""
    allowed_payment_methods = {Sale.PaymentMethod.CASH, Sale.PaymentMethod.BANK_ACCOUNT}
    if payment_method not in allowed_payment_methods:
        raise ValidationError("Выберите наличные или банковский перевод.")
    _, stock_model, _, sale_item_model, product_field = _configuration(product_type)
    try:
        stock = stock_model.objects.select_related("warehouse", "platform").get(pk=stock_id)
    except stock_model.DoesNotExist as exc:
        raise ValidationError("Остаток товара на реализации не найден.") from exc
    quantity = _positive_quantity(quantity)
    if stock_lines is None:
        stock_lines = [{"product_type": product_type, "stock_id": stock_id, "quantity": quantity}]
    else:
        from .grouping import stock_group_key
        rows = list(stock_model.objects.select_for_update().filter(pk__in=[line['stock_id'] for line in stock_lines]))
        if (len(rows) != len(stock_lines) or not rows
                or any(stock_group_key(row, product_type) != stock_group_key(stock, product_type) for row in rows)
                or any(line['product_type'] != product_type for line in stock_lines)
                or sum(_positive_quantity(line['quantity']) for line in stock_lines) != quantity):
            raise ValidationError('Партии продажи не соответствуют объединённой строке.')
    now = timezone.now()
    from partners.models import Partner
    partner = Partner.objects.filter(platform=stock.platform).first()
    sale = Sale.objects.create(
        warehouse=stock.warehouse, consignment_platform=stock.platform,
        partner=partner, partner_name_snapshot=partner.name if partner else '',
        price_type=Sale.PriceType.CONSIGNMENT, sale_type=Sale.SaleType.CONSIGNMENT,
        payment_method=payment_method, order_status=Sale.OrderStatus.DELIVERED,
        payment_status=Sale.PaymentStatus.PAID, completed_at=now, paid_at=now, paid_by=actor, total_amount=0,
        cash_received_amount=0,
        extra_cash_amount=Decimal("0.00"), created_by=actor,
    )
    sale.visible_id = f"SALE-{sale.pk:06d}"
    sale.save(update_fields=("visible_id",))
    items = consume_consignment_sale_lines(
        actor=actor, sale=sale,
        lines=stock_lines,
    )
    for snapshot in items:
        sale_item_model.objects.create(
            sale=sale, quantity=snapshot.quantity, unit_price=snapshot.unit_price,
            unit_discount=0, line_total=snapshot.line_total,
            product_name_snapshot=snapshot.product_name_snapshot,
            article_snapshot=snapshot.article_snapshot,
            unit_cost_snapshot=snapshot.unit_cost_snapshot,
            **{product_field: snapshot.product},
        )
    sale.total_amount = sum((item.line_total for item in items), Decimal('0.00'))
    sale.cash_received_amount = sale.total_amount
    sale.save(update_fields=("total_amount", "cash_received_amount"))
    if payment_method == Sale.PaymentMethod.CASH:
        credit_sale_payment(sale=sale, actor=actor)
    return sale
