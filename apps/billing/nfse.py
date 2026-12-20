import logging
from datetime import timedelta
from http import HTTPStatus

from django.conf import settings
from django.db import transaction
from django.utils import timezone, translation

from apps.billing import delinquency
from apps.billing.choices import InvoiceStatusChoices, NfseStatusChoices
from apps.billing.exceptions import UnknownGatewayNfse
from apps.billing.gateways import get_gateway
from apps.billing.gateways.base import GatewayError, GatewayNfse, GatewayRejected
from apps.billing.models.invoice import Invoice
from apps.generics.utils.db import queue_on_commit

logger = logging.getLogger(__name__)

RECHECK_AFTER = timedelta(hours=24)
REFERENCE_PREFIX = 'crewforge-invoice-'
FISCAL_LANGUAGE = 'pt-br'
NOT_A_REFUSAL = frozenset(
    {
        HTTPStatus.UNAUTHORIZED,
        HTTPStatus.FORBIDDEN,
        HTTPStatus.REQUEST_TIMEOUT,
        HTTPStatus.TOO_MANY_REQUESTS,
    }
)
ENDED = (NfseStatusChoices.CANCELED, NfseStatusChoices.FAILED)
NFSE_FIELDS = [
    'nfse_status',
    'nfse_gateway_id',
    'nfse_number',
    'nfse_url',
    'nfse_error',
]


def is_enabled() -> bool:
    return settings.BILLING_NFSE_ENABLED


def request_nfse(invoice: Invoice) -> None:
    """Ask for the NFS-e of a locked Invoice that was just paid, once."""
    from apps.billing.tasks import issue_nfse as issue_task

    if not is_enabled() or invoice.nfse_status:
        return
    invoice.nfse_status = NfseStatusChoices.PROCESSING
    invoice.save(update_fields=['nfse_status', 'updated_at'])
    queue_on_commit(
        lambda: issue_task.delay(invoice.pk), f'NFS-e of invoice {invoice.pk}'
    )


def _save(invoice: Invoice) -> None:
    invoice.save(update_fields=[*NFSE_FIELDS, 'updated_at'])


def _fail(invoice: Invoice, error: str) -> None:
    invoice.nfse_status = NfseStatusChoices.FAILED
    invoice.nfse_error = error
    logger.warning('billing.nfse_failed', extra={'invoice': invoice.pk})


def _mirror(invoice: Invoice, nfse: GatewayNfse) -> None:
    before = [getattr(invoice, name) for name in NFSE_FIELDS]
    was_failed = invoice.nfse_status == NfseStatusChoices.FAILED
    invoice.nfse_gateway_id = nfse.id
    invoice.nfse_status = nfse.status
    invoice.nfse_number = nfse.number
    invoice.nfse_url = nfse.url
    invoice.nfse_error = nfse.error
    if nfse.status == NfseStatusChoices.FAILED and not was_failed:
        _fail(invoice, nfse.error)
    if before != [getattr(invoice, name) for name in NFSE_FIELDS]:
        _save(invoice)


def _create(gateway, invoice: Invoice) -> GatewayNfse:
    with translation.override(FISCAL_LANGUAGE):
        observations = f'{invoice.plan.name} · {invoice.description}'
    return gateway.create_nfse(
        payment_id=invoice.gateway_id,
        value=invoice.amount,
        effective_date=delinquency.today(),
        observations=observations,
        external_reference=f'{REFERENCE_PREFIX}{invoice.pk}',
    )


@transaction.atomic
def issue_nfse(invoice_id: int) -> str:
    """Issue the NFS-e once: the lock and the lookup make a retry safe."""
    gateway = get_gateway()
    invoice = (
        Invoice.objects.select_for_update(of=('self',))
        .select_related('plan')
        .filter(pk=invoice_id, gateway=gateway.name)
        .first()
    )
    if (
        invoice is None
        or not is_enabled()
        or invoice.nfse_status != NfseStatusChoices.PROCESSING
        or invoice.nfse_gateway_id
    ):
        return ''
    nfse = gateway.find_nfse(invoice.gateway_id)
    if nfse is None and invoice.status != InvoiceStatusChoices.PAID:
        invoice.nfse_status = ''
        _save(invoice)
        return ''
    if nfse is None:
        try:
            nfse = _create(gateway, invoice)
        except GatewayRejected as error:
            if error.status in NOT_A_REFUSAL:
                raise
            _fail(invoice, error.reason or str(error))
            _save(invoice)
            return invoice.nfse_status
    _mirror(invoice, nfse)
    return invoice.nfse_status


def _is_replaced_by(invoice: Invoice, nfse: GatewayNfse) -> bool:
    if invoice.nfse_gateway_id in ('', nfse.id):
        return True
    return invoice.nfse_status in ENDED and nfse.status not in ENDED


def _locked_invoice(**lookup) -> Invoice | None:
    return Invoice.objects.select_for_update(of=('self',)).filter(**lookup).first()


def _valid_replacement(gateway, invoice: Invoice) -> GatewayNfse | None:
    found = gateway.find_nfse(invoice.gateway_id)
    return None if found is None or found.status in ENDED else found


@transaction.atomic
def sync_nfse(nfse_id: str) -> Invoice:
    """Mirror an NFS-e, read after the lock so an older state never wins."""
    gateway = get_gateway()
    invoice = _locked_invoice(gateway=gateway.name, nfse_gateway_id=nfse_id)
    nfse = gateway.get_nfse(nfse_id)
    if nfse is None:
        raise UnknownGatewayNfse(nfse_id)
    if invoice is None:
        invoice = _locked_invoice(gateway=gateway.name, gateway_id=nfse.payment_id)
        if invoice is None:
            raise UnknownGatewayNfse(nfse_id)
        nfse = gateway.get_nfse(nfse_id) or nfse
    if _is_replaced_by(invoice, nfse):
        if nfse.status in ENDED:
            nfse = _valid_replacement(gateway, invoice) or nfse
        _mirror(invoice, nfse)
    return invoice


def reconcile() -> dict[str, int]:
    """Create the NFS-e that were never requested and reread the slow ones."""
    pending = Invoice.objects.nfse_to_recheck(timezone.now() - RECHECK_AFTER).filter(
        gateway=get_gateway().name
    )
    outcome = {'checked': 0, 'failed': 0}
    for pk, nfse_id in list(
        pending.order_by('pk').values_list('pk', 'nfse_gateway_id')
    ):
        outcome['checked'] += 1
        try:
            if nfse_id:
                sync_nfse(nfse_id)
            else:
                issue_nfse(pk)
        except GatewayError, UnknownGatewayNfse:
            outcome['failed'] += 1
            logger.warning('billing.nfse_reconcile_failed', extra={'invoice': pk})
    logger.info('billing.nfse_reconciled', extra=outcome)
    return outcome
