from rest_framework import serializers

from apps.accounts.models.member import Member
from apps.accounts.serializers.organization import OrganizationListSerializer
from apps.accounts.serializers.user import UserReadySerializer
from apps.billing.choices import SubscriptionStatusChoices
from apps.billing.delinquency_serializers import DelinquencySerializer
from apps.generics.utils.people import PersonNameSerializerMixin
from apps.privacy.serializers import (
    LegalDocumentSummarySerializer,
    ScheduledDeletionSerializer,
)


class MemberPermissionsSerializer(serializers.ModelSerializer):
    class Meta:
        model = Member
        fields = [
            'is_owner',
            'is_admin',
            'is_manager',
            'is_member',
            'has_owner_permission',
            'has_admin_permission',
            'has_manager_permission',
            'has_member_permission',
        ]


class MemberAccessSerializer(serializers.ModelSerializer):
    members = serializers.BooleanField(source='has_members_access', read_only=True)
    invitations = serializers.BooleanField(
        source='has_invitations_access', read_only=True
    )
    teams = serializers.BooleanField(source='has_teams_access', read_only=True)
    organization_settings = serializers.BooleanField(
        source='has_organization_settings_access', read_only=True
    )
    audit = serializers.BooleanField(source='has_audit_access', read_only=True)
    billing = serializers.BooleanField(source='has_billing_access', read_only=True)
    billing_manage = serializers.BooleanField(
        source='has_billing_manage_access', read_only=True
    )
    ownership = serializers.BooleanField(source='has_ownership_access', read_only=True)

    class Meta:
        model = Member
        fields = [
            'members',
            'invitations',
            'teams',
            'organization_settings',
            'audit',
            'billing',
            'billing_manage',
            'ownership',
        ]


class MemberSessionSerializer(serializers.ModelSerializer):
    permissions = MemberPermissionsSerializer(source='*', read_only=True)
    access = MemberAccessSerializer(source='*', read_only=True)

    class Meta:
        model = Member
        fields = ['id', 'role', 'nickname', 'permissions', 'access', 'last_login_at']


class SessionUserSerializer(UserReadySerializer):
    class Meta(UserReadySerializer.Meta):
        fields = [*UserReadySerializer.Meta.fields, 'platform_role']
        read_only_fields = fields


class SessionPersonSerializer(PersonNameSerializerMixin, serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    full_name = serializers.CharField(read_only=True)


class SessionImpersonationSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    target = SessionPersonSerializer(read_only=True)
    staff = SessionPersonSerializer(read_only=True)
    expires_at = serializers.DateTimeField(read_only=True)


class SessionPlanSerializer(serializers.Serializer):
    code = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True)


class SessionSubscriptionSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=SubscriptionStatusChoices.choices, read_only=True
    )
    plan = SessionPlanSerializer(read_only=True)
    trial_ends_at = serializers.DateTimeField(read_only=True, allow_null=True)
    is_complimentary = serializers.BooleanField(read_only=True)
    delinquency = DelinquencySerializer(read_only=True, allow_null=True)


class SessionSerializer(serializers.Serializer):
    user = SessionUserSerializer()
    organizations = OrganizationListSerializer(many=True, read_only=True)
    organization = OrganizationListSerializer(allow_null=True, default=None)
    member = MemberSessionSerializer(allow_null=True, default=None)
    read_only = serializers.BooleanField(  # type: ignore[assignment]
        read_only=True, default=False
    )
    impersonation = SessionImpersonationSerializer(allow_null=True, default=None)
    subscription = SessionSubscriptionSerializer(allow_null=True, default=None)
    pending_documents = LegalDocumentSummarySerializer(
        many=True, read_only=True, default=list
    )
    account_deletion = ScheduledDeletionSerializer(allow_null=True, default=None)


class CookieSettingsSerializer(serializers.Serializer):
    session_cookie_samesite = serializers.CharField()
    session_cookie_secure = serializers.BooleanField()
    csrf_cookie_samesite = serializers.CharField()
    csrf_cookie_secure = serializers.BooleanField()


class SessionConfigSerializer(serializers.Serializer):
    session_configured = serializers.BooleanField()
    cookie_settings = CookieSettingsSerializer(required=False)
    cors_allowed_origins = serializers.ListField(
        child=serializers.CharField(), required=False
    )
    cors_allow_credentials = serializers.BooleanField(required=False)
    debug = serializers.BooleanField(required=False)
