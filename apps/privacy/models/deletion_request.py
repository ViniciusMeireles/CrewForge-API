from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.privacy.choices import (
    DataSubjectChoices,
    DeletionRequesterChoices,
    DeletionStatusChoices,
)


class DeletionRequest(models.Model):
    """Schedule, progress and, once completed, receipt of a deletion (ADR-018)."""

    OPEN_STATUSES = (DeletionStatusChoices.SCHEDULED, DeletionStatusChoices.PROCESSING)

    kind = models.CharField(
        max_length=16,
        choices=DataSubjectChoices.choices,
        verbose_name=_('Kind'),
        help_text=_('What is deleted'),
    )
    user = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='deletion_requests',
        null=True,
        blank=True,
        verbose_name=_('User'),
        help_text=_('Account to delete'),
    )
    organization = models.ForeignKey(
        to='accounts.Organization',
        on_delete=models.SET_NULL,
        related_name='deletion_requests',
        null=True,
        blank=True,
        verbose_name=_('Organization'),
        help_text=_('Organization to delete'),
    )
    subject_id = models.PositiveBigIntegerField(
        verbose_name=_('Subject ID'),
        help_text=_('Internal id of what is deleted; it survives the deletion'),
    )
    status = models.CharField(
        max_length=16,
        choices=DeletionStatusChoices.choices,
        default=DeletionStatusChoices.SCHEDULED,
        verbose_name=_('Status'),
        help_text=_('Stage of the deletion'),
    )
    requested_by = models.CharField(
        max_length=16,
        choices=DeletionRequesterChoices.choices,
        verbose_name=_('Requested By'),
        help_text=_('Who asked for the deletion'),
    )
    requester = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='+',
        null=True,
        blank=True,
        verbose_name=_('Requester'),
        help_text=_('User who made the request'),
    )
    reason = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_('Reason'),
        help_text=_('Reason given by the platform staff'),
    )
    requested_at = models.DateTimeField(
        default=timezone.now,
        verbose_name=_('Requested At'),
        help_text=_('When the deletion was requested'),
    )
    scheduled_for = models.DateTimeField(
        verbose_name=_('Scheduled For'),
        help_text=_('End of the grace period'),
    )
    started_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Started At'),
        help_text=_('When the deletion started; it can no longer be canceled'),
    )
    completed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Completed At'),
        help_text=_('When the last data was removed'),
    )
    canceled_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Canceled At'),
        help_text=_('When the deletion was canceled'),
    )
    attempts = models.PositiveIntegerField(
        default=0,
        verbose_name=_('Attempts'),
        help_text=_('Runs that stopped with an error'),
    )
    counts = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_('Counts'),
        help_text=_('Records removed or changed, by type'),
    )
    retained_until = models.DateField(
        null=True,
        blank=True,
        verbose_name=_('Retained Until'),
        help_text=_('End of the legal retention of the invoices'),
    )
    retention_ended_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Retention Ended At'),
        help_text=_('When the retained invoices were deleted'),
    )

    class Meta:
        ordering = ['-requested_at', '-id']
        verbose_name = _('Deletion Request')
        verbose_name_plural = _('Deletion Requests')
        indexes = [
            models.Index(
                fields=['status', 'scheduled_for'], name='deletion_status_due_idx'
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['kind', 'subject_id'],
                condition=Q(status__in=['scheduled', 'processing']),
                name='deletion_single_open',
            ),
            models.CheckConstraint(
                condition=~Q(status='completed') | Q(completed_at__isnull=False),
                name='deletion_completed_has_date',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.kind} {self.subject_id} - {self.status}'
