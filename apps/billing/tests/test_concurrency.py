from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.db import close_old_connections, connection, transaction
from django.test import (
    TransactionTestCase,
    override_settings,
    skipUnlessDBFeature,
)

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.factories.organizations import OrganizationFactory
from apps.accounts.factories.users import UserFactory
from apps.accounts.models.invitation import Invitation
from apps.accounts.models.organization import Organization
from apps.accounts.services.organizations import create_owner_membership
from apps.billing.choices import SubscriptionStatusChoices
from apps.billing.exceptions import PlanLimitReached
from apps.billing.models.subscription import Subscription
from apps.billing.services import ensure_within_limit, start_subscription
from apps.billing.tests.helpers import set_plan


@skipUnlessDBFeature('has_select_for_update')
class LimitConcurrencyTestCase(TransactionTestCase):
    def run_parallel(self, work, count=2):
        barrier = Barrier(count)

        def task(index):
            close_old_connections()
            try:
                barrier.wait()
                return work(index)
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=count) as pool:
            return list(pool.map(task, range(count)))

    def test_parallel_invitations_at_the_limit(self):
        organization = OrganizationFactory()
        set_plan(organization, max_members=2)

        def invite(index):
            try:
                with transaction.atomic():
                    ensure_within_limit(
                        organization=organization, key='max_members', count_pending=True
                    )
                    Invitation.objects.create(
                        organization=organization,
                        email=f'parallel{index}@example.com',
                        role=MemberRoleChoices.MEMBER,
                    )
                return 'created'
            except PlanLimitReached:
                return 'refused'

        self.assertEqual(sorted(self.run_parallel(invite)), ['created', 'refused'])

    def test_parallel_creations_one_trial(self):
        owner = UserFactory()

        def create(index):
            with transaction.atomic():
                organization = Organization.objects.create(
                    name=f'Parallel {index}', slug=f'parallel-{index}'
                )
                create_owner_membership(organization=organization, user=owner)
                return start_subscription(organization=organization, owner=owner).status

        self.assertEqual(
            sorted(self.run_parallel(create)),
            [SubscriptionStatusChoices.ACTIVE, SubscriptionStatusChoices.TRIALING],
        )
        self.assertEqual(Subscription.objects.count(), 2)

    def test_parallel_changes_one_gateway_subscription(self):
        from apps.billing.backfill import seed_plans
        from apps.billing.factories.payments import BillingProfileFactory
        from apps.billing.gateways import fake
        from apps.billing.models.plan import Plan
        from apps.billing.payments import change_plan
        from apps.generics.errors import InvalidState

        seed_plans(Plan)
        state = fake.reset()
        organization = OrganizationFactory()
        BillingProfileFactory(organization=organization)
        pro = Plan.objects.get(code='pro')

        def change(index):
            try:
                change_plan(organization, pro, 'monthly')
                return 'changed'
            except InvalidState:
                return 'conflict'

        self.assertEqual(sorted(self.run_parallel(change)), ['changed', 'conflict'])
        self.assertEqual(
            len([call for call in state.calls if call[0] == 'create_subscription']), 1
        )

    @override_settings(BILLING_DELINQUENCY_ENABLED=True)
    def test_payment_against_the_owner_cancellation(self):
        from apps.billing.backfill import seed_plans
        from apps.billing.gateways import fake
        from apps.billing.models.invoice import Invoice
        from apps.billing.models.plan import Plan
        from apps.billing.payments import cancel, sync_invoice
        from apps.billing.tests.helpers import make_delinquent
        from apps.generics.errors import InvalidState

        seed_plans(Plan)
        fake.reset()
        organization = OrganizationFactory()
        make_delinquent(organization, 'restricted')
        payment_id = Invoice.objects.get().gateway_id
        fake.FakeGateway().set_status(payment_id, 'paid')

        def work(index):
            if index == 0:
                sync_invoice(payment_id)
                return 'synced'
            try:
                cancel(organization, immediate=True)
                return 'canceled'
            except InvalidState:
                return 'conflict'

        self.assertEqual(self.run_parallel(work), ['synced', 'conflict'])
        subscription = Subscription.objects.get(organization=organization)
        self.assertEqual(
            (subscription.status, subscription.cycle), ('active', 'monthly')
        )

    @override_settings(BILLING_DELINQUENCY_ENABLED=True)
    def test_payment_against_the_daily_task(self):
        from datetime import timedelta

        from apps.billing.backfill import seed_plans
        from apps.billing.delinquency import today
        from apps.billing.gateways import fake
        from apps.billing.models.invoice import Invoice
        from apps.billing.models.plan import Plan
        from apps.billing.payments import progress_delinquency, sync_invoice
        from apps.billing.tests.helpers import add_overdue, make_paid

        seed_plans(Plan)
        fake.reset()
        organization = OrganizationFactory()
        subscription = make_paid(organization)
        add_overdue(subscription, days=7)
        payment_id = Invoice.objects.get().gateway_id
        fake.FakeGateway().set_status(payment_id, 'paid')
        tomorrow = today() + timedelta(days=1)

        def work(index):
            if index == 0:
                sync_invoice(payment_id)
            else:
                progress_delinquency(subscription.pk, tomorrow)

        self.run_parallel(work)
        subscription.refresh_from_db()
        self.assertEqual(subscription.status, 'active')
        self.assertIsNone(subscription.delinquent_since)
