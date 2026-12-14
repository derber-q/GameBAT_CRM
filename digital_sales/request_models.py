"""Заявка покупателя и доставка сообщений; финансовый заказ остаётся DigitalOrder."""
from django.db import models
from django.conf import settings
import uuid


class CustomerRequestConfig(models.Model):
    id=models.PositiveSmallIntegerField(primary_key=True,default=1,editable=False)
    enabled=models.BooleanField(default=False)
    supplier=models.ForeignKey('digital_sales.Supplier',null=True,on_delete=models.PROTECT)
    supplier_chat_id=models.BigIntegerField(null=True)


class CustomerRequest(models.Model):
    chat=models.ForeignKey('digital_sales.BuyerBalanceChat',on_delete=models.PROTECT)
    buyer=models.ForeignKey('digital_sales.Buyer',null=True,blank=True,on_delete=models.PROTECT)
    is_retail=models.BooleanField(default=False)
    buyer_name=models.CharField(max_length=180)
    final_price=models.DecimalField(max_digits=20,decimal_places=2,null=True,blank=True)
    final_price_message_id=models.BigIntegerField(null=True)
    sender_id=models.BigIntegerField()
    sender_name=models.CharField(max_length=255)
    sender_username=models.CharField(max_length=64,blank=True)
    original_chat_id=models.BigIntegerField()
    original_chat_username=models.CharField(max_length=64,blank=True)
    original_message_id=models.BigIntegerField()
    original_update_id=models.BigIntegerField(unique=True)
    encrypted_text=models.TextField()
    fingerprint=models.CharField(max_length=64)
    state=models.CharField(max_length=20,default='review',db_index=True)
    revision=models.PositiveIntegerField(default=1)
    supplier=models.ForeignKey('digital_sales.Supplier',null=True,on_delete=models.PROTECT)
    supplier_chat_id=models.BigIntegerField(null=True)
    supplier_message_id=models.BigIntegerField(null=True)
    sent_at=models.DateTimeField(null=True)
    sending_at=models.DateTimeField(null=True)
    approved_by=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,on_delete=models.PROTECT,related_name='+')
    digital_order=models.OneToOneField('digital_sales.DigitalOrder',null=True,on_delete=models.PROTECT,related_name='customer_request')
    replacement_order=models.OneToOneField('digital_sales.DigitalOrder',null=True,blank=True,
        on_delete=models.PROTECT,related_name='replacement_request')
    match_method=models.CharField(max_length=16,blank=True)
    order_revision=models.PositiveIntegerField(null=True)
    encrypted_result=models.TextField(blank=True)
    result_status=models.CharField(max_length=24,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    @property
    def number(self): return f'D-{self.pk:06d}'

    class Meta:
        constraints=[models.UniqueConstraint(fields=['original_chat_id','original_message_id'],name='digital_customer_request_original_once'),
            models.CheckConstraint(condition=(models.Q(is_retail=True,buyer__isnull=True)|models.Q(is_retail=False,buyer__isnull=False)),
                name='digital_request_customer_profile')]
        constraints.append(models.CheckConstraint(condition=(models.Q(final_price__isnull=True)|models.Q(is_retail=True,final_price__gt=0)),
            name='digital_request_retail_final_price'))


class CustomerRequestRevision(models.Model):
    request=models.ForeignKey(CustomerRequest,on_delete=models.PROTECT,related_name='original_versions')
    fingerprint=models.CharField(max_length=64)
    encrypted_text=models.TextField()
    created_at=models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints=[models.UniqueConstraint(fields=['request','fingerprint'],name='digital_customer_request_version_once')]


class CustomerRequestPrompt(models.Model):
    chat=models.ForeignKey('digital_sales.BuyerBalanceChat',on_delete=models.PROTECT)
    sender_id=models.BigIntegerField()
    active=models.BooleanField(default=True)
    price_request=models.ForeignKey(CustomerRequest,null=True,on_delete=models.PROTECT,related_name='+')
    command_update_id=models.BigIntegerField()
    prompt_message_id=models.BigIntegerField(null=True)
    expires_at=models.DateTimeField()

    class Meta:
        constraints=[models.UniqueConstraint(fields=['chat','sender_id'],name='digital_request_prompt_per_author')]


class CustomerRequestStaff(models.Model):
    access=models.OneToOneField('telegram_bots.StaffBotAccess',on_delete=models.PROTECT)
    private_chat_id=models.BigIntegerField()
    active=models.BooleanField(default=True)
    price_request=models.ForeignKey(CustomerRequest,null=True,on_delete=models.PROTECT)
    price_revision=models.PositiveIntegerField(null=True)
    expires_at=models.DateTimeField(null=True)


class CustomerRequestMessage(models.Model):
    request=models.ForeignKey(CustomerRequest,null=True,on_delete=models.PROTECT,related_name='deliveries')
    access=models.ForeignKey('telegram_bots.StaffBotAccess',null=True,on_delete=models.PROTECT)
    buyer=models.ForeignKey('digital_sales.Buyer',null=True,on_delete=models.PROTECT)
    chat_id=models.BigIntegerField()
    kind=models.CharField(max_length=24)
    part=models.PositiveSmallIntegerField(default=0)
    event_key=models.CharField(max_length=180,unique=True)
    encrypted_payload=models.TextField(blank=True)
    state=models.CharField(max_length=16,default='queued',db_index=True)
    message_id=models.BigIntegerField(null=True)
    attempts=models.PositiveSmallIntegerField(default=0)
    owner=models.UUIDField(null=True)
    error_category=models.CharField(max_length=40,blank=True)
    next_at=models.DateTimeField(null=True)
    created_at=models.DateTimeField(auto_now_add=True)
    sent_at=models.DateTimeField(null=True)


class ManualRequestDraft(models.Model):
    """Личный черновик сотрудника; суммы и выдача применяются только при подтверждении."""
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    access=models.ForeignKey('telegram_bots.StaffBotAccess',on_delete=models.PROTECT)
    request=models.ForeignKey(CustomerRequest,on_delete=models.PROTECT,related_name='manual_drafts')
    request_revision=models.PositiveIntegerField()
    order_revision=models.PositiveIntegerField()
    source_signature=models.CharField(max_length=64)
    revision=models.PositiveIntegerField(default=1)
    stage=models.CharField(max_length=20,default='card')
    state=models.CharField(max_length=16,default='open',db_index=True)
    cost=models.DecimalField(max_digits=20,decimal_places=2,null=True,blank=True)
    price=models.DecimalField(max_digits=20,decimal_places=2,null=True,blank=True)
    encrypted_result=models.TextField(blank=True)
    result_mode=models.CharField(max_length=16,blank=True)
    sale=models.ForeignKey('sales.Sale',on_delete=models.PROTECT,null=True)
    expires_at=models.DateTimeField()
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    class Meta:
        constraints=[models.CheckConstraint(condition=(models.Q(cost__isnull=True)|models.Q(cost__gte=0)) &
            (models.Q(price__isnull=True)|models.Q(price__gt=0)),name='digital_manual_draft_money')]
