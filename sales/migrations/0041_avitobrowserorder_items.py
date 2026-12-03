from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('sales', '0040_sale_label_print_job')]
    operations = [
        migrations.AddField(model_name='avitobrowserorder', name='items',
                            field=models.JSONField(blank=True, default=list)),
        migrations.AddField(model_name='avitobrowserorder', name='expected_count',
                            field=models.PositiveIntegerField(blank=True, null=True)),
    ]
