"""Проверка документированных GET v2; price — стоимость всей партии."""
import hashlib
import re
from datetime import datetime,timezone
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.views.decorators.debug import sensitive_variables
from digital_prices.api import APIError
from digital_prices.provider import wire
from .parser import money

ORDER_STATUSES = {'processing','accepted','partial','completed','finished','failed'}
ITEM_STATUSES = {'queued','processing','completed','active','cancelled'}
SUCCESS = {'completed','active'}


def external_id(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',value):
        raise APIError('invalid_order_identity')
    return value


def digest(value):
    return hashlib.sha256(wire(value).encode()).hexdigest()


def amount(value):
    if type(value) not in (str,int,Decimal):
        raise APIError('invalid_order_amount')
    try:
        result=money(value)
    except ValidationError:
        raise APIError('invalid_order_amount') from None
    if result<0: raise APIError('invalid_order_amount')
    return result


def order_page(payload, expected_page):
    if (not isinstance(payload,dict) or payload.get('ok') is False or type(payload.get('page')) is not int
            or payload['page']!=expected_page or type(payload.get('has_more')) is not bool
            or not isinstance(payload.get('orders'),list) or len(payload['orders'])>20):
        raise APIError('invalid_order_page')
    for row in payload['orders']:
        if not isinstance(row,dict): raise APIError('invalid_order_page')
        external_id(row.get('order_id'))
    return payload['orders'],payload['has_more']


@sensitive_variables()
def order_snapshot(payload):
    if (not isinstance(payload,dict) or payload.get('ok') is False
            or str(payload.get('currency','')).upper()!='RUB'
            or not isinstance(payload.get('items'),list) or len(payload['items'])>100
            or not isinstance(payload.get('unconfirmed_items'),list)):
        raise APIError('invalid_external_order')
    identity=external_id(payload.get('order_id'))
    client_id=payload.get('client_order_id') or ''
    if client_id: external_id(client_id)
    rows,ids,lines=[],set(),set()
    issues=[] if payload.get('status') in ORDER_STATUSES else ['unknown_order_status']
    for row in payload['items']:
        if not isinstance(row,dict): raise APIError('invalid_external_item')
        number=row.get('purchase_id')
        if type(number) is not int or not 0<number<10**20: raise APIError('invalid_purchase_identity')
        number=str(number)
        line=external_id(row.get('line_id'))
        quantity=row.get('quantity',1)
        if (number in ids or line in lines or type(quantity) is not int or not 1<=quantity<=10000
                or str(row.get('currency','')).upper()!='RUB' or type(row.get('paid')) is not bool):
            raise APIError('invalid_external_item')
        ids.add(number); lines.add(line)
        status=row.get('status')
        if row.get('result') is not None and not isinstance(row['result'],dict):
            raise APIError('invalid_external_result')
        if status not in ITEM_STATUSES: issues.append('unknown_item_status')
        rows.append({'purchase_id':number,'line_id':line,'quantity':quantity,'cost':amount(row.get('price')),
            'status':status if status in ITEM_STATUSES else 'unknown','paid':row['paid'],'result':row.get('result')})
    charged=amount(payload.get('charged_total'))
    quoted=amount(payload.get('quoted_total'))
    if sum((row['cost'] for row in rows),Decimal(0))!=charged: issues.append('amount_mismatch')
    if payload['unconfirmed_items'] or payload.get('status')=='partial': issues.append('partial_unconfirmed')
    if any(row['status']=='cancelled' for row in rows): issues.append('refund_unconfirmed')
    requested=payload.get('requested')
    if requested is not None and (type(requested) is not int or requested<sum(row['quantity'] for row in rows)):
        raise APIError('invalid_external_order')
    if requested is not None and requested>sum(row['quantity'] for row in rows) and payload.get('status')!='failed': issues.append('missing_items')
    if payload.get('status')=='failed' and (rows or charged): issues.append('failed_with_charges')
    created=payload.get('created_at')
    if created is not None and (type(created) is not int or not 0<created<253402300799):
        raise APIError('invalid_order_timestamp')
    return {'order_id':identity,'client_order_id':client_id,'status':payload.get('status') if payload.get('status') in ORDER_STATUSES else 'unknown',
        'charged_total':charged,'quoted_total':quoted,'items':rows,'issues':sorted(set(issues)),
        'occurred_at':datetime.fromtimestamp(created,tz=timezone.utc) if created is not None else None,
        'complete':bool(rows) and not issues and payload.get('status') in ('completed','finished')
            and all(row['status'] in SUCCESS and row['result'] is not None for row in rows)}
