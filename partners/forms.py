"""Серверная валидация пользовательского ввода и допустимого выбора контрагентов.

Partner, Supplier и SalesPlatform имеют разные роли; имя не заменяет финансовую FK-связь."""
from django import forms
from .models import Supplier, Partner, SalesPlatform
import uuid


class PartnerForm(forms.ModelForm):
    request_key = forms.UUIDField(required=False, widget=forms.HiddenInput, initial=uuid.uuid4)
    create_platform = forms.BooleanField(label='Создать новую площадку реализации', required=False)

    def clean_telegram(self):
        from .telegram import normalize_telegram
        return normalize_telegram(self.cleaned_data.get('telegram'))

    def __init__(self, *args, can_create_platform=False, can_edit_digital_buyers=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not can_create_platform:
            self.fields.pop('create_platform')
        if not can_edit_digital_buyers:
            self.fields.pop('digital_buyer')
        self.order_fields(('request_key', 'name', 'contact_person', 'phone_1', 'phone_2', 'telegram', 'address',
            'platform', 'create_platform', 'digital_buyer', 'is_archived'))

    def clean(self):
        data = super().clean()
        if data.get('create_platform') and data.get('platform'):
            self.add_error('platform', 'Выберите существующую площадку или создайте новую.')
        if self.instance.pk and 'digital_buyer' in data:
            if self.instance.buyer_set.exclude(pk=getattr(data['digital_buyer'], 'pk', None)).exists():
                self.add_error('digital_buyer', 'Сначала смените основного партнёра в карточке цифрового покупателя.')
        return data

    class Meta:
        model = Partner
        fields = ('name', 'contact_person', 'phone_1', 'phone_2', 'telegram', 'address',
                  'platform', 'digital_buyer', 'is_archived')
        widgets = {'address': forms.Textarea(attrs={'rows': 3})}
        help_texts = {'telegram': '@username или ссылка t.me/username. Кнопка чата открывает Telegram в браузере.',
                      'digital_buyer': 'Этого покупателя можно выбрать и у других партнёров.'}


class SalesPlatformForm(forms.ModelForm):
    class Meta:
        model = SalesPlatform
        fields = ('name', 'address', 'legal_entity', 'phone_1', 'phone_2', 'phone_3', 'email', 'telegram')


class SupplierForm(forms.ModelForm):
    class Meta:
        model = Supplier
        fields = (
            "name", "letter", "highlight_color", "legal_entity", "email", "phone_1",
            "phone_2", "phone_3", "website", "telegram",
            "priority",
        )
        widgets = {"highlight_color": forms.TextInput(attrs={"type": "color"})}
        help_texts = {
            "priority": "1 — самый высокий приоритет. При равной цене выбирается меньшее число.",
        }
