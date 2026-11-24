"""Розничный прайс — отдельная настройка, без фиктивного покупателя и баланса."""
from dataclasses import dataclass


@dataclass(frozen=True)
class RetailPricingProfile:
    pk: str = 'retail'
    name: str = 'Розничные покупатели'
    is_retail: bool = True


RETAIL_PROFILE = RetailPricingProfile()


def is_retail_profile(profile):
    return isinstance(profile, RetailPricingProfile)
