from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.privacy.choices import LegalDocumentChoices


class LegalAnnouncement(models.Model):
    document = models.CharField(
        max_length=16,
        choices=LegalDocumentChoices.choices,
        verbose_name=_('Document'),
        help_text=_('Announced legal document'),
    )
    version = models.PositiveIntegerField(
        verbose_name=_('Version'), help_text=_('Announced version')
    )
    completed_at = models.DateTimeField(
        default=timezone.now,
        verbose_name=_('Completed At'),
        help_text=_('When every user had been notified'),
    )

    class Meta:
        ordering = ['-completed_at', '-id']
        verbose_name = _('Legal Announcement')
        verbose_name_plural = _('Legal Announcements')
        constraints = [
            models.UniqueConstraint(
                fields=['document', 'version'], name='unique_legal_announcement'
            ),
        ]

    def __str__(self) -> str:
        return f'{self.document} {self.version}'
