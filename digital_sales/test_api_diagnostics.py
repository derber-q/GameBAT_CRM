import json
from pathlib import Path
from unittest.mock import Mock
from django.test import SimpleTestCase
from django.core.management import call_command,CommandError
from .api_diagnostics import coverage
from .test_api_sync import response


class DiagnosticsTests(SimpleTestCase):
    def test_coverage_is_candidates_not_proof_and_does_not_leak_results(self):
        client=Mock()
        client.orders.return_value={'orders':[{'order_id':'ov2_test'}],'page':1,'has_more':False}
        client.order.return_value=response()
        report=coverage(client,references=['6001','9999'])
        self.assertEqual(report['numeric_candidates'],['6001'])
        self.assertEqual(report['not_seen_references'],['9999'])
        self.assertEqual(report['identity_semantics'],'not_verified')
        self.assertNotIn('SYNTHETIC-SECRET',json.dumps(report))
        client.purchase.assert_not_called()

    def test_truncated_history_is_not_reported_as_complete(self):
        client=Mock(); client.orders.return_value={'orders':[],'page':1,'has_more':True}
        report=coverage(client,max_pages=1)
        self.assertFalse(report['history_complete'])

    def test_live_command_requires_separate_authorization_before_database_access(self):
        with self.assertRaises(CommandError):
            call_command('diagnose_yanstore_purchases',output=Path('outputs/should-not-exist.json'))
