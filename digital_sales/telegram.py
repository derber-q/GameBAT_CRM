"""Диалог сотрудников использует прежнюю привязку; черновик общий, не в Telegram."""
from datetime import timedelta
from django.core.exceptions import ValidationError, PermissionDenied
from django.utils import timezone
from .models import DigitalOrder, Buyer, StaffConversation, RETAIL_LABEL
from .services import require, save_customer_draft, select_buyer, confirm_order, _version, record_id, ignore_incoming_order
from telegram_bots.menu import DIGITAL
from .presentation import balance_amount, order_number


def _confirm_review(user, order, revision, rows):
    from .ingestion import correct_checklist
    from .services import normalized_items
    if order.source == 'api_v2':
        raise ValidationError('API-заказ проверяется в панели цифрового магазина.')
    rows = normalized_items(rows)
    numbers = [row['number'] for row in rows if row['number']]
    known = set(order.references.values_list('number', flat=True))
    if not numbers or len(numbers) != len(set(numbers)) or known - set(numbers):
        raise ValidationError('Укажите номера поставщика без повторов; сохраните все известные номера заказа.')
    return correct_checklist(actor=user, order_id=order.pk, revision=revision,
        items=rows, reason='Сотрудник подтвердил состав, себестоимость и выполнение в CRM-боте',
        goods_confirmed=True)


def card(order):
    if order.state == DigitalOrder.State.REPLACEMENT:
        return {'text': f'Цифровой заказ {order_number(order)} использован для исправленной выдачи.',
                'reply_markup': {'inline_keyboard': []}}
    if order.processing_stopped:
        text = f'⛔ Цифровой заказ {order_number(order)} отменён.\nИсключён из обработки; повторные сообщения поставщика не возобновят оформление.'
        if order.sale_id:
            text += f'\n{order.sale.visible_id}'
        return {'text': text, 'reply_markup': {'inline_keyboard': []}}
    buyer = order.buyer
    profit = order.profit
    text = (f'Цифровой заказ {order_number(order)}: {order.get_state_display()}\n'
            f'Покупатель: {order.customer_display_name}\n'
            f'Цена: {order.price if order.price is not None else "не задана"} ₽\n'
            + ('⚠️ Автоматическая цена — проверьте перед созданием продажи.\n' if order.price_source=='auto' and not order.sale_id else '')
            +
            f'Себестоимость: {order.cost_label}\n'
            + ('Оплата: банковская карта, без баланса\n' if order.is_retail else
               f'Баланс:\n{balance_amount(buyer.balance) if buyer else "—"}\n')
            + f'Прибыль: {profit if profit is not None else "—"} ₽\n'
            f'Последнее изменение: {order.edited_by_id or "система"}\n'
            + ('\n'.join(f"• {row['name'][:120]} — {row['cost']} ₽" for row in order.items[:15]))
            )[:3900]
    if order.sale_id:
        text += f'\n{order.sale.visible_id}'
        text += f'\nВыдача: {order.sale.get_order_status_display()} · Оплата: {order.sale.get_payment_status_display()}'
    elif order.review_reason:
        text += f'\n\nТребуется проверка: {order.review_reason[:450]}\nПокупателя и цену можно заполнить заранее.'
    elif not order.checklist_received or not order.goods_received:
        text += '\n\nОжидается полный чек-лист или готовность товара. Покупателя и цену можно заполнить заранее.'
    else:
        text += '\n\nЗаказ выполнен. Выберите покупателя, проверьте цену и создайте продажу.'
    if order.price_source=='auto' and not order.sale_id:
        text += '\n\n⚠️ Цена рассчитана автоматически '+('по розничному прайсу' if order.is_retail else 'по прайсу покупателя')+' — нужна проверка.'
        for line in order.price_calculation.get('lines',[])[:12]:
            text += f'\n{line["name"][:80]}: {line["amount"]} ₽'
        for warning in order.price_calculation.get('warnings',[])[:3]:
            text += '\n⚠️ '+warning
        text += '\n«Создать продажу» — принять эту цену. «Указать цену» — заменить вручную.'
    elif order.price_source=='manual' and not order.sale_id:
        text += '\nЦена указана вручную.'
    elif (order.buyer_id or order.is_retail) and order.price is None and order.price_calculation.get('reason'):
        text += '\n\nАвтоматическая цена не определена: '+order.price_calculation['reason'][:350]+'\nУкажите итоговую цену вручную.'
    buttons = [] if order.sale_id else [
        [{'text': 'Выбрать покупателя', 'callback_data': f'dg:{order.pk}:{order.revision}:buyers:0'}],
        [{'text': 'Указать цену продажи', 'callback_data': f'dg:{order.pk}:{order.revision}:price'}],
    ]
    if not order.sale_id:
        if order.source != 'api_v2' and (order.review_reason or not order.checklist_received or not order.goods_received):
            buttons.append([{'text': 'Заказ выполнен',
                             'callback_data': f'dg:{order.pk}:{order.revision}:fulfilled'}])
        if order.is_retail:
            text += '\nПодтверждение сразу завершит продажу и отметит оплату картой.'
        elif order.buyer_id:
            text += '\nПодтверждение сразу завершит продажу и спишет оплату с баланса покупателя.'
        buttons.append([{'text': 'Создать продажу', 'callback_data': f'dg:{order.pk}:{order.revision}:confirm'}])
    buttons.append([{'text': 'Обновить', 'callback_data': f'dg:{order.pk}:{order.revision}:open'}])
    buttons.append([{'text': 'Отменить', 'callback_data': f'dg:{order.pk}:{order.revision}:ignore'}])
    return {'text': text[:3900], 'reply_markup': {'inline_keyboard': buttons}}


def handle(access, user, message, callback):
    data = callback.get('data', '') if callback else ''
    text = message.get('text', '')
    pending = StaffConversation.objects.filter(access=access, expires_at__gt=timezone.now()).first()
    if not callback and pending and text in ('/menu', '/start', '/help', '/cancel', 'Отмена', 'Цифровые продажи'):
        pending.delete()
        pending = None
        if text in ('/cancel', 'Отмена'):
            return {'text': 'Ввод отменён. Откройте «Цифровые продажи», чтобы продолжить оформление.'}
    opening = data == DIGITAL.code or (not callback and text == DIGITAL.title)
    relevant = opening or (isinstance(data, str) and data.startswith('dg:')) or (not callback and pending)
    if not relevant:
        return None
    try:
        user = require(user, 'digital_sales.telegram_digital_sales', 'digital_sales.create_digital_sales', 'sales.create_sale')
        if callback:
            StaffConversation.objects.filter(access=access).delete()
        if opening:
            orders = DigitalOrder.objects.filter(state__in=['ready', 'review', 'goods', 'checklist']).prefetch_related('references').order_by('-pk')[:15]
            return {'text': 'Цифровые заказы. Общие данные хранятся в CRM.', 'reply_markup': {'inline_keyboard': [
                [{'text': f'{order_number(row)} · {row.get_state_display()}', 'callback_data': f'dg:{row.pk}:{row.revision}:open'}]
                for row in orders]}}
        if pending and not callback:
            order = DigitalOrder.objects.select_for_update().get(pk=pending.order_id)
            if order.sale_id or order.processing_stopped or order.revision != pending.revision:
                pending.delete()
                reply = card(order)
                reply['text'] = 'Заказ уже изменён. Открыта актуальная карточка.\n\n' + reply['text']
                return reply
            if pending.field == 'price':
                order = save_customer_draft(actor=user, order_id=order.pk, revision=pending.revision,
                                   buyer_id=order.buyer_id, price=text, is_retail=order.is_retail)
            elif pending.field == 'review_items':
                from .forms import ItemsField
                order = _confirm_review(user, order, pending.revision, ItemsField().clean(text))
            elif pending.field == 'new_buyer':
                # Старый диалог после обновления не должен создавать покупателя.
                pending.delete()
                reply = card(order)
                reply['text'] = 'Создание покупателей через бота отключено. Выберите покупателя.\n\n' + reply['text']
                return reply
            pending.delete()
            return card(order)
        parts = data.split(':')
        if len(parts) not in (4, 5) or not parts[1].isdecimal() or not parts[2].isdecimal():
            raise ValidationError('Откройте актуальную карточку заказа.')
        order = DigitalOrder.objects.select_for_update().get(pk=record_id(parts[1]))
        action = parts[3]
        if action == 'open':
            return card(order)
        if order.processing_stopped:
            return card(order)
        if action == 'ignore':
            if order.sale_id:
                require(user, 'digital_sales.cancel_digital_sales', 'sales.cancel_sale')
                _version(order, parts[2])
                return {'text': f'Отменить продажу {order.sale.visible_id}?\n'
                    'Она будет исключена из действующих продаж. Проведённые списания цифровых балансов будут возвращены штатным сторно.\n'
                    'Новые сообщения поставщика не возобновят оформление. Отмена в CRM не означает возврат денег самим поставщиком.',
                    'reply_markup': {'inline_keyboard': [
                        [{'text': 'Подтвердить отмену продажи', 'callback_data': f'dg:{order.pk}:{order.revision}:cancel_sale'}],
                        [{'text': 'Назад', 'callback_data': f'dg:{order.pk}:{order.revision}:open'}]]}}
            order = ignore_incoming_order(actor=user, order_id=order.pk, revision=parts[2])
            return card(order)
        if action == 'cancel_sale':
            require(user, 'digital_sales.cancel_digital_sales', 'sales.cancel_sale')
            _version(order, parts[2])
            if not order.sale_id:
                raise ValidationError('Продажа ещё не создана. Используйте отмену входящего заказа.')
            from sales.services import cancel_sale
            cancel_sale(actor=user, sale_id=order.sale_id, comment='Отмена цифровой продажи подтверждена в CRM-боте')
            order.refresh_from_db()
            return card(order)
        _version(order, parts[2])
        if order.sale_id:
            return card(order)
        if action == 'buyers':
            offset = int(parts[4]) if len(parts) == 5 and parts[4].isdecimal() else 0
            if offset > 1_000_000:
                raise ValidationError('Откройте список покупателей заново.')
            buyers = list(Buyer.objects.order_by('name', 'pk')[offset:offset + 20])
            buttons = [[{'text': RETAIL_LABEL, 'callback_data': f'dg:{order.pk}:{order.revision}:retail'}]]
            buttons += [[{'text': row.name[:60], 'callback_data': f'dg:{order.pk}:{order.revision}:buyer:{row.pk}'}] for row in buyers]
            if len(buyers) == 20:
                buttons.append([{'text': 'Следующие', 'callback_data': f'dg:{order.pk}:{order.revision}:buyers:{offset + 20}'}])
            return {'text': 'Выберите цифрового покупателя:', 'reply_markup': {'inline_keyboard': buttons}}
        if action == 'retail' or (action == 'buyer' and len(parts) == 5 and parts[4].isdecimal()):
            order = select_buyer(actor=user, order_id=order.pk, revision=parts[2],
                                 is_retail=action == 'retail',
                                 buyer_id=record_id(parts[4]) if action == 'buyer' else None)
            StaffConversation.objects.filter(access=access).delete()
            return card(order)
        if action == 'newbuyer':
            raise ValidationError('Создание покупателей через бота отключено. Выберите покупателя из базы или розничного покупателя.')
        if action == 'price':
            StaffConversation.objects.update_or_create(access=access, defaults={'order': order,
                'revision': order.revision, 'field': 'price',
                'expires_at': timezone.now() + timedelta(minutes=10)})
            return {'text': 'Пришлите общую окончательную цену в рублях (до копейки).'}
        if action in ('fulfilled', 'review', 'review_confirm', 'goods'):
            if order.source == 'api_v2':
                raise ValidationError('API-заказ проверяется в панели цифрового магазина.')
            if order.checklist_received and not order.review_reason:
                from .ingestion import confirm_fulfillment
                return card(confirm_fulfillment(actor=user, order_id=order.pk, revision=parts[2]))
            if order.items:
                try:
                    return card(_confirm_review(user, order, parts[2], order.items))
                except ValidationError:
                    # Неполный состав нужно ввести; известные данные не угадываем.
                    pass
            StaffConversation.objects.update_or_create(access=access, defaults={'order': order,
                'revision': order.revision, 'field': 'review_items',
                'expires_at': timezone.now() + timedelta(minutes=10)})
            sample = '\n'.join(f"{row['name']} | {row['cost']} | {row.get('number') or ''}" for row in order.items[:15])
            numbers = ', '.join('#' + number for number in order.references.values_list('number', flat=True))
            result = {'text': (f'Ручная проверка цифрового заказа {order_number(order)}.\n'
                'Пришлите весь состав одним сообщением, по одной позиции на строку:\n'
                'Название | Себестоимость | Номер поставщика\n'
                'Суммы — в рублях. Нужен хотя бы один номер поставщика, без повторов.\n'
                'Отправляя состав, вы подтверждаете его стоимость и фактическое выполнение услуги. '
                'Закупка через API не выполняется; продажа создаётся отдельно кнопкой «Создать продажу».\n'
                'Логины, пароли и коды выдачи сюда не присылайте. Для отмены: /cancel.'
                + (f'\n\nИзвестные номера: {numbers}' if numbers else '')
                + (f'\n\nТекущий состав для проверки:\n{sample}' if sample else ''))[:3900]}
            result['reply_markup'] = {'inline_keyboard': [
                [{'text': 'Назад', 'callback_data': f'dg:{order.pk}:{order.revision}:open'}]]}
            return result
        if action == 'confirm':
            confirm_order(actor=user, order_id=order.pk, revision=parts[2], complete_immediately=True)
            order.refresh_from_db()
            return card(order)
        raise ValidationError('Неизвестное действие цифрового заказа.')
    except ValidationError as exc:
        if 'order' in locals():
            order.refresh_from_db()
            reply = card(order)
            reply['text'] = '; '.join(exc.messages) + '\n\n' + reply['text']
            return reply
        return {'text': '; '.join(exc.messages)}
    except PermissionDenied as exc:
        return {'text': '; '.join(getattr(exc, 'messages', [])) or 'Доступ закрыт. Проверьте актуальные права в CRM.'}
    except (DigitalOrder.DoesNotExist, Buyer.DoesNotExist, ValueError):
        return {'text': 'Заказ или покупатель не найден. Откройте актуальную карточку.'}
