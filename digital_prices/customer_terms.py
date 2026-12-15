"""Согласованные условия покупателя, общие для подписей прайса и магазина."""
from decimal import Decimal


def new_account_fee(buyer_name='', *, retail=False):
    """Действующие доплаты; неизвестному покупателю доплата не назначается автоматически."""
    if retail:
        from .models import RetailPricingSettings
        return RetailPricingSettings.objects.filter(pk=1).values_list('new_account_fee',flat=True).first()
    fees = {'gns': '150', 'подписки gns': '150', 'играть': '100', 'подписки играть': '100',
            'playbox': '100', 'подписки playbox': '100',
            'playstore': '100', 'подписки playstore': '100',
            'iteam': '150', 'подписки iteam': '150'}
    value = fees.get(' '.join(str(buyer_name).casefold().split()))
    return Decimal(value) if value is not None else None
