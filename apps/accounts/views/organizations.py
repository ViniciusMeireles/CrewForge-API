from django.utils.translation import gettext_lazy as _
from django_filters.rest_framework import backends
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiExample,
    OpenApiParameter,
    OpenApiResponse,
    extend_schema,
    inline_serializer,
)
from rest_framework import serializers, viewsets
from rest_framework import status as http_status
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.accounts.access import can_enter
from apps.accounts.exceptions import BillingSuspended, OrganizationSuspended
from apps.accounts.filters.organization import OrganizationFilter
from apps.accounts.mixins.views import ModelViewSetMixin
from apps.accounts.models.organization import Organization
from apps.accounts.permissions.organization import OrganizationPermission
from apps.accounts.serializers.organization import (
    OrganizationDetailSerializer,
    OrganizationListSerializer,
    OrganizationSerializer,
    TransferOwnershipSerializer,
)
from apps.accounts.serializers.session import SessionSerializer
from apps.accounts.services.organizations import (
    record_organization_login,
    touch_last_login,
)
from apps.accounts.services.ownership import transfer_ownership
from apps.accounts.services.session import session_data
from apps.accounts.throttles import SelectiveAuthThrottleMixin
from apps.accounts.utils.requests import get_member
from apps.audit.choices import AuditActionChoices
from apps.billing.payments import end_for_deleted_organization
from apps.generics.mixins.views import FilterOptionsMixin
from apps.generics.utils.filters import orderable_filter_factory
from apps.generics.utils.schema import (
    extend_schema_list,
    extend_schema_model_view_set,
    extend_schema_retrieve,
)

_dark_logo_parameter = OpenApiParameter(
    name='dark_logo',
    type=OpenApiTypes.BOOL,
    description=_('Whether to show the dark logo or not.'),
)


@extend_schema_model_view_set(
    model=Organization,
    login=extend_schema(
        tags=Organization.schema_tags(),
        summary=_('Enter organization'),
        description=_(
            'Set the organization of the current session: organization-scoped routes '
            'act on it. Suspended organizations are refused.'
        ),
        request=None,
        responses={
            http_status.HTTP_200_OK: SessionSerializer,
            http_status.HTTP_404_NOT_FOUND: OpenApiResponse(
                response=inline_serializer(
                    name='LoginNotFoundResponse',
                    fields={
                        'detail': serializers.CharField(),
                    },
                ),
                examples=[
                    OpenApiExample(
                        name=_('Organization not found'),
                        value={'detail': _('Organization not found.')},
                        response_only=True,
                    )
                ],
                description=_('Organization not found.'),
            ),
            http_status.HTTP_401_UNAUTHORIZED: OpenApiResponse(
                response=inline_serializer(
                    name='LoginUnauthorizedResponse',
                    fields={
                        'detail': serializers.CharField(),
                    },
                ),
                examples=[
                    OpenApiExample(
                        name=_('User not authenticated'),
                        value={'detail': _('User not authenticated.')},
                        response_only=True,
                    )
                ],
                description=_('User not authenticated.'),
            ),
        },
    ),
    transfer_ownership=extend_schema(
        tags=Organization.schema_tags(),
        summary=_('Transfer ownership'),
        description=_(
            'Make another active member the owner of the organization of the '
            'session; you become an admin. Only the owner can do it, and it asks '
            'for the current password. Both are emailed.'
        ),
        request=TransferOwnershipSerializer,
        responses={
            http_status.HTTP_204_NO_CONTENT: OpenApiResponse(
                description=_('Ownership transferred.')
            ),
        },
    ),
    list=extend_schema_list(
        model=Organization,
        responses=OrganizationListSerializer,
        parameters=[_dark_logo_parameter],
    ),
    retrieve=extend_schema_retrieve(
        model=Organization,
        responses=OrganizationDetailSerializer,
        parameters=[_dark_logo_parameter],
    ),
)
class OrganizationViewSet(
    SelectiveAuthThrottleMixin,
    FilterOptionsMixin,
    ModelViewSetMixin,
    viewsets.ModelViewSet,
):
    """View for handling organization CRUD operations."""

    serializer_class = OrganizationSerializer
    queryset = Organization.objects.all()
    http_method_names = ['get', 'put', 'patch', 'post', 'delete']
    audit_actions = {
        'create': AuditActionChoices.ORGANIZATION_CREATED,
        'update': AuditActionChoices.ORGANIZATION_UPDATED,
        'partial_update': AuditActionChoices.ORGANIZATION_UPDATED,
        'destroy': AuditActionChoices.ORGANIZATION_DELETED,
    }
    permission_classes = [OrganizationPermission]
    organization_context_exempt_actions = ('list', 'create', 'login')
    filterset_class = orderable_filter_factory(
        OrganizationListSerializer, OrganizationFilter
    )
    filter_backends = [backends.DjangoFilterBackend]

    def is_auth_throttled(self) -> bool:
        return self.action == 'transfer_ownership'

    def get_queryset(self):
        """
        Override the get_queryset method to filter organizations by the authenticated
        user.
        """
        queryset = super().get_queryset()
        if self.action in ('list', 'retrieve'):
            queryset = queryset.with_logo_images()
        if self.action in ('list', 'login') and self.auth_user:
            queryset = queryset.for_member_cards(self.auth_user)
        if self.action in ('retrieve', 'update', 'partial_update'):
            queryset = queryset.with_owner()
        if self.action == 'create':
            return queryset
        if not self.auth_user:
            return queryset.none()
        return queryset.filter(
            members__user_id=self.auth_user.id,
            members__is_active=True,
            is_active=True,
        )

    def get_audit_organization_id(self, instance) -> int | None:
        return instance.pk

    def get_audit_kwargs(self, instance) -> dict:
        if self.action == 'create':
            return {'actor_member': instance.owner}
        return {}

    def get_serializer_class(self):
        if self.action == 'list':
            return OrganizationListSerializer
        elif self.action == 'retrieve':
            return OrganizationDetailSerializer
        return super().get_serializer_class()

    @action(detail=True, methods=['post'], url_path='transfer-ownership')
    def transfer_ownership(self, request, *args, **kwargs):
        organization = self.get_object()
        serializer = TransferOwnershipSerializer(
            data=request.data, context=self.get_serializer_context()
        )
        serializer.is_valid(raise_exception=True)
        transfer_ownership(
            request,
            organization,
            member_id=serializer.validated_data['member'],
            by_owner=True,
        )
        return Response(status=http_status.HTTP_204_NO_CONTENT)

    def perform_destroy(self, instance):
        with self.audited():
            end_for_deleted_organization(
                instance, request=self.request, actor_member=self.auth_member
            )
            super().perform_destroy(instance)

    @action(detail=True, methods=['post'])
    def login(self, request, *args, **kwargs):
        """Login to the organization."""
        if not (user := self.auth_user):
            return Response(
                data={'detail': _('User not authenticated.')},
                status=http_status.HTTP_401_UNAUTHORIZED,
            )
        if not (organization := self.get_object()):
            return Response(
                data={'detail': _('Organization not found.')},
                status=http_status.HTTP_404_NOT_FOUND,
            )
        if organization.is_suspended:
            raise OrganizationSuspended()
        if not can_enter(organization, organization.viewer_role):
            raise BillingSuspended()

        request.session.cycle_key()
        request.session['organization_id'] = organization.id
        record_organization_login(organization=organization, request=request)

        member = get_member(request)
        if member and not getattr(request, 'impersonator', None):
            touch_last_login(member=member)

        data = session_data(
            request, user=user, organization=organization, member=member
        )
        serializer = SessionSerializer(instance=data, context={'request': request})
        return Response(data=serializer.data, status=http_status.HTTP_200_OK)
