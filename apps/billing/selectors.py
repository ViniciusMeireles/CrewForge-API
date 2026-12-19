from django.db.models import Case, IntegerField, QuerySet, Sum, Value, When

from apps.accounts.models.files import StoredFile
from apps.accounts.models.invitation import Invitation
from apps.accounts.models.member import Member
from apps.accounts.models.organization import Organization
from apps.billing import delinquency, enforcement
from apps.billing.choices import InvoiceStatusChoices
from apps.billing.entitlements import (
    MAX_MEMBERS,
    MAX_TEAMS,
    plan_for,
    storage_bytes,
    value,
)
from apps.billing.models.invoice import Invoice
from apps.billing.models.subscription import Subscription
from apps.teams.models.team import Team


def active_members_count(organization: Organization) -> int:
    return Member.objects.filter(organization=organization, is_active=True).count()


def pending_invitations_count(organization: Organization) -> int:
    return Invitation.objects.filter(organization=organization).filter_pending().count()


def active_teams_count(organization: Organization) -> int:
    return Team.objects.filter(organization=organization, is_active=True).count()


def used_storage_bytes(organization: Organization) -> int:
    total = StoredFile.objects.filter(
        organization=organization, is_active=True
    ).aggregate(total=Sum('size'))['total']
    return total or 0


def usage(organization: Organization) -> dict[str, dict[str, int | None]]:
    plan = plan_for(organization)
    return {
        'members': {
            'current': active_members_count(organization),
            'max': value(plan, MAX_MEMBERS),
        },
        'teams': {
            'current': active_teams_count(organization),
            'max': value(plan, MAX_TEAMS),
        },
        'storage': {
            'current': used_storage_bytes(organization),
            'max': storage_bytes(plan),
        },
    }


def session_subscription(member: Member | None) -> dict | None:
    if member is None or not member.has_billing_access:
        return None
    try:
        subscription = member.organization.subscription
    except Subscription.DoesNotExist:
        return None
    return {
        'status': enforcement.enforced_status(subscription),
        'plan': subscription.plan,
        'trial_ends_at': subscription.trial_ends_at,
        'is_complimentary': subscription.is_complimentary,
        'delinquency': delinquency.delinquency_detail(
            subscription, can_manage=member.has_billing_manage_access
        ),
    }


def is_read_only(member: Member | None) -> bool:
    return member is not None and (
        enforcement.organization_status(member.organization) == enforcement.RESTRICTED
    )


def invoices_for_organization(organization: Organization) -> QuerySet[Invoice]:
    """The overdue Invoices first, then the newest."""
    return (
        Invoice.objects.filter(subscription__organization=organization)
        .annotate(
            overdue_first=Case(
                When(status=InvoiceStatusChoices.OVERDUE, then=Value(0)),
                default=Value(1),
                output_field=IntegerField(),
            )
        )
        .order_by('overdue_first', '-issued_at', '-id')
    )


def _plan_summary(plan) -> dict:
    return {'code': plan.code, 'name': plan.name}


def next_charge(subscription: Subscription) -> dict | None:
    if not subscription.is_paid or subscription.cancel_at_period_end:
        return None
    return {
        'amount': subscription.next_price,
        'date': subscription.paid_period_end().date(),
    }


def subscription_detail(subscription: Subscription, *, can_manage: bool) -> dict:
    from apps.billing.models.billing_profile import BillingProfile

    organization = subscription.organization
    scheduled_change = None
    if subscription.scheduled_plan_id is not None:
        scheduled_change = {
            'plan': _plan_summary(subscription.scheduled_plan),
            'cycle': subscription.scheduled_cycle,
            'effective_at': subscription.current_period_end,
        }
    pending_change = None
    if subscription.pending_plan_id is not None:
        invoice = (
            Invoice.objects.open()
            .filter(subscription=subscription, plan_id=subscription.pending_plan_id)
            .order_by('-issued_at')
            .first()
        )
        pending_change = {
            'plan': _plan_summary(subscription.pending_plan),
            'cycle': subscription.pending_cycle,
            'amount': invoice.amount if invoice else None,
            'invoice': invoice.pk if invoice else None,
            'payment_url': invoice.payment_url
            if invoice and can_manage and invoice.payment_url
            else None,
        }
    profile = BillingProfile.objects.filter(organization=organization).first()
    return {
        'plan': subscription.plan,
        'status': enforcement.enforced_status(subscription),
        'cycle': subscription.cycle,
        'trial_ends_at': subscription.trial_ends_at,
        'is_complimentary': subscription.is_complimentary,
        'usage': usage(organization),
        'current_period_end': subscription.current_period_end,
        'next_charge': next_charge(subscription),
        'negotiated_price': subscription.negotiated_price,
        'cancel_at_period_end': subscription.cancel_at_period_end,
        'scheduled_change': scheduled_change,
        'pending_change': pending_change,
        'billing_profile_complete': bool(profile and profile.is_complete),
        'delinquency': delinquency.delinquency_detail(
            subscription, can_manage=can_manage
        ),
    }
