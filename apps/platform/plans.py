from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Max
from django.utils.translation import gettext_lazy as _
from rest_framework.exceptions import ValidationError

from apps.accounts.models.organization import Organization
from apps.audit.choices import AuditActionChoices, AuditActorTypeChoices
from apps.audit.services import diff_instance, record_audit_event, snapshot_instance
from apps.billing import entitlements, payments
from apps.billing.models.plan import Plan
from apps.billing.models.subscription import Subscription
from apps.generics.errors import InvalidState

UNTRACKED_FIELDS = ('entitlements', 'sort_order')


def _locked_plans() -> dict[int, Plan]:
    plans = Plan.objects.select_for_update(no_key=True).order_by('pk')
    return {plan.pk: plan for plan in plans}


def _snapshot(plan: Plan) -> dict:
    return {
        **snapshot_instance(plan, exclude=UNTRACKED_FIELDS),
        **{key: entitlements.value(plan, key) for key in entitlements.CATALOG},
    }


def _plan_changes(before: dict, plan: Plan) -> list[dict]:
    limits = [
        {'field': key, 'before': before[key], 'after': after}
        for key in entitlements.CATALOG
        if before[key] != (after := entitlements.value(plan, key))
    ]
    return [*diff_instance(before, plan, exclude=UNTRACKED_FIELDS), *limits]


def _record_plan_event(request, action, plan: Plan, changes=()) -> None:
    record_audit_event(
        action,
        request=request,
        target=plan,
        changes=changes,
        actor_type=AuditActorTypeChoices.PLATFORM,
    )


def _save_plan(plan: Plan) -> None:
    try:
        plan.full_clean()
    except DjangoValidationError as error:
        raise ValidationError(error.message_dict) from error
    plan.save()


def _release_default(plans: dict[int, Plan], plan: Plan) -> None:
    for other in plans.values():
        if other.is_default and other.pk != plan.pk:
            other.is_default = False
            other.save(update_fields=['is_default', 'updated_at'])


def _check_default(plan: Plan, was_default: bool) -> None:
    if was_default and not plan.is_default:
        raise ValidationError(
            {'is_default': [_('Choose another default plan instead.')]}
        )
    if not plan.is_default:
        return
    if plan.is_free:
        raise ValidationError(
            {'is_default': [_('The free plan can not be the default plan.')]}
        )
    if not plan.is_active:
        raise ValidationError(
            {'is_default': [_('Reactivate the plan before making it the default.')]}
        )
    if not plan.trial_days:
        raise ValidationError({'trial_days': [_('The default plan needs trial days.')]})


@transaction.atomic
def create_plan(request, data: dict) -> Plan:
    plans = _locked_plans()
    plan = Plan(**data)
    last = Plan.objects.aggregate(last=Max('sort_order'))['last'] or 0
    plan.sort_order = last + 1
    _check_default(plan, was_default=False)
    if plan.is_default:
        _release_default(plans, plan)
    _save_plan(plan)
    _record_plan_event(request, AuditActionChoices.PLATFORM_PLAN_CREATED, plan)
    return plan


@transaction.atomic
def update_plan(request, plan_id: int, data: dict) -> Plan:
    plans = _locked_plans()
    plan = plans[plan_id]
    before = _snapshot(plan)
    was_default = plan.is_default
    limits = {**(plan.entitlements or {}), **data.pop('entitlements', {})}
    for name, value in data.items():
        setattr(plan, name, value)
    plan.entitlements = limits
    _check_default(plan, was_default)
    if plan.is_default and not was_default:
        _release_default(plans, plan)
    _save_plan(plan)
    if changes := _plan_changes(before, plan):
        _record_plan_event(
            request, AuditActionChoices.PLATFORM_PLAN_UPDATED, plan, changes
        )
    return plan


@transaction.atomic
def deactivate_plan(request, plan_id: int) -> Plan:
    plan = _locked_plans()[plan_id]
    if plan.is_default or plan.is_free:
        raise InvalidState(_("The default and free plans can't be deactivated."))
    if not plan.is_active:
        raise InvalidState(_('This plan is already inactive.'))
    plan.is_active = False
    plan.save(update_fields=['is_active', 'updated_at'])
    _record_plan_event(request, AuditActionChoices.PLATFORM_PLAN_DEACTIVATED, plan)
    return plan


@transaction.atomic
def reactivate_plan(request, plan_id: int) -> Plan:
    plan = _locked_plans()[plan_id]
    if plan.is_active:
        raise InvalidState(_('This plan is already active.'))
    plan.is_active = True
    plan.save(update_fields=['is_active', 'updated_at'])
    _record_plan_event(request, AuditActionChoices.PLATFORM_PLAN_REACTIVATED, plan)
    return plan


def _change_negotiated_price(
    request,
    organization: Organization,
    action: str,
    *,
    price: Decimal | None,
    reason: str,
) -> Subscription:
    subscription = payments.locked_subscription(organization)
    if not subscription.organization.is_active:
        raise InvalidState(_('This organization is deleted.'))
    if not subscription.is_paid:
        raise InvalidState(_('This organization has no paid subscription.'))
    if subscription.cancel_at_period_end or subscription.scheduled_plan_id is not None:
        raise InvalidState(
            _('This subscription has a scheduled change or cancellation.')
        )
    before = subscription.negotiated_price
    if price is None and before is None:
        raise InvalidState(_('This subscription has no negotiated price.'))
    before_recurring = subscription.recurring_price
    subscription.negotiated_price = price
    subscription.negotiated_reason = '' if price is None else reason
    if subscription.recurring_price != before_recurring:
        payments.update_recurring_value(subscription, before_recurring)
    subscription.save(
        update_fields=['negotiated_price', 'negotiated_reason', 'updated_at']
    )
    record_audit_event(
        action,
        request=request,
        organization_id=organization.pk,
        target=organization,
        changes=[
            {
                'field': 'negotiated_price',
                'before': None if before is None else str(before),
                'after': None if price is None else str(price),
            }
        ],
        metadata={'reason': reason},
        actor_type=AuditActorTypeChoices.PLATFORM,
    )
    return subscription


@payments.undo_gateway_on_failure
@transaction.atomic
def set_negotiated_price(
    request, organization: Organization, price: Decimal, reason: str
) -> Subscription:
    return _change_negotiated_price(
        request,
        organization,
        AuditActionChoices.PLATFORM_SUBSCRIPTION_PRICE_NEGOTIATED,
        price=price,
        reason=reason,
    )


@payments.undo_gateway_on_failure
@transaction.atomic
def remove_negotiated_price(
    request, organization: Organization, reason: str
) -> Subscription:
    return _change_negotiated_price(
        request,
        organization,
        AuditActionChoices.PLATFORM_SUBSCRIPTION_PRICE_REMOVED,
        price=None,
        reason=reason,
    )
