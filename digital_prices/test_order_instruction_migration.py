"""Исторические комплекты не получают новую рассылку при установке."""
from django.test import TransactionTestCase
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.contrib.auth import get_user_model
from django.utils import timezone


class InstructionMigrationTests(TransactionTestCase):
    def test_existing_dispatch_is_skipped_and_new_dispatch_is_pending(self):
        executor=MigrationExecutor(connection)
        current=executor.loader.graph.leaf_nodes()
        previous=[('digital_prices','0014_retail_price_profile')]
        executor.migrate(previous)
        try:
            apps=executor.loader.project_state(previous).apps
            actor=get_user_model().objects.create_superuser(username='instruction-migration')
            from digital_sales.models import Buyer,BuyerBalanceChat as Chat
            Job=apps.get_model('digital_prices','SyncJob')
            Dispatch=apps.get_model('digital_prices','BuyerPriceDispatch')
            buyer=Buyer.objects.create(name='Synthetic buyer')
            chat=Chat.objects.create(chat_id=-999999,buyer_id=buyer.pk,title='Synthetic group')
            job=Job.objects.create(state='done',active=False,run_after=timezone.now(),finished_at=timezone.now())
            row=Dispatch.objects.create(sync_job=job,buyer_id=buyer.pk,chat_id=chat.pk,actor_id=actor.pk,state='done')
            MigrationExecutor(connection).migrate(current)
            from .models import BuyerPriceDispatch
            self.assertEqual(BuyerPriceDispatch.objects.get(pk=row.pk).guide_state,'skipped')
            self.assertEqual(BuyerPriceDispatch.objects.get(pk=row.pk).state,'done')
            second=Job.objects.create(state='done',active=False,run_after=timezone.now(),finished_at=timezone.now())
            # Старый процесс не знает новых колонок: значение задаёт сама БД.
            legacy_writer=Dispatch.objects.create(sync_job=second,buyer_id=buyer.pk,chat_id=chat.pk,actor_id=actor.pk)
            self.assertEqual(BuyerPriceDispatch.objects.get(pk=legacy_writer.pk).guide_state,'pending')
        finally:
            MigrationExecutor(connection).migrate(current)
