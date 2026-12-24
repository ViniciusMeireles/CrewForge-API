from functools import cached_property

from django.utils.translation import gettext_lazy as _
from django_filters.rest_framework import backends
from drf_spectacular.utils import (
    OpenApiExample,
    OpenApiParameter,
    OpenApiResponse,
    OpenApiTypes,
    extend_schema,
    inline_serializer,
)
from rest_framework import serializers, viewsets
from rest_framework import status as http_status
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.accounts.choices import InvitationErrorMessages, InvitationStatusChoices
from apps.accounts.consts import INVITATION_LOOKUP_URL_KWARG
from apps.accounts.filters.members import MemberFilter
from apps.accounts.mixins.views import ModelViewSetMixin, OrganizationScopedViewSetMixin
from apps.accounts.models.invitation import Invitation
from apps.accounts.models.member import Member
from apps.accounts.permissions.member import MemberPermission
from apps.accounts.serializers.member import (
    MemberModelSerializer,
    MemberRoleUpdateSerializer,
    MemberUpdateSerializer,
    MemberWithInviteCreateSerializer,
)
from apps.accounts.services.auth import record_signup
from apps.accounts.services.invitations import (
    InvitationRefusedError,
    lock_acceptable_invitation,
)
from apps.accounts.utils.auth_cookies import (
    enforce_csrf,
    move_auth_token_to_cookies,
    wants_cookie_transport,
)
from apps.audit.choices import AuditActionChoices
from apps.billing.entitlements import MAX_MEMBERS
from apps.generics.mixins.views import FilterOptionsMixin
from apps.generics.utils.filters import orderable_filter_factory
from apps.generics.utils.schema import (
    extend_schema_model_view_set,
    extend_schema_update,
)
from apps.notifications.services import notify_member_removed, notify_role_changed


@extend_schema_model_view_set(
    model=Member,
    create_with_invite=extend_schema(
        request=MemberWithInviteCreateSerializer,
        parameters=[
            OpenApiParameter(
                name='invitation_key',
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.PATH,
                description=_('The secret key of the invitation.'),
                required=True,
            ),
        ],
        tags=Member.schema_tags(),
        summary=_('Join with invitation'),
        description=_(
            'Create the member of the authenticated user from the invitation '
            'identified by its secret key.'
        ),
        responses={
            http_status.HTTP_200_OK: MemberWithInviteCreateSerializer,
            http_status.HTTP_400_BAD_REQUEST: OpenApiResponse(
                response=inline_serializer(
                    name='CreateWithInviteBadRequest',
                    fields={'detail': serializers.CharField()},
                ),
                examples=[
                    OpenApiExample(
                        name=InvitationErrorMessages.INVITATION_EXPIRED.label,
                        value={
                            'detail': str(
                                InvitationErrorMessages.INVITATION_EXPIRED.label
                            )
                        },
                        response_only=True,
                    ),
                    OpenApiExample(
                        name=InvitationErrorMessages.USER_ALREADY_MEMBER.label,
                        value={
                            'detail': str(
                                InvitationErrorMessages.USER_ALREADY_MEMBER.label
                            )
                        },
                        response_only=True,
                    ),
                ],
                description=_(
                    'The invitation is expired or the user is already a member.'
                ),
            ),
            http_status.HTTP_404_NOT_FOUND: OpenApiResponse(
                response=inline_serializer(
                    name='CreateWithInviteNotFound',
                    fields={'detail': serializers.CharField()},
                ),
                examples=[
                    OpenApiExample(
                        name=InvitationErrorMessages.INVITATION_NOT_FOUND.label,
                        value={
                            'detail': str(
                                InvitationErrorMessages.INVITATION_NOT_FOUND.label
                            )
                        },
                        response_only=True,
                    ),
                ],
                description=_('Invitation not found or already accepted/expired.'),
            ),
        },
    ),
    # Create route is excluded
    create=extend_schema(exclude=True),
    update_role=extend_schema(
        request=MemberRoleUpdateSerializer,
        responses={
            http_status.HTTP_200_OK: MemberRoleUpdateSerializer,
            http_status.HTTP_400_BAD_REQUEST: OpenApiTypes.NONE,
        },
        tags=Member.schema_tags(),
        summary=_('Update member role'),
        description=_('Change the role of the member.'),
    ),
    update=extend_schema_update(
        model=Member,
        request=MemberUpdateSerializer,
        responses={
            http_status.HTTP_200_OK: MemberUpdateSerializer,
            http_status.HTTP_400_BAD_REQUEST: OpenApiTypes.NONE,
        },
    ),
)
class MemberViewSet(
    OrganizationScopedViewSetMixin,
    FilterOptionsMixin,
    ModelViewSetMixin,
    viewsets.ModelViewSet,
):
    queryset = Member.objects.select_related('user')
    http_method_names = ['get', 'post', 'put', 'patch', 'delete']
    audit_actions = {
        'create_with_invite': AuditActionChoices.MEMBER_JOINED,
        'update': AuditActionChoices.MEMBER_UPDATED,
        'partial_update': AuditActionChoices.MEMBER_UPDATED,
        'update_role': AuditActionChoices.MEMBER_ROLE_CHANGED,
        'destroy': AuditActionChoices.MEMBER_REMOVED,
    }
    permission_classes = [MemberPermission]
    organization_context_exempt_actions = ('create_with_invite',)
    plan_limits = {'create_with_invite': MAX_MEMBERS}

    def get_plan_limit_organization(self, serializer):
        if self.action == 'create_with_invite':
            return self.invitation.organization if self.invitation else None
        return super().get_plan_limit_organization(serializer)

    filterset_class = orderable_filter_factory(MemberModelSerializer, MemberFilter)
    filter_backends = [backends.DjangoFilterBackend]
    options_custom_actions = {'update_role': 'form_options_update_role'}

    base_filters = {'is_active': True}

    def perform_update(self, serializer):
        previous_role = serializer.instance.role
        with self.audited():
            super().perform_update(serializer)
            if self.action == 'update_role':
                notify_role_changed(serializer.instance, previous_role)

    def perform_destroy(self, instance):
        with self.audited():
            super().perform_destroy(instance)
            if instance.user_id != self.request.user.pk:
                notify_member_removed(instance)

    def get_serializer_class(self):
        """Get the serializer class for the view."""
        if self.action in ['update', 'partial_update']:
            return MemberUpdateSerializer
        elif self.action == 'update_role':
            return MemberRoleUpdateSerializer
        elif self.action == 'create_with_invite':
            return MemberWithInviteCreateSerializer
        return MemberModelSerializer

    def get_audit_kwargs(self, instance) -> dict:
        if self.action == 'create_with_invite':
            return {'actor_member': instance}
        return {}

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if self.action == 'create_with_invite' and (invitation := self.invitation):
            context['invitation'] = invitation
        return context

    def _pending_invitations(self):
        return Invitation.objects.filter_effective_status(
            InvitationStatusChoices.PENDING
        ).filter(key=self.kwargs.get(INVITATION_LOOKUP_URL_KWARG), is_active=True)

    @cached_property
    def invitation(self) -> Invitation | None:
        """The pending invitation of the URL key."""
        return self._pending_invitations().get_or_none()

    def create(self, request, *args, **kwargs):
        """Deprecated create action."""
        return Response(
            data={
                'detail': _(
                    'This route is not available anymore. Use the `create_with_invite` '
                    'route instead.'
                )
            },
            status=http_status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    @action(
        detail=False,
        methods=['post'],
        url_path='create-with-invite/(?P<invitation_key>[^/.]+)',
    )
    def create_with_invite(self, request, *args, **kwargs):
        """Create a new member."""
        if wants_cookie_transport(request):
            enforce_csrf(request)
        try:
            with lock_acceptable_invitation(
                pending=self._pending_invitations()
            ) as invitation:
                self.__dict__['invitation'] = invitation
                if invitation is None:
                    return Response(
                        data={
                            'detail': InvitationErrorMessages.INVITATION_NOT_FOUND.label
                        },
                        status=http_status.HTTP_404_NOT_FOUND,
                    )
                response = super().create(request, *args, **kwargs)
        except InvitationRefusedError as exc:
            return Response(
                data={'detail': str(exc)}, status=http_status.HTTP_400_BAD_REQUEST
            )
        record_signup(
            request=request,
            user_id=(response.data.get('user') or {}).get('id'),
            invitation_id=invitation.pk,
        )
        return move_auth_token_to_cookies(request, response, response.data.get('user'))

    @action(detail=True, methods=['patch'], url_path='update-role')
    def update_role(self, request, *args, **kwargs):
        """Update the role of a member."""
        kwargs.update({'partial': True})
        return self.update(request, *args, **kwargs)

    @extend_schema(
        summary=_('Role form options'),
        description=_(
            'Return the choices of the member role form. Send a field name as '
            'query parameter to get only that field.'
        ),
    )
    @action(detail=False, methods=['get'], url_path='form-options-update-role')
    def form_options_update_role(self, request, *args, **kwargs):
        return self.form_options(request, *args, **kwargs)
