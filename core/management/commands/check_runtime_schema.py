"""Отложенная схема выключенного модуля не мешает действующей CRM."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections, DEFAULT_DB_ALIAS
from django.db.migrations.executor import MigrationExecutor


def required_migrations(plan, *, purchase_sync_available):
    deferred = set() if purchase_sync_available else {('digital_sales', '0009_hybrid_supplier_purchases')}
    return [migration for migration, backwards in plan if backwards or (migration.app_label, migration.name) not in deferred]


class Command(BaseCommand):
    help = 'Проверка готовности схемы без применения миграций; исключение только для выключенного гибридного модуля.'

    def handle(self, *args, **options):
        executor = MigrationExecutor(connections[DEFAULT_DB_ALIAS])
        executor.loader.check_consistent_history(connections[DEFAULT_DB_ALIAS])
        plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
        required = required_migrations(plan, purchase_sync_available=settings.DIGITAL_PURCHASE_SYNC_AVAILABLE)
        if required:
            raise CommandError('Не применены обязательные миграции: ' + ', '.join(f'{row.app_label}.{row.name}' for row in required))
        if plan:
            self.stdout.write('Гибридный импорт выключен; его схема отложена. Миграции не применялись.')
