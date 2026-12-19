from collections import Counter

from django.core.management.base import BaseCommand

from apps.billing import delinquency
from apps.billing.choices import DelinquencyStepChoices
from apps.billing.tasks import delinquency_candidates


class Command(BaseCommand):
    help = 'Count the subscriptions per status the delinquency rules would give them.'

    def handle(self, *args, **options):
        day = delinquency.today()
        counts: Counter[str] = Counter()
        for subscription in delinquency_candidates().order_by('pk'):
            state = delinquency.evaluate(
                delinquency.counting_invoices(subscription), day
            )
            counts[str(state.status)] += 1
            if state.since and delinquency.warning_is_due(state.since, day):
                counts[str(DelinquencyStepChoices.CLOSED)] += 1
        for status in (
            delinquency.ACTIVE,
            delinquency.PAST_DUE,
            delinquency.RESTRICTED,
            delinquency.SUSPENDED,
        ):
            self.stdout.write(f'{status.value}: {counts[str(status)]}')
        self.stdout.write(
            'of the suspended, due for the closure warning: '
            f'{counts[str(DelinquencyStepChoices.CLOSED)]}'
        )
