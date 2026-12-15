from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="user",
            name="is_shop_worker",
            field=models.BooleanField("Работник магазина", default=False, db_default=False),
        ),
        migrations.AddConstraint(
            model_name="user",
            constraint=models.CheckConstraint(
                condition=models.Q(is_shop_worker=False) | models.Q(is_superuser=False, is_staff=False),
                name="accounts_shop_worker_without_admin_access",
            ),
        ),
    ]
