"""Тихое восстановление Telegram не скрывает длительный обрыв и поломку процесса."""
from datetime import timedelta
import uuid
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from .worker_models import WorkerController, WorkerProcess, WorkerService
from .worker_monitoring import monitoring_snapshot
from .worker_runtime import SERVICES


class TelegramAlertGraceTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        WorkerController.objects.create(mode='managed', heartbeat_at=self.now)

    def scenario(self, *, code='telegram_staff', error='network', since_success=30, **overrides):
        WorkerService.objects.all().delete()
        WorkerProcess.objects.all().delete()
        instance = uuid.uuid4()
        process = WorkerProcess.objects.create(instance=instance, pid=123, birth='synthetic', services=[code],
            heartbeat_at=self.now, progress_at=self.now, verified_at=self.now - timedelta(seconds=since_success),
            executor_at=self.now, ready=False, health_error=error)
        row = WorkerService.objects.create(code=code, expected='required', status='degraded',
            observed_at=self.now, heartbeat_at=self.now, stable_instance=instance,
            incident=uuid.uuid4(), incident_started_at=self.now - timedelta(seconds=10), **overrides)
        return process, row

    def snapshot(self, code='telegram_staff'):
        policy = dict.fromkeys(SERVICES, 'disabled')
        policy[code] = 'required'
        with patch('integrations.worker_monitoring.expected_services', return_value=policy):
            return monitoring_snapshot(now=self.now, include_queues=False)

    def test_short_transport_outages_are_visible_but_silent_for_all_bots(self):
        for code in ('telegram_staff', 'telegram_digital', 'telegram_opt'):
            for error in ('network', 'timeout', 'rate_limited', 'refused', 'invalid_response'):
                with self.subTest(code=code, error=error):
                    self.scenario(code=code, error=error)
                    data = self.snapshot(code)
                    row = next(item for item in data['services'] if item['code'] == code)
                    self.assertFalse(data['alarm'])
                    self.assertEqual(data['incidents'], [])
                    self.assertTrue(data['reconnecting'])
                    self.assertTrue(row['reconnecting'])
                    self.assertEqual(row['status'], 'degraded')
                    self.assertEqual(row['status_label'], 'Восстановление связи')
                    self.assertEqual(data['running_count'], 0)

    def test_five_minutes_without_success_raise_alarm_even_if_error_changes(self):
        for age, alarm in ((299, False), (300, True), (600, True)):
            with self.subTest(age=age):
                process, row = self.scenario(since_success=age, error='timeout')
                # Новое наблюдение/другая категория не начинают тихое окно заново.
                row.incident_started_at = self.now
                row.save(update_fields=['incident_started_at'])
                data = self.snapshot()
                self.assertEqual(data['alarm'], alarm)
                self.assertEqual(bool(data['incidents']), alarm)
                self.assertEqual(self.snapshot()['alarm'], alarm)

    def test_configuration_database_and_executor_errors_are_immediate(self):
        for error in ('unauthorized', 'conflict', 'wrong_bot', 'webhook', 'configuration',
                      'database', 'supplier_chat_access', 'supplier_chat_privacy'):
            with self.subTest(error=error):
                self.scenario(error=error)
                self.assertTrue(self.snapshot()['alarm'])
        process, _ = self.scenario(error='', since_success=1)
        process.ready = True
        process.executor_at = self.now - timedelta(seconds=901)
        process.save(update_fields=['executor_at', 'ready'])
        self.assertTrue(self.snapshot()['alarm'])

    def test_dead_heartbeat_stall_and_controller_failure_are_not_muted(self):
        for field in ('heartbeat_at', 'progress_at'):
            process, _ = self.scenario()
            setattr(process, field, self.now - timedelta(seconds=601))
            process.save(update_fields=[field])
            self.assertTrue(self.snapshot()['alarm'])
        self.scenario()
        controller = WorkerController.objects.get()
        controller.heartbeat_at = self.now - timedelta(seconds=601)
        controller.save(update_fields=['heartbeat_at'])
        self.assertTrue(self.snapshot()['controller_alarm'])

    def test_first_connection_has_fixed_grace_without_prior_success(self):
        process, _ = self.scenario()
        process.verified_at = None
        process.started_at = self.now - timedelta(seconds=299)
        process.save(update_fields=['verified_at', 'started_at'])
        self.assertFalse(self.snapshot()['alarm'])
        process.started_at = self.now - timedelta(seconds=300)
        process.save(update_fields=['started_at'])
        self.assertTrue(self.snapshot()['alarm'])

    def test_recovered_connection_does_not_alarm_during_stability_check(self):
        process, row = self.scenario(error='', since_success=1)
        process.ready = True
        process.save(update_fields=['ready'])
        # Успех уже записан heartbeat, supervisor увидит его на следующем тике.
        self.assertFalse(self.snapshot()['alarm'])
        row.status = 'recovering'
        row.save(update_fields=['status'])
        self.assertFalse(self.snapshot()['alarm'])
        row.status = 'running'
        row.save(update_fields=['status'])
        self.assertFalse(self.snapshot()['reconnecting'])

    def test_other_services_and_failed_process_launch_keep_existing_alarms(self):
        self.scenario(code='avito')
        self.assertTrue(self.snapshot('avito')['alarm'])
        self.scenario(failures=1)
        self.assertTrue(self.snapshot()['alarm'])
