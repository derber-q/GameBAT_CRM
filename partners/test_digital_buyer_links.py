from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from digital_sales.models import Buyer
from partners.models import Partner


class DigitalBuyerLinkTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('buyer-links-admin')
        self.client.force_login(self.admin)
        self.buyer = Buyer.objects.create(name='Общий цифровой покупатель')
        self.first = Partner.objects.create(name='Первый партнёр')
        self.second = Partner.objects.create(name='Второй партнёр')

    def link(self, partner, **fields):
        return self.client.post(reverse('partners:partner_edit', args=[partner.pk]), {
            'name': partner.name, 'digital_buyer': '', **fields,
        })

    def test_one_buyer_links_to_two_partners_and_keeps_one_sales_partner(self):
        for partner in (self.first, self.second):
            self.assertEqual(self.link(partner, digital_buyer=self.buyer.pk).status_code, 302)
            self.assertContains(self.client.get(reverse('partners:partner_detail', args=[partner.pk])), self.buyer.name)
        self.assertSetEqual(set(self.buyer.linked_partners.all()), {self.first, self.second})
        self.assertIsNone(self.buyer.partner_for_sale())

        response = self.client.post(reverse('digital_sales:buyer_edit', args=[self.buyer.pk]),
                                    {'name': self.buyer.name, 'partner': self.second.pk})
        self.assertEqual(response.status_code, 302)
        self.buyer.refresh_from_db()
        self.assertEqual(self.buyer.partner_for_sale(), self.second)
        self.assertSetEqual(set(self.buyer.linked_partners.all()), {self.first, self.second})
        self.assertContains(self.link(self.second), 'Сначала смените основного партнёра')
        self.assertEqual(self.link(self.first).status_code, 302)
        self.assertSetEqual(set(self.buyer.linked_partners.all()), {self.second})

    def test_only_link_can_be_used_for_sale_and_old_form_preserves_it(self):
        self.assertEqual(self.link(self.first, digital_buyer=self.buyer.pk).status_code, 302)
        self.assertEqual(self.buyer.partner_for_sale(), self.first)
        response = self.client.post(reverse('partners:partner_edit', args=[self.first.pk]),
                                    {'name': 'Переименованный партнёр'})
        self.assertEqual(response.status_code, 302)
        self.first.refresh_from_db()
        self.assertEqual(self.first.digital_buyer, self.buyer)

    def test_select_accepts_only_one_buyer_and_can_replace_non_primary_link(self):
        another = Buyer.objects.create(name='Второй цифровой покупатель')
        url = reverse('partners:partner_edit', args=[self.first.pk])
        html = self.client.get(url)
        self.assertContains(html, '<select name="digital_buyer"')
        self.assertNotContains(html, 'name="digital_buyers"')
        self.assertEqual(self.link(self.first, digital_buyer=self.buyer.pk).status_code, 302)
        self.assertContains(self.link(self.first, digital_buyer=[self.buyer.pk, another.pk]),
                            'Выберите одного цифрового покупателя.')
        self.assertEqual(self.link(self.first, digital_buyer=another.pk).status_code, 302)
        self.first.refresh_from_db()
        self.assertEqual(self.first.digital_buyer, another)
        self.assertFalse(self.buyer.linked_partners.filter(pk=self.first.pk).exists())
        response = self.client.post(reverse('digital_sales:buyer_edit', args=[self.buyer.pk]),
                                    {'name': self.buyer.name, 'partner': self.first.pk})
        self.assertContains(response, 'К этому партнёру уже привязан другой цифровой покупатель.')

    def test_partner_editor_without_digital_permission_cannot_see_or_change_links(self):
        self.first.digital_buyer = self.buyer
        self.first.save(update_fields=['digital_buyer'])
        editor = User.objects.create_user('buyer-links-partner-editor')
        editor.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='partners',
            codename__in=['view_partner', 'change_partner', 'view_partner_contacts'],
        ))
        self.client.force_login(editor)
        self.assertNotContains(self.client.get(reverse('partners:partner_edit', args=[self.first.pk])), 'name="digital_buyer"')
        self.assertNotContains(self.client.get(reverse('partners:partner_detail', args=[self.first.pk])), self.buyer.name)
        self.assertEqual(self.link(self.first).status_code, 403)
        self.first.refresh_from_db()
        self.assertEqual(self.first.digital_buyer, self.buyer)
