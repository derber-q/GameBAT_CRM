from datetime import timedelta
from unittest.mock import Mock, patch

from django.test import TestCase
from django.utils import timezone

from .api import APIError
from .models import Integration, SyncJob
from .services import process_one


class SyncRetryTests(TestCase):
    def test_transient_api_failure_keeps_retrying_after_five_attempts(self):
        config, _ = Integration.objects.get_or_create(pk=1)
        config.enabled = True
        config.encrypted_key = 'encrypted-fixture'
        config.error_category = ''
        config.daily_enabled = False
        config.save()
        job = SyncJob.objects.create(
            state='pending', source='daily', active=True, attempts=5,
            run_after=timezone.now() - timedelta(seconds=1),
        )
        client = Mock()
        client.fetch.side_effect = APIError('network_timeout', 15)

        with patch('digital_prices.services.expected_status', return_value='required'), \
             patch('digital_prices.services.require_live_operation'), \
             patch('integrations.crypto.decrypt_secret', return_value='synthetic-key'):
            process_one(client_factory=lambda key: client)

        job.refresh_from_db()
        self.assertEqual(job.attempts, 6)
        self.assertTrue(job.active)
        self.assertEqual(job.state, 'pending')
        self.assertEqual(job.error_category, 'network_timeout')
        self.assertIsNone(job.finished_at)
        self.assertGreater(job.run_after, timezone.now())
        client.close.assert_called_once_with()

    def test_retry_backoff_is_bounded_and_respects_provider_retry_after(self):
        from .services import _retry_delay

        self.assertEqual(_retry_delay(1, 0), 15)
        self.assertEqual(_retry_delay(5, 120), 240)
        self.assertEqual(_retry_delay(99, 0), 3600)
