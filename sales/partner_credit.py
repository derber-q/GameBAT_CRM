"""Подготовка остатков на счёте партнёра для формы новой продажи."""
from django.utils.formats import number_format

from partners.models import Partner


def partner_credit_preview(user, *, partner_id=None):
    if not user.has_perm('creditors.view_creditors'):
        return {}
    partners = Partner.objects.filter(is_archived=False).select_related('creditor')
    if partner_id is not None:
        partners = partners.filter(pk=partner_id)
    return {
        str(partner.pk): {
            'debt_label': partner.creditor.debt_direction,
            'debt_amount': number_format(partner.creditor.debt_amount, decimal_pos=2, force_grouping=True),
            'partner_owes': partner.creditor.current_debt > 0,
            'we_owe': partner.creditor.current_debt < 0,
            'prepayment': number_format(partner.creditor.prepayment_balance, decimal_pos=2, force_grouping=True),
            'has_prepayment': partner.creditor.prepayment_balance > 0,
        }
        for partner in partners
    }
