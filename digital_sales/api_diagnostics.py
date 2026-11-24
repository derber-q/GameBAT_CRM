"""Отчёт покрытия: только GET, без импорта, выдачи результатов и финансовых действий."""
from .api_contract import order_page,order_snapshot
from digital_prices.api import APIError


def coverage(client,*,references=(),max_pages=5,details=True):
    if type(max_pages) is not int or not 1<=max_pages<=10000: raise APIError('invalid_page_limit')
    result={'pages':0,'history_complete':False,'external_orders':0,'purchase_ids':[],
        'numeric_candidates':[],'not_seen_references':[],'fields':[],'item_fields':[],
        'errors':[],'identity_semantics':'not_verified','manual_order_coverage':'not_confirmed',
        'note':'Совпадение чисел — кандидат для проверки, а не подтверждение равенства идентификаторов.'}
    seen,ids,fields,item_fields=set(),set(),set(),set()
    field_types,item_types={},{}
    try:
        for page in range(1,max_pages+1):
            rows,more=order_page(client.orders(page=page),page)
            result['pages']+=1
            for header in rows:
                identity=header['order_id']
                if identity in seen: continue
                seen.add(identity)
                payload=client.order(identity) if details else header
                if not isinstance(payload,dict): raise APIError('invalid_external_order')
                fields.update(payload.keys())
                for key,value in payload.items(): field_types.setdefault(key,set()).add(type(value).__name__)
                items=payload.get('items',[])
                if not isinstance(items,list): items=[]
                if isinstance(items,list):
                    for item in items:
                        if isinstance(item,dict):
                            item_fields.update(item.keys())
                            for key,value in item.items(): item_types.setdefault(key,set()).add(type(value).__name__)
                if details:
                    try:
                        snapshot=order_snapshot(payload)
                        if snapshot['order_id']!=identity: raise APIError('order_identity_conflict')
                        ids.update(row['purchase_id'] for row in snapshot['items'])
                    except APIError as exc:
                        result['errors'].append({'order_id':identity,'category':exc.category})
                else:
                    ids.update(str(row['purchase_id']) for row in items if isinstance(row,dict) and type(row.get('purchase_id')) is int)
            if not more:
                result['history_complete']=True
                break
    except APIError as exc:
        result['errors'].append({'category':exc.category})
    known={str(value) for value in references}
    result.update(external_orders=len(seen),purchase_ids=sorted(ids),numeric_candidates=sorted(ids&known),
        not_seen_references=sorted(known-ids),fields=sorted(fields),item_fields=sorted(item_fields))
    result['coverage_fraction']=f'{len(ids&known)}/{len(known)}' if known else 'Нет номеров для проверки'
    result['field_types']={key:sorted(values) for key,values in field_types.items()}
    result['item_field_types']={key:sorted(values) for key,values in item_types.items()}
    return result
