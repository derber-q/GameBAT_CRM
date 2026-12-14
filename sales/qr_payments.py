"""Доплата за QR-оплату от стоимости продажи после скидок."""
from decimal import Decimal, ROUND_HALF_UP


COMMISSION_SCALE = 1_000_000
TAX_PERCENT = 6
RATE_SCALE = COMMISSION_SCALE * 100
# Доли от суммы в миллионных. CARD включает 22% от ставки 2,59%.
QR_COMMISSION_RATES = {
    "qr_sbp": 22_000,
    "qr_pay": 40_900,
    "qr_card": 46_598,
}
QR_FEE_RATES = {
    method: rate * (100 + TAX_PERCENT) + COMMISSION_SCALE * TAX_PERCENT
    for method, rate in QR_COMMISSION_RATES.items()
}


def qr_payment_label(method, label):
    percent = Decimal(QR_FEE_RATES[method] * 100) / RATE_SCALE
    return f"{label} (+{format(percent, 'f').replace('.', ',')}%)"


def qr_payment_fee(amount, method):
    rate = QR_FEE_RATES.get(method)
    if rate is None:
        return Decimal("0.00")
    return (amount * rate / RATE_SCALE).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP,
    )


def qr_payment_commission(amount, method):
    """Полное удержание по QR-тарифу, совпадающее с доплатой покупателя."""
    return qr_payment_fee(amount, method)
