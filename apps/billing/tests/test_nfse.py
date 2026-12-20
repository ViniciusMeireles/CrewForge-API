from datetime import timedelta
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.factories.organizations import OrganizationFactory
from apps.billing import delinquency, nfse, payments, tasks
from apps.billing.exceptions import UnknownGatewayNfse
from apps.billing.factories.payments import GatewayEventFactory, InvoiceFactory
from apps.billing.gateways.base import GatewayError, GatewayRejected
from apps.billing.models.gateway_event import GatewayEvent
from apps.billing.models.invoice import Invoice
from apps.billing.models.subscription import Subscription
from apps.billing.tests.helpers import FakeGatewayMixin, add_overdue, make_paid
from apps.billing.tests.test_payment_views import BillingTestCase
from apps.platform.serializers import PlatformInvoiceSerializer

CREATE = 'apps.billing.gateways.fake.FakeGateway.create_nfse'


class NfseMixin(FakeGatewayMixin):
    def pay(self, subscription, kind='recurring'):
        invoice = add_overdue(subscription, days=0, kind=kind)
        self.fake_gateway.set_status(invoice.gateway_id, 'paid')
        with self.captureOnCommitCallbacks(execute=True):
            payments.sync_invoice(invoice.gateway_id)
        invoice.refresh_from_db()
        return invoice

    def mirror(self, invoice, status, **kwargs):
        self.fake_gateway.set_nfse_status(invoice.nfse_gateway_id, status, **kwargs)
        nfse.sync_nfse(invoice.nfse_gateway_id)
        invoice.refresh_from_db()

    def processing(self, **kwargs):
        return InvoiceFactory(
            subscription=self.subscription,
            status='paid',
            nfse_status='processing',
            **kwargs,
        )


@override_settings(BILLING_NFSE_ENABLED=True, CELERY_TASK_ALWAYS_EAGER=True)
class IssueTestCase(NfseMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.subscription = make_paid(OrganizationFactory())

    def test_recurring_and_proration(self):
        for kind in ('recurring', 'proration'):
            with self.subTest(kind=kind):
                invoice = self.pay(self.subscription, kind)
                self.assertEqual(invoice.kind, kind)
                self.assertEqual(invoice.nfse_status, 'processing')
                self.assertTrue(invoice.nfse_gateway_id)
                self.assertEqual(
                    self.gateway_calls('create_nfse')[-1],
                    (invoice.gateway_id, invoice.amount, delinquency.today()),
                )

    def test_unpaid_has_none(self):
        self.assertEqual(add_overdue(self.subscription, days=1).nfse_status, '')
        self.assertFalse(self.gateway_calls('find_nfse'))

    @override_settings(BILLING_NFSE_ENABLED=False)
    def test_the_switch_off_requests_nothing(self):
        invoice = self.pay(self.subscription)
        self.assertEqual((invoice.status, invoice.nfse_status), ('paid', ''))
        pending = self.processing()
        nfse.issue_nfse(pending.pk)
        self.assertFalse(self.gateway_calls('create_nfse'))

    def test_paid_again_after_a_dispute_keeps_the_same_nfse(self):
        invoice = self.pay(self.subscription)
        self.fake_gateway.dispute(invoice.gateway_id)
        payments.sync_invoice(invoice.gateway_id)
        self.fake_gateway.set_status(invoice.gateway_id, 'paid')
        with self.captureOnCommitCallbacks(execute=True):
            payments.sync_invoice(invoice.gateway_id)
        self.assertEqual(len(self.gateway_calls('create_nfse')), 1)

    def test_retry_after_a_lost_answer_does_not_issue_twice(self):
        invoice = self.processing()

        def created_without_answer(gateway, *, payment_id, **kwargs):
            gateway.add_nfse(payment_id)
            raise GatewayError('timeout')

        with (
            mock.patch(CREATE, autospec=True, side_effect=created_without_answer),
            self.assertRaises(GatewayError),
        ):
            nfse.issue_nfse(invoice.pk)
        nfse.issue_nfse(invoice.pk)
        nfse.issue_nfse(invoice.pk)
        invoice.refresh_from_db()
        self.assertEqual(list(self.gateway_state.nfses), [invoice.nfse_gateway_id])
        self.assertFalse(self.gateway_calls('create_nfse'))

    def test_refusal_is_kept_and_not_retried(self):
        invoice = self.processing()
        error = GatewayRejected('POST /v3/invoices 400', reason='Unknown service')
        with (
            mock.patch(CREATE, side_effect=error),
            self.assertLogs('apps.billing.nfse', level='WARNING'),
        ):
            self.assertEqual(nfse.issue_nfse(invoice.pk), 'failed')
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, 'paid')
        self.assertEqual(
            (invoice.nfse_status, invoice.nfse_error), ('failed', 'Unknown service')
        )
        self.assertEqual(nfse.reconcile()['checked'], 0)

    def test_throttling_and_bad_credentials_are_not_refusals(self):
        invoice = self.processing()
        for status in (401, 403, 408, 429):
            with (
                self.subTest(status=status),
                mock.patch(CREATE, side_effect=GatewayRejected('no', status=status)),
                self.assertRaises(GatewayRejected),
            ):
                nfse.issue_nfse(invoice.pk)
        invoice.refresh_from_db()
        self.assertEqual(invoice.nfse_status, 'processing')

    def test_refunded_before_the_issue_gets_none(self):
        invoice = self.processing()
        Invoice.objects.filter(pk=invoice.pk).update(status='refunded')
        nfse.issue_nfse(invoice.pk)
        invoice.refresh_from_db()
        self.assertEqual(invoice.nfse_status, '')
        self.assertFalse(self.gateway_calls('create_nfse'))


@override_settings(BILLING_NFSE_ENABLED=True, CELERY_TASK_ALWAYS_EAGER=True)
class MirrorTestCase(NfseMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.subscription = make_paid(OrganizationFactory())
        self.invoice = self.pay(self.subscription)

    def test_authorized_then_canceled(self):
        self.mirror(self.invoice, 'authorized')
        self.assertEqual(
            (self.invoice.nfse_status, self.invoice.nfse_number), ('authorized', '123')
        )
        self.assertIn('/nfse/', self.invoice.nfse_url)
        self.fake_gateway.set_status(self.invoice.gateway_id, 'refunded')
        payments.sync_invoice(self.invoice.gateway_id)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.nfse_status, 'authorized')
        self.mirror(self.invoice, 'canceled')
        self.assertEqual(self.invoice.nfse_status, 'canceled')

    def test_failed_then_authorized_clears_the_error(self):
        with self.assertLogs('apps.billing.nfse', level='WARNING') as logs:
            self.mirror(self.invoice, 'failed', error='Wrong address')
            self.mirror(self.invoice, 'failed', error='Wrong address')
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(self.invoice.nfse_error, 'Wrong address')
        self.mirror(self.invoice, 'authorized')
        self.assertEqual(
            (self.invoice.nfse_status, self.invoice.nfse_error), ('authorized', '')
        )

    def test_replacement_issued_in_the_gateway_is_adopted(self):
        old = self.invoice.nfse_gateway_id
        new = self.fake_gateway.add_nfse(self.invoice.gateway_id)
        nfse.sync_nfse(new.id)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.nfse_gateway_id, old)
        self.mirror(self.invoice, 'canceled')
        nfse.sync_nfse(new.id)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.nfse_gateway_id, new.id)
        nfse.sync_nfse(old)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.nfse_gateway_id, new.id)

    def test_replacement_issued_before_the_cancellation_is_adopted(self):
        self.mirror(self.invoice, 'authorized')
        new = self.fake_gateway.add_nfse(self.invoice.gateway_id)
        self.fake_gateway.set_nfse_status(new.id, 'authorized')
        nfse.sync_nfse(new.id)
        self.mirror(self.invoice, 'canceled')
        self.assertEqual(
            (self.invoice.nfse_gateway_id, self.invoice.nfse_status),
            (new.id, 'authorized'),
        )

    def test_the_state_is_read_after_the_lock(self):
        Invoice.objects.filter(pk=self.invoice.pk).update(nfse_gateway_id='')
        nfse_id = next(iter(self.gateway_state.nfses))
        locked = nfse._locked_invoice

        def canceled_while_waiting(**lookup):
            self.fake_gateway.set_nfse_status(nfse_id, 'canceled')
            return locked(**lookup)

        self.fake_gateway.set_nfse_status(nfse_id, 'authorized')
        for linked in ('', nfse_id):
            Invoice.objects.filter(pk=self.invoice.pk).update(nfse_gateway_id=linked)
            self.fake_gateway.set_nfse_status(nfse_id, 'authorized')
            with (
                self.subTest(linked=linked),
                mock.patch.object(nfse, '_locked_invoice', canceled_while_waiting),
            ):
                nfse.sync_nfse(nfse_id)
            self.invoice.refresh_from_db()
            self.assertEqual(self.invoice.nfse_status, 'canceled')

    def test_unknown(self):
        stranger = self.fake_gateway.add_nfse('pay_unknown')
        for nfse_id in ('inv_missing', stranger.id):
            with self.subTest(nfse_id=nfse_id), self.assertRaises(UnknownGatewayNfse):
                nfse.sync_nfse(nfse_id)

    def test_events(self):
        self.fake_gateway.set_nfse_status(self.invoice.nfse_gateway_id, 'authorized')
        ignored = GatewayEventFactory(
            event_type='INVOICE_SOMETHING',
            payload={'invoice': {'id': self.invoice.nfse_gateway_id}},
        )
        tasks.process_gateway_event.apply(args=[ignored.pk], throw=True)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.nfse_status, 'processing')
        known = GatewayEventFactory(
            event_type='INVOICE_AUTHORIZED',
            payload={'invoice': {'id': self.invoice.nfse_gateway_id}},
        )
        unknown = GatewayEventFactory(
            event_type='INVOICE_AUTHORIZED', payload={'invoice': {'id': 'inv_x'}}
        )
        for event in (known, unknown):
            tasks.process_gateway_event.apply(args=[event.pk], throw=True)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.nfse_status, 'authorized')
        self.assertEqual(GatewayEvent.objects.get(pk=unknown.pk).error, 'unknown NFS-e')
        self.assertFalse(
            GatewayEvent.objects.filter(processed_at__isnull=True).exists()
        )

    @override_settings(BILLING_NFSE_ENABLED=False)
    def test_the_switch_off_still_mirrors(self):
        self.mirror(self.invoice, 'authorized')
        self.assertEqual(self.invoice.nfse_status, 'authorized')


@override_settings(BILLING_NFSE_ENABLED=True, CELERY_TASK_ALWAYS_EAGER=True)
class ReconcileTestCase(NfseMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.subscription = make_paid(OrganizationFactory())

    def test_lost_request_is_issued(self):
        invoice = self.processing()
        tasks.reconcile_invoices()
        invoice.refresh_from_db()
        self.assertTrue(invoice.nfse_gateway_id)

    def test_only_old_ones_are_reread(self):
        invoice = self.pay(self.subscription)
        self.fake_gateway.set_nfse_status(invoice.nfse_gateway_id, 'authorized')
        tasks.reconcile_invoices()
        invoice.refresh_from_db()
        self.assertEqual(invoice.nfse_status, 'processing')
        with mock.patch('apps.billing.nfse.timezone') as clock:
            clock.now.return_value = timezone.now() + timedelta(hours=25)
            tasks.reconcile_invoices()
        invoice.refresh_from_db()
        self.assertEqual(invoice.nfse_status, 'authorized')

    def test_lost_events_are_processed_again(self):
        invoice = self.pay(self.subscription)
        self.mirror(invoice, 'authorized')
        self.fake_gateway.set_nfse_status(invoice.nfse_gateway_id, 'canceled')
        payload = {'invoice': {'id': invoice.nfse_gateway_id}}
        event = GatewayEventFactory(event_type='INVOICE_CANCELED', payload=payload)
        tasks.reconcile_invoices()
        invoice.refresh_from_db()
        self.assertEqual(invoice.nfse_status, 'authorized')
        GatewayEvent.objects.filter(pk=event.pk).update(
            received_at=timezone.now() - timedelta(hours=2)
        )
        tasks.reconcile_invoices()
        invoice.refresh_from_db()
        self.assertEqual(invoice.nfse_status, 'canceled')

    def test_one_failure_does_not_stop_the_others(self):
        first, second = self.processing(), self.processing()
        self.gateway_state.fail_next = True
        with self.assertLogs('apps.billing.nfse', level='WARNING'):
            self.assertEqual(nfse.reconcile(), {'checked': 2, 'failed': 1})
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.nfse_gateway_id, '')
        self.assertTrue(second.nfse_gateway_id)


class ExposureTestCase(BillingTestCase):
    def invoice(self, **kwargs):
        Invoice.objects.all().delete()
        return InvoiceFactory(
            subscription=Subscription.objects.get(organization=self.organization),
            status='paid',
            **kwargs,
        )

    def shown(self):
        response = self.client.get(reverse('billing:invoices'))
        self.assertNotIn('nfse_error', response.data['results'][0])
        return response.data['results'][0]['nfse']

    def test_by_status_and_audience(self):
        url = 'https://sandbox.asaas.com/nfse/1.pdf'
        issued = {'nfse_number': '123', 'nfse_url': url}
        cases = [
            ('', {}, None),
            ('processing', {}, {'status': 'processing', 'number': '', 'url': None}),
            (
                'authorized',
                issued,
                {'status': 'authorized', 'number': '123', 'url': url},
            ),
            ('canceled', issued, {'status': 'canceled', 'number': '123', 'url': url}),
            (
                'failed',
                {'nfse_error': 'Wrong address'},
                {'status': 'processing', 'number': '', 'url': None},
            ),
        ]
        for status, fields, expected in cases:
            invoice = self.invoice(nfse_status=status, **fields)
            for role in (MemberRoleChoices.OWNER, MemberRoleChoices.ADMIN):
                with self.subTest(status=status, role=role):
                    self.as_role(role)
                    self.assertEqual(self.shown(), expected)
            platform = PlatformInvoiceSerializer(invoice).data['nfse']
            if expected is None:
                self.assertIsNone(platform)
            else:
                self.assertEqual(platform['status'], status)
                self.assertEqual(platform['error'], fields.get('nfse_error', ''))
