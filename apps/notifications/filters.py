from django.utils.translation import gettext_lazy as _
from django_filters import rest_framework as filters

from apps.notifications.models.notification import Notification


class NotificationFilter(filters.FilterSet):
    unread = filters.BooleanFilter(
        method='filter_unread',
        label=_('Only unread (true) or only read (false) notifications.'),
    )

    class Meta:
        model = Notification
        fields = ['unread']

    def filter_unread(self, queryset, name, value):
        if value is None:
            return queryset
        return queryset.filter(read_at__isnull=value)
