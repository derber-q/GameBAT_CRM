"""Промежуточные фото услуги не подменяют реквизиты и не выдаются покупателю."""
import base64
import binascii
from io import BytesIO
import re
from django.core.exceptions import ObjectDoesNotExist
from django.views.decorators.debug import sensitive_variables
from PIL import Image
from .crypto import decrypt


@sensitive_variables()
def _photo(payload):
    kind=payload.get('file_kind')
    if kind is not None:
        return kind=='photo'
    # Старые записи не сохраняли тип Telegram. Проверяем реальные сохранённые
    # байты фото; произвольный документ без типа не объявляется скриншотом.
    file=payload.get('file') or {}
    if file.get('file_name') or file.get('mime_type'):
        return False
    attachments=payload.get('attachments') or []
    if not attachments:
        return False
    for attachment in attachments:
        encoded=attachment.get('data')
        if not isinstance(encoded,str) or len(encoded)>16*1024*1024:
            return False
        try:
            with Image.open(BytesIO(base64.b64decode(encoded,validate=True))) as image:
                if image.format not in ('JPEG','PNG','WEBP') or image.width*image.height>20000000:
                    return False
                image.verify()
        except (ValueError,OSError,binascii.Error,Image.DecompressionBombError):
            return False
    return True


@sensitive_variables()
def intermediate_service_photos(order,events,expected_accounts):
    if expected_accounts or not order.goods_received or not order.checklist_received or order.review_reason:
        return set()
    try:
        request=order.customer_request
    except ObjectDoesNotExist:
        return set()
    original=decrypt(request.encrypted_text)['text']
    code=r'\b(?:код(?:ы|ов|а)?|ключ(?:и|ей|а)?|code|key|voucher|gift)\b'
    # Резервные коды входа относятся к присланным данным существующего аккаунта,
    # а не к покупке цифрового ключа. Сам запрос «купить код» остаётся запрещён.
    description=re.sub(r'\bрезервн(?:ые|ых|ый|ого)\s+код(?:ы|ов|а)?\b|\bbackup\s+codes?\b','',original,flags=re.I)
    if (request.state in ('cancelled','changed') or request.digital_order_id!=order.pk
            or not re.search(r'аккаунт|\bакк\b',original,re.I)
            or not re.search(r'[^\s<>]+@[^\s<>]+\.[^\s<>]+',original)
            or re.search(r'нов(?:ый|ого|ом)\s+акк',original,re.I)
            or re.search(code,description,re.I)
            or any(re.search(code,row.get('name',''),re.I) for row in order.items)):
        return set()
    completions=[event for event in events if event.kind=='goods'
        and not event.forwarded and not event.parsed.get('unverified_forward')
        and event.sender_id in order.supplier.sender_ids and event.chat_id in order.supplier.chat_ids]
    if not completions:
        return set()
    from .request_results import LABEL,bare_account_pair
    skipped=set()
    for event in events:
        if (event.kind!='data' or event.forwarded or event.parsed.get('unverified_forward')
                or event.sender_id not in order.supplier.sender_ids or event.chat_id not in order.supplier.chat_ids
                or not any((ready.occurred_at,ready.pk)>(event.occurred_at,event.pk) for ready in completions)):
            continue
        payload=decrypt(event.encrypted_payload)
        text=payload.get('text','')
        if not LABEL.search(text) and not bare_account_pair(text) and _photo(payload):
            skipped.add(event.pk)
    return skipped
