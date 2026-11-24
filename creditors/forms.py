"""Серверная валидация пользовательского ввода и допустимого выбора задолженности.

У связанного партнёра положительный долг — нам должны, отрицательный — мы должны."""
from decimal import Decimal
import uuid

from django import forms

from warehouse.form_defaults import SingleWarehouseInitialMixin
from warehouse.models import Warehouse
from .models import Creditor, CreditorTransaction


class CreditorCreateForm(forms.ModelForm):
    class Meta:
        model = Creditor
        fields = ("name",)


class CreditorEditForm(forms.ModelForm):
    class Meta:
        model = Creditor
        fields = ("name", "description")
        widgets = {"description": forms.Textarea(attrs={"rows": 4})}


class DebtAdjustmentForm(SingleWarehouseInitialMixin, forms.Form):
    warehouse = forms.ModelChoiceField(label="Склад", queryset=Warehouse.objects.all())
    money_source_type = forms.ChoiceField(
        label="Источник расчёта", choices=CreditorTransaction.MoneySourceType.choices,
    )
    amount_mode = forms.ChoiceField(
        label="Как указать задолженность", required=False, initial="total",
        choices=(("total", "Итоговая сумма"), ("change", "Изменить на сумму")),
        widget=forms.RadioSelect,
    )
    new_debt = forms.DecimalField(
        label="Новое значение задолженности", max_digits=20, decimal_places=2, required=False, localize=True,
        help_text="Плюс — контрагент должен GameBAT. Минус — GameBAT должен партнёру. Для старого счёта без партнёра доступен только плюс.",
        widget=forms.TextInput(attrs={"inputmode": "decimal", "autocomplete": "off"}),
    )
    change_direction = forms.ChoiceField(
        label="Изменение задолженности", required=False, initial="+",
        choices=(("+", "+ Увеличить"), ("-", "− Уменьшить")), widget=forms.RadioSelect,
    )
    change_amount = forms.DecimalField(
        label="Сумма изменения, ₽", max_digits=20, decimal_places=2,
        min_value=Decimal("0.01"), required=False, localize=True,
        widget=forms.TextInput(attrs={"inputmode": "decimal", "autocomplete": "off"}),
    )
    comment = forms.CharField(
        label="Комментарий", required=False, widget=forms.Textarea(attrs={"rows": 3}),
    )

    def clean(self):
        data = super().clean()
        # Отсутствие режима сохраняет совместимость с прежней формой и её POST.
        mode = data.get("amount_mode") or "total"
        data["amount_mode"] = mode
        if mode == "change":
            for name in ("change_amount", "change_direction"):
                if not data.get(name) and name not in self.errors:
                    self.add_error(name, "Обязательное поле.")
            if data.get("change_amount") is not None and data.get("change_direction"):
                data["debt_delta"] = data["change_amount"] * (1 if data["change_direction"] == "+" else -1)
        elif mode == "total" and data.get("new_debt") is None and "new_debt" not in self.errors:
            self.add_error("new_debt", "Обязательное поле.")
        return data


class PrepaymentForm(SingleWarehouseInitialMixin, forms.Form):
    warehouse = forms.ModelChoiceField(label="Склад", queryset=Warehouse.objects.all())
    direction = forms.ChoiceField(label="Изменение предоплаты", required=False, initial="increase",
        choices=(("increase", "+ Увеличить"), ("decrease", "− Уменьшить")), widget=forms.RadioSelect)
    amount = forms.DecimalField(label="Сумма, ₽", max_digits=20, decimal_places=2,
        min_value=Decimal("0.01"), localize=True,
        widget=forms.TextInput(attrs={"inputmode": "decimal", "autocomplete": "off"}))
    money_source_type = forms.ChoiceField(label="Движение денег", choices=[
        ("cash", "Касса склада"), ("safe", "Сейф склада"), ("bank", "Банковский перевод"),
        ("offset", "Без движения денег — корректировка"),
    ], help_text="При увеличении — поступление, при уменьшении — выдача. Корректировка без движения денег доступна при уменьшении.")
    comment = forms.CharField(label="Комментарий", required=False, widget=forms.Textarea(attrs={"rows": 2}),
                             help_text="Обязателен при уменьшении предоплаты.")
    operation_key = forms.UUIDField(initial=uuid.uuid4, widget=forms.HiddenInput)

    def __init__(self, *args, transfer=False, **kwargs):
        super().__init__(*args, **kwargs)
        if transfer:
            self.fields.pop("money_source_type")
            self.fields.pop("direction")
            self.fields["comment"].help_text = ""

    def clean(self):
        data = super().clean()
        direction = data.get("direction") or "increase"
        data["direction"] = direction
        if direction == "decrease" and not data.get("comment"):
            self.add_error("comment", "Для уменьшения предоплаты укажите комментарий.")
        if direction == "increase" and data.get("money_source_type") == "offset":
            self.add_error("money_source_type", "Корректировка без движения денег доступна только при уменьшении.")
        return data
