"""Схема данных, ограничения БД и вычисляемые свойства состояния пользователей и прав.

Управление сотрудниками и stuf требует superuser; документы выдаются защищённо."""
from django.contrib.auth.models import AbstractUser, Group
from django.db import models


SHOP_WORKER_PERMISSIONS = frozenset({
    "sales.create_sale",
    "warehouse.view_global_stock",
    "warehouse.view_warehouse_stock",
})


def verification_document_path(instance, filename):
    return f"verification_documents/{instance.pk or 'new'}/{filename}"


class User(AbstractUser):
    """Пользователь CRM с Django permissions; защищённый документ не является публичным медиа."""

    full_name = models.CharField("Ф.И.О.", max_length=255, blank=True)
    phone_1 = models.CharField("Телефон №1", max_length=40, blank=True)
    phone_2 = models.CharField("Телефон №2", max_length=40, blank=True)
    phone_3 = models.CharField("Телефон №3", max_length=40, blank=True)
    telegram = models.CharField("Telegram", max_length=100, blank=True)
    is_shop_worker = models.BooleanField("Работник магазина", default=False, db_default=False)
    verification_document = models.ImageField(
        "Подтверждающий документ", upload_to=verification_document_path, blank=True
    )

    class Meta(AbstractUser.Meta):
        verbose_name = "пользователь"
        verbose_name_plural = "пользователи"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(is_shop_worker=False) | models.Q(is_superuser=False, is_staff=False),
                name="accounts_shop_worker_without_admin_access",
            ),
        ]
        permissions = [
            ("view_user_document", "Может просматривать подтверждающие документы"),
            ("reset_user_password", "Может сбрасывать пароли пользователей"),
        ]

    @property
    def role_label(self):
        if self.is_shop_worker:
            return "Работник магазина"
        return "Администратор" if self.is_superuser else "Работник"

    def has_perm(self, perm, obj=None):
        if self.is_shop_worker:
            return self.is_active and obj is None and perm in SHOP_WORKER_PERMISSIONS
        return super().has_perm(perm, obj)

    def get_all_permissions(self, obj=None):
        if self.is_shop_worker:
            return set(SHOP_WORKER_PERMISSIONS) if self.is_active and obj is None else set()
        return super().get_all_permissions(obj)

    def __str__(self):
        return self.full_name or self.username


class PermissionSetMetadata(models.Model):
    """Дополнительные метаданные набора прав Django Group; не второй источник permissions."""

    group = models.OneToOneField(Group, on_delete=models.CASCADE, related_name="gamebat_metadata", verbose_name="Набор прав")
    description = models.TextField("Описание", blank=True)

    class Meta:
        verbose_name = "описание набора прав"
        verbose_name_plural = "описания наборов прав"

    def __str__(self):
        return self.group.name
