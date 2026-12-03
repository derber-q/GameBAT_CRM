"""Публичные сообщения создаются из разрешённых полей, не из ответа API."""
from dataclasses import dataclass
import re
import unicodedata
from django.core.exceptions import ValidationError
from django.views.decorators.debug import sensitive_variables
from digital_sales.customer_receipts import public_title

PRIVATE = re.compile(r'pan[\W_]*yan|yan[\W_]*store|пан[\W_]*ян|ян[\W_]*стор|себес|закуп|наценк|поставщик|'
    r'продав(?:ец|ц[ауе]|цом)|@yanptach\b|\b(?:cost|cogs|supplier|seller|markup)\b|'
    r'(?:pv2|ov2|qv2)_[\w-]+|https?://|www\.', re.I)
RESULT_FINANCIAL = re.compile(
    r'\b\d[\d\s.,]*\s*(?:руб(?:\b|\.)|₽|usdt\b|aed\b|usd\b|eur\b)|@yanptach|'
    r'^[ \t]*(?:цена|стоимость|итого|сумма|баланс|price|total|balance)[ \t]*[:=]', re.I | re.M)


def title(value):
    value = unicodedata.normalize('NFKC', str(value or ''))
    return 'Цифровой товар' if PRIVATE.search(value) else public_title(value)[:160]


def checked(text):
    if not isinstance(text, str) or PRIVATE.search(unicodedata.normalize('NFKC', text)):
        raise ValidationError('Публичное сообщение остановлено проверкой конфиденциальности.')
    if len(text.encode('utf-16-le')) // 2 > 4000:
        raise ValidationError('Сообщение слишком большое. Разделите корзину.')
    return text


@sensitive_variables()
def result_payload(text):
    """Оформление проверенной выдачи: отдельные разделы и нативный блок копирования.

    Текст остаётся обычной строкой. Entity pre не интерпретирует HTML/Markdown
    в паролях, а его границы считаются в UTF-16, как требует Telegram.
    """
    checked(text)
    if RESULT_FINANCIAL.search(text):
        raise ValidationError('В данных для выдачи найдены денежные суммы или контакт поставщика.')
    heading, separator, body = text.partition('\n')
    if not separator or body.strip() == 'Заказ выполнен.':
        return {'text': text}
    lines, previous = [], None
    for line in body.split('\n'):
        label, colon, value = line.partition(':')
        key = label.strip().casefold()
        section = None
        if key == 'резервные коды':
            section = 'codes'
        elif key == '2fa' or key.startswith('код двух'):
            section = '2fa'
        elif key in ('пароль почты', 'дата рождения psn'):
            section = 'mail'
        elif key in ('резервная почта', 'пароль резервной почты'):
            section = 'backup'
        elif key in ('логин', 'почта', 'пароль', 'почта playstation', 'пароль playstation'):
            section = 'main'
        account = bool(re.fullmatch(r'Аккаунт(?:\s+(?:\d+|PlayStation|Xbox))?\.?', line.strip(), re.I))
        if account:
            section = 'main'
        if lines and lines[-1] and (account or section and previous and section != previous):
            lines.append('')
        if section in ('codes', '2fa') and colon and value:
            # Убирается один пробел-разделитель после двоеточия; сами коды не меняются.
            line = label + ':\n' + (value[1:] if value.startswith(' ') else value)
        lines.append(line)
        if section:
            previous = section
    body = '\n'.join(lines)
    text = checked(heading + '\n' + body)
    if not body:
        return {'text': text}
    return {'text': text, 'entities': [{'type': 'pre',
        'offset': len((heading + '\n').encode('utf-16-le')) // 2,
        'length': len(body.encode('utf-16-le')) // 2}]}


@dataclass(frozen=True)
class CustomerResult:
    heading: str
    values: tuple[str, ...]

    def text(self):
        return checked(self.heading + '\n' + '\n'.join(self.values))

    def parts(self):
        result, lines = [], []
        for value in self.values:
            candidate = self.heading + '\n' + '\n'.join([*lines, value])
            if len(candidate.encode('utf-16-le')) // 2 > 3800 and lines:
                result.append(checked(self.heading + '\n' + '\n'.join(lines)))
                lines = []
            lines.append(value)
        result.append(checked(self.heading + '\n' + '\n'.join(lines)))
        return result


def result_dto(result, *, name, quantity, completed):
    """Неизвестный текст/ссылка/сумма блокируют выдачу целиком, секреты не редактируются."""
    if not isinstance(result, dict):
        raise ValidationError('Результат требует проверки сотрудником.')
    heading = '✅ ' + title(name)
    if set(result) == {'codes'}:
        values = result['codes']
        if (not isinstance(values, list) or len(values) != quantity or
                any(not isinstance(v, str) or not 1 <= len(v) <= 512 or '\n' in v or '\r' in v or PRIVATE.search(v) for v in values)
                or len(set(values)) != len(values)):
            raise ValidationError('Неоднозначный комплект кодов.')
        return CustomerResult(heading, tuple('Код: ' + v for v in values))
    if result == {'completed': True} and completed:
        return CustomerResult(heading, ('Заказ выполнен.',))
    if set(result) == {'data'} and isinstance(result['data'], str):
        data = result['data']
        if PRIVATE.search(unicodedata.normalize('NFKC', data)):
            raise ValidationError('В результате найдены закрытые данные.')
        labels = {'login': 'Логин', 'логин': 'Логин', 'email': 'Почта', 'почта': 'Почта',
                  'password': 'Пароль', 'пароль': 'Пароль', 'email_password': 'Пароль почты',
                  'пароль почты': 'Пароль почты', 'code': 'Код', 'код': 'Код'}
        values, used = [], set()
        for line in data.splitlines():
            if not line.strip():
                continue
            key, sep, value = line.partition(':')
            key = key.strip().casefold()
            if not sep or key not in labels or key in used or not value.strip() or len(value) > 1024:
                raise ValidationError('Свободный результат требует проверки сотрудником.')
            used.add(key)
            # Убирается лишь форматирующий пробел после двоеточия; сами данные не меняются.
            values.append(labels[key] + ':' + value)
        if values:
            return CustomerResult(heading, tuple(values))
    raise ValidationError('Автоматическая выдача этого формата не подтверждена.')
