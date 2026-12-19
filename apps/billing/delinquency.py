import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

from apps.audit.choices import AuditActionChoices, AuditActorTypeChoices
from apps.audit.services import record_audit_event
from apps.billing import emails
from apps.billing.choices import DelinquencyReasonChoices, DelinquencyStepChoices
from apps.billing.enforcement import (
    ACTIVE,
    PAST_DUE,
    RESTRICTED,
    SUSPENDED,
    is_delinquent,
    is_enabled,
)
from apps.billing.models.invoice import Invoice
from apps.billing.models.subscription import Subscription

logger = logging.getLogger(__name__)

SEVERITY: dict[str, int] = {ACTIVE: 0, PAST_DUE: 1, RESTRICTED: 2, SUSPENDED: 3}
NEXT_STEP: dict[str, str] = {
    PAST_DUE: DelinquencyStepChoices.RESTRICTED,
    RESTRICTED: DelinquencyStepChoices.SUSPENDED,
    SUSPENDED: DelinquencyStepChoices.CLOSED,
}
AUDIT_ACTIONS: dict[str, str] = {
    ACTIVE: AuditActionChoices.BILLING_SUBSCRIPTION_REACTIVATED,
    PAST_DUE: AuditActionChoices.BILLING_SUBSCRIPTION_PAST_DUE,
    RESTRICTED: AuditActionChoices.BILLING_SUBSCRIPTION_RESTRICTED,
    SUSPENDED: AuditActionChoices.BILLING_SUBSCRIPTION_SUSPENDED,
}
EMAILS: dict[str, str] = {
    PAST_DUE: 'InvoiceOverdueEmail',
    RESTRICTED: 'OrganizationRestrictedEmail',
    SUSPENDED: 'OrganizationBillingSuspendedEmail',
}


@dataclass(frozen=True)
class DelinquencyState:
    status: str
    reason: str = ''
    since: date | None = None
    days: int = 0
    amount: Decimal = Decimal('0.00')
    invoices: int = 0


def today() -> date:
    return timezone.localdate(timezone=ZoneInfo(settings.BILLING_TIME_ZONE))


def severity(status: str) -> int:
    return SEVERITY.get(status, 0)


def _counted_from(invoice: Invoice) -> date:
    return invoice.disputed_at or invoice.due_date


def _status_after(days: int) -> str:
    thresholds = settings.BILLING_DELINQUENCY_DAYS
    if days >= thresholds['suspended']:
        return SUSPENDED
    if days >= thresholds['restricted']:
        return RESTRICTED
    return PAST_DUE if days >= 1 else ACTIVE


def _status_of(invoices: list[Invoice], day: date) -> str:
    if not invoices:
        return ACTIVE
    oldest = min(_counted_from(invoice) for invoice in invoices)
    status = _status_after((day - oldest).days)
    disputed = any(invoice.disputed_at for invoice in invoices)
    if disputed and severity(status) < severity(RESTRICTED):
        return RESTRICTED
    return status


def _reason(invoices: list[Invoice], status: str, day: date) -> str:
    overdue = [invoice for invoice in invoices if not invoice.disputed_at]
    if severity(_status_of(overdue, day)) >= severity(status):
        return DelinquencyReasonChoices.OVERDUE
    if len(overdue) == len(invoices):
        return DelinquencyReasonChoices.OVERDUE
    return DelinquencyReasonChoices.DISPUTE


def evaluate(invoices: Iterable[Invoice], day: date) -> DelinquencyState:
    counted = list(invoices)
    status = _status_of(counted, day)
    if status == ACTIVE:
        return DelinquencyState(status=ACTIVE)
    since = min(_counted_from(invoice) for invoice in counted)
    return DelinquencyState(
        status=status,
        reason=_reason(counted, status, day),
        since=since,
        days=(day - since).days,
        amount=sum((invoice.amount for invoice in counted), Decimal('0.00')),
        invoices=len(counted),
    )


def counting_invoices(subscription: Subscription) -> list[Invoice]:
    return list(
        Invoice.objects.counting()
        .filter(subscription=subscription)
        .order_by('due_date', 'pk')
    )


def closure_date(since: date, warned_on: date | None, day: date) -> date:
    return max(
        since + timedelta(days=settings.BILLING_DELINQUENCY_DAYS['closed']),
        (warned_on or day) + timedelta(days=settings.BILLING_CLOSURE_WARNING_DAYS),
    )


def warning_is_due(since: date, day: date) -> bool:
    closes_after = (
        settings.BILLING_DELINQUENCY_DAYS['closed']
        - settings.BILLING_CLOSURE_WARNING_DAYS
    )
    return (day - since).days >= closes_after


def next_step_on(
    status: str, since: date, warned_on: date | None, day: date
) -> tuple[str, date]:
    step = NEXT_STEP[status]
    if step == DelinquencyStepChoices.CLOSED:
        on = closure_date(since, warned_on, day)
    else:
        on = since + timedelta(days=settings.BILLING_DELINQUENCY_DAYS[step])
    return step, max(on, day + timedelta(days=1))


def delinquency_detail(subscription: Subscription, *, can_manage: bool) -> dict | None:
    if not is_delinquent(subscription) or subscription.delinquent_since is None:
        return None
    invoices = counting_invoices(subscription)
    if not invoices:
        return None
    day = today()
    step, on = next_step_on(
        subscription.status,
        subscription.delinquent_since,
        subscription.closure_warned_on,
        day,
    )
    payable = [
        invoice.payment_url
        for invoice in invoices
        if invoice.payment_url and not invoice.disputed_at
    ]
    return {
        'reason': _reason(invoices, subscription.status, day),
        'overdue_amount': sum((i.amount for i in invoices), Decimal('0.00')),
        'overdue_invoices': len(invoices),
        'days_overdue': max((day - subscription.delinquent_since).days, 0),
        'next_status': step,
        'next_status_on': on,
        'pay_by': on - timedelta(days=1),
        'payment_url': payable[0] if can_manage and len(payable) == 1 else None,
    }


def _record_status_change(
    subscription: Subscription, before: str, since: date | None, state: DelinquencyState
) -> None:
    metadata = {
        'reason': state.reason or 'settled',
        'since': since.isoformat() if since else None,
        'overdue_amount': str(state.amount),
    }
    record_audit_event(
        AUDIT_ACTIONS[state.status],
        organization_id=subscription.organization_id,
        target=subscription.organization,
        actor_type=AuditActorTypeChoices.SYSTEM,
        metadata=metadata,
        changes=[{'field': 'status', 'before': before, 'after': state.status}],
    )


def _queue_status_email(
    subscription: Subscription, state: DelinquencyState, day: date
) -> None:
    if state.status not in EMAILS or state.since is None:
        return
    _step, on = next_step_on(state.status, state.since, None, day)
    if state.status == PAST_DUE:
        on -= timedelta(days=1)
    emails.queue_billing_email(
        EMAILS[state.status],
        subscription.organization,
        plan_name=subscription.plan.name,
        amount=str(state.amount),
        ends_on=on.isoformat(),
        reason=state.reason,
    )


def refresh_delinquency(subscription: Subscription, day: date | None = None) -> bool:
    """Apply the delinquency rules to a locked Subscription."""
    if not is_enabled() or not subscription.is_paid:
        return False
    day = day or today()
    state = evaluate(counting_invoices(subscription), day)
    before, since = subscription.status, subscription.delinquent_since
    if (state.status, state.since) == (before, since):
        return False
    subscription.status = state.status
    subscription.delinquent_since = state.since
    subscription.closure_warned_on = None
    subscription.save(
        update_fields=[
            'status',
            'delinquent_since',
            'closure_warned_on',
            'updated_at',
        ]
    )
    if state.status == before:
        return False
    _record_status_change(subscription, before, state.since or since, state)
    _queue_status_email(subscription, state, day)
    logger.info(
        'billing.delinquency_changed',
        extra={
            'organization_id': subscription.organization_id,
            'before': before,
            'after': state.status,
        },
    )
    return True


def send_closure_warning(subscription: Subscription, day: date) -> None:
    if subscription.delinquent_since is None:
        raise ValueError('The subscription is not delinquent.')
    subscription.closure_warned_on = day
    subscription.save(update_fields=['closure_warned_on', 'updated_at'])
    state = evaluate(counting_invoices(subscription), day)
    emails.queue_billing_email(
        'ClosureWarningEmail',
        subscription.organization,
        plan_name=subscription.plan.name,
        amount=str(state.amount),
        ends_on=closure_date(subscription.delinquent_since, day, day).isoformat(),
        reason=state.reason,
    )
