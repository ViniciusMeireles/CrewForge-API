from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.notifications import catalog
from apps.notifications.managers.notification import NotificationManager


class Notification(models.Model):
    user = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='notifications',
        verbose_name=_('User'),
    )
    organization = models.ForeignKey(
        to='accounts.Organization',
        on_delete=models.CASCADE,
        related_name='notifications',
        null=True,
        blank=True,
        verbose_name=_('Organization'),
    )
    type = models.CharField(max_length=64, verbose_name=_('Type'))
    params = models.JSONField(default=dict, blank=True, verbose_name=_('Parameters'))
    read_at = models.DateTimeField(null=True, blank=True, verbose_name=_('Read At'))
    created_at = models.DateTimeField(
        auto_now_add=True, db_index=True, verbose_name=_('Created At')
    )

    objects = NotificationManager()

    class Meta:
        verbose_name = _('Notification')
        verbose_name_plural = _('Notifications')
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(
                fields=['user', 'organization', '-created_at'],
                name='notification_list_idx',
            ),
            models.Index(
                fields=['user', 'organization'],
                condition=models.Q(read_at__isnull=True),
                name='notification_unread_idx',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.type} → {self.user_id}'

    @property
    def entry(self) -> catalog.NotificationType | None:
        return catalog.find_type(self.type)

    @property
    def is_read(self) -> bool:
        return self.read_at is not None
