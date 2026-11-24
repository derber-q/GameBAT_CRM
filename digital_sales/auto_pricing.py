"""Предварительная клиентская цена из того же каталога, что персональный прайс.

Сетевых закупок/запросов здесь нет: используется синхронизированный API-каталог
и сохранённые сообщения того же заказа. Итог требует проверки сотрудником.
"""
import hashlib
import json
import re
import unicodedata
from datetime import timedelta
from decimal import Decimal, ROUND_CEILING

from django.db.models import Q
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from digital_prices.buyer_pricing import profile_rows
from digital_prices.classification import region_code
from digital_prices.customer_terms import new_account_fee
from digital_prices.models import Product, ManualPriceEntry, CatalogState, Integration
from digital_prices.services import product_price, selling_price
from digital_prices.sheet_source import normalized_label
from .crypto import decrypt
from .models import SupplierMessage
from .parser import money


def normalized(value):
    value=unicodedata.normalize('NFKC',str(value)).casefold().replace('ё','е')
    value=re.sub(r'месяц\w*|мес\.?','мес',value)
    value=re.sub(r'invidual','individual',value)
    return ' '.join(re.findall(r'[a-zа-я0-9]+',value))


def line_data(row):
    name=str(row.get('name',''))
    quantity=row.get('quantity',1)
    suffix=re.search(r'\s*[×xх]\s*(\d+)\s*$',name,re.I)
    if suffix:
        if 'quantity' in row and quantity!=int(suffix[1]):
            raise ValidationError('Неоднозначное количество в строке заказа')
        quantity=int(suffix[1]); name=name[:suffix.start()].strip()
    if type(quantity) is not int or not 1<=quantity<=10000:
        raise ValidationError('Не определено корректное количество товара')
    return {**row,'name':name,'quantity':quantity}


def is_account(row):
    return bool(re.fullmatch(r'новый\s+акк(?:аунт)?(?:\s+ps)?',normalized(row.get('name',''))))


def identity(text,kind=''):
    value=normalized(text)
    month=re.search(r'(\d+)\s*мес',value)
    day=re.search(r'(\d+)\s*(?:дн|день|дня|дней)',value)
    duration=(int(month[1]) if month else None,int(day[1]) if day else 0)
    if 'ea play' in value:
        platform='ps' if kind=='ps' or re.search(r'\bps\b|playstation',value) else 'xbox' if kind=='xbox' or 'xbox' in value else ''
        return (platform+'_ea','ea',duration)
    plan=next((word for word in ('deluxe','extra','essential','premium') if word in value.split()),None)
    if plan and (kind=='ps' or re.search(r'\bps\b|playstation|\bpsn\b',value)):
        return ('ps',plan,duration)
    if kind=='xbox' or 'game pass' in value or 'gamepass' in value or 'xbox' in value:
        plan=next((word for word in ('ultimate','core','pc','standard') if word in value.split()),None)
        if plan: return ('xbox',plan,duration)
    if 'spotify' in value or kind=='cprod' and re.search(r'\b(individual|duo|family)\b',value):
        plan=next((word for word in ('individual','duo','family') if word in value.split()),None)
        if plan: return ('spotify',plan,duration)
    if 'chatgpt' in value or kind=='cprod' and value.startswith('plus '):
        return ('chatgpt','plus' if 'plus' in value else value,duration)
    return None


def regions(text):
    value=str(text).casefold()
    aliases={'sng':r'снг|украин|\bua\b|🇺🇦|🇷🇺','tr':r'турци|турец|\btr\b|🇹🇷',
        'in':r'инди[яи]|\bindia\b|🇮🇳','pl':r'польш|\bpoland\b|🇵🇱',
        'id':r'индонез|\bindonesia\b|🇮🇩','us':r'\bсша\b|\busa\b|🇺🇸',
        'eu':r'европ|\beurope\b|🇪🇺'}
    return {key for key,pattern in aliases.items() if re.search(pattern,value)}


def messages(order):
    # Только версии оригиналов того же поставщика, без произвольной переписки.
    return SupplierMessage.objects.filter(supplier_id=order.supplier_id).filter(
        Q(order=order)|Q(order_links__order=order)).filter(kind__in=['checklist','goods']).distinct().order_by('-pk')[:100]


def order_signature(order):
    sources=list(messages(order).values_list('pk','fingerprint'))
    raw=json.dumps({'items':order.items,'sources':sources},sort_keys=True,ensure_ascii=False,default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


@sensitive_variables()
def context(order):
    hints=[]
    account_messages=set()
    seen=set()
    for event in messages(order):
        key=(event.chat_id,event.message_id)
        if key in seen or event.parsed.get('unverified_forward'): continue
        seen.add(key)
        payload=decrypt(event.encrypted_payload)
        text=payload.get('text','') if isinstance(payload,dict) else ''
        # Реквизиты выдачи не участвуют в распознавании и не сохраняются в расчёте.
        text=re.split(r'данные\s+аккаунта|аккаунт\s+(?:playstation|xbox)|'
            r'(?<!\w)(?:логин|login|пароль(?:\s+ps)?|password|почта(?:\s+ps)?|email)\s*(?::|[-—–=])',text,flags=re.I)[0]
        if event.kind=='checklist':
            heading='\n'.join(text.splitlines()[:3])
            for country in regions(heading):
                hints.append('_region:'+country)
        lines=[line.strip(' •●\t')[:500] for line in text.splitlines()
            if line.lstrip().startswith(('•','●'))]
        hints.extend(lines)
        if event.kind=='goods' and any(re.search(r'новый\s+акк|new\s+account',line,re.I) for line in lines):
            account_messages.add(key)
    explicit_accounts=sum(line_data(row)['quantity'] for row in order.items if is_account(line_data(row)))
    return hints,explicit_accounts or len(account_messages)


def row_hints(row,hints,count):
    name=row.get('name','')
    key=identity(name)
    selected=[]
    for line in hints:
        if line.startswith('_region:'):
            country=line.split(':',1)[1]
            selected.append({'sng':'СНГ','tr':'Турция','in':'Индия','pl':'Польша',
                'id':'Индонезия','us':'США','eu':'Европа'}.get(country,''))
            continue
        # В группе подписка и игра получают только свои метаданные.
        if (key and identity(line)==key) or (normalized(name) and normalized(name) in normalized(line)):
            selected.append(line)
        elif count==1 and not line.casefold().startswith('новый аккаунт'):
            selected.append(line)
    return '\n'.join([name,*selected])


def nominal(text):
    matches=re.findall(r'(\d+(?:[.,]\d{1,2})?)\s*(?:вал\.?|uah|грн|try|лир|usd|inr|idr|pln)\b',text,re.I)
    matches+=re.findall(r'игра\s*(?:ps|xbox)\s*[·:—–-]\s*(\d+(?:[.,]\d{1,2})?)\b',text,re.I)
    values={Decimal(value.replace(',','.')) for value in matches}
    return next(iter(values)) if len(values)==1 else None


def fits(label,value):
    label=normalized_label(label)
    bounds=re.fullmatch(r'(\d+(?:[.,]\d+)?)-(\d+(?:[.,]\d+)?)',label)
    if bounds:
        lower,upper=Decimal(bounds[1].replace(',','.')),Decimal(bounds[2].replace(',','.'))
        return lower<=value and (value<upper+1 if upper==upper.to_integral_value() else value<=upper)
    bound=re.fullmatch(r'(до|от)?(\d+(?:[.,]\d+)?)(\+)?',label)
    if not bound: return False
    number=Decimal(bound[2].replace(',','.'))
    if bound[1]=='до': return value<number+1 if number==number.to_integral_value() else value<=number
    return value>=number if bound[1]=='от' or bound[3] else value==number


def product_match(row,text,products):
    key=identity(row['name'])
    country=regions(text)
    if len(country)>1: return None,'Неоднозначный регион'
    candidates=[]
    for product in products:
        if product.source_type=='empty': continue
        matched=(key is not None and identity(product.source_name,product.source_type)==key or
            normalized(row['name']) in {normalized(product.source_name),normalized(product.display_name)}- {''})
        if not matched: continue
        region=region_code(product.region)
        if region=='ua': region='sng'
        if country and region and region not in country: continue
        modes=product.requirements.get('account_modes',[]) if isinstance(product.requirements,dict) else []
        if re.search(r'новый\s+акк',text,re.I) and modes and 'new' not in modes: continue
        price=product_price(product)
        if price is not None and price>0 and not product.mapping_issue:
            candidates.append((product,price))
    if len(candidates)>1:
        # Стоимость уточняет уже совпавшие тип/срок, но не заменяет название товара.
        same_cost=[pair for pair in candidates if pair[0].purchase_cost is not None and
            pair[0].purchase_cost*row.get('quantity',1)==money(row['cost'])]
        if len(same_cost)==1: candidates=same_cost
    if not candidates: return None,''
    if len({pair[1] for pair in candidates})!=1:
        return None,'Найдено несколько вариантов с разной ценой'
    product,price=candidates[0]
    return {'name':row['name'][:255],'amount':str(price),'source':'product','source_id':product.pk,
        'source_revision':getattr(product,'profile_revision',str(product.revision))},''


def tariff_match(row,text,entries):
    steam=bool(re.search(r'steam|стим',text,re.I))
    if not steam and not re.search(r'игра\s*(?:ps|xbox)|playstation|store\.playstation|standard edition|ultimate edition',text,re.I):
        return None,'Товар не найден в персональном прайсе'
    amount=nominal(text)
    if steam and re.search(r'\b(?:usd|uah|try|eur|inr|idr|pln)\b|грн|лир|доллар|евро|[$€]',text,re.I):
        return None,'Для Steam не определена сумма пополнения в рублях'
    if steam and amount is None:
        rub=re.findall(r'(\d+(?:[.,]\d{1,2})?)\s*(?:руб|₽)',row['name'],re.I)
        if not rub:
            rub=re.findall(r'(?:steam|стим)\s*[·:—–-]\s*(\d+(?:[.,]\d{1,2})?)\b',row['name'],re.I)
        if len(rub)==1: amount=Decimal(rub[0].replace(',','.'))
    country=regions(text)
    if amount is None or amount<=0: return None,'Не определён номинал для тарифа'
    if not steam and len(country)!=1: return None,'Не определён один регион игры'
    matches=[entry for entry in entries if entry.kind==('steam_tariff' if steam else 'game_tariff')
        and (steam or region_code(entry.region) in country) and not entry.sheet_issue and fits(entry.label,amount)]
    if len(matches)!=1: return None,'Не найден однозначный диапазон персонального тарифа'
    entry=matches[0]
    if entry.pricing_mode=='rub': price=selling_price(entry.manual_cost,'RUB',entry.markup,Product.Rule.OTHER)
    elif entry.pricing_mode=='coefficient' and entry.cost_coefficient is not None and entry.markup_coefficient is not None:
        price=(amount*(entry.cost_coefficient+entry.markup_coefficient)/10).to_integral_value(rounding=ROUND_CEILING)*10
    elif entry.pricing_mode=='percent' and entry.cost_percent is not None and entry.markup_percent is not None:
        price=(amount*(1+(entry.cost_percent+entry.markup_percent)/100)/10).to_integral_value(rounding=ROUND_CEILING)*10
    else: price=None
    if price is None or price<=0: return None,'В персональном тарифе не заполнена цена'
    return {'name':row['name'][:255],'amount':str(price),'source':'manual','source_id':entry.pk,
        'nominal':str(amount),'source_revision':getattr(entry,'profile_revision',str(entry.revision))},''


@sensitive_variables()
def calculate(order,buyer):
    from digital_prices.profiles import is_retail_profile
    retail=is_retail_profile(buyer)
    state=CatalogState.objects.filter(pk=1).first()
    result={'buyer_id':None if retail else buyer.pk,'profile':'retail' if retail else 'buyer','catalog_revision':state.revision if state else None,
        'calculated_at':timezone.now().isoformat(),'signature':order_signature(order),'lines':[],'warnings':[]}
    if not order.items:
        return None,{**result,'reason':'Состав заказа ещё не получен'}
    rows=profile_rows(Product.objects.filter(superseded_by__isnull=True).exclude(external_id__startswith='v1_code_'),
        ManualPriceEntry.objects.filter(source_archived=False),buyer)
    products=[row for row in rows if isinstance(row,Product)]
    entries=[row for row in rows if isinstance(row,ManualPriceEntry)]
    try:
        hints,accounts=context(order)
    except ValidationError as exc:
        return None,{**result,'reason':'; '.join(exc.messages)}
    total=Decimal(0)
    failures=[]
    try:
        ordinary=[line_data(row) for row in order.items if not is_account(line_data(row))]
    except ValidationError as exc:
        return None,{**result,'reason':'; '.join(exc.messages)}
    for row in ordinary:
        text=row_hints(row,hints,len(ordinary))
        match,error=product_match(row,text,products)
        if match is None and not error: match,error=tariff_match(row,text,entries)
        if match is None:
            failures.append(f'{row["name"][:80]}: {error}')
            continue
        if row['quantity']!=1:
            match['unit_amount']=match['amount']
            match['quantity']=row['quantity']
            match['amount']=str(Decimal(match['amount'])*row['quantity'])
        result['lines'].append(match)
        total+=Decimal(match['amount'])
    if accounts:
        fee=new_account_fee(buyer.name,retail=retail)
        if fee is None: failures.append('Не задана доплата за создание аккаунта для покупателя')
        else:
            total+=fee*accounts
            result['lines'].append({'name':f'Новый аккаунт × {accounts}','amount':str(fee*accounts),'source':'account_fee'})
    if not state or not state.source_at or timezone.now()-state.source_at>timedelta(days=1):
        result['warnings'].append('Проверьте актуальность прайса')
    integration=Integration.objects.filter(pk=1).first()
    if integration and (integration.error_category or integration.manual_sheet_error_category):
        result['warnings'].append('Последнее обновление прайса требует проверки')
    if failures or total<=0:
        return None,{**result,'reason':'; '.join(failures) or 'Цена не определена'}
    result['total']=str(money(total,positive=True))
    return money(total,positive=True),result
