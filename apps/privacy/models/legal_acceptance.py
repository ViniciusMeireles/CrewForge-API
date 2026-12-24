from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.accounts.choices import PreferredLanguageChoices
from apps.privacy.choices import LegalDocumentChoices


class LegalAcceptanceQuerySet(models.QuerySet):
    def anonymize_user(self, user) -> int:
        """The only change of an acceptance: the proof stays without the address."""
        return self.filter(user=user, ip__isnull=False).update(ip=None)


class LegalAcceptance(models.Model):
    user = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='legal_acceptances',
        verbose_name=_('User'),
        help_text=_('User who accepted the document'),
    )
    document = models.CharField(
        max_length=16,
        choices=LegalDocumentChoices.choices,
        verbose_name=_('Document'),
        help_text=_('Accepted legal document'),
    )
    version = models.PositiveIntegerField(
        verbose_name=_('Version'), help_text=_('Accepted version')
    )
    accepted_at = models.DateTimeField(
        default=timezone.now,
        editable=False,
        verbose_name=_('Accepted At'),
        help_text=_('When the user accepted the version'),
    )
    language = models.CharField(
        max_length=8,
        choices=PreferredLanguageChoices.choices,
        verbose_name=_('Language'),
        help_text=_('Language in which the document was shown'),
    )
    ip = models.GenericIPAddressField(
        null=True,
        blank=True,
        verbose_name=_('IP Address'),
        help_text=_('Client address of the request'),
    )

    objects = LegalAcceptanceQuerySet.as_manager()

    class Meta:
        ordering = ['-accepted_at', '-id']
        verbose_name = _('Legal Acceptance')
        verbose_name_plural = _('Legal Acceptances')
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'document', 'version'],
                name='unique_legal_acceptance',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.document} {self.version} - {self.user_id}'

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise RuntimeError('Legal acceptances are immutable.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError('Legal acceptances are immutable.')
