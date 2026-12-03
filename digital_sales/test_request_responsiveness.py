"""Команды не ждут рассылки карточек и фоновой сверки API; сеть подменена."""
from unittest.mock import Mock,patch
from contextlib import ExitStack
import threading,uuid
from django.core.exceptions import ValidationError
from django.test import TestCase
from . import test_customer_requests as requests_fixture,test_worker as worker_fixture
from . import request_delivery as delivery,request_service as service
from .request_models import CustomerRequestMessage
from .models import DigitalBot


class RequestQueueTests(TestCase):
    setUp=requests_fixture.CustomerWorkflowTests.setUp
    event=requests_fixture.CustomerWorkflowTests.event

    def test_new_order_prompt_precedes_older_staff_notifications(self):
        for index in range(20):
            service.enqueue('notice',f'old-staff-{index}',123,access=self.access,payload={'text':'Staff update'})
        self.event('/new_order')
        delivery.publish_one(self.client,self.owner)
        first=self.client.call.call_args.args[1]
        self.assertEqual(first['chat_id'],-999)
        self.assertIn('Опишите заказ',first['text'])
        self.assertEqual(CustomerRequestMessage.objects.filter(kind='notice',state='queued').count(),20)

    def test_drain_delivers_multiple_messages_with_one_owner(self):
        for index in range(4):
            service.enqueue('notice',f'staff-{index}',123,access=self.access,payload={'text':'Staff update'})
        renew=Mock()
        self.assertEqual(delivery.drain(self.client,self.owner,renew=renew,limit=3),3)
        self.assertEqual(self.client.call.call_count,3)
        self.assertEqual(renew.call_count,3)
        self.assertEqual(CustomerRequestMessage.objects.filter(state='queued').count(),1)

    def test_drain_obeys_time_budget(self):
        service.enqueue('notice','staff-budget',123,access=self.access,payload={'text':'Staff update'})
        with patch('digital_sales.request_delivery.monotonic',side_effect=[0,9]):
            self.assertEqual(delivery.drain(self.client,self.owner,budget=8),0)
        self.client.call.assert_not_called()


class PollingOrderTests(TestCase):
    setUp=worker_fixture.WorkerTests.setUp
    run_once=worker_fixture.WorkerTests.run_once

    def test_poll_precedes_background_api_and_its_validation_failure_does_not_block_poll(self):
        client=worker_fixture.FakeClient([])
        def fail_background(*args,**kwargs):
            self.assertTrue(any(method=='getUpdates' for method,_ in client.calls))
            raise ValidationError('Synthetic background configuration')
        with patch('digital_shop.telegram.process_one',side_effect=fail_background) as sync:
            self.run_once(client)
        sync.assert_called_once()
        self.assertTrue(any(method=='getUpdates' for method,_ in client.calls))
        self.bot.refresh_from_db()
        self.assertEqual(self.bot.error_category,'')
        self.assertIsNotNone(self.bot.last_success_at)

    def test_only_one_background_step_between_polls_and_all_steps_get_a_turn(self):
        from .worker import run_polling
        client=worker_fixture.FakeClient([])
        stop=threading.Event()
        original=client.call
        polls=0
        executed=[]
        def call(method,data=None):
            nonlocal polls
            if method=='getUpdates':
                polls+=1
                if polls==10:stop.set()
            return original(method,data)
        client.call=call
        targets=('digital_shop.telegram.process_one','digital_shop.execution.poll_orders',
                 'digital_sales.api_worker.sync_one','digital_shop.execution.process_one',
                 'digital_shop.execution.publish_result','digital_sales.chat_balances.process_command',
                 'digital_sales.chat_balances.publish_one','digital_prices.dispatch.publish_one',
                 'digital_sales.supplier_operations.process_pending')
        with ExitStack() as stack:
            for target in targets:
                def step(*args,_target=target,**kwargs):
                    executed.append((polls,_target))
                    return False
                stack.enter_context(patch(target,side_effect=step))
            run_polling(uuid.uuid4(),stop,client_factory=lambda _:client)
        self.assertEqual([number for number,_ in executed],list(range(1,10)))
        self.assertEqual([target for _,target in executed],list(targets))
