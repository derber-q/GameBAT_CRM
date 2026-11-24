"""Offline-отчёт по умолчанию; рабочий GET требует отдельного явного разрешения."""
import json
from pathlib import Path
from django.core.management.base import BaseCommand,CommandError
from digital_sales.api_diagnostics import coverage
from digital_prices.api import APIError


class FixtureClient:
    def __init__(self,payload): self.payload=payload
    def orders(self,*,page):
        for row in self.payload.get('pages',[]):
            if row.get('page')==page: return row
        raise APIError('fixture_missing_page')
    def order(self,identity):
        try: return self.payload['details'][identity]
        except KeyError: raise APIError('fixture_missing_order') from None


class Command(BaseCommand):
    help='Отчёт покрытия закупок API v2 без импорта. Рабочий ключ — только после отдельного разрешения.'

    def add_arguments(self,parser):
        parser.add_argument('--fixture',type=Path)
        parser.add_argument('--output',type=Path,required=True)
        parser.add_argument('--max-pages',type=int,default=5)
        parser.add_argument('--live-authorized',action='store_true')
        parser.add_argument('--actor')
        parser.add_argument('--supplier',type=int)
        parser.add_argument('--list-only',action='store_true')

    def handle(self,*args,**options):
        client=None
        if options['fixture']:
            payload=json.loads(options['fixture'].read_text(encoding='utf-8'))
            client=FixtureClient(payload)
            references=payload.get('telegram_references',[])
            mode='documented_fixture'
        else:
            if not options['live_authorized'] or not Path('/.dockerenv').exists():
                raise CommandError('Рабочая диагностика требует отдельного разрешения владельца, --live-authorized и запуска внутри Docker.')
            from django.contrib.auth import get_user_model
            from digital_sales.services import require
            from digital_sales.models import OrderReference
            from digital_prices.models import Integration
            from digital_prices.provider import ProviderClient
            from integrations.crypto import decrypt_secret
            if not options['actor'] or not options['supplier']: raise CommandError('Укажите --actor и --supplier.')
            actor=get_user_model().objects.get(username=options['actor'])
            require(actor,'digital_sales.configure_digital_bot','digital_sales.view_digital_reconciliation')
            integration=Integration.objects.get(pk=1,enabled=True)
            references=list(OrderReference.objects.filter(supplier_id=options['supplier'],order__source='telegram').values_list('number',flat=True))
            client=ProviderClient(decrypt_secret(integration.encrypted_key),priority='background')
            mode='authorized_live_get'
        try:
            report=coverage(client,references=references,max_pages=options['max_pages'],details=not options['list_only'])
            report['mode']=mode
            report['business_records_modified']=False
            report['shared_rate_gate_used']=not bool(options['fixture'])
            options['output'].parent.mkdir(parents=True,exist_ok=True)
            options['output'].write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            self.stdout.write(f'Отчёт сохранён: {options["output"]}; реальная доступность ручных закупок не предполагается.')
        finally:
            if client and hasattr(client,'close'): client.close()
