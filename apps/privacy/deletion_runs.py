import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.audit.models.audit_event import AuditEvent
from apps.privacy import ledger
from apps.privacy.anonymization import STEPS, AccountPurge, erase_user
from apps.privacy.choices import DataSubjectChoices, DeletionStatusChoices
from apps.privacy.models import DeletionRequest
from apps.privacy.services.deletions import blocking_organizations

logger = logging.getLogger(__name__)

LOCK_NAMESPACE = 18_018
MAX_LOCK_KEY = 2**31
DAY = timedelta(hours=24)


def deletions_enabled() -> bool:
    return settings.PRIVACY_DELETIONS_ENABLED


@contextmanager
def deletion_lock(deletion_id: int) -> Iterator[bool]:
    """A PostgreSQL advisory lock, so two workers never run the same deletion."""
    key = [LOCK_NAMESPACE, deletion_id % MAX_LOCK_KEY]
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_lock(%s, %s)', key)
        acquired = cursor.fetchone()[0]
    try:
        yield acquired
    finally:
        if acquired:
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_unlock(%s, %s)', key)


def _due(now) -> Q:
    return Q(status=DeletionStatusChoices.PROCESSING) | Q(
        status=DeletionStatusChoices.SCHEDULED, scheduled_for__lte=now
    )


def _refusal(user) -> str | None:
    if user.is_platform_staff:
        return 'platform_role'
    if blocking_organizations(user).exists():
        return 'owns_organizations'
    return None


@transaction.atomic
def _start(deletion_id: int) -> AccountPurge | None:
    """Lock and check again: from ``processing`` on, canceling is refused."""
    found = DeletionRequest.objects.filter(
        pk=deletion_id, kind=DataSubjectChoices.USER
    ).first()
    if found is None or found.user_id is None:
        return None
    user = get_user_model().objects.select_for_update().get(pk=found.user_id)
    now = timezone.now()
    deletion = (
        DeletionRequest.objects.select_for_update()
        .filter(_due(now), pk=deletion_id)
        .first()
    )
    if deletion is None:
        return None
    if deletion.status == DeletionStatusChoices.SCHEDULED:
        if reason := _refusal(user):
            logger.error(
                'privacy.deletion.refused',
                extra={'deletion_id': deletion.pk, 'reason': reason},
            )
            return None
        deletion.status = DeletionStatusChoices.PROCESSING
        deletion.started_at = now
        deletion.save(update_fields=['status', 'started_at'])
    return AccountPurge(user=user, deletion=deletion, counts=dict(deletion.counts))


def _finish(purge: AccountPurge, *, send_email: bool) -> None:
    from apps.notifications.services import queue_user_email

    deletion, user = purge.deletion, purge.user
    now = timezone.now()
    ledger.write_entry(
        ledger.LedgerEntry(
            kind=deletion.kind,
            subject_id=deletion.subject_id,
            requested_at=deletion.requested_at,
            completed_at=now,
        )
    )
    with transaction.atomic():
        if send_email:
            queue_user_email(user, 'apps.privacy.emails.AccountDeletedEmail', {})
        erase_user(user, now)
        deletion.status = DeletionStatusChoices.COMPLETED
        deletion.completed_at = now
        deletion.counts = purge.counts
        deletion.save(update_fields=['status', 'completed_at', 'counts'])


def _fail(purge: AccountPurge, step: str, exc: Exception) -> None:
    DeletionRequest.objects.filter(pk=purge.deletion.pk).update(
        attempts=F('attempts') + 1, counts=purge.counts
    )
    logger.error(
        'privacy.deletion.failed',
        extra={
            'deletion_id': purge.deletion.pk,
            'step': step,
            'error': type(exc).__name__,
        },
    )


def run_account_deletion(deletion_id: int, *, send_email: bool = True) -> bool:
    """Anonymize the User of the request; ``False`` when it could not finish."""
    with deletion_lock(deletion_id) as acquired:
        if not acquired or (purge := _start(deletion_id)) is None:
            return False
        name = ''
        try:
            for step in STEPS:
                name = step.__name__
                step(purge)
            name = 'finish'
            _finish(purge, send_email=send_email)
        except Exception as exc:
            _fail(purge, name, exc)
            return False
    logger.info(
        'privacy.deletion.completed',
        extra={'deletion_id': deletion_id, 'counts': purge.counts},
    )
    return True


def _expire_access_records(now) -> int:
    before = now - timedelta(days=settings.ACCESS_RECORD_RETENTION_DAYS)
    return AuditEvent.objects.expire_access_records(before)


def _log_summary(now) -> None:
    deletions = DeletionRequest.objects.all()
    summary = {
        'completed': deletions.filter(
            status=DeletionStatusChoices.COMPLETED, completed_at__gt=now - DAY
        ).count(),
        'failed': deletions.filter(
            status=DeletionStatusChoices.PROCESSING, attempts__gt=0
        ).count(),
        'overdue': deletions.filter(
            status__in=DeletionRequest.OPEN_STATUSES, scheduled_for__lt=now - DAY
        ).count(),
        'enabled': deletions_enabled(),
    }
    level = logging.ERROR if summary['overdue'] else logging.INFO
    logger.log(level, 'privacy.deletions.summary', extra=summary)


def queue_due_deletions() -> None:
    from apps.privacy.tasks import anonymize_account

    now = timezone.now()
    _log_summary(now)
    if not deletions_enabled():
        return
    _expire_access_records(now)
    due = DeletionRequest.objects.filter(_due(now), kind=DataSubjectChoices.USER)
    for deletion_id in due.order_by('scheduled_for').values_list('pk', flat=True):
        anonymize_account.delay(deletion_id)
