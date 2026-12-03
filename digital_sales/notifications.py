"""Старый цифровой канал CRM-бота закрыт; общая очередь обслуживает прайсы."""


def enqueue_alert(event, text):
    """Совместимость прежних вызовов: цифровые события CRM-боту не отправляются."""


def eligible(access):
    """Старые подписки на цифровые события отключены, привязки сотрудников сохранены."""
    return False


def notification_allowed(row):
    # Прайсы используют ту же историческую таблицу outbox, но не карточки продаж.
    if row.event_key.startswith('price_dispatch:') and not row.order_id and not row.observation_id:
        from digital_prices.dispatch import alert_allowed
        return alert_allowed(row.access)
    return False


def enqueue_order(order, *, event='ready', extra=''):
    """Совместимость сервисов учёта: обработкой заявок занимается только Digital-бот."""
