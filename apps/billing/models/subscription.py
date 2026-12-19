from datetime import datetime
from decimal import Decimal

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.billing.choices import (
    DELINQUENT_STATUSES,
    BillingCycleChoices,
    SubscriptionCourtesyChoices,
    SubscriptionStatusChoices,
)
from apps.billing.managers import SubscriptionQuerySet
from apps.generics.models.abstracts import BaseModel


class Subscription(BaseModel):
    organization = models.OneToOneField(
        to='accounts.Organization',
        on_delete=models.CASCADE,
        related_name='subscription',
        verbose_name=_('Organization'),
    )
    plan = models.ForeignKey(
        to='billing.Plan',
        on_delete=models.PROTECT,
        related_name='subscriptions',
        verbose_name=_('Plan'),
    )
    status = models.CharField(
        max_length=20,
        choices=SubscriptionStatusChoices.choices,
        db_index=True,
        verbose_name=_('Status'),
    )
    cycle = models.CharField(
        max_length=10,
        choices=BillingCycleChoices.choices,
        null=True,
        blank=True,
        verbose_name=_('Cycle'),
    )
    trial_ends_at = models.DateTimeField(
        null=True, blank=True, verbose_name=_('Trial ends at')
    )
    courtesy = models.CharField(
        max_length=10,
        choices=SubscriptionCourtesyChoices.choices,
        blank=True,
        default='',
        verbose_name=_('Courtesy'),
    )

    current_period_start = models.DateTimeField(
        null=True, blank=True, verbose_name=_('Current period start')
    )
    current_period_end = models.DateTimeField(
        null=True, blank=True, verbose_name=_('Current period end')
    )
    cancel_at_period_end = models.BooleanField(
        default=False, verbose_name=_('Cancel at period end')
    )
    scheduled_plan = models.ForeignKey(
        to='billing.Plan',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='+',
        verbose_name=_('Scheduled plan'),
    )
    scheduled_cycle = models.CharField(
        max_length=10,
        choices=BillingCycleChoices.choices,
        null=True,
        blank=True,
        verbose_name=_('Scheduled cycle'),
    )
    pending_plan = models.ForeignKey(
        to='billing.Plan',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='+',
        verbose_name=_('Pending plan'),
    )
    pending_cycle = models.CharField(
        max_length=10,
        choices=BillingCycleChoices.choices,
        null=True,
        blank=True,
        verbose_name=_('Pending cycle'),
    )
    price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name=_('Price'),
    )
    period_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name=_('Period price'),
    )
    scheduled_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name=_('Scheduled price'),
    )
    pending_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name=_('Pending price'),
    )
    negotiated_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name=_('Negotiated price'),
    )
    negotiated_reason = models.CharField(
        max_length=500,
        blank=True,
        default='',
        verbose_name=_('Negotiated price reason'),
    )
    gateway_customer_id = models.CharField(
        max_length=64, blank=True, default='', verbose_name=_('Gateway customer id')
    )
    gateway_subscription_id = models.CharField(
        max_length=64,
        blank=True,
        default='',
        verbose_name=_('Gateway subscription id'),
    )
    trial_reminder_sent = models.PositiveSmallIntegerField(
        null=True, blank=True, verbose_name=_('Trial reminder sent')
    )
    delinquent_since = models.DateField(
        null=True, blank=True, verbose_name=_('Delinquent since')
    )
    closure_warned_on = models.DateField(
        null=True, blank=True, verbose_name=_('Closure warned on')
    )

    objects = SubscriptionQuerySet.as_manager()

    class Meta:
        verbose_name = _('Subscription')
        verbose_name_plural = _('Subscriptions')
        constraints = [
            models.CheckConstraint(
                condition=~Q(status=SubscriptionStatusChoices.TRIALING)
                | Q(trial_ends_at__isnull=False),
                name='billing_subscription_trial_has_end',
            ),
            models.CheckConstraint(
                condition=Q(cycle__isnull=True, current_period_end__isnull=True)
                | Q(cycle__isnull=False, current_period_end__isnull=False),
                name='billing_subscription_cycle_has_period',
            ),
            models.CheckConstraint(
                condition=Q(scheduled_plan__isnull=True, scheduled_cycle__isnull=True)
                | Q(scheduled_plan__isnull=False, scheduled_cycle__isnull=False),
                name='billing_subscription_scheduled_pair',
            ),
            models.CheckConstraint(
                condition=Q(pending_plan__isnull=True, pending_cycle__isnull=True)
                | Q(pending_plan__isnull=False, pending_cycle__isnull=False),
                name='billing_subscription_pending_pair',
            ),
            models.CheckConstraint(
                condition=Q(cancel_at_period_end=False)
                | Q(scheduled_plan__isnull=True),
                name='billing_subscription_cancel_or_schedule',
            ),
            models.CheckConstraint(
                condition=Q(
                    cycle__isnull=True, price__isnull=True, period_price__isnull=True
                )
                | Q(
                    cycle__isnull=False,
                    price__isnull=False,
                    period_price__isnull=False,
                ),
                name='billing_subscription_cycle_has_price',
            ),
            models.CheckConstraint(
                condition=Q(scheduled_plan__isnull=True, scheduled_price__isnull=True)
                | Q(scheduled_plan__isnull=False, scheduled_price__isnull=False),
                name='billing_subscription_scheduled_price',
            ),
            models.CheckConstraint(
                condition=Q(pending_plan__isnull=True, pending_price__isnull=True)
                | Q(pending_plan__isnull=False, pending_price__isnull=False),
                name='billing_subscription_pending_price',
            ),
            models.CheckConstraint(
                condition=Q(negotiated_price__isnull=True) | Q(cycle__isnull=False),
                name='billing_subscription_negotiated_is_paid',
            ),
            models.CheckConstraint(
                condition=Q(
                    status__in=DELINQUENT_STATUSES,
                    delinquent_since__isnull=False,
                    cycle__isnull=False,
                )
                | (
                    ~Q(status__in=DELINQUENT_STATUSES)
                    & Q(delinquent_since__isnull=True, closure_warned_on__isnull=True)
                ),
                name='billing_subscription_delinquent_since',
            ),
            models.UniqueConstraint(
                fields=['gateway_subscription_id'],
                condition=~Q(gateway_subscription_id=''),
                name='billing_subscription_unique_gateway_id',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.organization_id} · {self.plan_id} · {self.status}'

    @property
    def is_trialing(self) -> bool:
        return self.status == SubscriptionStatusChoices.TRIALING

    @property
    def is_complimentary(self) -> bool:
        return (
            self.status == SubscriptionStatusChoices.ACTIVE
            and self.cycle is None
            and not self.plan.is_free
        )

    @property
    def is_paid(self) -> bool:
        return self.cycle is not None and self.current_period_end is not None

    @property
    def is_delinquent(self) -> bool:
        return self.status in DELINQUENT_STATUSES

    @property
    def has_pending_change(self) -> bool:
        return self.pending_plan_id is not None

    def paid_period_end(self) -> datetime:
        if self.current_period_end is None:
            raise ValueError('The subscription has no paid period.')
        return self.current_period_end

    def paid_cycle(self) -> str:
        if self.cycle is None:
            raise ValueError('The subscription has no cycle.')
        return self.cycle

    @property
    def recurring_price(self) -> Decimal:
        value = self.price if self.negotiated_price is None else self.negotiated_price
        if value is None:
            raise ValueError('The subscription has no price.')
        return value

    @property
    def next_price(self) -> Decimal:
        if self.scheduled_price is not None:
            return self.scheduled_price
        return self.recurring_price

    def clear_negotiated_price(self) -> None:
        self.negotiated_price = None
        self.negotiated_reason = ''

    def clear_delinquency(self) -> None:
        self.status = SubscriptionStatusChoices.ACTIVE
        self.delinquent_since = None
        self.closure_warned_on = None

    def clear_scheduled_change(self) -> None:
        self.scheduled_plan = None
        self.scheduled_cycle = None
        self.scheduled_price = None
