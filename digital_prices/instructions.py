"""Общая инструкция после комплекта; неизвестная отправка не повторяется."""
from telegram_bots.client import TelegramError


def instruction_text():
    return (
        '<b>📝 Как оформить заказ</b>\n\n'
        'Заказы теперь принимаем через бота прямо в этом чате 👇\n\n'
        '<b>1️⃣ Начните заказ</b>\n'
        'Нажмите <b>«Новый заказ»</b> или отправьте команду /new_order.\n\n'
        '<b>2️⃣ Опишите, что нужно</b>\n'
        'Дождитесь вопроса бота и <b>одним сообщением</b> укажите товар, регион, срок подписки или номинал, '
        'новый или ваш аккаунт и необходимые данные.\n'
        'Если позиций несколько — перечислите их в этом же сообщении. '
        'Отвечайте с того аккаунта, с которого вызвали команду.\n\n'
        '<b>3️⃣ Сохраните номер</b>\n'
        'Бот подтвердит приём и пришлёт <b>уникальный номер заказа</b>, например <code>D-000003</code>. '
        'Указывайте его при вопросах по заказу.\n\n'
        '<b>✅ Получите результат</b>\n'
        'После выполнения бот отправит подтверждение и, если нужны, данные для входа. '
        'Сообщение придёт <b>ответом на ваш исходный запрос</b>, поэтому сразу будет видно, '
        'к какому заказу относится результат.'
    )


def send_instruction(record,client,chat_id,*,check):
    check()
    if record.guide_state in ('done','skipped'): return
    if record.guide_state in ('sending','uncertain'):
        record.guide_state='uncertain'; record.save(update_fields=['guide_state'])
        raise TelegramError('instruction_uncertain',uncertain=True)
    record.guide_state='sending'; record.save(update_fields=['guide_state'])
    try:
        result=client.call('sendMessage',{'chat_id':chat_id,'text':instruction_text(),'parse_mode':'HTML'})
        if not isinstance(result,dict) or type(result.get('message_id')) is not int or result['message_id']<=0:
            raise TelegramError('invalid_response',uncertain=True)
    except TelegramError as exc:
        record.guide_state='uncertain' if exc.uncertain or exc.category in ('timeout','network','invalid_response') else 'pending'
        record.save(update_fields=['guide_state'])
        raise
    record.guide_state='done'; record.guide_message_id=result['message_id']
    record.save(update_fields=['guide_state','guide_message_id'])
