"""Группы одинаковых условий — только представление, исходные партии неизменны."""
from decimal import Decimal
from django.core.exceptions import ValidationError


def stock_group_key(stock, kind):
    return (getattr(stock, f'{kind}_id'), stock.platform_id, stock.warehouse_id,
            stock.receivable_per_unit, stock.unit_cost)


def grouped_stocks(stocks, kind):
    groups = {}
    # В моделях нет даты партии. PK отражает порядок её появления в учёте;
    # исторически внесённые партии тем самым предшествуют новым передачам.
    for stock in sorted(stocks, key=lambda row: row.pk):
        groups.setdefault(stock_group_key(stock, kind), []).append(stock)
    return list(groups.values())


def matching_stocks(stock, kind):
    return type(stock).objects.filter(
        **{f'{kind}_id': getattr(stock, f'{kind}_id')},
        platform_id=stock.platform_id, warehouse_id=stock.warehouse_id,
        receivable_per_unit=stock.receivable_per_unit, unit_cost=stock.unit_cost,
        quantity__gt=0,
    ).order_by('pk')


def lot_snapshot(stocks, kind):
    return [{'id': row.pk, 'product': getattr(row, f'{kind}_id'),
             'platform': row.platform_id, 'warehouse': row.warehouse_id,
             'quantity': row.quantity, 'reward': f'{Decimal(str(row.receivable_per_unit)):.2f}',
             'cost': f'{Decimal(str(row.unit_cost)):.2f}'} for row in stocks]


def allocate_fifo(stocks, kind, quantity):
    """Разложить одно количество по старым партиям без изменения БД."""
    remaining = quantity
    lines = []
    for stock in sorted(stocks, key=lambda row: row.pk):
        amount = min(stock.quantity, remaining)
        if amount:
            lines.append({'product_type': kind, 'stock_id': stock.pk, 'quantity': amount})
            remaining -= amount
        if not remaining:
            return lines
    raise ValidationError('Недостаточно товара на реализации. Обновите список.')
