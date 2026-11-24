from django import forms
from .models import Supplier


class SyncConfigurationForm(forms.Form):
    supplier=forms.ModelChoiceField(label='Поставщик',queryset=Supplier.objects.all())
    enabled=forms.BooleanField(label='Разрешить чтение заказов API',required=False)
    numbers_verified=forms.BooleanField(label='Соответствие номеров Telegram и purchase_id проверено',required=False)
    evidence=forms.CharField(label='Основание проверки номеров',max_length=500,required=False,widget=forms.Textarea(attrs={'rows':2}))
    revision=forms.IntegerField(widget=forms.HiddenInput,required=False)


class MatchForm(forms.Form):
    order_id=forms.IntegerField(label='Номер существующего заказа CRM',min_value=1)
    fingerprint=forms.CharField(widget=forms.HiddenInput)
    reason=forms.CharField(label='Основание точного сопоставления',min_length=10,max_length=500,widget=forms.Textarea(attrs={'rows':2}))
    confirmed=forms.BooleanField(label='Проверил источники: это одна и та же закупка')
