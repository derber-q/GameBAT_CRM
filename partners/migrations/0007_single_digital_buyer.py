import django.db.models.deletion
from django.db import migrations, models


def migrate_links(apps, schema_editor):
    partner = apps.get_model('partners', 'Partner')
    buyer = apps.get_model('digital_sales', 'Buyer')
    through = partner.digital_buyers.through
    alias = schema_editor.connection.alias
    links = {}
    existing = through.objects.using(alias).values_list('partner_id', 'buyer_id')
    primary = buyer.objects.using(alias).exclude(partner_id=None).values_list('partner_id', 'pk')
    for rows in (existing, primary):
        for partner_id, buyer_id in rows:
            if links.setdefault(partner_id, buyer_id) != buyer_id:
                raise RuntimeError(f'У партнёра №{partner_id} несколько цифровых покупателей. Сначала выберите одного.')
    partner.objects.using(alias).bulk_update(
        [partner(pk=partner_id, digital_buyer_id=buyer_id) for partner_id, buyer_id in links.items()],
        ['digital_buyer'],
    )


def restore_links(apps, schema_editor):
    partner = apps.get_model('partners', 'Partner')
    through = partner.digital_buyers.through
    alias = schema_editor.connection.alias
    rows = partner.objects.using(alias).exclude(digital_buyer_id=None).values_list('pk', 'digital_buyer_id')
    through.objects.using(alias).bulk_create(
        [through(partner_id=partner_id, buyer_id=buyer_id) for partner_id, buyer_id in rows],
    )


class Migration(migrations.Migration):
    dependencies = [('partners', '0006_digital_buyer_links')]

    operations = [
        migrations.AddField(
            model_name='partner',
            name='digital_buyer',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='+', to='digital_sales.buyer', verbose_name='Покупатель цифровых товаров'),
        ),
        migrations.RunPython(migrate_links, restore_links),
        migrations.RemoveField(model_name='partner', name='digital_buyers'),
        migrations.AlterField(
            model_name='partner',
            name='digital_buyer',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='linked_partners', to='digital_sales.buyer',
                                    verbose_name='Покупатель цифровых товаров'),
        ),
    ]
