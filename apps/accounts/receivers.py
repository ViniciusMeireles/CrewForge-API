from django.db.models.signals import post_delete
from django.dispatch import receiver

from apps.accounts.models.files import StoredFile
from apps.accounts.services.stored_files import remove_object_on_commit


@receiver(post_delete, sender=StoredFile, dispatch_uid='stored_file_remove_object')
def remove_stored_file_object(sender, instance: StoredFile, **kwargs) -> None:
    remove_object_on_commit(instance.file.name, uuid=instance.uuid)
