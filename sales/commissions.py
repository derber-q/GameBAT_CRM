"""Decimal-расчёт комиссии Avito по строке; комиссия не уменьшает фактически полученную наличную оплату."""
from decimal import Decimal, ROUND_DOWN


CENT = Decimal("0.01")
RUBLE = Decimal("1")
AVITO_COMMISSION_RATE = Decimal("0.005")
AVITO_COMMISSION_MINIMUM = Decimal("1.00")
ZERO = Decimal("0.00")


def calculate_avito_commission(line_total, *, enabled):
    """0,5% суммы строки после скидки: вниз до целого рубля, минимум 1 ₽."""
    if not enabled:
        return ZERO
    amount = max(
        Decimal(line_total) * AVITO_COMMISSION_RATE,
        AVITO_COMMISSION_MINIMUM,
    )
    return amount.quantize(RUBLE, rounding=ROUND_DOWN).quantize(CENT)


def calculate_avito_commissions(line_totals, *, extra_amount=ZERO):
    """Доплата сверх стоимости входит в базы строк пропорционально их суммам.

    Целые копейки сохраняют точность больших сумм. Дробные копейки долей
    не влияют на последующее округление комиссии вниз до целого рубля.
    """
    totals = [Decimal(value) for value in line_totals]
    weights = [int(value / CENT) for value in totals]
    weight_total = sum(weights)
    if not weight_total:
        weights, weight_total = [1] * len(totals), len(totals)
    extra_cents = int(Decimal(extra_amount) / CENT)
    return [calculate_avito_commission(value + Decimal(extra_cents * weight // weight_total) * CENT,
                                      enabled=True)
            for value, weight in zip(totals, weights)]
