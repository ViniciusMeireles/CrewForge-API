from datetime import datetime, timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.audit.choices import AuditActionChoices
from apps.audit.services import record_audit_event
from apps.generics.errors import InvalidState
from apps.generics.utils.db import queue_on_commit
from apps.privacy.choices import (
    DataExportStatusChoices,
    DataSubjectChoices,
    DeletionStatusChoices,
)
from apps.privacy.exceptions import DeletionStarted
from apps.privacy.models import DataExport, DeletionRequest

EXPORT_COOLDOWN = timedelta(hours=24)


def _user_exports(user):
    return DataExport.objects.filter(requester=user, kind=DataSubjectChoices.USER)


def _available_at(user) -> datetime | None:
    """When the next export can be requested; only delivered ones count (AC-11)."""
    finished_at = (
        _user_exports(user)
        .filter(
            status__in=(DataExportStatusChoices.READY, DataExportStatusChoices.EXPIRED)
        )
        .aggregate(value=Max('finished_at'))['value']
    )
    if finished_at is None:
        return None
    available_at = finished_at + EXPORT_COOLDOWN
    return available_at if available_at > timezone.now() else None


def export_state(user) -> dict:
    export = _user_exports(user).first()
    if export is not None and not (
        export.is_available
        or export.status
        in (DataExportStatusChoices.IN_PROGRESS, DataExportStatusChoices.FAILED)
    ):
        export = None
    return {'export': export, 'next_request_at': _available_at(user)}


@transaction.atomic
def request_user_export(user, request) -> DataExport:
    from apps.privacy.tasks import generate_export

    get_user_model().objects.select_for_update().get(pk=user.pk)
    if DeletionRequest.objects.filter(
        user=user, status=DeletionStatusChoices.PROCESSING
    ).exists():
        raise DeletionStarted()
    if _user_exports(user).filter(status=DataExportStatusChoices.IN_PROGRESS).exists():
        raise InvalidState(
            _('Your export is already being prepared.'),
            details={'reason': 'export_in_progress'},
        )
    if available_at := _available_at(user):
        raise InvalidState(
            _('You can request one export every 24 hours.'),
            details={
                'reason': 'export_cooldown',
                'available_at': available_at.isoformat(),
            },
        )
    export = DataExport.objects.create(requester=user, kind=DataSubjectChoices.USER)
    record_audit_event(
        AuditActionChoices.USER_EXPORT_REQUESTED,
        request=request,
        subject_user_id=user.pk,
    )
    queue_on_commit(
        lambda: generate_export.delay(str(export.uuid)), f'the export {export.uuid}'
    )
    return export
