import logging
import tempfile
from datetime import timedelta

from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.core.files import File
from django.db import transaction
from django.utils import timezone

from apps.accounts.services.stored_files import delete_object, remove_object
from apps.accounts.storages import stored_file_storage
from apps.notifications.services import notify_account, queue_user_email
from apps.privacy.choices import DataExportFailureChoices, DataExportStatusChoices
from apps.privacy.exports.archive import ExportTooLargeError, write_user_archive
from apps.privacy.models import DataExport

logger = logging.getLogger(__name__)

EXPORT_PREFIX = 'private/exports/'
STALE_AFTER = timedelta(hours=2)


def _failure(exc: Exception) -> str:
    if isinstance(exc, ExportTooLargeError):
        return DataExportFailureChoices.TOO_LARGE
    if isinstance(exc, SoftTimeLimitExceeded):
        return DataExportFailureChoices.TIMEOUT
    return DataExportFailureChoices.ERROR


def _locked_in_progress(export_uuid) -> DataExport | None:
    return (
        DataExport.objects.select_for_update(of=('self',))
        .select_related('requester')
        .filter(uuid=export_uuid, status=DataExportStatusChoices.IN_PROGRESS)
        .first()
    )


@transaction.atomic
def _finish(export_uuid, file_name: str, size: int) -> bool:
    """``False`` when the export failed by time, or its User is gone, meanwhile."""
    if (export := _locked_in_progress(export_uuid)) is None:
        return False
    now = timezone.now()
    export.status = DataExportStatusChoices.READY
    export.finished_at = now
    export.expires_at = now + timedelta(days=settings.DATA_EXPORT_RETENTION_DAYS)
    export.file_name = file_name
    export.size = size
    export.save()
    params = {'date': export.expires_at.date().isoformat()}
    notify_account('export.ready', export.requester, params)
    queue_user_email(
        export.requester, 'apps.privacy.emails.DataExportReadyEmail', params
    )
    return True


@transaction.atomic
def _fail(export_uuid, failure: str) -> None:
    if (export := _locked_in_progress(export_uuid)) is None:
        return
    export.status = DataExportStatusChoices.FAILED
    export.finished_at = timezone.now()
    export.failure = failure
    export.save(update_fields=['status', 'finished_at', 'failure'])
    notify_account('export.failed', export.requester, {})
    queue_user_email(export.requester, 'apps.privacy.emails.DataExportFailedEmail', {})
    logger.error(
        'privacy.export.failed', extra={'export': str(export.uuid), 'failure': failure}
    )


def generate(export_uuid) -> None:
    export = (
        DataExport.objects.select_related('requester')
        .filter(uuid=export_uuid, status=DataExportStatusChoices.IN_PROGRESS)
        .first()
    )
    if export is None:
        return
    file_name = ''
    ready = False
    try:
        with tempfile.TemporaryFile() as output:
            write_user_archive(export.requester, output)
            size = output.tell()
            output.seek(0)
            file_name = stored_file_storage().save(
                f'{EXPORT_PREFIX}{export.uuid}.zip', File(output)
            )
        ready = _finish(export.uuid, file_name, size)
    except Exception as exc:
        _fail(export.uuid, _failure(exc))
    finally:
        if file_name and not ready:
            remove_object(file_name, uuid=export.uuid)


def expire_ready(now=None) -> int:
    """The object goes first, so a storage error keeps the row for the next run."""
    expired = 0
    due = DataExport.objects.filter(
        status=DataExportStatusChoices.READY, expires_at__lte=now or timezone.now()
    )
    for export in due:
        try:
            delete_object(export.file_name)
        except Exception:
            logger.exception(
                'privacy.export.expire_failed', extra={'export': str(export.uuid)}
            )
            continue
        expired += DataExport.objects.filter(
            pk=export.pk, status=DataExportStatusChoices.READY
        ).update(status=DataExportStatusChoices.EXPIRED, file_name='')
    return expired


def fail_stale(now=None) -> None:
    stale = DataExport.objects.filter(
        status=DataExportStatusChoices.IN_PROGRESS,
        requested_at__lt=(now or timezone.now()) - STALE_AFTER,
    )
    for export_uuid in stale.values_list('uuid', flat=True):
        _fail(export_uuid, DataExportFailureChoices.TIMEOUT)
