"""Подписи административной сверки; не используются в сообщениях покупателям."""

STATUS_LABELS = {
    'processing': 'Обрабатывается', 'accepted': 'Принят', 'partial': 'Выполнен частично',
    'completed': 'Выполнен', 'finished': 'Обработка закончена', 'failed': 'Не выполнен',
    'queued': 'В очереди', 'active': 'Активен', 'cancelled': 'Отменён', 'unknown': 'Неизвестный статус',
}

CONFLICT_LABELS = {
    'identity_not_verified': 'Соответствие номеров ещё не подтверждено',
    'telegram_identity_not_verified': 'Номер Telegram нельзя автоматически связать с API',
    'incomplete_group_identity': 'Получены не все позиции группы',
    'unidentified_legacy_expense': 'Есть старый расход без достоверного номера закупки',
    'cost_mismatch': 'Себестоимость API отличается от сохранённого учёта',
    'telegram_cost_mismatch': 'Сумма Telegram отличается от API',
    'status_mismatch': 'API ещё не подтверждает готовность',
    'telegram_status_mismatch': 'Статусы Telegram и API расходятся',
    'partial_unconfirmed': 'Частичное выполнение требует проверки',
    'refund_unconfirmed': 'Отмена не подтверждает возврат денег',
    'unknown_order_status': 'API передал неизвестный статус заказа',
    'unknown_item_status': 'API передал неизвестный статус позиции',
    'amount_mismatch': 'Сумма API не равна стоимости его позиций',
    'missing_items': 'В API отсутствует часть состава',
    'missing_previous_purchases': 'Ранее полученные позиции исчезли из ответа API',
    'telegram_group_mismatch': 'Состав группы Telegram расходится с API',
    'telegram_cancellation': 'Получено сообщение Telegram об отмене',
    'telegram_unverified_source': 'Автор пересланного сообщения не подтверждён',
    'client_identity_changed': 'Изменился идентификатор клиента внешнего заказа',
    'intent_identity_conflict': 'Неоднозначная связь с заказом автономного магазина',
    'purchase_identity_conflict': 'Одна закупка API оказалась в разных заказах',
    'expense_coverage_conflict': 'Финансовое покрытие группы не подтверждено',
    'stopped_order': 'Внутренний заказ остановлен',
    'failed_with_charges': 'API сообщил об отказе, но сохранил стоимость или позиции',
}
