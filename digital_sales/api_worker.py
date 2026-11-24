"""Возобновляемый GET-импорт с арендой; сеть не удерживает транзакцию."""
import uuid
from datetime import timedelta
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from django.core.exceptions import ImproperlyConfigured,PermissionDenied,ValidationError
from core.db_retry import retry_database_lock
from digital_prices.api import APIError
from digital_prices.provider import ProviderClient
from .api_contract import order_page,digest
from .api_import import available,apply_order
from .api_models import PurchaseSyncConfig,ExternalOrder


@retry_database_lock
@transaction.atomic
def claim(config_id=None):
    if not available(): return None
    rows=PurchaseSyncConfig.objects.select_for_update().filter(enabled=True).filter(
        Q(lease_until__isnull=True)|Q(lease_until__lte=timezone.now())).filter(Q(next_at__isnull=True)|Q(next_at__lte=timezone.now()))
    if config_id is not None: rows=rows.filter(pk=config_id)
    config=rows.order_by('next_at','pk').first()
    if config is None: return None
    config.lease_owner,config.lease_until=uuid.uuid4(),timezone.now()+timedelta(minutes=3)
    config.save(update_fields=['lease_owner','lease_until'])
    return config


def _current(claimed):
    current=PurchaseSyncConfig.objects.select_for_update().get(pk=claimed.pk)
    if (not available() or not current.enabled or current.lease_owner!=claimed.lease_owner
            or not current.lease_until or current.lease_until<=timezone.now()):
        raise APIError('sync_lease_lost')
    return current


@retry_database_lock
@transaction.atomic
def heartbeat(claimed):
    config=_current(claimed)
    config.lease_until=timezone.now()+timedelta(minutes=3)
    config.save(update_fields=['lease_until'])


@sensitive_variables()
def sync_one(*,config_id=None,client_factory=None,renew=lambda:None):
    if not available(): return False
    config=claim(config_id)
    if config is None: return False
    client=None
    job=None
    payload=None
    try:
        from .services import require
        require(config.actor,'digital_sales.configure_digital_bot','digital_sales.view_digital_reconciliation',
            'digital_sales.create_digital_sales','sales.create_sale')
        def beat():
            renew()
            heartbeat(config)
        if client_factory is None:
            from digital_prices.models import Integration
            from integrations.crypto import decrypt_secret
            integration=Integration.objects.filter(pk=1,enabled=True).first()
            if not integration or not integration.encrypted_key: raise APIError('api_not_configured')
            client=ProviderClient(decrypt_secret(integration.encrypted_key),priority='background',heartbeat=beat)
        else:
            client=client_factory(priority='background',heartbeat=beat)
        due=ExternalOrder.objects.filter(supplier_id=config.supplier_id).filter(
            Q(next_at__isnull=True)|Q(next_at__lte=timezone.now())).order_by('poll_priority','next_at','pk').first()
        detail=config.phase%2==1 and due is not None
        if detail:
            job=due
            payload=client.order(due.external_id)
            if not isinstance(payload,dict) or payload.get('order_id')!=due.external_id:
                raise APIError('order_identity_conflict')
        else:
            page=config.page if config.phase%4==2 else 1
            payload=client.orders(page=page)
            headers,more=order_page(payload,page)
        with transaction.atomic():
            from .models import Supplier
            Supplier.objects.select_for_update().get(pk=config.supplier_id)
            current=_current(config)
            if detail:
                apply_order(current.pk,payload)
            else:
                for header in headers:
                    row,_=ExternalOrder.objects.get_or_create(supplier_id=current.supplier_id,
                        external_id=header['order_id'],defaults={'next_at':timezone.now()})
                    stamp=digest({key:value for key,value in header.items() if key!='result'})
                    if row.list_fingerprint!=stamp:
                        row.list_fingerprint,row.next_at=stamp,timezone.now()
                        priority=10 if header.get('status') in ('processing','accepted','partial') else 20 if row.fingerprint else 30
                        row.poll_priority=min(row.poll_priority,priority)
                        row.save(update_fields=['list_fingerprint','next_at','poll_priority'])
                if more and page>=10000: raise APIError('history_page_limit')
                if page!=1 or current.page==1:
                    current.page=page+1 if more else 1
                if page==1 and more and current.page<2: current.page=2
                if not more:
                    current.history_completed_at=timezone.now()
                    if page==1: current.page=1
            current.phase=(current.phase+1)%4
            current.last_success_at=timezone.now()
            current.error_category=''
            current.next_at=timezone.now()+timedelta(seconds=5)
            current.lease_owner=current.lease_until=None
            current.save()
    except (APIError,ImproperlyConfigured,PermissionDenied,ValidationError) as exc:
        with transaction.atomic():
            current=PurchaseSyncConfig.objects.select_for_update().get(pk=config.pk)
            if current.lease_owner==config.lease_owner:
                if current.enabled and available() and job and isinstance(payload,dict) and isinstance(exc,APIError) and exc.category!='sync_lease_lost':
                    from .api_import import store_invalid
                    store_invalid(job,payload,exc.category)
                current.error_category='permissions' if isinstance(exc,PermissionDenied) else getattr(exc,'category',getattr(exc,'code',None) or 'configuration')
                current.next_at=timezone.now()+timedelta(seconds=max(30,min(3600,getattr(exc,'retry_after',0) or 30)))
                current.lease_owner=current.lease_until=None
                current.save(update_fields=['error_category','next_at','lease_owner','lease_until'])
                if job:
                    job.error_category=current.error_category
                    job.next_at=current.next_at
                    job.save(update_fields=['error_category','next_at'])
    finally:
        if client: client.close()
    return True
