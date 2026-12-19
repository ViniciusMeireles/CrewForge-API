from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.contrib.auth import get_user_model
from django.db.models import (
    Case,
    Count,
    DecimalField,
    F,
    IntegerField,
    Max,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Coalesce

from apps.accounts.choices import OrganizationStatusChoices
from apps.accounts.models.files import StoredFile
from apps.accounts.models.invitation import Invitation
from apps.accounts.models.member import Member
from apps.accounts.models.organization import Organization
from apps.billing.choices import BillingCycleChoices, SubscriptionStatusChoices
from apps.billing.models.plan import Plan
from apps.billing.models.subscription import Subscription
from apps.billing.pricing import CENT, MONTHS
from apps.platform.consts import (
    PLATFORM_ACTIVE_ORGANIZATION_DAYS,
    PLATFORM_NEW_RECORDS_DAYS,
)
from apps.teams.models.team import Team

User = get_user_model()


def _subquery_aggregate(queryset: QuerySet, expression, field: str = 'organization'):
    rows = queryset.filter(**{field: OuterRef('pk')}).order_by().values(field)
    return Coalesce(
        Subquery(rows.annotate(value=expression).values('value')[:1]),
        Value(0),
        output_field=IntegerField(),
    )


def _active_members():
    return Member.objects.filter(is_active=True, user__is_active=True)


def organizations_queryset() -> QuerySet[Organization]:
    return (
        Organization.objects.with_owner()
        .select_related('profile', 'suspended_by')
        .annotate(
            active_members_count=_subquery_aggregate(_active_members(), Count('id')),
            last_access_at=Subquery(
                _active_members()
                .filter(organization=OuterRef('pk'))
                .order_by()
                .values('organization')
                .annotate(value=Max('last_login_at'))
                .values('value')[:1]
            ),
        )
        .order_by('-created_at', '-id')
    )


def organization_detail_queryset() -> QuerySet[Organization]:
    return (
        organizations_queryset()
        .select_related('subscription__plan')
        .annotate(
            teams_count=_subquery_aggregate(
                Team.objects.filter(is_active=True), Count('id')
            ),
            pending_invitations_count=_subquery_aggregate(
                Invitation.objects.filter(is_active=True).filter_pending(), Count('id')
            ),
            storage_bytes=_subquery_aggregate(
                StoredFile.objects.filter(is_active=True), Sum('size')
            ),
        )
    )


def users_queryset() -> QuerySet:
    return User.objects.annotate(
        organizations_count=_subquery_aggregate(
            _active_members().filter(organization__is_active=True),
            Count('id'),
            field='user',
        ),
    ).order_by('-date_joined', '-id')


def plans_queryset() -> QuerySet[Plan]:
    return Plan.objects.annotate(
        subscriptions_count=_subquery_aggregate(
            Subscription.objects.filter(organization__is_active=True),
            Count('id'),
            field='plan',
        )
    ).order_by('sort_order', 'id')


def billing_metrics() -> dict:
    recurring = Coalesce(
        F('negotiated_price'),
        F('price'),
        output_field=DecimalField(max_digits=10, decimal_places=2),
    )
    months = Case(
        When(
            cycle=BillingCycleChoices.ANNUAL,
            then=Value(Decimal(MONTHS[BillingCycleChoices.ANNUAL])),
        ),
        default=Value(Decimal(1)),
        output_field=DecimalField(max_digits=4, decimal_places=2),
    )
    metrics = Subscription.objects.filter(organization__is_active=True).aggregate(
        mrr=Sum(
            recurring / months,
            filter=Q(cycle__isnull=False)
            & Q(
                status__in=(
                    SubscriptionStatusChoices.ACTIVE,
                    SubscriptionStatusChoices.PAST_DUE,
                    SubscriptionStatusChoices.RESTRICTED,
                )
            ),
            output_field=DecimalField(max_digits=24, decimal_places=10),
        ),
        organizations_trialing=Count(
            'id', filter=Q(status=SubscriptionStatusChoices.TRIALING)
        ),
        organizations_past_due=Count(
            'id', filter=Q(status=SubscriptionStatusChoices.PAST_DUE)
        ),
        organizations_restricted=Count(
            'id', filter=Q(status=SubscriptionStatusChoices.RESTRICTED)
        ),
        organizations_billing_suspended=Count(
            'id', filter=Q(status=SubscriptionStatusChoices.SUSPENDED)
        ),
    )
    mrr = metrics['mrr'] or Decimal('0')
    return {**metrics, 'mrr': mrr.quantize(CENT, rounding=ROUND_HALF_UP)}


def overview(*, now: datetime) -> dict:
    organizations = Organization.objects.filter(is_active=True)
    users = User.objects.filter(is_active=True)
    active_since = now - timedelta(days=PLATFORM_ACTIVE_ORGANIZATION_DAYS)
    organization_counts = organizations.aggregate(
        organizations_total=Count('id'),
        organizations_suspended=Count(
            'id', filter=Q(status=OrganizationStatusChoices.SUSPENDED)
        ),
        **{
            f'organizations_new_{days}d': Count(
                'id', filter=Q(created_at__gte=now - timedelta(days=days))
            )
            for days in PLATFORM_NEW_RECORDS_DAYS
        },
    )
    user_counts = users.aggregate(
        users_total=Count('id'),
        users_blocked=Count('id', filter=Q(blocked_at__isnull=False)),
        **{
            f'users_new_{days}d': Count(
                'id', filter=Q(date_joined__gte=now - timedelta(days=days))
            )
            for days in PLATFORM_NEW_RECORDS_DAYS
        },
    )
    organizations_active = (
        organizations.filter(
            members__is_active=True,
            members__last_login_at__gte=active_since,
        )
        .distinct()
        .count()
    )
    return {
        **organization_counts,
        **user_counts,
        'organizations_active_30d': organizations_active,
        **billing_metrics(),
    }
