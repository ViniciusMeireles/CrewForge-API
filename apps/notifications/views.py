from typing import cast

from django.utils.translation import gettext_lazy as _
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.accounts.mixins.requests import OrganizationScopedRequestMixin
from apps.notifications import catalog, services
from apps.notifications.filters import NotificationFilter
from apps.notifications.models.notification import Notification
from apps.notifications.serializers import (
    NotificationPreferencesSerializer,
    NotificationPreferencesUpdateSerializer,
    NotificationReadAllSerializer,
    NotificationSerializer,
    NotificationUnreadCountSerializer,
)

TAGS = cast(list[str], [_('Notifications')])
USER_TAGS = cast(list[str], [_('Users')])


@extend_schema_view(
    list=extend_schema(
        summary=_('List my notifications'),
        description=_(
            'List the notifications of the authenticated user, newest first: their '
            'account notifications plus those of the session Organization.'
        ),
        tags=TAGS,
    ),
)
class NotificationViewSet(
    OrganizationScopedRequestMixin, mixins.ListModelMixin, viewsets.GenericViewSet
):
    serializer_class = NotificationSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend]
    filterset_class = NotificationFilter
    organization_context_exempt_actions = ('list', 'unread_count', 'read', 'read_all')
    billing_state_exempt = True

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Notification.objects.none()
        return (
            Notification.objects.visible_to(self.request.user, self.auth_member)
            .filter(type__in=catalog.CATALOG.keys())
            .select_related('organization')
        )

    @extend_schema(
        summary=_('Count my unread notifications'),
        tags=TAGS,
        responses=NotificationUnreadCountSerializer,
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='unread-count',
        url_name='unread-count',
        filter_backends=[],
        pagination_class=None,
    )
    def unread_count(self, request, *args, **kwargs):
        return Response({'count': self.get_queryset().unread().count()})

    @extend_schema(
        summary=_('Mark a notification as read'),
        tags=TAGS,
        request=None,
        responses={
            status.HTTP_204_NO_CONTENT: OpenApiResponse(
                description=_('Marked as read.')
            ),
        },
    )
    @action(detail=True, methods=['post'], url_path='read', url_name='read')
    def read(self, request, *args, **kwargs):
        services.mark_read(self.get_queryset(), kwargs['pk'])
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        summary=_('Mark every visible notification as read'),
        tags=TAGS,
        request=None,
        responses=NotificationReadAllSerializer,
    )
    @action(
        detail=False,
        methods=['post'],
        url_path='read-all',
        url_name='read-all',
        filter_backends=[],
        pagination_class=None,
    )
    def read_all(self, request, *args, **kwargs):
        return Response({'updated': services.mark_all_read(self.get_queryset())})


class NotificationPreferencesViewSet(viewsets.GenericViewSet):
    serializer_class = NotificationPreferencesSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None
    filter_backends = []

    @extend_schema(
        summary=_('My notification email preferences'),
        tags=USER_TAGS,
        responses=NotificationPreferencesSerializer,
    )
    def retrieve(self, request, *args, **kwargs):
        return Response(
            {'preferences': services.email_preferences(request.user)},
        )

    @extend_schema(
        summary=_('Update my notification email preferences'),
        tags=USER_TAGS,
        request=NotificationPreferencesUpdateSerializer,
        responses=NotificationPreferencesSerializer,
    )
    def update(self, request, *args, **kwargs):
        serializer = NotificationPreferencesUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        preferences = services.update_email_preferences(
            request.user, serializer.validated_data['preferences'], request=request
        )
        return Response({'preferences': preferences})
