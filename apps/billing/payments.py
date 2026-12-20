import functools
import logging
import math
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from rest_framework.exceptions import ValidationError

from apps.accounts.models.organization import Organization
from apps.audit.choices import AuditActionChoices, AuditActorTypeChoices
from apps.audit.services import record_audit_event
from apps.billing import delinquency, emails, enforcement, nfse, pricing
from apps.billing.choices import (
    BillingCycleChoices,
    ChangeKindChoices,
    ClosureReasonChoices,
    InvoiceKindChoices,
    InvoiceStatusChoices,
    SubscriptionStatusChoices,
)
from apps.billing.exceptions import (
    BillingProfileRequiredError,
    GatewayUnavailableError,
    UnknownGatewayPayment,
)
from apps.billing.gateways import get_gateway
from apps.billing.gateways.base import CustomerData, GatewayError, GatewayPayment
from apps.billing.models.billing_profile import BillingProfile
from apps.billing.models.invoice import Invoice
from apps.billing.models.plan import Plan
from apps.billing.models.subscription import Subscription
from apps.generics.errors import InvalidState

logger = logging.getLogger(__name__)

PROFILE_FIELDS = (
    'legal_name',
    'tax_id',
    'email',
    'postal_code',
    'street',
    'number',
    'complement',
    'district',
    'city',
    'state',
)
OPEN_STATUSES = (InvoiceStatusChoices.PENDING, InvoiceStatusChoices.OVERDUE)
UNCHANGED = 'unchanged'
CLOSED = 'closed'
REFERENCE_PREFIX = 'crewforge-subscription-'
_undo: ContextVar[list[Callable[[], None]] | None] = ContextVar(
    'billing_gateway_undo', default=None
)


def _remember_undo(action: Callable[[], None]) -> None:
    pending = _undo.get()
    if pending is not None:
        pending.append(action)


def undo_gateway_on_failure(function):
    """Undo the gateway objects a service created when it fails (ADR-014)."""

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        token = _undo.set([])
        try:
            return function(*args, **kwargs)
        except Exception:
            for action in reversed(_undo.get() or []):
                try:
                    action()
                except Exception:
                    logger.exception('billing.gateway_undo_failed')
            raise
        finally:
            _undo.reset(token)

    return wrapper


@dataclass(frozen=True)
class NegotiatedPriceEnds:
    amount: Decimal
    date: date


@dataclass(frozen=True)
class ChangePreview:
    kind: str
    charged_now: Decimal
    recurring_amount: Decimal
    recurring_from: date
    effective_at: datetime
    requires_billing_profile: bool
    negotiated_price_ends: NegotiatedPriceEnds | None = None


def reference(subscription: Subscription) -> str:
    return f'{REFERENCE_PREFIX}{subscription.pk}'


def subscription_id_from_reference(value: str) -> int | None:
    if not value.startswith(REFERENCE_PREFIX):
        return None
    suffix = value.removeprefix(REFERENCE_PREFIX)
    return int(suffix) if suffix.isdigit() else None


def locked_subscription(organization: Organization) -> Subscription:
    subscription = (
        Subscription.objects.select_for_update(of=('self',))
        .select_related('plan', 'organization')
        .filter(organization=organization)
        .first()
    )
    if subscription is None:
        raise InvalidState(_('This organization has no subscription.'))
    return subscription


def billing_profile(organization: Organization) -> BillingProfile | None:
    return BillingProfile.objects.filter(organization=organization).first()


def _gateway_call(call):
    try:
        return call()
    except GatewayError as error:
        logger.warning('billing.gateway_error', extra={'error': str(error)})
        raise GatewayUnavailableError() from error


def _customer_data(profile: BillingProfile, subscription: Subscription) -> CustomerData:
    return CustomerData(
        name=profile.legal_name,
        tax_id=profile.tax_id,
        email=profile.email,
        postal_code=profile.postal_code,
        street=profile.street,
        number=profile.number,
        complement=profile.complement,
        district=profile.district,
        external_reference=reference(subscription),
    )


def _ensure_customer(
    gateway, subscription: Subscription, profile: BillingProfile
) -> str:
    if subscription.gateway_customer_id:
        return subscription.gateway_customer_id
    existing = _gateway_call(lambda: gateway.find_customer(reference(subscription)))
    customer_id = _gateway_call(
        lambda: gateway.upsert_customer(_customer_data(profile, subscription), existing)
    )
    subscription.gateway_customer_id = customer_id
    return customer_id


def _description(plan: Plan, cycle: str) -> str:
    return f'{plan.name} · {BillingCycleChoices(cycle).label}'


def _record(
    action,
    subscription: Subscription,
    *,
    request=None,
    actor_member=None,
    system=False,
    metadata=None,
    changes=(),
):
    record_audit_event(
        action,
        request=None if system else request,
        organization_id=subscription.organization_id,
        target=subscription.organization,
        actor_member=None if system else actor_member,
        actor_type=AuditActorTypeChoices.SYSTEM if system else None,
        metadata=metadata or {},
        changes=changes,
    )


def _plan_changes(
    before_plan: Plan, before_cycle, after_plan: Plan, after_cycle
) -> list[dict]:
    changes = []
    if before_plan.pk != after_plan.pk:
        changes.append(
            {'field': 'plan', 'before': before_plan.code, 'after': after_plan.code}
        )
    if before_cycle != after_cycle:
        changes.append({'field': 'cycle', 'before': before_cycle, 'after': after_cycle})
    return changes


def _invoice_status(
    invoice: Invoice, payment: GatewayPayment, previous: str | None
) -> str:
    if invoice.disputed_at is None or payment.status == InvoiceStatusChoices.PAID:
        return payment.status
    if previous == InvoiceStatusChoices.CANCELED:
        return InvoiceStatusChoices.CANCELED
    if payment.status == InvoiceStatusChoices.REFUNDED:
        return InvoiceStatusChoices.OVERDUE
    return payment.status


def upsert_invoice(
    subscription: Subscription,
    payment: GatewayPayment,
    *,
    gateway_name: str,
    kind: str | None = None,
    plan: Plan | None = None,
    cycle: str | None = None,
) -> tuple[Invoice, str | None]:
    invoice = (
        Invoice.objects.select_for_update()
        .filter(gateway=gateway_name, gateway_id=payment.id)
        .first()
    )
    previous = invoice.status if invoice else None
    if invoice is None:
        invoice = Invoice(
            subscription=subscription,
            gateway=gateway_name,
            gateway_id=payment.id,
            kind=kind
            or (
                InvoiceKindChoices.RECURRING
                if payment.subscription_id
                else InvoiceKindChoices.PRORATION
            ),
            plan=plan or subscription.pending_plan or subscription.plan,
            cycle=cycle
            or subscription.pending_cycle
            or subscription.cycle
            or BillingCycleChoices.MONTHLY,
        )
    invoice.amount = payment.value
    invoice.status = _invoice_status(invoice, payment, previous)
    if invoice.status == InvoiceStatusChoices.PAID:
        invoice.disputed_at = None
    elif payment.disputed and invoice.disputed_at is None:
        invoice.disputed_at = delinquency.today()
    invoice.issued_at = invoice.issued_at or payment.issued_at
    invoice.due_date = payment.due_date
    invoice.paid_at = payment.paid_at
    invoice.payment_url = '' if invoice.disputed_at else payment.invoice_url
    invoice.save()
    return invoice, previous


def _cancel_open_invoices(
    subscription: Subscription, *, due_from: date | None = None
) -> None:
    invoices = Invoice.objects.open().filter(
        subscription=subscription, kind=InvoiceKindChoices.RECURRING
    )
    if due_from is not None:
        invoices = invoices.filter(due_date__gte=due_from)
    invoices.update(status=InvoiceStatusChoices.CANCELED, updated_at=timezone.now())


def _queue_email(email_class: str, subscription: Subscription, **kwargs) -> None:
    emails.queue_billing_email(email_class, subscription.organization, **kwargs)


@transaction.atomic
def upsert_profile(
    organization: Organization, data: dict, *, request=None, actor_member=None
) -> BillingProfile:
    subscription = locked_subscription(organization)
    profile = billing_profile(organization) or BillingProfile(organization=organization)
    changed = [
        name
        for name in PROFILE_FIELDS
        if getattr(profile, name, None) != data.get(name, '')
    ]
    for name in PROFILE_FIELDS:
        setattr(profile, name, data.get(name, ''))
    profile.full_clean(exclude=['organization'])
    profile.save()
    if subscription.gateway_customer_id and changed:
        gateway = get_gateway()
        _gateway_call(
            lambda: gateway.upsert_customer(
                _customer_data(profile, subscription), subscription.gateway_customer_id
            )
        )
    if changed:
        _record(
            AuditActionChoices.BILLING_PROFILE_UPDATED,
            subscription,
            request=request,
            actor_member=actor_member,
            metadata={'fields': changed},
        )
    return profile


def _negotiated_price_ends(
    subscription: Subscription, day: date
) -> NegotiatedPriceEnds | None:
    if subscription.negotiated_price is None:
        return None
    return NegotiatedPriceEnds(amount=subscription.negotiated_price, date=day)


def _refuse_while_delinquent(subscription: Subscription) -> None:
    if enforcement.is_delinquent(subscription):
        raise InvalidState(_('Pay the overdue invoices before changing your plan.'))


def preview_change(
    subscription: Subscription, plan: Plan, cycle: str, now: datetime | None = None
) -> ChangePreview:
    _refuse_while_delinquent(subscription)
    now = now or timezone.now()
    kind = pricing.classify(subscription, plan, cycle)
    recurring = pricing.required_price(plan, cycle)
    if kind == ChangeKindChoices.NEW:
        profile = billing_profile(subscription.organization)
        return ChangePreview(
            kind=kind,
            charged_now=recurring,
            recurring_amount=recurring,
            recurring_from=pricing.period_end(now, cycle).date(),
            effective_at=now,
            requires_billing_profile=profile is None or not profile.is_complete,
        )
    if kind == ChangeKindChoices.DOWNGRADE:
        return ChangePreview(
            kind=kind,
            charged_now=Decimal('0.00'),
            recurring_amount=recurring,
            recurring_from=subscription.paid_period_end().date(),
            effective_at=subscription.paid_period_end(),
            requires_billing_profile=False,
            negotiated_price_ends=_negotiated_price_ends(
                subscription, subscription.paid_period_end().date()
            ),
        )
    charged = pricing.proration(subscription, plan, cycle, now)
    if charged < settings.BILLING_MIN_CHARGE:
        charged = Decimal('0.00')
    recurring_from = (
        subscription.paid_period_end().date()
        if cycle == subscription.cycle
        else pricing.period_end(now, cycle).date()
    )
    return ChangePreview(
        kind=kind,
        charged_now=charged,
        recurring_amount=recurring,
        recurring_from=recurring_from,
        effective_at=now,
        requires_billing_profile=False,
        negotiated_price_ends=_negotiated_price_ends(subscription, now.date()),
    )


def _create_gateway_subscription(
    gateway,
    subscription: Subscription,
    plan: Plan,
    cycle: str,
    *,
    value: Decimal,
    next_due: date,
) -> str:
    gateway_subscription_id = _gateway_call(
        lambda: gateway.create_subscription(
            customer_id=subscription.gateway_customer_id,
            value=value,
            cycle=cycle,
            next_due_date=next_due,
            description=_description(plan, cycle),
            external_reference=reference(subscription),
        )
    )
    _remember_undo(lambda: gateway.delete_subscription(gateway_subscription_id))
    return gateway_subscription_id


def _start_new(gateway, subscription: Subscription, plan: Plan, cycle: str) -> str:
    profile = billing_profile(subscription.organization)
    if profile is None or not profile.is_complete:
        raise BillingProfileRequiredError()
    _ensure_customer(gateway, subscription, profile)
    price = pricing.required_price(plan, cycle)
    gateway_subscription_id = _create_gateway_subscription(
        gateway,
        subscription,
        plan,
        cycle,
        value=price,
        next_due=timezone.localdate(),
    )
    payments = _gateway_call(
        lambda: gateway.list_subscription_payments(gateway_subscription_id)
    )
    first = min(
        (p for p in payments if p.status == InvoiceStatusChoices.PENDING),
        key=lambda p: p.due_date,
        default=None,
    )
    if first is None:
        raise GatewayUnavailableError()
    subscription.gateway_subscription_id = gateway_subscription_id
    subscription.pending_plan = plan
    subscription.pending_cycle = cycle
    subscription.pending_price = price
    subscription.save()
    upsert_invoice(
        subscription,
        first,
        gateway_name=gateway.name,
        kind=InvoiceKindChoices.RECURRING,
        plan=plan,
        cycle=cycle,
    )
    return first.invoice_url


def _cancel_stale_charges(gateway, subscription: Subscription, before: date) -> None:
    payments = _gateway_call(
        lambda: gateway.list_subscription_payments(subscription.gateway_subscription_id)
    )
    for payment in payments:
        if payment.status == InvoiceStatusChoices.PENDING and payment.due_date < before:
            _gateway_call(lambda p=payment: gateway.cancel_payment(p.id))
            Invoice.objects.filter(gateway=gateway.name, gateway_id=payment.id).update(
                status=InvoiceStatusChoices.CANCELED, updated_at=timezone.now()
            )


def _gateway_terms(subscription: Subscription) -> tuple[Decimal, str]:
    cycle = subscription.scheduled_cycle or subscription.paid_cycle()
    return subscription.next_price, cycle


def _remember_gateway_value(
    gateway, gateway_subscription_id: str, value, cycle: str, next_due: date | None
) -> None:
    _remember_undo(
        lambda: gateway.update_subscription(
            gateway_subscription_id, value=value, cycle=cycle, next_due_date=next_due
        )
    )


def _upgrade(
    gateway,
    subscription: Subscription,
    plan: Plan,
    cycle: str,
    now: datetime,
    *,
    request,
    actor_member,
) -> str | None:
    price = pricing.required_price(plan, cycle)
    amount = pricing.proration(subscription, plan, cycle, now)
    before_plan, before_cycle = subscription.plan, subscription.paid_cycle()
    before_end = subscription.paid_period_end().date()
    before_value, before_gateway_cycle = _gateway_terms(subscription)
    if cycle != subscription.cycle:
        subscription.current_period_start = now
        subscription.current_period_end = pricing.period_end(now, cycle)
    next_due = subscription.paid_period_end().date()
    cycle_switch = cycle != before_cycle
    _gateway_call(
        lambda: gateway.update_subscription(
            subscription.gateway_subscription_id,
            value=price,
            cycle=cycle,
            next_due_date=next_due if cycle_switch else None,
        )
    )
    _remember_gateway_value(
        gateway,
        subscription.gateway_subscription_id,
        before_value,
        before_gateway_cycle,
        before_end if cycle_switch else None,
    )
    payment_url = None
    if amount >= settings.BILLING_MIN_CHARGE:
        payment = _gateway_call(
            lambda: gateway.create_payment(
                customer_id=subscription.gateway_customer_id,
                value=amount,
                due_date=timezone.localdate(),
                description=str(_('Plan change adjustment')),
                external_reference=reference(subscription),
            )
        )
        _remember_undo(lambda: gateway.cancel_payment(payment.id))
        upsert_invoice(
            subscription,
            payment,
            gateway_name=gateway.name,
            kind=InvoiceKindChoices.PRORATION,
            plan=plan,
            cycle=cycle,
        )
        payment_url = payment.invoice_url
    if cycle_switch:
        _cancel_stale_charges(gateway, subscription, next_due)
    subscription.plan = plan
    subscription.cycle = cycle
    subscription.price = price
    subscription.period_price = price
    subscription.clear_negotiated_price()
    subscription.clear_scheduled_change()
    subscription.save()
    _record(
        AuditActionChoices.BILLING_SUBSCRIPTION_PLAN_CHANGED,
        subscription,
        request=request,
        actor_member=actor_member,
        changes=_plan_changes(before_plan, before_cycle, plan, cycle),
        metadata={'reason': 'upgrade', 'charged_now': str(amount)},
    )
    _queue_email('PlanChangedEmail', subscription, plan_name=plan.name)
    return payment_url


def _downgrade(
    gateway,
    subscription: Subscription,
    plan: Plan,
    cycle: str,
    *,
    request,
    actor_member,
) -> None:
    price = pricing.required_price(plan, cycle)
    before_value, before_cycle = _gateway_terms(subscription)
    _gateway_call(
        lambda: gateway.update_subscription(
            subscription.gateway_subscription_id,
            value=price,
            cycle=cycle,
        )
    )
    _remember_gateway_value(
        gateway, subscription.gateway_subscription_id, before_value, before_cycle, None
    )
    subscription.scheduled_plan = plan
    subscription.scheduled_cycle = cycle
    subscription.scheduled_price = price
    subscription.save()
    _record(
        AuditActionChoices.BILLING_SUBSCRIPTION_CHANGE_SCHEDULED,
        subscription,
        request=request,
        actor_member=actor_member,
        changes=_plan_changes(subscription.plan, subscription.cycle, plan, cycle),
        metadata={'effective_at': subscription.paid_period_end().isoformat()},
    )


def _restore_gateway_subscription(gateway, subscription: Subscription) -> None:
    subscription.gateway_subscription_id = _create_gateway_subscription(
        gateway,
        subscription,
        subscription.plan,
        subscription.paid_cycle(),
        value=subscription.recurring_price,
        next_due=subscription.paid_period_end().date(),
    )
    subscription.cancel_at_period_end = False


@undo_gateway_on_failure
@transaction.atomic
def change_plan(
    organization: Organization,
    plan: Plan,
    cycle: str,
    *,
    request=None,
    actor_member=None,
) -> tuple[Subscription, str | None]:
    subscription = locked_subscription(organization)
    _refuse_while_delinquent(subscription)
    if subscription.has_pending_change:
        raise InvalidState(_('A plan change is waiting for payment.'))
    kind = pricing.classify(subscription, plan, cycle)
    gateway = get_gateway()
    now = timezone.now()
    if kind == ChangeKindChoices.NEW:
        return subscription, _start_new(gateway, subscription, plan, cycle)
    if subscription.cancel_at_period_end:
        _restore_gateway_subscription(gateway, subscription)
        _record(
            AuditActionChoices.BILLING_SUBSCRIPTION_RESUMED,
            subscription,
            request=request,
            actor_member=actor_member,
        )
    if kind == ChangeKindChoices.UPGRADE:
        payment_url = _upgrade(
            gateway,
            subscription,
            plan,
            cycle,
            now,
            request=request,
            actor_member=actor_member,
        )
        return subscription, payment_url
    _downgrade(
        gateway, subscription, plan, cycle, request=request, actor_member=actor_member
    )
    return subscription, None


def update_recurring_value(subscription: Subscription, before: Decimal) -> None:
    gateway = get_gateway()
    cycle = subscription.paid_cycle()
    _gateway_call(
        lambda: gateway.update_subscription(
            subscription.gateway_subscription_id,
            value=subscription.recurring_price,
            cycle=cycle,
        )
    )
    _remember_gateway_value(
        gateway, subscription.gateway_subscription_id, before, cycle, None
    )


def _move_to_free(subscription: Subscription) -> None:
    subscription.plan = Plan.objects.free()
    subscription.cycle = None
    subscription.price = None
    subscription.period_price = None
    subscription.clear_negotiated_price()
    subscription.clear_scheduled_change()
    subscription.clear_delinquency()
    subscription.current_period_start = None
    subscription.current_period_end = None
    subscription.cancel_at_period_end = False
    subscription.gateway_subscription_id = ''
    subscription.save()


def _cancel_gateway_charges(
    gateway, subscription: Subscription, charges: list[tuple[Invoice, GatewayPayment]]
) -> None:
    for invoice, payment in charges:
        if payment.status not in OPEN_STATUSES or payment.disputed:
            continue
        if (
            invoice.kind == InvoiceKindChoices.PRORATION
            or not subscription.gateway_subscription_id
        ):
            _gateway_call(lambda p=payment: gateway.cancel_payment(p.id))
    if subscription.gateway_subscription_id:
        _gateway_call(
            lambda: gateway.delete_subscription(subscription.gateway_subscription_id)
        )


def close_subscription(
    subscription: Subscription, reason: str, *, request=None, actor_member=None
) -> bool:
    """End a locked paid Subscription at once and waive its open Invoices."""
    gateway = get_gateway()
    charges: list[tuple[Invoice, GatewayPayment]] = []
    for invoice in Invoice.objects.open().filter(subscription=subscription):
        found = _gateway_call(lambda i=invoice: gateway.get_payment(i.gateway_id))
        if found is not None:
            charges.append((invoice, found))
    paid = [p for _invoice, p in charges if p.status == InvoiceStatusChoices.PAID]
    if paid and reason == ClosureReasonChoices.OWNER_IMMEDIATE:
        raise InvalidState(
            _('An invoice was just paid. Reload the page to see your subscription.')
        )
    for payment in paid:
        _apply_payment(gateway, subscription, payment)
    if paid and reason == ClosureReasonChoices.NONPAYMENT:
        delinquency.refresh_delinquency(subscription)
        return False
    _cancel_gateway_charges(gateway, subscription, charges)
    Invoice.objects.open().filter(subscription=subscription).update(
        status=InvoiceStatusChoices.CANCELED, updated_at=timezone.now()
    )
    before_plan, before_cycle = subscription.plan, subscription.cycle
    _move_to_free(subscription)
    _record(
        AuditActionChoices.BILLING_SUBSCRIPTION_CANCELED,
        subscription,
        request=request,
        actor_member=actor_member,
        system=reason
        in (ClosureReasonChoices.PERIOD_END, ClosureReasonChoices.NONPAYMENT),
        changes=_plan_changes(before_plan, before_cycle, subscription.plan, None),
        metadata={'reason': str(reason)},
    )
    if reason != ClosureReasonChoices.ORGANIZATION_DELETED:
        _queue_email(
            'SubscriptionCanceledEmail', subscription, plan_name=before_plan.name
        )
    logger.info(
        'billing.subscription_closed',
        extra={
            'organization_id': subscription.organization_id,
            'reason': str(reason),
        },
    )
    return True


@transaction.atomic
def end_for_deleted_organization(
    organization: Organization, *, request=None, actor_member=None
) -> None:
    Organization.objects.select_for_update(no_key=True).get(pk=organization.pk)
    subscription = (
        Subscription.objects.select_for_update(of=('self',))
        .select_related('plan', 'organization')
        .filter(organization=organization)
        .first()
    )
    if subscription is None:
        return
    if subscription.has_pending_change:
        discard_change(organization, request=request, actor_member=actor_member)
    elif subscription.is_paid:
        close_subscription(
            subscription,
            ClosureReasonChoices.ORGANIZATION_DELETED,
            request=request,
            actor_member=actor_member,
        )


@transaction.atomic
def cancel(
    organization: Organization,
    *,
    immediate: bool | None = None,
    request=None,
    actor_member=None,
) -> Subscription:
    subscription = locked_subscription(organization)
    delinquent = enforcement.is_delinquent(subscription)
    if immediate is not None and immediate != delinquent:
        raise InvalidState(
            _('The subscription changed. Reload the page and try again.')
        )
    if not subscription.is_paid:
        raise ValidationError(_('There is no paid subscription to cancel.'))
    if delinquent:
        close_subscription(
            subscription,
            ClosureReasonChoices.OWNER_IMMEDIATE,
            request=request,
            actor_member=actor_member,
        )
        return subscription
    if subscription.cancel_at_period_end:
        raise ValidationError(_('The cancellation is already scheduled.'))
    gateway = get_gateway()
    if subscription.gateway_subscription_id:
        _gateway_call(
            lambda: gateway.delete_subscription(subscription.gateway_subscription_id)
        )
    _cancel_open_invoices(subscription, due_from=subscription.paid_period_end().date())
    subscription.gateway_subscription_id = ''
    subscription.cancel_at_period_end = True
    subscription.clear_scheduled_change()
    subscription.save()
    _record(
        AuditActionChoices.BILLING_SUBSCRIPTION_CANCEL_SCHEDULED,
        subscription,
        request=request,
        actor_member=actor_member,
        metadata={'effective_at': subscription.paid_period_end().isoformat()},
    )
    _queue_email(
        'CancellationScheduledEmail',
        subscription,
        plan_name=subscription.plan.name,
        ends_on=subscription.paid_period_end().date().isoformat(),
    )
    return subscription


@undo_gateway_on_failure
@transaction.atomic
def resume(
    organization: Organization, *, request=None, actor_member=None
) -> Subscription:
    subscription = locked_subscription(organization)
    gateway = get_gateway()
    if subscription.cancel_at_period_end:
        _restore_gateway_subscription(gateway, subscription)
        subscription.save()
        _record(
            AuditActionChoices.BILLING_SUBSCRIPTION_RESUMED,
            subscription,
            request=request,
            actor_member=actor_member,
        )
        return subscription
    if subscription.scheduled_plan_id is not None:
        scheduled_value, scheduled_cycle = _gateway_terms(subscription)
        _gateway_call(
            lambda: gateway.update_subscription(
                subscription.gateway_subscription_id,
                value=subscription.recurring_price,
                cycle=subscription.paid_cycle(),
            )
        )
        _remember_gateway_value(
            gateway,
            subscription.gateway_subscription_id,
            scheduled_value,
            scheduled_cycle,
            None,
        )
        scheduled_plan = subscription.scheduled_plan
        if scheduled_plan is None:
            raise ValueError('Scheduled plan is missing.')
        changes = _plan_changes(
            scheduled_plan,
            subscription.scheduled_cycle,
            subscription.plan,
            subscription.cycle,
        )
        subscription.clear_scheduled_change()
        subscription.save()
        _record(
            AuditActionChoices.BILLING_SUBSCRIPTION_CHANGE_CANCELED,
            subscription,
            request=request,
            actor_member=actor_member,
            changes=changes,
        )
        return subscription
    raise ValidationError(_('Nothing is scheduled.'))


@transaction.atomic
def discard_change(
    organization: Organization, *, request=None, actor_member=None
) -> Subscription:
    subscription = locked_subscription(organization)
    if not subscription.has_pending_change:
        raise ValidationError(_('No plan change is waiting for payment.'))
    gateway = get_gateway()
    pending_invoices = Invoice.objects.open().filter(
        subscription=subscription, plan_id=subscription.pending_plan_id
    )
    for invoice in pending_invoices:
        payment = _gateway_call(lambda i=invoice: gateway.get_payment(i.gateway_id))
        if payment is not None and payment.status == InvoiceStatusChoices.PAID:
            raise InvalidState(
                _('This change is already paid. It will be active in a few minutes.')
            )
    if subscription.gateway_subscription_id:
        _gateway_call(
            lambda: gateway.delete_subscription(subscription.gateway_subscription_id)
        )
    _cancel_open_invoices(subscription)
    pending_plan = subscription.pending_plan
    if pending_plan is None:
        raise ValueError('Pending plan is missing.')
    subscription.gateway_subscription_id = ''
    subscription.pending_plan = None
    subscription.pending_cycle = None
    subscription.pending_price = None
    subscription.save()
    _record(
        AuditActionChoices.BILLING_SUBSCRIPTION_CHANGE_CANCELED,
        subscription,
        request=request,
        actor_member=actor_member,
        metadata={'discarded_plan': pending_plan.code},
    )
    return subscription


def _find_subscription(payment: GatewayPayment, gateway_name: str) -> Subscription:
    invoice = (
        Invoice.objects.filter(gateway=gateway_name, gateway_id=payment.id)
        .values_list('subscription_id', flat=True)
        .first()
    )
    if invoice is not None:
        return Subscription.objects.get(pk=invoice)
    if payment.subscription_id:
        match = Subscription.objects.filter(
            gateway_subscription_id=payment.subscription_id
        ).first()
        if match is not None:
            return match
    subscription_id = subscription_id_from_reference(payment.external_reference)
    if subscription_id is not None:
        match = Subscription.objects.filter(pk=subscription_id).first()
        if match is not None:
            return match
    raise UnknownGatewayPayment(payment.id)


def _waive_old_disputes(subscription: Subscription, paid: Invoice) -> None:
    Invoice.objects.open().filter(
        subscription=subscription, disputed_at__isnull=False
    ).exclude(pk=paid.pk).update(
        status=InvoiceStatusChoices.CANCELED, updated_at=timezone.now()
    )


def _activate(subscription: Subscription, invoice: Invoice) -> None:
    before_plan, before_cycle = subscription.plan, subscription.cycle
    start = timezone.make_aware(datetime.combine(invoice.due_date, time.min))
    pending_plan, pending_cycle = subscription.pending_plan, subscription.pending_cycle
    if pending_plan is None or pending_cycle is None:
        raise ValueError('The pending change is incomplete.')
    subscription.plan = pending_plan
    subscription.cycle = pending_cycle
    subscription.price = subscription.pending_price
    subscription.period_price = subscription.pending_price
    subscription.status = SubscriptionStatusChoices.ACTIVE
    subscription.current_period_start = start
    subscription.current_period_end = pricing.period_end(start, pending_cycle)
    subscription.trial_ends_at = None
    subscription.trial_reminder_sent = None
    subscription.courtesy = ''
    subscription.cancel_at_period_end = False
    subscription.pending_plan = None
    subscription.pending_cycle = None
    subscription.pending_price = None
    subscription.save()
    _waive_old_disputes(subscription, invoice)
    invoice.period_start = subscription.current_period_start
    invoice.period_end = subscription.current_period_end
    invoice.save(update_fields=['period_start', 'period_end', 'updated_at'])
    _record(
        AuditActionChoices.BILLING_SUBSCRIPTION_ACTIVATED,
        subscription,
        system=True,
        changes=_plan_changes(
            before_plan, before_cycle, subscription.plan, subscription.cycle
        ),
    )


def _is_current_period_charge(subscription: Subscription, invoice: Invoice) -> bool:
    return (
        subscription.is_paid
        and subscription.current_period_start is not None
        and invoice.kind == InvoiceKindChoices.RECURRING
        and invoice.plan_id == subscription.plan_id
        and invoice.cycle == subscription.cycle
        and invoice.due_date == subscription.current_period_start.date()
    )


def _apply_payment(
    gateway, subscription: Subscription, payment: GatewayPayment
) -> Invoice:
    invoice, previous = upsert_invoice(subscription, payment, gateway_name=gateway.name)
    if previous == invoice.status:
        return invoice
    if invoice.status == InvoiceStatusChoices.PAID:
        if (
            subscription.has_pending_change
            and invoice.kind == InvoiceKindChoices.RECURRING
            and payment.subscription_id == subscription.gateway_subscription_id
        ):
            _activate(subscription, invoice)
        elif _is_current_period_charge(subscription, invoice):
            subscription.period_price = invoice.amount
            subscription.save(update_fields=['period_price', 'updated_at'])
        nfse.request_nfse(invoice)
        _record(
            AuditActionChoices.BILLING_INVOICE_PAID,
            subscription,
            system=True,
            metadata={'invoice': invoice.pk, 'amount': str(invoice.amount)},
        )
        _queue_email(
            'PaymentConfirmedEmail',
            subscription,
            plan_name=subscription.plan.name,
            amount=str(invoice.amount),
        )
    elif invoice.status == InvoiceStatusChoices.REFUNDED:
        _record(
            AuditActionChoices.BILLING_INVOICE_REFUNDED,
            subscription,
            system=True,
            metadata={'invoice': invoice.pk, 'amount': str(invoice.amount)},
        )
    return invoice


def _locked(subscription_id: int) -> Subscription:
    return (
        Subscription.objects.select_for_update(of=('self',))
        .select_related('plan', 'organization', 'pending_plan', 'scheduled_plan')
        .get(pk=subscription_id)
    )


@transaction.atomic
def sync_invoice(payment_id: str) -> Invoice | None:
    gateway = get_gateway()
    payment = gateway.get_payment(payment_id)
    if payment is None:
        return None
    subscription = _locked(_find_subscription(payment, gateway.name).pk)
    invoice = _apply_payment(gateway, subscription, payment)
    if _would_get_worse(subscription, delinquency.today()):
        try:
            _reread_counting_invoices(subscription, known=invoice)
        except GatewayError:
            logger.warning(
                'billing.delinquency_skipped', extra={'subscription': subscription.pk}
            )
            return invoice
    delinquency.refresh_delinquency(subscription)
    return invoice


def _would_get_worse(subscription: Subscription, day: date) -> bool:
    if not enforcement.is_enabled() or not subscription.is_paid:
        return False
    state = delinquency.evaluate(delinquency.counting_invoices(subscription), day)
    return delinquency.severity(state.status) > delinquency.severity(
        subscription.status
    )


def _reread_counting_invoices(
    subscription: Subscription, known: Invoice | None = None
) -> None:
    gateway = get_gateway()
    for invoice in delinquency.counting_invoices(subscription):
        if known is not None and invoice.pk == known.pk:
            continue
        payment = gateway.get_payment(invoice.gateway_id)
        if payment is not None:
            _apply_payment(gateway, subscription, payment)


@transaction.atomic
def progress_delinquency(subscription_id: int, day: date | None = None) -> str:
    day = day or delinquency.today()
    subscription = _locked(subscription_id)
    if not enforcement.is_enabled() or not subscription.is_paid:
        return UNCHANGED
    before = subscription.status
    state = delinquency.evaluate(delinquency.counting_invoices(subscription), day)
    closing = state.status == SubscriptionStatusChoices.SUSPENDED and (
        state.since is not None and delinquency.warning_is_due(state.since, day)
    )
    if closing or _would_get_worse(subscription, day):
        _reread_counting_invoices(subscription)
    delinquency.refresh_delinquency(subscription, day)
    since = subscription.delinquent_since
    if (
        subscription.status == SubscriptionStatusChoices.SUSPENDED
        and since is not None
        and delinquency.warning_is_due(since, day)
    ):
        if subscription.closure_warned_on is None:
            delinquency.send_closure_warning(subscription, day)
        elif day >= delinquency.closure_date(
            since, subscription.closure_warned_on, day
        ) and close_subscription(subscription, ClosureReasonChoices.NONPAYMENT):
            return CLOSED
    return UNCHANGED if subscription.status == before else subscription.status


@transaction.atomic
def end_trial(subscription_id: int, now: datetime | None = None) -> bool:
    now = now or timezone.now()
    subscription = (
        Subscription.objects.select_for_update(of=('self',))
        .select_related('plan', 'organization')
        .get(pk=subscription_id)
    )
    if (
        subscription.status != SubscriptionStatusChoices.TRIALING
        or subscription.trial_ends_at is None
        or subscription.trial_ends_at > now
    ):
        return False
    before = subscription.plan
    free = Plan.objects.free()
    subscription.plan = free
    subscription.status = SubscriptionStatusChoices.ACTIVE
    subscription.trial_ends_at = None
    subscription.trial_reminder_sent = None
    subscription.courtesy = ''
    subscription.save()
    _record(
        AuditActionChoices.BILLING_SUBSCRIPTION_PLAN_CHANGED,
        subscription,
        system=True,
        changes=_plan_changes(before, None, free, None),
        metadata={'reason': 'trial_ended'},
    )
    return True


def _paid_for_period(subscription: Subscription, day: date) -> Decimal:
    paid = (
        Invoice.objects.filter(
            subscription=subscription,
            kind=InvoiceKindChoices.RECURRING,
            status=InvoiceStatusChoices.PAID,
            plan_id=subscription.plan_id,
            cycle=subscription.cycle,
            due_date=day,
        )
        .values_list('amount', flat=True)
        .first()
    )
    return subscription.recurring_price if paid is None else paid


@transaction.atomic
def apply_period_end(subscription_id: int, now: datetime | None = None) -> bool:
    now = now or timezone.now()
    subscription = (
        Subscription.objects.select_for_update(of=('self',))
        .select_related('plan', 'organization', 'scheduled_plan')
        .get(pk=subscription_id)
    )
    if not subscription.is_paid or subscription.paid_period_end() > now:
        return False
    if subscription.cancel_at_period_end:
        return close_subscription(subscription, ClosureReasonChoices.PERIOD_END)
    start = subscription.paid_period_end()
    if subscription.scheduled_plan_id is not None:
        before_plan, before_cycle = subscription.plan, subscription.cycle
        scheduled_plan = subscription.scheduled_plan
        if scheduled_plan is None:
            raise ValueError('Scheduled plan is missing.')
        subscription.plan = scheduled_plan
        subscription.cycle = subscription.scheduled_cycle
        subscription.price = subscription.scheduled_price
        subscription.clear_negotiated_price()
        subscription.clear_scheduled_change()
        _record(
            AuditActionChoices.BILLING_SUBSCRIPTION_PLAN_CHANGED,
            subscription,
            system=True,
            changes=_plan_changes(
                before_plan, before_cycle, subscription.plan, subscription.cycle
            ),
            metadata={'reason': 'scheduled'},
        )
        _queue_email('PlanChangedEmail', subscription, plan_name=subscription.plan.name)
    cycle = subscription.paid_cycle()
    period_start = start
    period_end = pricing.period_end(period_start, cycle)
    while period_end <= now:
        period_start, period_end = period_end, pricing.period_end(period_end, cycle)
    subscription.current_period_start = period_start
    subscription.current_period_end = period_end
    subscription.period_price = _paid_for_period(subscription, period_start.date())
    subscription.save()
    return True


def days_left(trial_ends_at: datetime, now: datetime) -> int:
    return math.ceil((trial_ends_at - now) / timedelta(days=1))


@transaction.atomic
def send_trial_reminder(subscription_id: int, now: datetime | None = None) -> bool:
    now = now or timezone.now()
    subscription = (
        Subscription.objects.select_for_update(of=('self',))
        .select_related('plan', 'organization')
        .get(pk=subscription_id)
    )
    if (
        subscription.status != SubscriptionStatusChoices.TRIALING
        or subscription.trial_ends_at is None
    ):
        return False
    left = days_left(subscription.trial_ends_at, now)
    marks = sorted(day for day in settings.BILLING_TRIAL_REMINDER_DAYS if day >= left)
    if left <= 0 or not marks:
        return False
    mark = marks[0]
    if (
        subscription.trial_reminder_sent is not None
        and subscription.trial_reminder_sent <= mark
    ):
        return False
    subscription.trial_reminder_sent = mark
    subscription.save(update_fields=['trial_reminder_sent', 'updated_at'])
    _queue_email(
        'TrialEndingEmail',
        subscription,
        plan_name=subscription.plan.name,
        days=left,
        ends_on=subscription.trial_ends_at.date().isoformat(),
    )
    return True
