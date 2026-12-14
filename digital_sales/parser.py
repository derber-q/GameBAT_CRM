"""Детерминированный парсер чек-листов; свободная переписка не является покупкой."""
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from django.core.exceptions import ValidationError

CENT = Decimal('0.01')
MONEY = r'(\d[\d\s\u00a0]*(?:[.,]\d{1,2})?)\s*(?:руб\.?|₽)'


def money(value, *, positive=False):
    try:
        result = Decimal(re.sub(r'\s', '', str(value)).replace(',', '.'))
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError('Укажите корректную сумму.') from None
    if (not result.is_finite() or result.copy_abs() >= Decimal('1e18')
            or result != result.quantize(CENT, rounding=ROUND_HALF_UP) or (positive and result <= 0)):
        raise ValidationError('Сумма должна быть конечной, до копейки и в допустимом диапазоне.')
    return result.quantize(CENT)


def topup_receipt(text, balance):
    """Явная квитанция изменения баланса; исторические поля topup_* сохраняются."""
    import unicodedata
    lines = [unicodedata.normalize('NFKC', line).casefold().replace('ё', 'е').strip() for line in text.splitlines()]
    # Убираются только декоративные символы в начале, сам текст не угадывается.
    lines = [re.sub(r'^[^\w]+', '', line).strip() for line in lines]
    credit_heading = r'(?:пополнение\s+(?:баланса|счета)|(?:ваш\s+)?(?:баланс|счет)\s+(?:успешно\s+)?пополнен|зачисление\s+средств)'
    debit_heading = r'(?:списание\s+(?:средств|с\s+(?:баланса|счета)|со\s+счета)|средства\s+списаны)'
    credit = any(re.match(credit_heading + r'(?:\s|[:!✅]|$)', line, re.I) for line in lines)
    debit = any(re.match(debit_heading + r'(?:\s|[:!✅]|$)', line, re.I) for line in lines)
    if not credit and not debit:
        return None
    amounts, issues = set(), []
    if credit and debit:
        issues.append('В одной квитанции противоречат направления операции')
    for line in lines:
        match = re.fullmatch(r'(?:сумма(?:\s+(?:пополнения|зачисления|списания))?\s*:\s*|'
            r'зачислено(?:\s+на\s+(?:счет|баланс))?\s*:?\s*|'
            r'списано(?:\s+с\s+(?:счета|баланса))?\s*:?\s*|'
            r'пополнение\s+(?:баланса|счета)\s*:\s*|'
            r'(?:ваш\s+)?(?:баланс|счет)\s+(?:успешно\s+)?пополнен\s+на\s*)'
            r'([+−-]?)\s*' + MONEY + r'[.!]?\s*', line, re.I)
        if match:
            try:
                value = money(match[2])
                if not value or debit and match[1] == '+':
                    raise ValidationError('Некорректная сумма')
                amounts.add(str(-value if debit or match[1] in ('-', '−') else value))
            except ValidationError:
                issues.append('Некорректная сумма пополнения')
    if len(amounts) != 1:
        issues.append('Нет одной однозначной ненулевой суммы операции')
    if re.search(r'отмен[а-я]*|отклон[а-я]*|ошибк[а-я]*|не\s+(?:выполнен[а-я]*|зачислен[а-я]*|подтвержден[а-я]*)|'
                 r'ожида[а-я]*|в\s+обработке|заявка|запрос\s+на\s+пополнение', text, re.I):
        issues.append('Пополнение не подтверждено поставщиком')
    balance_matches = re.findall(r'новый\s+баланс\s*:\s*([+−-]?)\s*' + MONEY, text, re.I)
    if not balance_matches:
        balance_matches = re.findall(r'баланс\s*:\s*([+−-]?)\s*' + MONEY, text, re.I)
    balances = set()
    for sign, value in balance_matches:
        try:
            balances.add(str(money(('-' if sign in ('-', '−') else '') + value)))
        except ValidationError:
            issues.append('Некорректный новый баланс')
    balance = next(iter(balances)) if len(balances) == 1 else None
    if balance is None:
        issues.append('В сообщении нет нового баланса для сверки')
    amount = next(iter(amounts)) if len(amounts) == 1 else None
    return {'balance': balance, 'topup_receipt': True, 'topup_amount': amount,
            'receipt_direction': 'debit' if amount and Decimal(amount) < 0 else 'credit', 'topup_issues': issues}


def looks_like_order(text):
    """Явные признаки заказа для сохранения непонятного формата без проведения закупки."""
    if not isinstance(text, str) or len(text) > 32768:
        return False
    text = '\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('>'))
    return bool(re.search(r'чек[\s\-–—‑]*лист\s+заказа|(?:ваш\s+)?заказ\s*#\s*\d', text, re.I))


def fulfilled_order(text):
    """Номер и положительный статус должны быть в одном служебном заголовке.

    Поддерживаются полный заголовок, короткий статус и короткая выдача с суммой.
    Отдельный ✅, цитата или вопрос о готовности не подтверждают выполнение.
    """
    prefix = r'^(?P<decoration>[^\w\n]*)(?:@[\w]{1,64}\s*\|\s*)?'
    reference = r'#(?P<number>\d{1,20})(?:\+(?P<extra>\d{1,3}))?\s*(?P<status>[^\n]*)$'
    classic = prefix + r'(?:ваш\s+)?заказ\s*' + reference
    compact = r'^(?P<decoration>[^\w\n]*)@[\w]{1,64}\s*\|\s*' + reference
    decoration = r'[\s✅✔☑\ufe0f!.]*'
    positive = r'(?:готов(?:ы|о)?|выполнен(?:ы|о)?)' + decoration + r'(?:\|\s*Показать' + decoration + r')?'
    for line in text.splitlines():
        match = re.fullmatch(classic, line, re.I)
        legacy = match is not None
        match = match or re.fullmatch(compact, line, re.I)
        if not match or any(char in match['decoration'] for char in '❌🚫⏳🕐⌛'):
            continue
        status = match['status'].strip()
        explicit = re.fullmatch(positive, status, re.I)
        checkmark = any(char in line for char in '✅✔☑')
        # Прежний заголовок выдачи содержал сумму вместо слова «готов».
        legacy_suffix = re.fullmatch(decoration, status) or re.fullmatch(r'\|\s*' + MONEY + decoration, status, re.I)
        marked = legacy and legacy_suffix and checkmark
        compact_total = re.fullmatch(r'\|\s*' + MONEY + decoration + r'\|\s*Показать' + decoration, status, re.I)
        if not legacy and compact_total and checkmark:
            return {'numbers': [match['number']], 'group_count': int(match['extra'] or 0) + 1,
                    'goods_total': str(money(compact_total[1]))}
        if explicit or marked:
            return {'numbers': [match['number']], 'group_count': int(match['extra'] or 0) + 1}
    return None


def parse(text):
    if not isinstance(text, str) or len(text) > 32768:
        return None
    # Цитата предыдущего чек-листа не превращает сообщение готовности в новый
    # чек-лист. Оригинальный текст хранится отдельно без этого преобразования.
    text = '\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('>'))
    # Знак разрешён только у баланса; цены и себестоимости чек-листа остаются неотрицательными.
    balance = re.search(r'баланс\s*:\s*([+−-]?)\s*' + MONEY, text, re.I)
    try:
        result = {'balance': str(money(('-' if balance[1] in ('-', '−') else '') + balance[2])) if balance else None}
    except ValidationError:
        result = {'balance': None}
    if re.search(r'чек[\s\-–—‑]*лист\s+заказа', text, re.I):
        rows, issues = [], []
        for line in text.splitlines():
            if not line.lstrip().startswith(('●', '•')):
                continue
            match = re.fullmatch(r'\s*[●•]\s*(.+?)\s*[·—–]\s*' + MONEY + r'(?:\s*\|\s*#([0-9]{1,20}))?\s*', line, re.I)
            if not match or not 1 <= len(match[1]) <= 255:
                issues.append('Нераспознанная товарная строка')
                continue
            rows.append({'name': match[1].strip(), 'cost': str(money(match[2])), 'number': match[3] or ''})
        total = re.search(r'итого\s*:\s*' + MONEY, text, re.I)
        total = money(total[1]) if total else None
        numbers = [row['number'] for row in rows if row['number']]
        if not rows or len(rows) > 100 or total is None or sum((money(r['cost']) for r in rows), Decimal(0)) != total:
            issues.append('Сумма строк не совпадает с итогом либо состав неполный')
        if len(numbers) != len(set(numbers)):
            issues.append('Повтор номера внутри группы')
        if not re.search(r'статус\s*:\s*✅\s*выполнено', text, re.I):
            issues.append('Нет выполненного статуса')
        # Поставщик может выдать товар в долг. Его отметка об оплате хранится
        # отдельно и не блокирует оформление при разрешённом отрицательном балансе.
        payment_received = bool(re.search(r'оплата\s*:\s*✅\s*получена', text, re.I))
        if not numbers:
            issues.append('Нет номера поставщика')
        status = re.search(r'статус\s*:\s*([^\n]+)', text, re.I)
        status_text = status[1].casefold().replace('ё', 'е') if status else ''
        cancelled = bool(re.fullmatch(r'[^\w]*отмен(?:а|ен)[^\w]*', status_text))
        waiting = bool(re.fullmatch(r'[^\w]*(?:в очереди|в работе|ожидается)[^\w]*', status_text))
        return dict(result, kind='checklist', items=rows, numbers=numbers, total=str(total) if total is not None else None,
                    cancelled=cancelled, waiting=waiting,
                    issues=issues, payment_received=payment_received)
    cancelled = re.search(r'^[^\w\n]*(?:@[\w]+\s*\|\s*)?(?:ваш\s+)?заказ\s*#(\d{1,20})'
                          r'(?:\+(\d{1,3}))?\s+отмен[её]н(?:ы)?(?:[.!]|\s|$)', text, re.I | re.M)
    if cancelled:
        return dict(result, kind='cancelled', numbers=[cancelled[1]], group_count=int(cancelled[2] or 0) + 1)
    pending = re.search(r'^[^\w\n]*(?:ваш\s+)?заказ\s*#(\d{1,20})(?:\+(\d{1,3}))?\s+принят\s+в\s+работу\b', text, re.I | re.M)
    if pending:
        # Это начало жизненного цикла, а не расход или выдача. Номер нужен
        # для последующего чек-листа, в том числе редактирования этого сообщения.
        return dict(result, kind='pending', numbers=[pending[1]], group_count=int(pending[2] or 0)+1)
    ready = fulfilled_order(text)
    if ready:
        return dict(result, kind='goods', **ready)
    receipt = topup_receipt(text, result['balance'])
    if receipt:
        return {**result, 'kind': 'balance', 'numbers': [], **receipt}
    if balance:
        return dict(result, kind='balance', numbers=[])
    return None
