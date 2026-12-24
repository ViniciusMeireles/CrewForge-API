from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class NotificationPreference(models.Model):
    user = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='notification_preferences',
        verbose_name=_('User'),
    )
    type = models.CharField(max_length=64, verbose_name=_('Type'))
    email = models.BooleanField(default=True, verbose_name=_('Email'))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_('Updated At'))

    class Meta:
        verbose_name = _('Notification preference')
        verbose_name_plural = _('Notification preferences')
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'type'],
                name='unique_notification_preference_per_user',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.type}: {self.email}'
