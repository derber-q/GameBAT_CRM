"""Разрешённая клиентская выдача из типовых данных PanYan, без пересылки исходника."""
import re
from django.core.exceptions import ValidationError
from django.views.decorators.debug import sensitive_variables
from digital_shop.public import CustomerResult,checked,PRIVATE,RESULT_FINANCIAL as MONEY
from .crypto import decrypt


LABEL=re.compile(r'(?<!\w)(Резервная\s+почта\s*[.:]?\s*(?:Почта|Email|Логин)|Почта\s+PS|Пароль\s+PS|Резервные\s+коды|'
    r'Код\s+двух[-‑ ]факторной\s+аутентификации\s+2FA|Пароль\s+Почта|Пароль\s+почты|'
    r'Дата\s+рождения\s+PSN|Резервная\s+почта|email_password|password|login|email|логин|почта|пароль|2fa|код)'
    r'[ \t]*(?::|={1,2}|(?:--|[—–-])>?)[ \t]*',re.I)
FIELD_LINE=re.compile(r'(?im)^[ \t]*(?:[•●]\s*)?(?:логин|login|пароль|password|почта|email|2fa|резервные\s+коды)\b')


def validate_account_provider(text):
    if 'yanstore' in str(text).casefold():
        raise ValidationError('Ошибка со стороны PanYan: в данных аккаунта обнаружено yanstore. Нужны правильные данные.',
                              code='supplier_account_error')


def account_only(items):
    return bool(items) and all(re.search(r'^(?:пустой|готовый|empty)?\s*(?:аккаунт|account)\b',row.get('name',''),re.I) for row in items)


@sensitive_variables()
def bare_account_pair(text):
    """Xbox: одна строка почта;пароль, без свободного текста и закупочных сведений."""
    text=without_support_footer(text)
    marker=re.search(r'(?im)^[^\w\n]*Данные\s+аккаунта\s*:[ \t]*\n',text)
    body=text[marker.end():] if marker else text
    return re.fullmatch(r'\s*([^\s;<>]+@[^\s;<>]+\.[^\s;<>]+);([^\s;]{1,512})\s*',body)


@sensitive_variables()
def credential_blocks(source,text):
    """Границы pre из Telegram отделяют реквизиты от закупочной цены и контактов."""
    encoded=text.encode('utf-16-le'); blocks=[]
    for entity in (source.get('entities') or source.get('caption_entities') or [])[:100]:
        if not isinstance(entity,dict) or entity.get('type')!='pre': continue
        start,length=entity.get('offset'),entity.get('length')
        if type(start) is not int or type(length) is not int or start<0 or length<=0 or (start+length)*2>len(encoded): continue
        try: value=encoded[start*2:(start+length)*2].decode('utf-16-le')
        except UnicodeDecodeError: continue
        if LABEL.search(value) or bare_account_pair(value): blocks.append(value)
    return blocks


def without_support_footer(text):
    return re.split(r'(?im)^\s*(?:[^\w\s]+\s*)?(?:По\s+(?:подписке|вопросам)|Поддержка)\s*:\s*@\w+[^\n]*$',text,maxsplit=1)[0].rstrip()


@sensitive_variables()
def account_values(text):
    # В конце блока поставщик иногда передаёт адрес и пароль резервной почты двумя строками.
    # Подставляем метку, затем пропускаем обе строки через обычную проверку полей.
    text = re.sub(
        r'(?im)^([ \t]*резервная[ \t]+почта[ \t]*:[ \t]*\r?\n[ \t]*[^\s<>]+@[^\s<>]+[ \t]*)'
        r'\r?\n[ \t]*([!-~]{1,512})[ \t]*(?=\s*\Z)',
        r'\1\nПароль: \2',
        text,
    )
    matches=list(LABEL.finditer(text))
    if not matches:
        pair=bare_account_pair(text)
        if pair: return account_values('Логин: '+pair[1]+'\nПароль: '+pair[2])
        raise ValidationError('Формат данных для выдачи требует проверки сотрудником.')
    if FIELD_LINE.search(text[:matches[0].start()]):
        raise ValidationError('Часть полей аккаунта не распознана. Проверьте оригинал перед выдачей.')
    result=[]
    seen=set()
    backup=False
    for index,match in enumerate(matches):
        raw=' '.join(match[1].casefold().split())
        end=matches[index+1].start() if index+1<len(matches) else len(text)
        value=text[match.end():end].strip()
        if raw.startswith('резервная'):
            label='Резервная почта'; backup=True
        elif raw in ('пароль','password'):
            label='Пароль резервной почты' if backup else 'Пароль'
        elif raw in ('почта ps','почта','email'): label='Почта PlayStation' if 'ps' in raw else 'Почта'
        elif raw=='пароль ps': label='Пароль PlayStation'
        elif raw in ('пароль почта','пароль почты','email_password'): label='Пароль почты'
        elif raw.startswith('резервные'):
            label='Резервные коды'
            value=re.sub(r'\s+[_—–-]{5,}\s*$','',value)
        elif raw.startswith('код двух') or raw=='2fa': label='2FA'
        elif raw.startswith('дата'): label='Дата рождения PSN'
        elif raw in ('login','логин'): label='Логин'
        else: label='Код'
        if (label in seen or not value or len(value)>2000 or PRIVATE.search(value) or MONEY.search(value)
                or any(ord(ch)<32 and ch not in '\n\r\t' for ch in value)):
            raise ValidationError('Данные для выдачи неоднозначны или содержат служебные сведения. Нужна проверка.')
        if label.startswith('Почта') or label=='Резервная почта':
            if not re.fullmatch(r'[^\s<>]+@[^\s<>]+',value):
                raise ValidationError('В почте для выдачи найден лишний текст. Проверьте оригинал.')
        elif label.startswith('Пароль') and not re.fullmatch(r'\S{1,512}',value):
            raise ValidationError('В поле пароля найден неоднозначный текст. Проверьте оригинал.')
        elif label=='Дата рождения PSN' and not re.fullmatch(r'(?:\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2})',value):
            raise ValidationError('Проверьте дату рождения аккаунта в оригинале.')
        seen.add(label)
        result.append(label+': '+value)
    return tuple(result)


@sensitive_variables()
def prepare_result(order,number):
    # По одному последнему оригиналу каждого сообщения, включая отдельный reply с данными.
    events=[]
    versions=set()
    for event in order.messages.filter(kind__in=['goods','data']).order_by('-pk'):
        key=(event.chat_id,event.message_id)
        if key not in versions:
            versions.add(key);events.append(event)
    from .auto_pricing import context
    _,expected_accounts=context(order)
    if not expected_accounts and account_only(order.items):
        expected_accounts=sum(int(row.get('quantity',1)) for row in order.items)
    from .request_media import intermediate_service_photos
    intermediate=intermediate_service_photos(order,events,expected_accounts)
    accounts=[]; ids=[]
    for event in events:
        if event.parsed.get('unverified_forward'):
            raise ValidationError('Автор результата поставщика не подтверждён.')
        if event.pk in intermediate:
            continue
        payload=decrypt(event.encrypted_payload)
        if payload.get('file') or payload.get('attachments'):
            raise ValidationError('Вложение результата требует отдельной проверки перед выдачей.')
        text=payload.get('text','')
        sensitive=bool(LABEL.search(text) or bare_account_pair(text) or re.search(r'данные\s+аккаунта|почта\s*PS|пароль|password|login\s*:',text,re.I))
        if not sensitive:
            if event.kind=='data' and text.strip():
                if re.fullmatch(r'[^\w]*(?:завтра\s+(?:сделаем|будет\s+готово)|в\s+работе|в\s+очереди|ожидайте)[.!]?\s*',text,re.I): continue
                raise ValidationError('Свободный формат результата требует проверки перед выдачей.')
            continue
        # Служебные заголовки/товарные цены не переносятся: выдаются только поля после маркеров.
        sources=payload.get('credential_blocks') or [without_support_footer(text)]
        for body in sources:
            blocks=re.split(r'Аккаунт\s+(?:PlayStation|Xbox)\.?',body,flags=re.I)
            blocks=blocks[1:] if len(blocks)>1 else [body]
            for block in blocks:
                account=account_values(block)
                for field in account:
                    validate_account_provider(field)
                accounts.append(account)
        ids.append(event.pk)
    if expected_accounts==1 and len(accounts)>1:
        # Дополнительное сообщение с резервной почтой относится к тому же новому аккаунту.
        merged={}
        for account in reversed(accounts):
            for field in account:
                label=field.partition(':')[0]
                if label in merged and merged[label]!=field:
                    raise ValidationError('В сообщениях отличаются данные одного аккаунта. Требуется проверка.')
                merged[label]=field
        accounts=[tuple(merged.values())]
    if expected_accounts:
        if len(accounts)!=expected_accounts:
            raise ValidationError('Получены не все данные новых аккаунтов. Требуется проверка.')
        for account in accounts:
            labels={field.partition(':')[0] for field in account}
            if not (labels & {'Логин','Почта','Почта PlayStation'} and labels & {'Пароль','Пароль PlayStation'}):
                raise ValidationError('Не получены логин и пароль нового аккаунта. Требуется проверка.')
    values=[]
    for index,account in enumerate(reversed(accounts),1):
        if len(accounts)>1: values.append(f'Аккаунт {index}')
        elif any(field.startswith(('Почта PlayStation:', 'Пароль PlayStation:')) for field in account):
            values.append('Аккаунт PlayStation.')
        values.extend(account)
    if not values: values=['Заказ выполнен.']
    result=CustomerResult('✅ Заказ №'+number,tuple(values))
    parts=result.parts()
    for part in parts: checked(part)
    return {'parts':parts,'source_ids':ids,'intermediate_photo_ids':sorted(intermediate)}
