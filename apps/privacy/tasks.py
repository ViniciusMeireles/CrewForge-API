from celery import shared_task

from apps.privacy.announcements import announce_minor_documents


@shared_task(ignore_result=True)
def announce_minor_versions() -> int:
    return announce_minor_documents()
