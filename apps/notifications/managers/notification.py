from datetime import timedelta

from django.conf import settings
from django.db import models


class NotificationQuerySet(models.QuerySet):
    def for_user(self, user):
        return self.filter(user=user)

    def visible_to(self, user, member=None):
        scope = models.Q(organization__isnull=True)
        if member is not None and member.user_id == user.pk:
            scope |= models.Q(organization_id=member.organization_id)
        return self.filter(user=user).filter(scope)

    def unread(self):
        return self.filter(read_at__isnull=True)

    def expired(self, now):
        days = settings.NOTIFICATION_RETENTION_DAYS
        return self.filter(created_at__lt=now - timedelta(days=days))


NotificationManager = models.Manager.from_queryset(NotificationQuerySet)
