"""Ссылки изображений и AI ZIP на Диск; перенос содержимого выполняется отдельно."""
from django.db import migrations, models
import yandex_market.storage


class Migration(migrations.Migration):
    dependencies = [("yandex_market", "0008_card_drafts")]
    operations = [
        migrations.AlterField(model_name="yandexdraftimage", name="image",
            field=models.ImageField(upload_to="yandex/drafts/%Y/%m/", max_length=255, storage=yandex_market.storage.YandexDiskStorage())),
        migrations.AlterField(model_name="media", name="image",
            field=models.ImageField(upload_to="yandex/products/%Y/%m/", max_length=255, storage=yandex_market.storage.YandexDiskStorage())),
        migrations.AlterField(model_name="yandexcardimport", name="archive",
            field=models.FileField(upload_to="yandex/ai_imports/%Y/%m/", max_length=255, storage=yandex_market.storage.YandexDiskStorage())),
    ]
