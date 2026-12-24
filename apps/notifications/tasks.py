from celery import shared_task

from apps.notifications.services import purge_expired


@shared_task(ignore_result=True)
def purge_notifications() -> int:
    return purge_expired()
