"""Гибридные закупки: документированные фикстуры, отдельная БД, фиктивный API."""
from decimal import Decimal
from unittest.mock import patch
from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import TestCase, SimpleTestCase, override_settings
from django.test import TransactionTestCase
from .models import Supplier, DigitalOrder, SupplierPurchase, BalanceMovement, DigitalBot, SupplierMessage, OrderReference
from django.utils import timezone
from digital_prices.api import APIError


def response(order_id='ov2_test', numbers=(6001,), status='completed', price='100', **extra):
    return {'ok':True, 'order_id':order_id, 'client_order_id':'external-test', 'status':status,
        'currency':'rub', 'quoted_total':str(Decimal(price)*len(numbers)),
        'charged_total':str(Decimal(price)*len(numbers)), 'unconfirmed_items':[],
        'items':[{'line_id':f'line_{index}', 'purchase_id':number, 'price':price,
                  'currency':'rub', 'quantity':1, 'status':'completed', 'paid':False,
                  'result':{'data':'SYNTHETIC-SECRET'}} for index,number in enumerate(numbers)], **extra}


class ContractTests(SimpleTestCase):
    def test_price_is_total_of_batch_not_unit_price(self):
        from .api_contract import order_snapshot
        data=response()
        data['items'][0]['quantity']=3
        result=order_snapshot(data)
        self.assertEqual(result['charged_total'],Decimal('100'))
        self.assertEqual(result['items'][0]['quantity'],3)

    def test_duplicate_identity_and_float_money_fail_closed(self):
        from .api_contract import order_snapshot
        from digital_prices.api import APIError
        for data in (response(numbers=(6001,6001)),response(price=100.1)):
            with self.assertRaises(APIError): order_snapshot(data)

    def test_documented_page_requires_boolean_has_more_and_expected_page(self):
        from .api_contract import order_page
        from digital_prices.api import APIError
        self.assertEqual(order_page({'orders':[],'page':1,'has_more':False},1),([],False))
        with self.assertRaises(APIError): order_page({'orders':[],'page':2,'has_more':False},1)


@override_settings(DIGITAL_PURCHASE_SYNC_AVAILABLE=True)
class ImportTests(TestCase):
    def setUp(self):
        from .api_models import PurchaseSyncConfig
        self.enterContext(patch('digital_sales.crypto.cipher',return_value=Fernet(Fernet.generate_key())))
        self.user=get_user_model().objects.create_superuser(username='hybrid')
        self.supplier=Supplier.objects.create(name='Synthetic',chat_ids=[-123],sender_ids=[55])
        DigitalBot.objects.update_or_create(pk=1,defaults={'enabled':True})
        self.sequence=0
        self.config=PurchaseSyncConfig.objects.create(supplier=self.supplier,enabled=True,
            numbers_verified=True,identity_evidence='Подтверждено синтетическим контрактом', actor=self.user)

    def test_new_purchase_and_repeated_response_have_one_expense_and_no_debit(self):
        from .api_import import apply_order
        from .api_models import ExternalOrder, ExternalPurchase
        apply_order(self.config.pk,response())
        apply_order(self.config.pk,response())
        self.assertEqual(ExternalOrder.objects.count(),1)
        self.assertEqual(ExternalPurchase.objects.count(),1)
        self.assertEqual(DigitalOrder.objects.count(),1)
        self.assertEqual(SupplierPurchase.objects.count(),1)
        self.assertFalse(BalanceMovement.objects.exists())

    def test_unverified_number_semantics_do_not_create_second_financial_record(self):
        from .api_import import apply_order
        self.config.numbers_verified=False
        self.config.save(update_fields=['numbers_verified'])
        apply_order(self.config.pk,response())
        self.assertFalse(SupplierPurchase.objects.exists())
        self.assertFalse(BalanceMovement.objects.exists())

    def telegram(self,text,edit=None):
        from .ingestion import accept_update
        self.sequence+=1
        message={'chat':{'id':-123,'type':'supergroup'},'from':{'id':55,'is_bot':True},
            'date':int(timezone.now().timestamp()),'message_id':edit or self.sequence,'text':text}
        if edit: message['edit_date']=int(timezone.now().timestamp())+self.sequence
        return accept_update({'update_id':self.sequence,'edited_message' if edit else 'message':message})

    def checklist(self,number='6001',price='100',status='✅ Выполнено'):
        return f'Чек-лист заказа\n● Подписка · {price} руб | #{number}\nСтатус: {status}\nИтого: {price} руб'

    def test_telegram_first_missing_composition_and_cost_is_enriched(self):
        from .api_import import apply_order
        order=self.telegram('⏳ Заказ #6001 принят в работу!')
        apply_order(self.config.pk,response())
        order.refresh_from_db()
        self.assertEqual(DigitalOrder.objects.count(),1)
        self.assertEqual(order.cost,Decimal('100'))
        self.assertTrue(order.items)
        self.assertEqual(order.state,'ready')
        self.assertFalse(BalanceMovement.objects.exists())

    def test_telegram_queue_gets_confirmed_status_from_api(self):
        from .api_import import apply_order
        order=self.telegram(self.checklist(status='🕐 В очереди'))
        apply_order(self.config.pk,response())
        order.refresh_from_db()
        self.assertTrue(order.checklist_received and order.goods_received)
        self.assertEqual(order.state,'ready')
        self.assertEqual(SupplierPurchase.objects.count(),1)

    def test_group_telegram_expense_is_reused_for_multiple_api_purchases(self):
        from .api_import import apply_order
        text='Чек-лист заказа\n● A · 100 руб | #6001\n● B · 100 руб | #6002\nСтатус: ✅ Выполнено\nИтого: 200 руб'
        order=self.telegram(text)
        apply_order(self.config.pk,response(numbers=(6001,6002)))
        self.assertEqual(DigitalOrder.objects.count(),1)
        self.assertEqual(SupplierPurchase.objects.get().amount,Decimal('200'))
        self.assertEqual(set(order.api_purchases.values_list('accounted_purchase_id',flat=True)),{order.purchase.pk})

    def test_api_first_then_telegram_does_not_duplicate_expense(self):
        from .api_import import apply_order
        apply_order(self.config.pk,response())
        order=self.telegram(self.checklist())
        self.assertEqual(DigitalOrder.objects.count(),1)
        self.assertEqual(SupplierPurchase.objects.count(),1)
        self.assertEqual(order.items[0]['name'],'Подписка')
        self.assertFalse(BalanceMovement.objects.exists())

    def test_group_receipt_can_cover_positions_from_several_external_orders(self):
        from .api_import import apply_order,has_open_conflict
        order=self.telegram('Чек-лист заказа\n● A · 100 руб | #6001\n● B · 100 руб | #6002\nСтатус: ✅ Выполнено\nИтого: 200 руб')
        apply_order(self.config.pk,response(order_id='ov2_a',numbers=(6001,)))
        apply_order(self.config.pk,response(order_id='ov2_b',numbers=(6002,)))
        apply_order(self.config.pk,response(order_id='ov2_a',numbers=(6001,)))
        order.refresh_from_db()
        self.assertFalse(has_open_conflict(order))
        self.assertEqual(order.state,'ready')
        self.assertEqual(SupplierPurchase.objects.count(),1)
        self.assertEqual(order.purchase.api_coverage.count(),2)

    def test_separate_telegram_checklists_can_cover_parts_of_one_api_order(self):
        from .api_import import apply_order
        from .api_models import ApiConflict
        apply_order(self.config.pk,response(numbers=(6001,6002)))
        self.telegram(self.checklist(number='6001'))
        self.telegram(self.checklist(number='6002'))
        order=DigitalOrder.objects.get()
        self.assertEqual(len(order.items),2)
        self.assertEqual(sum((Decimal(row['cost']) for row in order.items),Decimal(0)),order.cost)
        self.assertFalse(ApiConflict.objects.exists())
        self.assertEqual(SupplierPurchase.objects.count(),1)

    def test_temporary_status_and_cost_disagreements_resolve_without_repricing(self):
        from .api_import import apply_order
        from .api_models import ApiConflict,ApiObservation
        order=self.telegram(self.checklist())
        self.telegram('✅ Ваш заказ #6001 готов!')
        pending=response(status='accepted'); pending['items'][0].update(status='processing',result=None)
        apply_order(self.config.pk,pending)
        apply_order(self.config.pk,response())
        order.refresh_from_db()
        self.assertEqual(order.state,'ready')
        apply_order(self.config.pk,response(price='135'))
        apply_order(self.config.pk,response())
        self.assertFalse(ApiConflict.objects.filter(resolved_at__isnull=True).exists())
        self.assertEqual(SupplierPurchase.objects.get().amount,Decimal('100'))
        self.assertEqual(ApiObservation.objects.count(),3)

    def test_returning_cost_disagreement_reopens_automatically_closed_conflict(self):
        from .api_import import apply_order,has_open_conflict
        from .api_models import ApiConflict
        apply_order(self.config.pk,response())
        order=DigitalOrder.objects.get()
        apply_order(self.config.pk,response(price='135'))
        apply_order(self.config.pk,response())
        self.assertFalse(has_open_conflict(order))
        apply_order(self.config.pk,response(price='135'))
        self.assertTrue(has_open_conflict(order))
        self.assertEqual(ApiConflict.objects.filter(kind='cost_mismatch').count(),1)
        self.assertEqual(SupplierPurchase.objects.get().amount,Decimal('100'))

    def test_edited_telegram_does_not_repeat_or_overwrite_confirmed_api_cost(self):
        from .api_import import apply_order
        from .api_models import ApiConflict
        apply_order(self.config.pk,response())
        order=self.telegram(self.checklist())
        self.telegram(self.checklist(price='200'),edit=1)
        order.refresh_from_db()
        self.assertEqual(order.cost,Decimal('100'))
        self.assertEqual(SupplierPurchase.objects.get().amount,Decimal('100'))
        self.assertTrue(ApiConflict.objects.filter(kind='telegram_cost_mismatch').exists())

    def test_unknown_status_goes_to_review_without_invented_completion(self):
        from .api_import import apply_order
        apply_order(self.config.pk,response(status='future_unknown'))
        order=DigitalOrder.objects.get()
        self.assertEqual(order.state,'review')
        self.assertFalse(order.goods_received)

    def test_identical_name_cost_and_time_are_not_automatic_identity(self):
        from .api_import import apply_order
        self.telegram(self.checklist(number='7000'))
        apply_order(self.config.pk,response())
        self.assertEqual(DigitalOrder.objects.count(),2)
        self.assertEqual(SupplierPurchase.objects.count(),2)

    def test_purchase_id_cannot_belong_to_two_external_orders(self):
        from .api_import import apply_order
        from .api_models import ApiConflict, ExternalPurchase
        apply_order(self.config.pk,response())
        apply_order(self.config.pk,response(order_id='ov2_other'))
        self.assertEqual(ExternalPurchase.objects.count(),1)
        self.assertEqual(SupplierPurchase.objects.count(),1)
        self.assertTrue(ApiConflict.objects.filter(kind='purchase_identity_conflict').exists())

    def test_cost_mismatch_preserves_confirmed_telegram_expense(self):
        from .api_import import apply_order
        order=self.telegram(self.checklist())
        apply_order(self.config.pk,response(price='200'))
        order.refresh_from_db()
        self.assertEqual(order.cost,Decimal('100'))
        self.assertEqual(order.state,'review')
        self.assertEqual(SupplierPurchase.objects.get().amount,Decimal('100'))

    def test_ready_telegram_and_processing_api_preserve_status_conflict(self):
        from .api_import import apply_order
        from .api_models import ApiConflict
        order=self.telegram(self.checklist())
        self.telegram('✅ Ваш заказ #6001 готов!')
        data=response(status='accepted')
        data['items'][0].update(status='processing',result=None)
        apply_order(self.config.pk,data)
        order.refresh_from_db()
        self.assertTrue(ApiConflict.objects.filter(kind='status_mismatch').exists())
        self.assertTrue(order.goods_received)
        self.assertEqual(SupplierPurchase.objects.count(),1)

    def test_active_status_updates_after_worker_restart_reuse_expense(self):
        from .api_import import apply_order
        data=response(status='accepted')
        data['items'][0].update(status='queued',result=None)
        apply_order(self.config.pk,data)
        self.assertEqual(DigitalOrder.objects.get().state,'goods')
        apply_order(self.config.pk,response())
        self.assertEqual(DigitalOrder.objects.get().state,'ready')
        self.assertEqual(SupplierPurchase.objects.count(),1)

    def test_quantity_is_not_multiplied_into_group_cost(self):
        from .api_import import apply_order
        data=response(); data['items'][0]['quantity']=3
        apply_order(self.config.pk,data)
        self.assertEqual(SupplierPurchase.objects.get().amount,Decimal('100'))

    def test_partial_and_cancelled_are_not_treated_as_fully_completed(self):
        from .api_import import apply_order
        data=response(status='finished'); data['items'][0]['status']='cancelled'
        apply_order(self.config.pk,data)
        self.assertFalse(DigitalOrder.objects.get().goods_received)
        self.assertFalse(BalanceMovement.objects.exists())

    def test_changed_api_cost_never_reprices_completed_sale(self):
        from .api_import import apply_order
        from .services import manual_sale,complete_sale
        from .models import Buyer
        from catalog.models import SystemProduct
        import uuid
        SystemProduct.objects.get_or_create(kind='DIGITAL_PRODUCT')
        buyer=Buyer.objects.create(name='Buyer')
        sale=manual_sale(actor=self.user,supplier_id=self.supplier.pk,buyer_id=buyer.pk,
            items=[{'name':'Подписка','cost':'100','number':'6001'}],price='120',numbers=['6001'],creation_key=uuid.uuid4())
        complete_sale(actor=self.user,sale_id=sale.pk)
        before=list(BalanceMovement.objects.values_list('pk','delta'))
        apply_order(self.config.pk,response(price='200'))
        sale.refresh_from_db()
        self.assertEqual(sale.custom_items.get().unit_cost_snapshot,Decimal('100'))
        self.assertEqual(sale.total_amount,Decimal('120'))
        self.assertEqual(list(BalanceMovement.objects.values_list('pk','delta')),before)

    def test_results_and_originals_are_encrypted_and_not_in_notifications(self):
        from .api_import import apply_order
        from .api_models import ApiObservation,ExternalPurchase
        from .models import Notification
        apply_order(self.config.pk,response())
        self.assertNotIn('SYNTHETIC-SECRET',ApiObservation.objects.get().encrypted_payload)
        self.assertNotIn('SYNTHETIC-SECRET',ExternalPurchase.objects.get().encrypted_result)
        self.assertFalse(Notification.objects.filter(text__contains='SYNTHETIC-SECRET').exists())

    @override_settings(DIGITAL_PURCHASE_SYNC_AVAILABLE=False)
    def test_feature_off_does_not_query_new_tables_or_break_telegram(self):
        from .api_worker import sync_one
        with self.assertNumQueries(0): self.assertFalse(sync_one())
        order=self.telegram(self.checklist())
        self.assertEqual(order.cost,Decimal('100'))


@override_settings(DIGITAL_PURCHASE_SYNC_AVAILABLE=True)
class WorkerTests(TestCase):
    setUp=ImportTests.setUp

    def run_job(self,client):
        from .api_worker import sync_one
        self.config.next_at=None
        self.config.save(update_fields=['next_at'])
        return sync_one(config_id=self.config.pk,client_factory=lambda **kwargs: client)

    def test_pagination_duplicate_orders_and_resumed_worker(self):
        from unittest.mock import Mock
        from .api_models import ExternalOrder
        client=Mock()
        client.orders.side_effect=[{'orders':[{'order_id':'ov2_test'}],'page':1,'has_more':True},
            {'orders':[{'order_id':'ov2_test'},{'order_id':'ov2_second'}],'page':2,'has_more':False}]
        client.order.return_value=response()
        for _ in range(3):
            self.run_job(client)
            self.config.refresh_from_db()
        self.assertEqual(ExternalOrder.objects.count(),2)
        self.assertEqual(SupplierPurchase.objects.count(),1)
        self.assertIsNotNone(self.config.history_completed_at)
        client.purchase.assert_not_called()

    def test_no_manual_orders_in_api_keeps_telegram_available(self):
        from unittest.mock import Mock
        from .ingestion import accept_update
        client=Mock(); client.orders.return_value={'orders':[],'page':1,'has_more':False}
        self.run_job(client)
        order=accept_update({'update_id':1,'message':{'message_id':1,'date':int(timezone.now().timestamp()),
            'chat':{'id':-123,'type':'supergroup'},'from':{'id':55},'text':'⏳ Заказ #7000 принят в работу!'}})
        self.assertEqual(list(order.references.values_list('number',flat=True)),['7000'])

    def test_concurrent_claim_is_exclusive_and_expired_lease_recovers(self):
        from .api_worker import claim
        from datetime import timedelta
        first=claim(self.config.pk)
        self.assertIsNotNone(first)
        self.assertIsNone(claim(self.config.pk))
        self.config.lease_until=timezone.now()-timedelta(seconds=1)
        self.config.save(update_fields=['lease_until'])
        second=claim(self.config.pk)
        self.assertNotEqual(first.lease_owner,second.lease_owner)

    def test_lost_lease_during_network_does_not_import_or_buy(self):
        from unittest.mock import Mock
        client=Mock()
        def disable(**kwargs):
            self.config.enabled=False
            self.config.save(update_fields=['enabled'])
            return {'orders':[{'order_id':'ov2_test'}],'page':1,'has_more':False}
        client.orders.side_effect=disable
        self.run_job(client)
        self.assertFalse(SupplierPurchase.objects.exists())
        self.assertFalse(DigitalOrder.objects.exists())
        client.purchase.assert_not_called()

    def test_error_is_sanitized_and_retry_is_saved(self):
        from unittest.mock import Mock
        client=Mock(); client.orders.side_effect=APIError('network_timeout',30)
        self.run_job(client)
        self.config.refresh_from_db()
        self.assertEqual(self.config.error_category,'network_timeout')
        self.assertIsNotNone(self.config.next_at)
        self.assertIsNone(self.config.lease_owner)

    def test_active_order_is_polled_again_without_a_changed_list(self):
        from unittest.mock import Mock
        from .api_import import apply_order
        from .api_models import ExternalOrder
        data=response(status='accepted'); data['items'][0].update(status='queued',result=None)
        apply_order(self.config.pk,data)
        external=ExternalOrder.objects.get(); external.next_at=None; external.save(update_fields=['next_at'])
        self.config.phase=1; self.config.save(update_fields=['phase'])
        client=Mock(); client.order.return_value=response()
        self.run_job(client)
        self.assertEqual(DigitalOrder.objects.get().state,'ready')
        self.assertEqual(SupplierPurchase.objects.count(),1)

    def test_worker_uses_existing_provider_gate_and_only_get_requests(self):
        from unittest.mock import Mock
        from digital_prices.models import ProviderGate
        from digital_prices.provider import ProviderClient
        from .api_worker import sync_one
        session=Mock(); answer=Mock(status_code=200,content=b'{}')
        answer.json.return_value={'orders':[],'page':1,'has_more':False}
        session.request.return_value=answer
        sync_one(config_id=self.config.pk,client_factory=lambda **kwargs: ProviderClient('synthetic',session=session,**kwargs))
        self.assertEqual(len(ProviderGate.objects.get(pk=1).requests_at),1)
        self.assertEqual(session.request.call_args.args[0],'GET')

    def test_manual_and_active_checks_precede_initial_history_details(self):
        from unittest.mock import Mock
        from .api_models import ExternalOrder
        from datetime import timedelta
        old=ExternalOrder.objects.create(supplier=self.supplier,external_id='ov2_history',next_at=timezone.now()-timedelta(days=1))
        active=ExternalOrder.objects.create(supplier=self.supplier,external_id='ov2_active',poll_priority=10,next_at=timezone.now())
        self.config.phase=1; self.config.save(update_fields=['phase'])
        client=Mock(); client.order.return_value=response(order_id='ov2_active')
        self.run_job(client)
        client.order.assert_called_once_with('ov2_active')

    def test_invalid_detail_keeps_encrypted_original_and_never_creates_expense(self):
        from unittest.mock import Mock
        from .api_models import ExternalOrder,ApiObservation
        ExternalOrder.objects.create(supplier=self.supplier,external_id='ov2_test',next_at=timezone.now())
        self.config.phase=1; self.config.save(update_fields=['phase'])
        data=response(); data['charged_total']='not-a-number'
        client=Mock(); client.order.return_value=data
        self.run_job(client)
        self.assertFalse(SupplierPurchase.objects.exists())
        self.assertEqual(ApiObservation.objects.count(),1)
        self.assertNotIn('SYNTHETIC-SECRET',ApiObservation.objects.get().encrypted_payload)


from digital_shop.test_checkout import ShopFixture

@override_settings(DIGITAL_PURCHASE_SYNC_AVAILABLE=True)
class StoreCompatibilityTests(ShopFixture,TestCase):
    def setUp(self):
        super().setUp()
        from .api_models import PurchaseSyncConfig
        self.sync=PurchaseSyncConfig.objects.create(supplier=self.supplier,enabled=True,numbers_verified=True,
            actor=self.user,identity_evidence='Подтверждено синтетическим сопоставлением')

    def test_own_intent_is_only_observed_and_owned_by_original_executor(self):
        from .api_import import apply_order
        from digital_shop.execution import reconcile
        intent=self.claim(self.reserved())
        payload=self.response(intent,status='accepted',line_status='queued',result={})
        apply_order(self.sync.pk,payload)
        self.assertFalse(DigitalOrder.objects.exists())
        self.assertFalse(SupplierPurchase.objects.exists())
        reconcile(intent,payload)
        self.assertEqual(SupplierPurchase.objects.count(),1)

    def test_discovered_own_order_is_read_instead_of_repeating_post(self):
        from .api_import import apply_order
        from digital_shop.execution import process_one
        from digital_prices.models import Integration
        from unittest.mock import Mock
        intent=self.reserved()
        payload=self.response(intent)
        apply_order(self.sync.pk,payload)
        Integration.objects.update_or_create(pk=1,defaults={'enabled':True,'encrypted_key':'synthetic'})
        client=Mock(); client.order.return_value=payload
        with patch('integrations.crypto.decrypt_secret',return_value='synthetic-key'):
            process_one(client_factory=Mock(return_value=client))
        client.purchase.assert_not_called()
        client.order.assert_called_once_with(payload['order_id'])
        self.assertEqual(SupplierPurchase.objects.count(),1)
        apply_order(self.sync.pk,payload)
        self.assertEqual(SupplierPurchase.objects.count(),1)

    def test_known_single_telegram_purchase_is_adopted_without_duplicate_expense(self):
        from digital_shop.execution import reconcile
        intent=self.claim(self.reserved())
        payload=self.response(intent,status='accepted',line_status='queued',result={})
        number=str(payload['items'][0]['purchase_id'])
        order=DigitalOrder.objects.create(supplier=self.supplier,cost='100',items=[{'name':'Game','cost':'100','number':number}],
            checklist_received=True,state='goods')
        OrderReference.objects.create(supplier=self.supplier,order=order,number=number)
        SupplierPurchase.objects.create(order=order,amount='100',occurred_at=timezone.now())
        reconcile(intent,payload)
        line=intent.lines.get()
        self.assertEqual(line.digital_order_id,order.pk)
        self.assertEqual(DigitalOrder.objects.count(),1)
        self.assertEqual(SupplierPurchase.objects.count(),1)
        self.assertEqual(self.supplier.balance,Decimal('900'))

    def test_group_telegram_message_links_several_existing_shop_lines(self):
        from digital_shop import services,execution
        from digital_shop.models import CartLine
        cart=services.open_cart(self.access)
        cart=services.add(self.access,cart.pk,cart.revision,self.product.pk)
        CartLine.objects.create(cart=cart,product=self.product,quantity=1)
        cart=self.quote(cart)
        intent=self.claim(services.confirm(self.access,cart.pk,cart.revision))
        rows=[{'line_id':line.line_id,'purchase_id':90000+line.pk,'status':'queued','paid':False,
            'price':'100','currency':'rub','result':None} for line in intent.lines.all()]
        payload={'ok':True,'order_id':'ov2_group','client_order_id':intent.client_order_id,'currency':'rub',
            'quoted_total':'200','charged_total':'200','status':'accepted','unconfirmed_items':[],'items':rows}
        execution.reconcile(intent,payload)
        self.supplier.chat_ids=[-123]; self.supplier.sender_ids=[55]; self.supplier.save()
        text='Чек-лист заказа\n'+'\n'.join(f'● Item · 100 руб | #{row["purchase_id"]}' for row in rows)+'\nСтатус: ✅ Выполнено\nИтого: 200 руб'
        from .ingestion import accept_update
        order=accept_update({'update_id':1,'message':{'message_id':1,'date':int(timezone.now().timestamp()),
            'chat':{'id':-123,'type':'supergroup'},'from':{'id':55},'text':text}})
        self.assertIsNotNone(order)
        self.assertEqual(SupplierMessage.objects.get().order_links.count(),2)
        self.assertEqual(SupplierPurchase.objects.count(),2)

    def test_telegram_group_first_is_covered_once_after_shop_line_adoption(self):
        from digital_shop import services,execution
        from digital_shop.models import CartLine
        cart=services.open_cart(self.access); cart=services.add(self.access,cart.pk,cart.revision,self.product.pk)
        CartLine.objects.create(cart=cart,product=self.product,quantity=1)
        cart=self.quote(cart); intent=self.claim(services.confirm(self.access,cart.pk,cart.revision))
        rows=[{'line_id':line.line_id,'purchase_id':90000+line.pk,'status':'queued','paid':False,
            'price':'100','currency':'rub','result':None} for line in intent.lines.all()]
        original=DigitalOrder.objects.create(supplier=self.supplier,cost='200',checklist_received=True,
            items=[{'name':'Game','cost':'100','number':str(row['purchase_id'])} for row in rows])
        for row in rows: OrderReference.objects.create(supplier=self.supplier,order=original,number=str(row['purchase_id']))
        receipt=SupplierPurchase.objects.create(order=original,amount='200',occurred_at=timezone.now())
        payload={'ok':True,'order_id':'ov2_group','client_order_id':intent.client_order_id,'currency':'rub',
            'quoted_total':'200','charged_total':'200','status':'accepted','unconfirmed_items':[],'items':rows}
        execution.reconcile(intent,payload)
        self.assertEqual(SupplierPurchase.objects.count(),1)
        self.assertEqual(receipt.api_coverage.count(),2)
        self.assertEqual(self.supplier.balance,Decimal('800'))
        original.refresh_from_db()
        self.assertTrue(original.processing_stopped)
        self.assertFalse(original.references.exists())

    def test_completed_manual_sale_is_not_charged_or_created_again(self):
        from .services import manual_sale,complete_sale
        from digital_shop.execution import reconcile
        from digital_shop.models import BalanceHold,ResultDelivery
        from sales.models import Sale
        import uuid
        intent=self.claim(self.reserved())
        payload=self.response(intent)
        number=str(payload['items'][0]['purchase_id'])
        sale=manual_sale(actor=self.user,supplier_id=self.supplier.pk,buyer_id=self.buyer.pk,
            items=[{'name':'Game','cost':'100','number':number}],price='120',numbers=[number],creation_key=uuid.uuid4())
        complete_sale(actor=self.user,sale_id=sale.pk)
        before=list(BalanceMovement.objects.values_list('pk','delta'))
        reconcile(intent,payload)
        self.assertEqual(Sale.objects.count(),1)
        self.assertEqual(list(BalanceMovement.objects.values_list('pk','delta')),before)
        self.assertEqual(BalanceHold.objects.get(intent=intent).remaining,Decimal(0))
        self.assertFalse(ResultDelivery.objects.exists())


@override_settings(DIGITAL_PURCHASE_SYNC_AVAILABLE=True)
class AdministrationTests(TestCase):
    setUp=ImportTests.setUp

    def test_cent_coverage_of_aliased_group_is_compared_as_decimal(self):
        from .api_import import apply_order,unidentified_expenses
        from .api_admin import manual_match
        external=apply_order(self.config.pk,response(numbers=(6001,6002,6003),price='0.10'))
        target=DigitalOrder.objects.create(supplier=self.supplier)
        manual_match(actor=self.user,external_id=external.pk,order_id=target.pk,fingerprint=external.fingerprint,
            reason='Сверено точное соответствие всей группы закупок')
        self.assertFalse(unidentified_expenses(self.supplier.pk).exists())
        apply_order(self.config.pk,response(order_id='ov2_next',numbers=(6004,),price='0.10'))
        self.assertEqual(SupplierPurchase.objects.count(),2)

    def test_manual_fulfillment_of_relinked_expense_does_not_create_second_receipt(self):
        from .api_import import apply_order
        from .api_admin import manual_match
        from .ingestion import confirm_fulfillment,correct_checklist
        external=apply_order(self.config.pk,response())
        target=DigitalOrder.objects.create(supplier=self.supplier)
        manual_match(actor=self.user,external_id=external.pk,order_id=target.pk,fingerprint=external.fingerprint,
            reason='Проверены исходные сообщения об одной закупке')
        target.refresh_from_db()
        target.goods_received=False; target.state='goods'; target.save(update_fields=['goods_received','state'])
        result=confirm_fulfillment(actor=self.user,order_id=target.pk,revision=target.revision)
        correct_checklist(actor=self.user,order_id=target.pk,revision=result.revision,items=result.items,
            reason='Тот же состав подтверждён сотрудником',goods_confirmed=True)
        self.assertEqual(SupplierPurchase.objects.count(),1)

    def test_old_receipt_without_number_requires_explicit_mapping_or_distinct_decision(self):
        from .api_import import apply_order
        from .api_admin import confirm_distinct
        from .api_models import ApiConflict
        original=DigitalOrder.objects.create(supplier=self.supplier,cost='100')
        SupplierPurchase.objects.create(order=original,amount='100',occurred_at=timezone.now())
        external=apply_order(self.config.pk,response())
        self.assertEqual(SupplierPurchase.objects.count(),1)
        issue=ApiConflict.objects.get(kind='unidentified_legacy_expense')
        confirm_distinct(actor=self.user,conflict_id=issue.pk,fingerprint=external.fingerprint,
            reason='Оператор проверил исходники: это отдельная новая закупка')
        confirm_distinct(actor=self.user,conflict_id=issue.pk,fingerprint=external.fingerprint,
            reason='Повтор нажатия той же подтверждённой операции')
        self.assertEqual(SupplierPurchase.objects.count(),2)
        self.assertFalse(BalanceMovement.objects.exists())

    def test_api_cost_correction_is_explicit_idempotent_and_before_sale_only(self):
        from .api_import import apply_order
        from .api_admin import accept_api_cost
        from .api_models import ApiConflict
        apply_order(self.config.pk,response())
        external=apply_order(self.config.pk,response(price='135'))
        issue=ApiConflict.objects.get(kind='cost_mismatch')
        accept_api_cost(actor=self.user,conflict_id=issue.pk,fingerprint=external.fingerprint,
            reason='Проверен расход поставщика, подтверждена новая сумма API')
        accept_api_cost(actor=self.user,conflict_id=issue.pk,fingerprint=external.fingerprint,
            reason='Повтор того же ручного решения')
        self.assertEqual(SupplierPurchase.objects.get().amount,Decimal('135'))
        self.assertEqual(DigitalOrder.objects.get().cost,Decimal('135'))
        self.assertFalse(BalanceMovement.objects.exists())

    def test_explicit_manual_match_works_without_assuming_equal_number_formats(self):
        from .api_import import apply_order
        from .api_admin import manual_match
        from .api_models import ExternalOrder
        self.config.numbers_verified=False; self.config.save(update_fields=['numbers_verified'])
        target=DigitalOrder.objects.create(supplier=self.supplier)
        OrderReference.objects.create(supplier=self.supplier,order=target,number='TG-123')
        external=apply_order(self.config.pk,response())
        manual_match(actor=self.user,external_id=external.pk,order_id=target.pk,
            fingerprint=external.fingerprint,reason='Оператор проверил оригиналы и внешние идентификаторы')
        self.assertEqual(SupplierPurchase.objects.count(),1)
        self.assertEqual(target.api_purchases.count(),1)
        self.assertEqual(target.api_purchases.get().match_method,'manual')
        self.assertFalse(BalanceMovement.objects.exists())

    def test_mapping_two_already_accounted_sources_requires_separate_correction(self):
        from .api_import import apply_order
        from .api_admin import manual_match
        from django.core.exceptions import ValidationError
        external=apply_order(self.config.pk,response())
        target=DigitalOrder.objects.create(supplier=self.supplier,cost='100')
        SupplierPurchase.objects.create(order=target,amount='100',occurred_at=timezone.now())
        before=list(SupplierPurchase.objects.values_list('pk','amount'))
        with self.assertRaises(ValidationError):
            manual_match(actor=self.user,external_id=external.pk,order_id=target.pk,
                fingerprint=external.fingerprint,reason='Два исходника проверены оператором')
        self.assertEqual(list(SupplierPurchase.objects.values_list('pk','amount')),before)

    def test_retaining_existing_accounting_requires_financial_permission(self):
        from .api_import import apply_order
        from .api_admin import keep_existing
        from .api_models import ApiConflict
        from django.core.exceptions import PermissionDenied
        external=apply_order(self.config.pk,response(status='unknown'))
        issue=ApiConflict.objects.first()
        plain=get_user_model().objects.create_user(username='no-financial-permission')
        with self.assertRaises(PermissionDenied):
            keep_existing(actor=plain,conflict_id=issue.pk,reason='Проверены исходные сведения')
        before=list(BalanceMovement.objects.values_list('pk','delta'))
        keep_existing(actor=self.user,conflict_id=issue.pk,reason='Проверены исходные сведения; учёт оставлен без изменений')
        self.assertEqual(list(BalanceMovement.objects.values_list('pk','delta')),before)

    def test_http_permissions_and_results_are_not_exposed_by_get(self):
        from .api_import import apply_order
        from .api_models import ExternalPurchase
        from django.urls import reverse
        apply_order(self.config.pk,response())
        purchase=ExternalPurchase.objects.get()
        self.client.force_login(self.user)
        url=reverse('digital_sales:api_reveal',args=[purchase.pk])
        self.assertEqual(self.client.get(url).status_code,405)
        detail=self.client.get(reverse('digital_sales:api_order',args=[purchase.external_order_id]))
        self.assertEqual(detail.status_code,200)
        self.assertNotContains(detail,'SYNTHETIC-SECRET')
        secret=self.client.post(url)
        self.assertContains(secret,'SYNTHETIC-SECRET')
        self.assertIn('no-store',secret['Cache-Control'])
        plain=get_user_model().objects.create_user(username='unprivileged')
        self.client.force_login(plain)
        self.assertEqual(self.client.post(url).status_code,403)

    def test_rescan_has_no_financial_side_effect_or_new_purchase(self):
        from .api_import import apply_order
        from .api_admin import request_rescan
        from .api_models import ExternalOrder
        external=apply_order(self.config.pk,response())
        before=list(SupplierPurchase.objects.values_list('pk','amount'))
        request_rescan(actor=self.user,config_id=self.config.pk,external_id=external.pk,full=True)
        self.assertEqual(ExternalOrder.objects.count(),1)
        self.assertEqual(list(SupplierPurchase.objects.values_list('pk','amount')),before)


@override_settings(DIGITAL_PURCHASE_SYNC_AVAILABLE=True)
class ConcurrentImportTests(TransactionTestCase):
    setUp=ImportTests.setUp

    def test_real_sqlite_parallel_telegram_and_api_have_one_expense(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        from django.db import connections,close_old_connections
        from .api_import import apply_order
        from .ingestion import accept_update
        gate=threading.Barrier(2)
        def process(kind):
            close_old_connections()
            try:
                gate.wait(timeout=10)
                if kind=='api': apply_order(self.config.pk,response())
                else:
                    accept_update({'update_id':1,'message':{'message_id':1,'date':int(timezone.now().timestamp()),
                        'chat':{'id':-123,'type':'supergroup'},'from':{'id':55},
                        'text':'Чек-лист заказа\n● Game · 100 руб | #6001\nСтатус: ✅ Выполнено\nИтого: 100 руб'}})
            finally: connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as executor: list(executor.map(process,('api','telegram')))
        self.assertEqual(DigitalOrder.objects.count(),1)
        self.assertEqual(SupplierPurchase.objects.count(),1)
        self.assertFalse(BalanceMovement.objects.exists())
