from django.contrib.auth import get_user_model
from django.db.models import Exists, OuterRef, Q
from django.utils.translation import gettext_lazy as _
from django_filters.rest_framework import filters, filterset

from apps.accounts.choices import (
    MemberRoleChoices,
    OrganizationStatusChoices,
    PlatformRoleChoices,
)
from apps.accounts.models.member import Member
from apps.accounts.models.organization import Organization
from apps.audit.choices import PLAN_ACTION_PREFIX
from apps.audit.models.audit_event import AuditEvent
from apps.billing.choices import SubscriptionStatusChoices
from apps.generics.utils.filters import PeriodValidationMixin, StableOrderingFilter
from apps.privacy.choices import DataSubjectChoices, DeletionStatusChoices
from apps.privacy.models import DeletionRequest

User = get_user_model()


class DeletedFilterMixin:
    def filter_queryset(self, queryset):
        if not self.form.cleaned_data.get('deleted'):
            queryset = queryset.filter(is_active=True)
        return super().filter_queryset(queryset)


class PlatformOrganizationFilter(
    PeriodValidationMixin, DeletedFilterMixin, filterset.FilterSet
):
    period_fields = ('created_at',)

    search = filters.CharFilter(method='filter_search', label=_('Search'))
    status = filters.ChoiceFilter(choices=OrganizationStatusChoices.choices)
    billing_status = filters.ChoiceFilter(
        field_name='subscription__status',
        choices=SubscriptionStatusChoices.choices,
        label=_('Billing status'),
    )
    created_at = filters.DateFromToRangeFilter()
    deleted = filters.BooleanFilter(method='filter_noop', label=_('Include deleted'))
    order_by = StableOrderingFilter(
        fields=(
            ('name', 'name'),
            ('created_at', 'created_at'),
            ('last_access_at', 'last_access_at'),
            ('active_members_count', 'active_members_count'),
        ),
    )

    class Meta:
        model = Organization
        fields = ['search', 'status', 'billing_status', 'created_at', 'deleted']

    def filter_search(self, queryset, name, value):
        return queryset.filter(
            Q(name__icontains=value)
            | Q(slug__icontains=value)
            | Exists(
                Member.objects.filter(
                    organization=OuterRef('pk'),
                    role=MemberRoleChoices.OWNER,
                    is_active=True,
                    user__email__icontains=value,
                )
            )
        )

    def filter_noop(self, queryset, name, value):
        return queryset


class PlatformUserFilter(
    PeriodValidationMixin, DeletedFilterMixin, filterset.FilterSet
):
    period_fields = ('date_joined',)

    search = filters.CharFilter(method='filter_search', label=_('Search'))
    verified = filters.BooleanFilter(method='filter_verified', label=_('Verified'))
    blocked = filters.BooleanFilter(method='filter_blocked', label=_('Blocked'))
    platform_role = filters.ChoiceFilter(choices=PlatformRoleChoices.choices)
    date_joined = filters.DateFromToRangeFilter()
    deleted = filters.BooleanFilter(method='filter_noop', label=_('Include deleted'))
    order_by = StableOrderingFilter(
        fields=(
            ('full_name', 'full_name'),
            ('date_joined', 'date_joined'),
            ('last_login', 'last_login'),
        ),
    )

    class Meta:
        model = User
        fields = ['search', 'verified', 'blocked', 'platform_role', 'date_joined']

    def filter_search(self, queryset, name, value):
        return queryset.filter(
            Q(full_name__icontains=value)
            | Q(email__icontains=value)
            | Q(username__icontains=value)
        )

    def filter_verified(self, queryset, name, value):
        return queryset.filter(email_verified_at__isnull=not value)

    def filter_blocked(self, queryset, name, value):
        return queryset.filter(blocked_at__isnull=not value)

    def filter_noop(self, queryset, name, value):
        return queryset


class PlatformMemberFilter(filterset.FilterSet):
    search = filters.CharFilter(method='filter_search', label=_('Search'))
    is_active = filters.BooleanFilter()
    exclude_owner = filters.BooleanFilter(
        method='filter_exclude_owner', label=_('Exclude owner')
    )

    class Meta:
        model = Member
        fields = ['search', 'is_active', 'exclude_owner']

    def filter_search(self, queryset, name, value):
        return queryset.filter(
            Q(user__full_name__icontains=value)
            | Q(user__email__icontains=value)
            | Q(nickname__icontains=value)
        )

    def filter_exclude_owner(self, queryset, name, value):
        if not value:
            return queryset
        return queryset.exclude(role=MemberRoleChoices.OWNER)


class PlatformDeletionFilter(filterset.FilterSet):
    status = filters.ChoiceFilter(
        choices=[
            choice
            for choice in DeletionStatusChoices.choices
            if choice[0]
            in (DeletionStatusChoices.SCHEDULED, DeletionStatusChoices.COMPLETED)
        ],
        method='filter_status',
        label=_('Status'),
    )
    kind = filters.ChoiceFilter(choices=DataSubjectChoices.choices)
    ordering = StableOrderingFilter(
        fields=(
            ('requested_at', 'requested_at'),
            ('scheduled_for', 'scheduled_for'),
            ('completed_at', 'completed_at'),
        ),
    )

    class Meta:
        model = DeletionRequest
        fields = ['status', 'kind']

    def filter_status(self, queryset, name, value):
        if value == DeletionStatusChoices.SCHEDULED:
            return queryset.filter(status__in=DeletionRequest.OPEN_STATUSES)
        return queryset.filter(status=value)


class PlatformAuditEventFilter(PeriodValidationMixin, filterset.FilterSet):
    period_fields = ('created_at',)
    scope_account = 'account'
    scope_organization = 'organization'

    created_at = filters.DateFromToRangeFilter()
    organization = filters.ModelChoiceFilter(
        queryset=Organization.objects.all(), label=_('Organization')
    )
    user = filters.NumberFilter(method='filter_user', label=_('User'))
    scope = filters.ChoiceFilter(
        method='filter_scope',
        label=_('Scope'),
        choices=(
            (scope_account, _('Account')),
            (scope_organization, _('Organization')),
        ),
    )

    class Meta:
        model = AuditEvent
        fields = {
            'action': ['exact', 'in'],
            'target_type': ['exact', 'in'],
        }
        options_extra_kwargs = {
            'organization': {
                'label_field_name': 'name',
                'filter_lookup_expr': 'unaccent__icontains',
            }
        }

    def filter_user(self, queryset, name, value):
        return queryset.filter(Q(actor_user_id=value) | Q(subject_user_id=value))

    def filter_scope(self, queryset, name, value):
        if value == self.scope_account:
            return queryset.filter(organization__isnull=True).exclude(
                action__startswith=PLAN_ACTION_PREFIX
            )
        return queryset.filter(organization__isnull=False)
