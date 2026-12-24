from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.validators import UniqueValidator

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.models.invitation import Invitation
from apps.accounts.models.member import Member
from apps.accounts.models.organization import Organization
from apps.accounts.serializers.organization import (
    OrganizationProfileDetailRelatedSerializer,
)
from apps.audit.serializers.audit_event import AuditEventSerializer
from apps.billing import entitlements
from apps.billing.choices import (
    BillingCycleChoices,
    NfseStatusChoices,
    SubscriptionStatusChoices,
)
from apps.billing.delinquency import delinquency_detail
from apps.billing.delinquency_serializers import DelinquencySerializer
from apps.billing.models.invoice import Invoice
from apps.billing.models.plan import Plan
from apps.billing.models.subscription import Subscription
from apps.billing.selectors import next_charge
from apps.billing.serializers import InvoiceSerializer, NextChargeSerializer
from apps.generics.utils.formats import format_amount
from apps.generics.utils.people import PersonNameSerializerMixin, person_label
from apps.platform.impersonation import can_be_impersonated
from apps.privacy.choices import (
    LISTED_DELETION_CHOICES,
    DataSubjectChoices,
    DeletionRequesterChoices,
    DeletionStatusChoices,
)
from apps.privacy.models import DeletionRequest
from apps.privacy.services import open_deletion
from apps.teams.models.team import Team

User = get_user_model()


class PlatformOverviewSerializer(serializers.Serializer):
    organizations_total = serializers.IntegerField()
    organizations_suspended = serializers.IntegerField()
    organizations_new_7d = serializers.IntegerField()
    organizations_new_30d = serializers.IntegerField()
    organizations_active_30d = serializers.IntegerField()
    users_total = serializers.IntegerField()
    users_blocked = serializers.IntegerField()
    users_new_7d = serializers.IntegerField()
    users_new_30d = serializers.IntegerField()
    mrr = serializers.DecimalField(max_digits=14, decimal_places=2)
    organizations_trialing = serializers.IntegerField()
    organizations_past_due = serializers.IntegerField()
    organizations_restricted = serializers.IntegerField()
    organizations_billing_suspended = serializers.IntegerField()


class PlatformUserRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()
    email = serializers.EmailField()


class PlatformOwnerSerializer(PlatformUserRefSerializer):
    member_id = serializers.IntegerField()
    member_since = serializers.DateTimeField()


class PlatformSuspensionSerializer(serializers.Serializer):
    suspended_at = serializers.DateTimeField()
    suspended_by = PlatformUserRefSerializer(allow_null=True)
    reason = serializers.CharField()


class PlatformOrganizationCountsSerializer(serializers.Serializer):
    active_members = serializers.IntegerField()
    teams = serializers.IntegerField()
    pending_invitations = serializers.IntegerField()


def user_ref(user) -> dict | None:
    if user is None:
        return None
    return {
        'id': user.pk,
        'full_name': person_label(user.full_name),
        'email': user.email,
    }


class PlatformOrganizationListSerializer(serializers.ModelSerializer):
    owner = serializers.SerializerMethodField()
    active_members_count = serializers.IntegerField(read_only=True)
    last_access_at = serializers.DateTimeField(read_only=True, allow_null=True)
    is_deleted = serializers.SerializerMethodField()

    class Meta:
        model = Organization
        fields = [
            'id',
            'name',
            'slug',
            'owner',
            'active_members_count',
            'created_at',
            'last_access_at',
            'status',
            'is_deleted',
        ]
        read_only_fields = fields

    @extend_schema_field(PlatformOwnerSerializer(allow_null=True))
    def get_owner(self, obj: Organization) -> dict | None:
        if not (member := obj.owner):
            return None
        return {
            **user_ref(member.user),
            'member_id': member.pk,
            'member_since': member.joined_at,
        }

    def get_is_deleted(self, obj) -> bool:
        return not obj.is_active


class PlatformSubscriptionPlanSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    code = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True)


class PlatformOrganizationSubscriptionSerializer(serializers.Serializer):
    plan = PlatformSubscriptionPlanSerializer(read_only=True)
    status = serializers.ChoiceField(
        choices=SubscriptionStatusChoices.choices, read_only=True
    )
    is_complimentary = serializers.BooleanField(read_only=True)
    trial_ends_at = serializers.DateTimeField(allow_null=True, read_only=True)


class PlatformOrganizationDetailSerializer(PlatformOrganizationListSerializer):
    profile = OrganizationProfileDetailRelatedSerializer(read_only=True)
    counts = serializers.SerializerMethodField()
    storage_bytes = serializers.IntegerField(read_only=True)
    suspension = serializers.SerializerMethodField()
    subscription = serializers.SerializerMethodField()

    class Meta(PlatformOrganizationListSerializer.Meta):
        fields = [
            *PlatformOrganizationListSerializer.Meta.fields,
            'profile',
            'counts',
            'storage_bytes',
            'suspension',
            'subscription',
        ]
        read_only_fields = fields

    @extend_schema_field(PlatformOrganizationCountsSerializer)
    def get_counts(self, obj: Organization) -> dict:
        return {
            'active_members': obj.active_members_count,
            'teams': obj.teams_count,
            'pending_invitations': obj.pending_invitations_count,
        }

    @extend_schema_field(PlatformOrganizationSubscriptionSerializer(allow_null=True))
    def get_subscription(self, obj: Organization) -> dict | None:
        try:
            subscription = obj.subscription
        except Subscription.DoesNotExist:
            return None
        return PlatformOrganizationSubscriptionSerializer(subscription).data

    @extend_schema_field(PlatformSuspensionSerializer(allow_null=True))
    def get_suspension(self, obj: Organization) -> dict | None:
        if not obj.is_suspended:
            return None
        return {
            'suspended_at': obj.suspended_at,
            'suspended_by': user_ref(obj.suspended_by),
            'reason': obj.suspension_reason,
        }


class PlatformMemberSerializer(serializers.ModelSerializer):
    user = serializers.SerializerMethodField()

    class Meta:
        model = Member
        fields = ['id', 'user', 'role', 'joined_at', 'last_login_at', 'is_active']
        read_only_fields = fields

    @extend_schema_field(PlatformUserRefSerializer)
    def get_user(self, obj: Member) -> dict:
        return user_ref(obj.user)


class PlatformTeamSerializer(serializers.ModelSerializer):
    members_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Team
        fields = ['id', 'name', 'description', 'members_count', 'created_at']
        read_only_fields = fields


class PlatformInvitationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Invitation
        fields = ['id', 'email', 'role', 'expired_at', 'last_email_sent_at']
        read_only_fields = fields


class PlatformMembershipOrganizationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organization
        fields = ['id', 'name', 'status']
        read_only_fields = fields


class PlatformMembershipSerializer(serializers.ModelSerializer):
    organization = PlatformMembershipOrganizationSerializer(read_only=True)

    class Meta:
        model = Member
        fields = ['id', 'organization', 'role', 'is_active', 'joined_at']
        read_only_fields = fields


class PlatformBlockingSerializer(serializers.Serializer):
    blocked_at = serializers.DateTimeField()
    blocked_by = PlatformUserRefSerializer(allow_null=True)
    reason = serializers.CharField()


class PlatformUserListSerializer(
    PersonNameSerializerMixin, serializers.ModelSerializer
):
    email_verified = serializers.BooleanField(read_only=True)
    organizations_count = serializers.IntegerField(read_only=True)
    is_blocked = serializers.BooleanField(read_only=True)
    is_deleted = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id',
            'username',
            'full_name',
            'email',
            'email_verified',
            'date_joined',
            'last_login',
            'organizations_count',
            'platform_role',
            'is_blocked',
            'is_deleted',
        ]
        read_only_fields = fields

    def get_is_deleted(self, obj) -> bool:
        return not obj.is_active


def requester_label(deletion: DeletionRequest) -> str:
    """Name of the platform staff; holders and the system have none."""
    if (
        deletion.requested_by != DeletionRequesterChoices.PLATFORM
        or deletion.requester is None
    ):
        return ''
    return str(person_label(deletion.requester.full_name))


class PlatformScheduledDeletionSerializer(serializers.ModelSerializer):
    requested_by = serializers.ChoiceField(
        DeletionRequesterChoices.choices, read_only=True
    )
    requested_by_label = serializers.SerializerMethodField()

    class Meta:
        model = DeletionRequest
        fields = [
            'scheduled_for',
            'requested_at',
            'requested_by',
            'requested_by_label',
            'reason',
        ]
        read_only_fields = fields

    def get_requested_by_label(self, obj) -> str:
        return requester_label(obj)


class PlatformUserDetailSerializer(PlatformUserListSerializer):
    blocking = serializers.SerializerMethodField()
    memberships = serializers.SerializerMethodField()
    can_impersonate = serializers.SerializerMethodField()
    can_block = serializers.SerializerMethodField()
    deletion = serializers.SerializerMethodField()
    is_anonymized = serializers.BooleanField(read_only=True)

    class Meta(PlatformUserListSerializer.Meta):
        fields = [
            *PlatformUserListSerializer.Meta.fields,
            'blocking',
            'memberships',
            'can_impersonate',
            'can_block',
            'deletion',
            'is_anonymized',
        ]
        read_only_fields = fields

    def _request_user(self):
        request = self.context.get('request')
        return getattr(request, 'user', None)

    @extend_schema_field(PlatformBlockingSerializer(allow_null=True))
    def get_blocking(self, obj) -> dict | None:
        if not obj.is_blocked:
            return None
        return {
            'blocked_at': obj.blocked_at,
            'blocked_by': user_ref(obj.blocked_by),
            'reason': obj.blocked_reason,
        }

    @extend_schema_field(PlatformMembershipSerializer(many=True))
    def get_memberships(self, obj) -> list[dict]:
        members = (
            Member.objects.filter(user=obj, organization__is_active=True)
            .select_related('organization')
            .order_by('organization__name', 'id')
        )
        return PlatformMembershipSerializer(members, many=True).data

    @extend_schema_field(PlatformScheduledDeletionSerializer(allow_null=True))
    def get_deletion(self, obj) -> dict | None:
        if (deletion := open_deletion(obj)) is None:
            return None
        return PlatformScheduledDeletionSerializer(deletion).data

    def get_can_impersonate(self, obj) -> bool:
        staff = self._request_user()
        return bool(staff and can_be_impersonated(staff, obj))

    def get_can_block(self, obj) -> bool:
        staff = self._request_user()
        return bool(
            staff and staff.is_platform_admin and staff.pk != obj.pk and obj.is_active
        )


class PlatformDeletionSerializer(serializers.ModelSerializer):
    kind = serializers.ChoiceField(DataSubjectChoices.choices, read_only=True)
    status = serializers.ChoiceField(LISTED_DELETION_CHOICES, read_only=True)
    subject_label = serializers.SerializerMethodField()
    requested_by = serializers.ChoiceField(
        DeletionRequesterChoices.choices, read_only=True
    )
    requested_by_label = serializers.SerializerMethodField()
    retained_invoices_count = serializers.SerializerMethodField()

    class Meta:
        model = DeletionRequest
        fields = [
            'id',
            'kind',
            'subject_id',
            'subject_label',
            'status',
            'requested_by',
            'requested_by_label',
            'reason',
            'requested_at',
            'scheduled_for',
            'completed_at',
            'retained_invoices_count',
        ]
        read_only_fields = fields

    def get_subject_label(self, obj) -> str:
        if obj.status == DeletionStatusChoices.COMPLETED:
            return ''
        if obj.organization is not None:
            return obj.organization.name
        return obj.user.full_name if obj.user is not None else ''

    def get_requested_by_label(self, obj) -> str:
        return requester_label(obj)

    def get_retained_invoices_count(self, obj) -> int:
        return 0


class ReceiptFiscalProfileSerializer(serializers.Serializer):
    legal_name = serializers.CharField()
    tax_id = serializers.CharField()
    address = serializers.CharField()


class ReceiptInvoiceSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    issued_at = serializers.DateTimeField()
    paid_at = serializers.DateTimeField(allow_null=True)
    description = serializers.CharField()
    amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    status = serializers.CharField()
    nfse_status = serializers.CharField()
    nfse_number = serializers.CharField()
    nfse_url = serializers.CharField()


class PurgeReceiptSerializer(PlatformDeletionSerializer):
    counts = serializers.DictField(child=serializers.IntegerField(), read_only=True)
    fiscal_profile = serializers.SerializerMethodField()
    invoices = serializers.SerializerMethodField()

    class Meta(PlatformDeletionSerializer.Meta):
        fields = [
            *PlatformDeletionSerializer.Meta.fields,
            'counts',
            'retained_until',
            'retention_ended_at',
            'fiscal_profile',
            'invoices',
        ]
        read_only_fields = fields

    @extend_schema_field(ReceiptFiscalProfileSerializer(allow_null=True))
    def get_fiscal_profile(self, obj) -> None:
        return None

    @extend_schema_field(ReceiptInvoiceSerializer(many=True))
    def get_invoices(self, obj) -> list:
        return []


class PlatformAuditOrganizationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organization
        fields = ['id', 'name']
        read_only_fields = fields


class PlatformAuditEventSerializer(AuditEventSerializer):
    organization = PlatformAuditOrganizationSerializer(read_only=True, allow_null=True)

    class Meta(AuditEventSerializer.Meta):
        fields = [*AuditEventSerializer.Meta.fields, 'organization', 'subject_user']
        read_only_fields = fields


REASON_MAX_LENGTH = 500
REASON_ERROR_MESSAGES = {
    'required': _('Enter a reason.'),
    'blank': _('Enter a reason.'),
    'max_length': _('Use at most 500 characters.'),
}


class ReasonRequiredSerializer(serializers.Serializer):
    reason = serializers.CharField(
        max_length=REASON_MAX_LENGTH, error_messages=REASON_ERROR_MESSAGES
    )


class ReasonOptionalSerializer(serializers.Serializer):
    reason = serializers.CharField(
        max_length=REASON_MAX_LENGTH,
        required=False,
        allow_blank=True,
        default='',
        error_messages=REASON_ERROR_MESSAGES,
    )


class ChangePlanSerializer(ReasonRequiredSerializer):
    plan = serializers.PrimaryKeyRelatedField(queryset=Plan.objects.filter_actives())

    def __init__(self, *args, organization: Organization | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.organization = organization

    def validate_plan(self, plan: Plan) -> Plan:
        subscription = getattr(self.organization, 'subscription', None)
        if subscription is not None and subscription.plan_id == plan.pk:
            raise serializers.ValidationError(
                _('The organization is already on this plan.')
            )
        return plan


class OwnershipTransferSerializer(ReasonRequiredSerializer):
    member = serializers.PrimaryKeyRelatedField(queryset=Member.objects.none())

    def __init__(self, *args, organization: Organization | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        if organization is None:
            return
        self.fields['member'].queryset = (
            Member.objects.filter_actives()
            .filter(organization=organization, user__is_active=True)
            .exclude(role=MemberRoleChoices.OWNER)
        )


class ImpersonationExitSerializer(serializers.Serializer):
    user = serializers.IntegerField(read_only=True)


def minimum_price_message() -> str:
    return _('Enter {min} or more.').format(
        min=format_amount(settings.BILLING_MIN_CHARGE)
    )


def validate_minimum_price(value: Decimal) -> Decimal:
    if value < settings.BILLING_MIN_CHARGE:
        raise serializers.ValidationError(minimum_price_message())
    return value


class PlatformEntitlementsSerializer(serializers.Serializer):
    max_members = serializers.IntegerField(allow_null=True)
    max_teams = serializers.IntegerField(allow_null=True)
    storage_mb = serializers.IntegerField(allow_null=True)
    audit = serializers.BooleanField()
    audit_retention_days = serializers.IntegerField(allow_null=True)


class PlatformEntitlementsInputSerializer(serializers.Serializer):
    max_members = serializers.IntegerField(allow_null=True, required=False, min_value=0)
    max_teams = serializers.IntegerField(allow_null=True, required=False, min_value=0)
    storage_mb = serializers.IntegerField(allow_null=True, required=False, min_value=0)
    audit = serializers.BooleanField(required=False)
    audit_retention_days = serializers.IntegerField(
        allow_null=True, required=False, min_value=0
    )


@extend_schema_field(PlatformEntitlementsInputSerializer)
class EntitlementsField(serializers.Field):
    def to_representation(self, value: Plan) -> dict:
        return {key: entitlements.value(value, key) for key in entitlements.CATALOG}

    def get_attribute(self, instance: Plan) -> Plan:
        return instance

    def to_internal_value(self, data) -> dict:
        if not isinstance(data, dict):
            raise serializers.ValidationError(_('Entitlements must be an object.'))
        if errors := entitlements.entitlement_errors(data):
            raise serializers.ValidationError(
                {key: [message] for key, message in errors.items()}
            )
        return data


@extend_schema_field(PlatformEntitlementsSerializer)
class ReadOnlyEntitlementsField(EntitlementsField):
    pass


class PlatformPlanSerializer(serializers.ModelSerializer):
    entitlements = ReadOnlyEntitlementsField(read_only=True)
    subscriptions_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Plan
        fields = [
            'id',
            'code',
            'name',
            'description',
            'monthly_price',
            'annual_price',
            'trial_days',
            'is_public',
            'is_default',
            'is_free',
            'is_active',
            'entitlements',
            'subscriptions_count',
        ]
        read_only_fields = fields


WHOLE_NUMBER_MESSAGE = _('Enter a whole number, zero or more.')
WHOLE_NUMBER_ERRORS = {
    'invalid': WHOLE_NUMBER_MESSAGE,
    'min_value': WHOLE_NUMBER_MESSAGE,
}
MAX_TRIAL_DAYS = 365


class PlatformPlanInputSerializer(serializers.ModelSerializer):
    trial_days = serializers.IntegerField(
        min_value=0, max_value=MAX_TRIAL_DAYS, error_messages=WHOLE_NUMBER_ERRORS
    )
    is_public = serializers.BooleanField()
    is_default = serializers.BooleanField()
    entitlements = EntitlementsField()

    class Meta:
        model = Plan
        fields = [
            'name',
            'description',
            'monthly_price',
            'annual_price',
            'trial_days',
            'is_public',
            'is_default',
            'entitlements',
        ]
        extra_kwargs = {
            'monthly_price': {'required': True},
            'annual_price': {'required': True},
        }

    def validate(self, attrs: dict) -> dict:
        prices = {name: attrs[name] for name in ('monthly_price', 'annual_price')}
        if self.instance is not None and self.instance.is_free:
            errors = {
                name: [_('The free plan costs nothing.')]
                for name, value in prices.items()
                if value != 0
            }
        elif all(value is None for value in prices.values()):
            errors = {'monthly_price': [_('Enter at least one price.')]}
        else:
            errors = {
                name: [minimum_price_message()]
                for name, value in prices.items()
                if value is not None and value < settings.BILLING_MIN_CHARGE
            }
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class PlatformPlanCreateSerializer(PlatformPlanInputSerializer):
    code = serializers.RegexField(
        r'^[a-z0-9]+(-[a-z0-9]+)*$',
        max_length=50,
        validators=[
            UniqueValidator(
                queryset=Plan.objects.all(),
                message=_('This code is already in use.'),
            )
        ],
        error_messages={'invalid': _('Use lowercase letters, numbers and hyphens.')},
    )

    class Meta(PlatformPlanInputSerializer.Meta):
        fields = ['code', *PlatformPlanInputSerializer.Meta.fields]


class PlatformSubscriptionDetailSerializer(PlatformOrganizationSubscriptionSerializer):
    cycle = serializers.ChoiceField(
        choices=BillingCycleChoices.choices, allow_null=True, read_only=True
    )
    current_period_end = serializers.DateTimeField(allow_null=True, read_only=True)
    cancel_at_period_end = serializers.BooleanField(read_only=True)
    next_charge = serializers.SerializerMethodField()
    plan_price = serializers.DecimalField(
        source='price', max_digits=10, decimal_places=2, allow_null=True, read_only=True
    )
    negotiated_price = serializers.DecimalField(
        max_digits=10, decimal_places=2, allow_null=True, read_only=True
    )
    negotiated_reason = serializers.CharField(read_only=True)
    minimum_price = serializers.SerializerMethodField()
    delinquency = serializers.SerializerMethodField()

    @extend_schema_field(NextChargeSerializer(allow_null=True))
    def get_next_charge(self, obj: Subscription) -> dict | None:
        charge = next_charge(obj)
        return None if charge is None else NextChargeSerializer(charge).data

    @extend_schema_field(serializers.DecimalField(max_digits=10, decimal_places=2))
    def get_minimum_price(self, obj: Subscription) -> str:
        return str(settings.BILLING_MIN_CHARGE)

    @extend_schema_field(DelinquencySerializer(allow_null=True))
    def get_delinquency(self, obj: Subscription) -> dict | None:
        detail = delinquency_detail(obj, can_manage=False)
        return None if detail is None else DelinquencySerializer(detail).data


class PlatformNfseSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=NfseStatusChoices.choices, read_only=True)
    number = serializers.CharField(read_only=True)
    url = serializers.URLField(read_only=True, allow_null=True)
    error = serializers.CharField(read_only=True)


class PlatformInvoiceSerializer(InvoiceSerializer):
    payment_url = None

    class Meta:
        model = Invoice
        fields = [
            name for name in InvoiceSerializer.Meta.fields if name != 'payment_url'
        ]
        read_only_fields = fields

    @extend_schema_field(PlatformNfseSerializer(allow_null=True))
    def get_nfse(self, obj: Invoice) -> dict | None:
        if not obj.nfse_status:
            return None
        return {
            'status': obj.nfse_status,
            'number': obj.nfse_number,
            'url': obj.nfse_url or None,
            'error': obj.nfse_error,
        }


class NegotiatedPriceSerializer(ReasonRequiredSerializer):
    price = serializers.DecimalField(
        max_digits=10, decimal_places=2, validators=[validate_minimum_price]
    )
