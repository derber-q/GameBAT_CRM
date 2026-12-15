"""Изменение оптовой цены и цены Avito в личном диалоге CRM-бота."""

import re
import secrets
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from catalog.models import CD, Tech
from pricing.services import update_product_prices

from . import consignment_prices
from .menu import PRODUCT_PRICES, main_menu_reply
from .models import StaffPriceConversation


MODELS = {'cd': CD, 'tech': Tech}
PICK = 'product_prices:pick:'
REWARDS = 'product_prices:reward:'
MATCH_WHOLESALE = 'product_prices:wholesale:'
CANCEL = 'product_prices:cancel'
PRICE_FORMAT = re.compile(r'[0-9]{1,18}(?:[.,][0-9]{1,2})?')
SEARCH_PROMPT = 'Введите название товара или артикул. Поиск показывает только товары в наличии.'
PRICE_PROMPT = 'Отправьте новые цены в рублях через пробел: сначала опт, затем Avito. Например: 4500 4990.'


def clear(access):
    StaffPriceConversation.objects.filter(access=access).delete()


def _reply(text, buttons=()):
    return {'text': text, 'reply_markup': {'inline_keyboard': [
        *buttons, [{'text': 'Отмена', 'callback_data': CANCEL}],
    ]}}


def _normalize(value):
    return ' '.join(value.casefold().replace('ё', 'е').split())


def _in_stock(model):
    # Количество на каждом складе неотрицательно, поэтому достаточно одного положительного остатка.
    return model.objects.active().filter(warehouse_stocks__quantity__gt=0).distinct()


def _find(query):
    words = query.split()
    matches = []
    for kind, model in MODELS.items():
        for pk, name, sku in _in_stock(model).order_by().values_list('pk', 'name', 'sku').iterator():
            normalized_name, normalized_sku = _normalize(name), _normalize(sku)
            if not all(word in normalized_name or word in normalized_sku for word in words):
                continue
            rank = (query not in (normalized_name, normalized_sku), not normalized_name.startswith(query))
            matches.append((rank, normalized_name, kind, pk, name, sku))
    return sorted(matches)[:10]


def _search(state, text):
    query = _normalize(text[:300])
    results = _find(query) if query else []
    state.search_token = secrets.token_hex(8)
    state.candidates = [[kind, pk] for _, _, kind, pk, _, _ in results]
    state.save(update_fields=['search_token', 'candidates'])
    if not results:
        return _reply(f'Товары не найдены. {SEARCH_PROMPT}')
    rows = []
    for index, (_, _, kind, pk, name, sku) in enumerate(results):
        label = f'{name[:55]} · {sku or f"{kind.upper()} #{pk}"}'
        rows.append([{'text': label[:95], 'callback_data': f'{PICK}{state.search_token}:{index}'}])
    return _reply('Выберите товар. Если нужного варианта нет, отправьте другой запрос.', rows)


def _price_display(value):
    return 'не указана' if value is None else f'{value:.2f} ₽'


def _pick(state, data, user):
    if not state or state.product_id is not None:
        return _reply('Этот список устарел. Откройте «Изменить цену товара» заново.')
    token, _, index = data[len(PICK):].partition(':')
    if token != state.search_token or index not in tuple(str(i) for i in range(len(state.candidates))):
        return _reply('Этот список устарел. Выберите товар из последней выдачи или введите новый запрос.')
    kind, pk = state.candidates[int(index)]
    product = _in_stock(MODELS[kind]).filter(pk=pk).first()
    if product is None:
        return _reply(f'Товар больше не доступен. {SEARCH_PROMPT}')
    state.product_kind, state.product_id = kind, pk
    state.save(update_fields=['product_kind', 'product_id'])
    buttons = [[{'text': 'Другой товар', 'callback_data': PRODUCT_PRICES.code}]]
    if user.has_perm(consignment_prices.PERMISSION) and product.consignment_stocks.filter(quantity__gt=0).exists():
        buttons.insert(0, [{'text': 'Изменить вознаграждение на реализации',
                            'callback_data': REWARDS + state.search_token}])
    return _reply(
        f'{product.name}\nСебестоимость: {_price_display(product.cost)}\n'
        f'Оптовая цена: {_price_display(product.wholesale_price)}\n'
        f'Цена Avito: {_price_display(product.avito_price)}\n\n{PRICE_PROMPT}',
        buttons,
    )


def _amounts(text, count):
    values = text.split()
    if len(values) != count or not all(PRICE_FORMAT.fullmatch(value) for value in values):
        return None
    return [Decimal(value.replace(',', '.')) for value in values]


def _reward_prompt(platforms):
    return (
        'Текущие вознаграждения за единицу:\n' + consignment_prices.describe(platforms)
        + '\n\nВведите по одной сумме для каждой площадки через пробел в указанном порядке. '
          'Если у площадки несколько партий, новая сумма применяется к каждой из них.'
    )


def _offer_reply(state, notice=''):
    platforms = state.rewards['platforms']
    wholesale = _price_display(Decimal(state.rewards['wholesale']))
    regular = [row for row in platforms if not consignment_prices.is_playbox(row)]
    playbox = [row for row in platforms if consignment_prices.is_playbox(row)]
    details = []
    if regular:
        details.append(f'Установить вознаграждение {wholesale} на площадках: '
                       + ', '.join(row['name'] for row in regular) + '?')
    if playbox:
        details.append('Для PlayBox бот запросит отдельную сумму.')
    return _reply('\n\n'.join(filter(None, [notice, *details])), [[{
        'text': 'Обновить вознаграждения' if regular else 'Ввести вознаграждение PlayBox',
        'callback_data': MATCH_WHOLESALE + state.search_token,
    }]])


def _save_rewards(access, user, state, amounts, *, wholesale=None):
    try:
        consignment_prices.save(user=user, model=MODELS[state.product_kind], state=state,
                                amounts=amounts, expected_wholesale=wholesale)
    except ValidationError as exc:
        clear(access)
        return main_menu_reply(user, notice=exc.messages[0])
    clear(access)
    return main_menu_reply(user, notice='Вознаграждения на реализации сохранены.')


def _reward_input(access, user, state, text):
    flow = state.rewards
    platforms = flow['platforms']
    if flow['mode'] == 'offer':
        return _offer_reply(state)
    if flow['mode'] == 'manual':
        amounts = _amounts(text, len(platforms))
        if amounts is None:
            return _reply(f'Укажите {len(platforms)} неотрицательных сумм с точностью до копеек.\n\n'
                          + _reward_prompt(platforms))
        return _save_rewards(access, user, state, amounts)
    amounts = _amounts(text, 1)
    if amounts is None:
        return _reply('Введите одну сумму вознаграждения за единицу для PlayBox с точностью до копеек.')
    wholesale = Decimal(flow['wholesale'])
    return _save_rewards(access, user, state, [
        amounts[0] if consignment_prices.is_playbox(row) else wholesale for row in platforms
    ], wholesale=wholesale)


def _reward_action(access, user, state, data):
    if not state or not state.product_id or data.rsplit(':', 1)[-1] != state.search_token:
        return _reply('Эта кнопка устарела. Откройте товар заново.')
    if not user.has_perm(consignment_prices.PERMISSION):
        return _reply('Нет права изменять вознаграждение на реализации.')
    if data.startswith(REWARDS) and not state.rewards:
        product = MODELS[state.product_kind].objects.active().filter(pk=state.product_id).first()
        platforms = consignment_prices.snapshot(product) if product else []
        if not platforms:
            return _reply('У товара больше нет активных партий на реализации.', [
                [{'text': 'Другой товар', 'callback_data': PRODUCT_PRICES.code}],
            ])
        state.rewards = {'mode': 'manual', 'platforms': platforms}
        state.save(update_fields=['rewards'])
        return _reply(_reward_prompt(platforms))
    if data.startswith(MATCH_WHOLESALE) and state.rewards.get('mode') == 'offer':
        platforms = state.rewards['platforms']
        playbox = [row for row in platforms if consignment_prices.is_playbox(row)]
        if not playbox:
            wholesale = Decimal(state.rewards['wholesale'])
            return _save_rewards(access, user, state, [wholesale] * len(platforms), wholesale=wholesale)
        state.rewards['mode'] = 'playbox'
        state.save(update_fields=['rewards'])
        return _reply('Введите новое вознаграждение за единицу для PlayBox.\n'
                      + consignment_prices.describe(playbox)
                      + '\n\nВсе вознаграждения сохранятся после ввода этой суммы.')
    return _reply('Эта кнопка устарела. Следуйте подсказке в последнем сообщении.')


def handle(access, user, text, data, *, is_callback):
    start = data == PRODUCT_PRICES.code or (not is_callback and text.strip() == PRODUCT_PRICES.title)
    pick = isinstance(data, str) and data.startswith(PICK)
    reward_action = isinstance(data, str) and data.startswith((REWARDS, MATCH_WHOLESALE))
    if not (start or pick or reward_action or (not is_callback and text.strip() and not text.lstrip().startswith('/'))):
        return None
    state = StaffPriceConversation.objects.filter(access=access, expires_at__gt=timezone.now()).first()
    if not (start or pick or reward_action or state):
        return None
    if not PRODUCT_PRICES.allowed(user):
        clear(access)
        return main_menu_reply(user, notice='У вас нет разрешения на просмотр и изменение этих цен.')
    if start:
        clear(access)
        StaffPriceConversation.objects.create(access=access, expires_at=timezone.now() + timedelta(minutes=20))
        return _reply(SEARCH_PROMPT)
    if pick:
        return _pick(state, data, user)
    if reward_action:
        return _reward_action(access, user, state, data)
    if state.product_id is None:
        return _search(state, text)
    if state.rewards:
        if not user.has_perm(consignment_prices.PERMISSION):
            clear(access)
            return main_menu_reply(user, notice='Нет права изменять вознаграждение на реализации.')
        return _reward_input(access, user, state, text)
    values = _amounts(text, 2)
    if values is None:
        return _reply(f'Укажите две неотрицательные цены с точностью до копеек. {PRICE_PROMPT}')
    wholesale, avito = values
    try:
        product = update_product_prices(
            actor=user, product_type=state.product_kind, product_id=state.product_id,
            changes={'wholesale_price': wholesale, 'avito_price': avito},
        )
    except ValidationError as exc:
        return _reply(f'{exc.messages[0]}\n\n{PRICE_PROMPT}',
                      [[{'text': 'Другой товар', 'callback_data': PRODUCT_PRICES.code}]])
    notice = (
        f'Цены сохранены: {product.name}\nОпт: {_price_display(product.wholesale_price)}\n'
        f'Avito: {_price_display(product.avito_price)}'
    )
    if user.has_perm(consignment_prices.PERMISSION):
        platforms = consignment_prices.snapshot(product)
        if platforms:
            state.rewards = {'mode': 'offer', 'platforms': platforms, 'wholesale': str(product.wholesale_price)}
            state.save(update_fields=['rewards'])
            return _offer_reply(state, notice)
    clear(access)
    return main_menu_reply(user, notice=notice)
