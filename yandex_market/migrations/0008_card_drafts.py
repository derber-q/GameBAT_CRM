"""Только новая структура черновиков; рабочие данные не переносятся."""
import uuid

import django.core.serializers.json
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("yandex_market", "0007_label_cache_signature"),
        ("catalog", "0033_hide_from_wholesale_price"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="YandexCardDraft",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("category_id", models.PositiveBigIntegerField(blank=True, null=True)),
                ("content", models.JSONField(blank=True, default=dict, encoder=django.core.serializers.json.DjangoJSONEncoder)),
                ("parameters", models.JSONField(blank=True, default=list, encoder=django.core.serializers.json.DjangoJSONEncoder)),
                ("sources", models.JSONField(blank=True, default=dict, encoder=django.core.serializers.json.DjangoJSONEncoder)),
                ("review_required", models.JSONField(blank=True, default=list, encoder=django.core.serializers.json.DjangoJSONEncoder)),
                ("status", models.CharField(choices=[("draft", "Черновик"), ("queued", "Отправка запрошена")], default="draft", max_length=16)),
                ("revision", models.PositiveIntegerField(default=1)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("cd", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="yandex_drafts", to="catalog.cd")),
                ("tech", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="yandex_drafts", to="catalog.tech")),
                ("integration", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="card_drafts", to="yandex_market.integration")),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ],
            options={"constraints": [
                models.CheckConstraint(condition=(models.Q(cd__isnull=False, tech__isnull=True) | models.Q(cd__isnull=True, tech__isnull=False)), name="ym_draft_exact_product"),
                models.UniqueConstraint(condition=models.Q(cd__isnull=False), fields=("integration", "cd"), name="ym_draft_unique_cd"),
                models.UniqueConstraint(condition=models.Q(tech__isnull=False), fields=("integration", "tech"), name="ym_draft_unique_tech"),
            ]},
        ),
        migrations.CreateModel(
            name="YandexDraftImage",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("image", models.ImageField(upload_to="yandex/drafts/%Y/%m/")),
                ("position", models.PositiveIntegerField(default=0)),
                ("source", models.JSONField(blank=True, default=dict, encoder=django.core.serializers.json.DjangoJSONEncoder)),
                ("rights_status", models.CharField(default="review_required", max_length=40)),
                ("active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("draft", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="images", to="yandex_market.yandexcarddraft")),
                ("rights_confirmed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["position", "id"]},
        ),
        migrations.CreateModel(
            name="YandexCardImport",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("revision", models.PositiveIntegerField()),
                ("archive", models.FileField(upload_to="yandex/ai_imports/%Y/%m/")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("expires_at", models.DateTimeField()),
                ("applied_at", models.DateTimeField(blank=True, null=True)),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ("draft", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="imports", to="yandex_market.yandexcarddraft")),
            ],
        ),
    ]
