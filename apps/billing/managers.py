from datetime import timedelta

from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from apps.generics.managers.querysets import BaseQuerySet


class PlanQuerySet(BaseQuerySet):
    def offered(self):
        return self.filter(is_active=True, is_public=True).order_by(
            'sort_order', F('monthly_price').asc(nulls_last=True), 'id'
        )

    def default(self):
        return self.get(is_default=True)

    def free(self):
        return self.get(is_free=True)


class SubscriptionQuerySet(BaseQuerySet):
    pass


class InvoiceQuerySet(BaseQuerySet):
    def open(self):
        return self.filter(status__in=('pending', 'overdue'))

    def nfse_to_recheck(self, before):
        """NFS-e never created at the gateway, or slow for a payment of ``before``."""
        return self.filter(nfse_status='processing').filter(
            Q(nfse_gateway_id='') | Q(paid_at__lte=before) | Q(paid_at__isnull=True)
        )

    def counting(self):
        return self.filter(status='overdue', subscription__cycle__isnull=False)


class GatewayEventQuerySet(models.QuerySet):
    def unprocessed(self):
        return self.filter(processed_at__isnull=True)

    def stalled(self, event_types):
        """Events of the last week that failed or were never queued."""
        now = timezone.now()
        return self.unprocessed().filter(
            event_type__in=event_types,
            received_at__gte=now - timedelta(days=7),
            received_at__lte=now - timedelta(hours=1),
        )

    def older_than(self, days: int):
        return self.filter(received_at__lt=timezone.now() - timedelta(days=days))
