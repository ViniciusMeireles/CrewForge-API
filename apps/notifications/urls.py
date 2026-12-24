from django.urls import include, path
from rest_framework import routers

from apps.notifications.views import (
    NotificationPreferencesViewSet,
    NotificationViewSet,
)

app_name = 'notifications'

router = routers.SimpleRouter()
router.register(r'', NotificationViewSet, basename='notifications')

urlpatterns = [
    path('api/notifications/', include(router.urls)),
    path(
        'api/accounts/users/me/notification-preferences/',
        NotificationPreferencesViewSet.as_view({'get': 'retrieve', 'put': 'update'}),
        name='users-me-notification-preferences',
    ),
]
