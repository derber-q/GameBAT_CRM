"""Идентификаторы и зашифрованные наблюдения; денежный журнал остаётся прежним."""
from django.conf import settings
from django.db import models


class PurchaseSyncConfig(models.Model):
    supplier=models.OneToOneField('digital_sales.Supplier',on_delete=models.PROTECT)
    enabled=models.BooleanField('Обнаруживать закупки API',default=False)
    numbers_verified=models.BooleanField('Семантика номеров подтверждена',default=False)
    identity_evidence=models.CharField('Основание сопоставления номеров',max_length=500,blank=True)
    actor=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,on_delete=models.PROTECT)
    revision=models.PositiveBigIntegerField(default=1)
    page=models.PositiveIntegerField(default=2)
    phase=models.PositiveSmallIntegerField(default=0)
    next_at=models.DateTimeField(null=True)
    history_completed_at=models.DateTimeField(null=True)
    lease_owner=models.UUIDField(null=True)
    lease_until=models.DateTimeField(null=True)
    last_success_at=models.DateTimeField(null=True)
    error_category=models.CharField(max_length=40,blank=True)

    class Meta:
        constraints=[models.UniqueConstraint(fields=['enabled'],condition=models.Q(enabled=True),name='digital_single_active_sync')]


class ExternalOrder(models.Model):
    supplier=models.ForeignKey('digital_sales.Supplier',on_delete=models.PROTECT)
    external_id=models.CharField(max_length=128)
    client_order_id=models.CharField(max_length=128,blank=True)
    occurred_at=models.DateTimeField(null=True)
    intent=models.OneToOneField('digital_shop.PurchaseIntent',null=True,on_delete=models.PROTECT)
    status=models.CharField(max_length=32,blank=True)
    charged_total=models.DecimalField(max_digits=20,decimal_places=2,null=True)
    quoted_total=models.DecimalField(max_digits=20,decimal_places=2,null=True)
    fingerprint=models.CharField(max_length=64,blank=True)
    list_fingerprint=models.CharField(max_length=64,blank=True)
    poll_priority=models.PositiveSmallIntegerField(default=30)
    owner_refresh_requested=models.BooleanField(default=False)
    next_at=models.DateTimeField(null=True,db_index=True)
    last_success_at=models.DateTimeField(null=True)
    error_category=models.CharField(max_length=40,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints=[models.UniqueConstraint(fields=['supplier','external_id'],name='digital_api_order_once')]


class ExternalPurchase(models.Model):
    supplier=models.ForeignKey('digital_sales.Supplier',on_delete=models.PROTECT)
    external_order=models.ForeignKey(ExternalOrder,on_delete=models.PROTECT,related_name='purchases')
    purchase_id=models.CharField(max_length=40)
    line_id=models.CharField(max_length=128)
    digital_order=models.ForeignKey('digital_sales.DigitalOrder',null=True,on_delete=models.PROTECT,related_name='api_purchases')
    accounted_purchase=models.ForeignKey('digital_sales.SupplierPurchase',null=True,on_delete=models.PROTECT,related_name='api_coverage')
    shop_line=models.OneToOneField('digital_shop.PurchaseLine',null=True,on_delete=models.PROTECT)
    cost=models.DecimalField(max_digits=20,decimal_places=2)
    quantity=models.PositiveIntegerField(default=1)
    status=models.CharField(max_length=20)
    paid=models.BooleanField(default=False)
    encrypted_result=models.TextField(blank=True)
    identity_confirmed=models.BooleanField(default=False)
    match_method=models.CharField(max_length=12,blank=True)
    accounted_amount=models.DecimalField(max_digits=20,decimal_places=2,null=True)

    class Meta:
        constraints=[models.UniqueConstraint(fields=['supplier','purchase_id'],name='digital_api_purchase_once'),
            models.UniqueConstraint(fields=['external_order','line_id'],name='digital_api_order_line_once')]


class ApiObservation(models.Model):
    external_order=models.ForeignKey(ExternalOrder,on_delete=models.PROTECT,related_name='observations')
    fingerprint=models.CharField(max_length=64)
    encrypted_payload=models.TextField()
    received_at=models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints=[models.UniqueConstraint(fields=['external_order','fingerprint'],name='digital_api_observation_once')]


class ApiConflict(models.Model):
    external_order=models.ForeignKey(ExternalOrder,on_delete=models.PROTECT,related_name='conflicts')
    digital_order=models.ForeignKey('digital_sales.DigitalOrder',null=True,on_delete=models.PROTECT,related_name='api_conflicts')
    kind=models.CharField(max_length=40)
    fingerprint=models.CharField(max_length=64)
    detail=models.JSONField(default=dict)
    created_at=models.DateTimeField(auto_now_add=True)
    resolved_at=models.DateTimeField(null=True)
    resolved_by=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,on_delete=models.PROTECT)
    resolution=models.CharField(max_length=500,blank=True)
    resolution_code=models.CharField(max_length=20,blank=True)

    class Meta:
        constraints=[models.UniqueConstraint(fields=['external_order','fingerprint'],name='digital_api_conflict_once')]


class MessageOrderLink(models.Model):
    message=models.ForeignKey('digital_sales.SupplierMessage',on_delete=models.PROTECT,related_name='order_links')
    order=models.ForeignKey('digital_sales.DigitalOrder',on_delete=models.PROTECT,related_name='linked_messages')

    class Meta:
        constraints=[models.UniqueConstraint(fields=['message','order'],name='digital_api_message_link_once')]
