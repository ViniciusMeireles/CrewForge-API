from celery import shared_task

from apps.privacy.announcements import announce_minor_documents

EXPORT_TIME_LIMIT_SECONDS = 60 * 60


@shared_task(ignore_result=True)
def announce_minor_versions() -> int:
    return announce_minor_documents()


@shared_task(ignore_result=True, soft_time_limit=EXPORT_TIME_LIMIT_SECONDS)
def generate_export(export_uuid: str) -> None:
    from apps.privacy.exports.generation import generate

    generate(export_uuid)


@shared_task(ignore_result=True)
def expire_exports() -> None:
    from apps.privacy.exports.generation import expire_ready, fail_stale

    expire_ready()
    fail_stale()


@shared_task(ignore_result=True)
def run_due_deletions() -> None:
    from apps.privacy.deletion_runs import queue_due_deletions

    queue_due_deletions()


@shared_task(ignore_result=True)
def anonymize_account(deletion_id: int) -> None:
    from apps.privacy.deletion_runs import deletions_enabled, run_account_deletion

    if deletions_enabled():
        run_account_deletion(deletion_id)
