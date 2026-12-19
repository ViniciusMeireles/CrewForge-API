import uuid

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import models
from django.db.models.functions import Upper
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.accounts.choices import (
    InvitationErrorMessages,
    InvitationStatusChoices,
    MemberRoleChoices,
)
from apps.accounts.consts import INVITATION_ACCEPT_URL_PATH
from apps.accounts.managers.invitation import InvitationManager
from apps.generics.errors import InvalidState
from apps.generics.models.abstracts import BaseModel
from apps.generics.utils.shortcuts import get_object_or_none


class Invitation(BaseModel):
    email = models.EmailField(
        verbose_name=_('Email'),
        help_text=_('Email of the user to invite'),
        null=False,
        blank=False,
    )
    status = models.CharField(
        max_length=16,
        choices=InvitationStatusChoices.choices,
        default=InvitationStatusChoices.PENDING,
        db_index=True,
        verbose_name=_('Status'),
        help_text=_('Lifecycle state of the invitation'),
    )
    expired_at = models.DateTimeField(
        verbose_name=_('Expired At'),
        help_text=_('Date and time when the invitation will expire'),
        null=True,
        blank=True,
    )
    declined_at = models.DateTimeField(
        verbose_name=_('Declined At'),
        help_text=_('When the invitation was declined'),
        null=True,
        blank=True,
    )
    accepted_at = models.DateTimeField(
        verbose_name=_('Accepted At'),
        help_text=_('When the invitation was accepted'),
        null=True,
        blank=True,
    )
    role = models.CharField(
        max_length=20,
        choices=MemberRoleChoices.choices,
        default=MemberRoleChoices.MEMBER,
        verbose_name=_('Role'),
        help_text=_('User role in the organization'),
    )
    organization = models.ForeignKey(
        to='accounts.Organization',
        on_delete=models.CASCADE,
        related_name='invitations',
        verbose_name=_('Organization'),
        help_text=_('Organization to which the user is invited'),
        null=False,
        blank=False,
    )
    key = models.UUIDField(
        unique=True,
        default=uuid.uuid4,
        verbose_name=_('Key'),
        help_text=_('Key for the invitation'),
    )
    member = models.ForeignKey(
        to='accounts.Member',
        on_delete=models.CASCADE,
        related_name='invitations',
        verbose_name=_('Member'),
        help_text=_('Member associated with the invitation'),
        null=True,
        blank=True,
    )
    user = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        verbose_name=_('User'),
        help_text=_('User associated with the invitation'),
        null=True,
        blank=True,
    )
    last_email_sent_at = models.DateTimeField(
        verbose_name=_('Last Email Sent At'),
        help_text=_('Date and time when the last invitation email was sent'),
        null=True,
        blank=True,
    )

    objects = InvitationManager()

    class Meta:
        ordering = ['-id']
        verbose_name = _('Invitation')
        verbose_name_plural = _('Invitations')
        indexes = [models.Index(Upper('email'), name='invitation_email_upper_idx')]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(status=InvitationStatusChoices.ACCEPTED)
                | models.Q(accepted_at__isnull=False),
                name='invitation_accepted_has_date',
            ),
            models.CheckConstraint(
                condition=~models.Q(status=InvitationStatusChoices.DECLINED)
                | models.Q(declined_at__isnull=False),
                name='invitation_declined_has_date',
            ),
            models.UniqueConstraint(
                Upper('email'),
                'organization',
                condition=models.Q(status=InvitationStatusChoices.PENDING),
                name='invitation_single_pending',
                violation_error_message=_(
                    'An invitation with this email already exists.'
                ),
            ),
        ]

    def __str__(self):
        return self.email

    @property
    def effective_status(self) -> str:
        if (
            self.status == InvitationStatusChoices.PENDING
            and self.expired_at
            and self.expired_at <= timezone.now()
        ):
            return InvitationStatusChoices.EXPIRED
        return self.status

    @property
    def is_accepted(self) -> bool:
        return self.status == InvitationStatusChoices.ACCEPTED

    @property
    def is_declined(self) -> bool:
        return self.status == InvitationStatusChoices.DECLINED

    @property
    def is_expired(self) -> bool:
        return self.effective_status == InvitationStatusChoices.EXPIRED

    def get_user(self):
        """Get the user associated with the invitation email."""
        if self.user_id:
            return self.user
        return get_object_or_none(
            get_user_model(), email__iexact=self.email, is_active=True
        )

    def get_invitation_link(self) -> str:
        """Return the absolute URL for accepting the invitation."""
        return (
            f'{settings.FRONTEND_URL}/{INVITATION_ACCEPT_URL_PATH.format(key=self.key)}'
        )

    def is_acceptable(self) -> tuple[bool, str]:
        """
        Check if the invitation is acceptable or not.
        :return: Tuple of boolean and message.
        """
        if self.is_accepted:
            return False, str(InvitationErrorMessages.INVITATION_ACCEPTED.label)
        if self.is_declined:
            return False, str(InvitationErrorMessages.INVITATION_DECLINED.label)
        if self.is_expired:
            return False, str(InvitationErrorMessages.INVITATION_EXPIRED.label)
        elif not self.organization.is_active:
            return False, str(InvitationErrorMessages.ORGANIZATION_INACTIVE.label)
        elif (user := self.get_user()) and self.organization.members.filter(
            user=user,
            is_active=True,
        ).exists():
            return False, str(InvitationErrorMessages.USER_ALREADY_MEMBER.label)
        return True, ''

    def ensure_organization_not_suspended(self) -> None:
        """Refuse accepting while the Organization is suspended (BR-11)."""
        if self.organization.is_suspended:
            raise InvalidState(InvitationErrorMessages.ORGANIZATION_SUSPENDED.label)

    def ensure_organization_accepts_members(self) -> None:
        """Refuse new Members while suspended or read-only (BR-11, BR-26)."""
        from apps.billing.enforcement import RESTRICTED, SUSPENDED, organization_status

        self.ensure_organization_not_suspended()
        if organization_status(self.organization) in (RESTRICTED, SUSPENDED):
            raise InvalidState(InvitationErrorMessages.ORGANIZATION_READ_ONLY.label)

    def accept(self, member, check: bool = True):
        """
        Accept the invitation.
        :param member: Member created with this invite.
        :param check: Whether to check if the invitation is acceptable or not.
        :return: Member object if the invitation is accepted, None otherwise.
        """
        if check:
            is_acceptable, message = self.is_acceptable()
            if not is_acceptable:
                raise ValueError(message)

        self.member = member
        self.user_id = member.user_id
        self.status = InvitationStatusChoices.ACCEPTED
        self.accepted_at = timezone.now()
        self.save(
            update_fields=[
                'member',
                'user_id',
                'status',
                'accepted_at',
                'updated_at',
            ],
        )

    def is_declinable(self) -> tuple[bool, str]:
        return self.is_acceptable()

    def decline(self, *, user, check: bool = True):
        if check:
            is_declinable, message = self.is_declinable()
            if not is_declinable:
                raise ValueError(message)

        self.user = user
        self.status = InvitationStatusChoices.DECLINED
        self.declined_at = timezone.now()
        self.save(
            update_fields=[
                'user',
                'status',
                'declined_at',
                'updated_at',
            ]
        )

    def inactivate(self):
        if self.status == InvitationStatusChoices.PENDING:
            self.status = InvitationStatusChoices.REVOKED
        super().inactivate()

    def clean(self):
        """
        Clean the invitation before saving it.
        :return: None
        """
        if self.expired_at and self.expired_at <= timezone.now():
            raise ValueError(_('Expired date must be greater than now'))

    def send_email(self) -> None:
        from apps.accounts.tasks import send_invitation_email
        from apps.accounts.utils.language import resolve_invitation_language

        send_invitation_email(
            self.id,
            [self.email],
            language=resolve_invitation_language(self.email),
        )

    def save(self, *args, **kwargs):
        if not self.key:
            self.key = uuid.uuid4()
            if (
                update_fields := kwargs.pop('update_fields', None)
            ) and 'key' not in update_fields:
                update_fields.append('key')
                kwargs['update_fields'] = update_fields
        return super().save(*args, **kwargs)
