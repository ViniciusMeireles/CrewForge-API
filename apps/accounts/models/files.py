import base64
import mimetypes
import os
from urllib.parse import urljoin

import uuid6
from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from rest_framework.reverse import reverse

from apps.accounts.choices import StoredFileAccess
from apps.accounts.managers.files import StoredFileManager
from apps.accounts.services.stored_files import (
    AREA_PREFIXES,
    area_for,
    move_to_area,
    remove_object_on_commit,
)
from apps.accounts.storages import is_public_name, stored_file_storage
from apps.accounts.utils.files import content_type_for, is_inline_content_type
from apps.generics.models.abstracts import BaseModel


def upload_to_storage_files(instance, filename):
    current_date = timezone.now()
    guessed_type, _ = mimetypes.guess_type(filename)
    content_type = guessed_type or instance.content_type or 'application/octet-stream'
    new_filename = str(instance.uuid)
    if '.' in filename:
        new_filename += os.path.splitext(filename)[1]
    return (
        f'{area_for(getattr(instance, "viewing_permission", None))}'
        f'stored/files/{content_type}/'
        f'{current_date.strftime("%Y")}/'
        f'{current_date.strftime("%m")}/'
        f'{current_date.strftime("%d")}/'
        f'{new_filename}'
    )


class StoredFile(BaseModel):
    uuid = models.UUIDField(
        default=uuid6.uuid7,
        unique=True,
        db_index=True,
        editable=False,
        verbose_name=_('UUID'),
        help_text=_('Unique identifier for the file'),
    )
    file = models.FileField(
        upload_to=upload_to_storage_files,
        storage=stored_file_storage,
        max_length=255,
        verbose_name=_('File'),
        help_text=_('File to be stored'),
    )
    name = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        verbose_name=_('Name'),
        help_text=_('Name of the file'),
    )
    original_name = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_('Original Name'),
        help_text=_('Original name of the file'),
    )
    content_type = models.CharField(
        max_length=100,
        verbose_name=_('Content Type'),
        help_text=_('Content type of the file'),
        blank=True,
    )
    size = models.PositiveBigIntegerField(
        default=0,
        verbose_name=_('Size'),
        help_text=_('Size of the file'),
    )
    viewing_permission = models.CharField(
        max_length=30,
        choices=StoredFileAccess.choices,
        default=StoredFileAccess.OWNER,
        verbose_name=_('Viewing Permission'),
        help_text=_('Access level for viewing the file'),
    )
    updating_permission = models.CharField(
        max_length=30,
        choices=StoredFileAccess.choices,
        default=StoredFileAccess.OWNER,
        verbose_name=_('Updating Permission'),
        help_text=_('Access level for updating the file'),
    )
    owner = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='stored_files',
        verbose_name=_('Owner'),
        help_text=_('Owner of the file'),
        null=True,
        blank=True,
    )
    organization = models.ForeignKey(
        to='accounts.Organization',
        on_delete=models.CASCADE,
        related_name='stored_files',
        null=True,
        blank=True,
        verbose_name=_('Organization'),
        help_text=_('Organization to which the file belongs'),
    )

    objects = StoredFileManager()

    class Meta:
        ordering = ['-id']
        verbose_name = _('Stored File')
        verbose_name_plural = _('Stored Files')

    def __str__(self):
        return f'{self.uuid} - {self.name or self.original_name}'

    @property
    def download_name(self) -> str:
        """Return the name to download the file."""
        name = (self.name or self.original_name or str(self.uuid)).strip()
        if '.' not in name:
            extension = mimetypes.guess_extension(
                type=self.content_type or 'application/octet-stream'
            )
            if extension and (extension != '.bin' and '.bin' not in self.original_name):
                name += extension
        return name

    @property
    def file_path(self) -> str:
        """Return the path to download the file."""
        return str(reverse(viewname='accounts:stored_files-file', args=[self.uuid]))

    def to_base64(self) -> str | None:
        """Return the file as a base64 string."""
        try:
            with self.file.open('rb') as f:
                encoded = base64.b64encode(f.read()).decode('utf-8')
            return f'data:{self.content_type};base64,{encoded}'
        except Exception:
            return None

    @property
    def public_url(self) -> str | None:
        """Return the public object URL of a public inline file on object storage."""
        storage = stored_file_storage()
        if (
            storage.is_object_storage
            and is_public_name(self.file.name)
            and is_inline_content_type(self.content_type)
        ):
            return storage.public_url(self.file.name)
        return None

    @property
    def file_url(self) -> str | None:
        """Return the absolute URL to download the file."""
        if public_url := self.public_url:
            return public_url
        if not settings.SELF_URL:
            return None
        base = settings.SELF_URL.rstrip('/') + '/'
        return urljoin(base, self.file_path.lstrip('/'))

    @classmethod
    def label_expression(
        cls, outer_ref: str | None = None
    ) -> models.expressions.Combinable:
        """
        Define the label expression for the stored file model.
        This is used to generate the label of the stored file
        """
        name = f'{outer_ref}__name' if outer_ref else 'name'
        original_name = f'{outer_ref}__original_name' if outer_ref else 'original_name'
        label_expression = models.Case(
            models.When(
                condition=models.Q(
                    ~models.Q(**{name: ''}),
                    **{f'{name}__isnull': False},
                ),
                then=models.F(name),
            ),
            default=models.F(original_name),
        )
        return label_expression

    @classmethod
    def from_db(cls, db, field_names, values):
        instance = super().from_db(db, field_names, values)
        loaded = dict(zip(field_names, values, strict=True))
        if 'file' in loaded:
            instance._loaded_file = loaded['file']
        return instance

    def _file_replaced(self) -> bool:
        loaded_file = getattr(self, '_loaded_file', None)
        return loaded_file is not None and self.file.name != loaded_file

    def _area_changed(self) -> bool:
        name = self.file.name or ''
        area = area_for(self.viewing_permission)
        return name.startswith(AREA_PREFIXES) and not name.startswith(area)

    def inactivate(self):
        super().inactivate()
        remove_object_on_commit(self.file.name, uuid=self.uuid)

    def save(self, *args, **kwargs):
        replaced_name = None
        if self.file and self._file_replaced():
            replaced_name = self._loaded_file
        elif self.file and self.pk and self._area_changed():
            move_to_area(self, area_for(self.viewing_permission))
        if self.file:
            if not self.original_name:
                self.original_name = self.file.name.split('/')[-1]

            if not self.content_type or self._file_replaced():
                self.content_type = content_type_for(self.file)

            try:
                size = self.file.size
            except ValueError:
                size = 0
            if size and (not self.size or self.size != size):
                self.size = size

        super().save(*args, **kwargs)
        if replaced_name:
            remove_object_on_commit(replaced_name, uuid=self.uuid)
        if self.file:
            self._loaded_file = self.file.name
        self._loaded_file = self.file.name
