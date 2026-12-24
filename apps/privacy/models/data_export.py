import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.privacy.choices import (
    DataExportFailureChoices,
    DataExportStatusChoices,
    DataSubjectChoices,
)


class DataExport(models.Model):
    uuid = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        verbose_name=_('UUID'),
        help_text=_('Public identifier of the export'),
    )
    kind = models.CharField(
        max_length=16,
        choices=DataSubjectChoices.choices,
        default=DataSubjectChoices.USER,
        verbose_name=_('Kind'),
        help_text=_('Whose data the export holds'),
    )
    requester = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='data_exports',
        verbose_name=_('Requester'),
        help_text=_('User who requested the export'),
    )
    organization = models.ForeignKey(
        to='accounts.Organization',
        on_delete=models.CASCADE,
        related_name='data_exports',
        null=True,
        blank=True,
        verbose_name=_('Organization'),
        help_text=_('Exported organization; empty for the export of a user'),
    )
    status = models.CharField(
        max_length=16,
        choices=DataExportStatusChoices.choices,
        default=DataExportStatusChoices.IN_PROGRESS,
        verbose_name=_('Status'),
        help_text=_('Stage of the export'),
    )
    requested_at = models.DateTimeField(
        default=timezone.now,
        verbose_name=_('Requested At'),
        help_text=_('When the export was requested'),
    )
    finished_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Finished At'),
        help_text=_('When the export became ready or failed'),
    )
    expires_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Expires At'),
        help_text=_('Until when the file can be downloaded'),
    )
    size = models.PositiveBigIntegerField(
        null=True,
        blank=True,
        verbose_name=_('Size'),
        help_text=_('Size of the file, in bytes'),
    )
    file_name = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_('File Name'),
        help_text=_('Name of the object in the storage'),
    )
    failure = models.CharField(
        max_length=16,
        choices=DataExportFailureChoices.choices,
        blank=True,
        verbose_name=_('Failure'),
        help_text=_('Why the export failed'),
    )

    class Meta:
        ordering = ['-requested_at', '-id']
        verbose_name = _('Data Export')
        verbose_name_plural = _('Data Exports')
        indexes = [
            models.Index(
                fields=['requester', '-requested_at'], name='data_export_latest_idx'
            ),
            models.Index(
                fields=['status', 'expires_at'], name='data_export_expiry_idx'
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['requester'],
                condition=Q(kind='user', status='in_progress'),
                name='data_export_single_user',
            ),
            models.UniqueConstraint(
                fields=['organization'],
                condition=Q(kind='organization', status='in_progress'),
                name='data_export_single_org',
            ),
            models.CheckConstraint(
                condition=Q(kind='user', organization__isnull=True)
                | Q(kind='organization', organization__isnull=False),
                name='data_export_organization_kind',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.kind} {self.uuid}'

    @property
    def is_available(self) -> bool:
        return (
            self.status == DataExportStatusChoices.READY
            and self.expires_at is not None
            and self.expires_at > timezone.now()
        )

    @property
    def download_name(self) -> str:
        return f'crewforge-export-{self.requested_at:%Y-%m-%d}.zip'
