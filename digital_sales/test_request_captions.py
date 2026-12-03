"""В заявке используется подпись к фотографии; сама фотография поставщику не передаётся."""
from django.test import TestCase
from . import test_customer_requests as fixtures, request_delivery as delivery
from .request_models import CustomerRequest, CustomerRequestMessage, CustomerRequestPrompt
from .models import DigitalOrder, BalanceMovement
from .ingestion import accept_update
from .crypto import decrypt


class CaptionRequestTests(TestCase):
    setUp=fixtures.CustomerWorkflowTests.setUp
    event=fixtures.CustomerWorkflowTests.event

    def photo(self, caption=None, *, edit=None, sender=88):
        self.sequence+=1
        message={'message_id':edit or self.sequence,'chat':{'id':-999,'type':'group'},
                 'from':{'id':sender},'photo':[{'file_id':'SYNTHETIC-PHOTO','file_unique_id':'unique'}]}
        if caption is not None:message['caption']=caption
        update={'update_id':self.sequence,'edited_message' if edit else 'message':message}
        accept_update(update,owner=self.owner)
        return message['message_id']

    def test_caption_creates_request_and_queues_text_without_photo(self):
        self.event('/new_order')
        self.photo('Улучшение игры на существующем аккаунте. Логин: synthetic@example.invalid')
        request=CustomerRequest.objects.get()
        self.assertIn('Улучшение игры',decrypt(request.encrypted_text)['text'])
        outbound=decrypt(CustomerRequestMessage.objects.get(kind='supplier_order').encrypted_payload)
        self.assertIn('Улучшение игры',outbound['text'])
        self.assertNotIn('photo',outbound)
        self.assertNotIn('file',outbound)
        self.assertNotIn('SYNTHETIC-PHOTO',str(outbound))
        self.assertFalse(CustomerRequestPrompt.objects.get().active)
        self.assertFalse(DigitalOrder.objects.exists())
        self.assertFalse(BalanceMovement.objects.exists())
        self.event('Заказ принят?')
        self.assertEqual(CustomerRequest.objects.count(),1)

    def test_photo_without_caption_or_from_other_author_does_not_consume_prompt(self):
        self.event('/new_order')
        self.photo()
        self.photo('Чужой заказ',sender=99)
        self.assertFalse(CustomerRequest.objects.exists())
        self.assertTrue(CustomerRequestPrompt.objects.get().active)

    def test_editing_caption_updates_existing_request_instead_of_creating_second(self):
        self.event('/new_order')
        source=self.photo('Первое описание услуги')
        request=CustomerRequest.objects.get()
        self.photo('Исправленное описание услуги',edit=source)
        request.refresh_from_db()
        self.assertEqual(CustomerRequest.objects.count(),1)
        self.assertEqual(decrypt(request.encrypted_text)['text'],'Исправленное описание услуги')
        self.assertEqual(request.original_versions.count(),2)
