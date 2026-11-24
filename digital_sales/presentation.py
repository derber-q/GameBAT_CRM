"""Номера заказов и суммы для сообщений без раскрытия служебных данных покупателю."""


def balance_amount(amount):
    """Неразрывные пробелы удерживают сумму и валюту на одной строке телефона."""
    return f'{amount:+,.2f}'.replace(',', '\u00a0').replace('.', ',') + '\u00a0₽'


def order_number(order):
    numbers = [reference.number for reference in order.references.all()]
    supplier_numbers = ' + '.join('№' + number for number in numbers) or 'Без номера поставщика'
    return f'{supplier_numbers} (№{order.pk})'
