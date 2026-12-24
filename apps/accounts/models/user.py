from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models.expressions import Case, Value, When
from django.db.models.fields.generated import GeneratedField
from django.db.models.functions import Concat, Upper
from django.utils.translation import gettext_lazy as _

from apps.accounts.choices import PlatformRoleChoices, PreferredLanguageChoices
from apps.accounts.managers.user import UserManager
from apps.generics.models.abstracts import BaseModel


def _get_user_full_name_expression() -> models.Expression:
    """
    Define the full name expression for the user model.
    This is used to generate the full name of the user based on
    the first name, last name, and username.
    """
    first_name = 'first_name'
    last_name = 'last_name'
    username = 'username'
    return Case(
        When(
            condition=models.Q(
                ~models.Q(**{first_name: ''}),
                ~models.Q(**{last_name: ''}),
                **{f'{first_name}__isnull': False},
                **{f'{last_name}__isnull': False},
            ),
            then=Concat(
                first_name,
                Value(' '),
                last_name,
            ),
        ),
        When(
            condition=models.Q(
                ~models.Q(**{last_name: ''}),
                **{f'{last_name}__isnull': False},
            ),
            then=last_name,
        ),
        When(
            condition=models.Q(
                ~models.Q(**{first_name: ''}),
                **{f'{first_name}__isnull': False},
            ),
            then=first_name,
        ),
        default=models.F(username),
        output_field=models.CharField(),
    )


class User(AbstractUser, BaseModel):
    organizations = models.ManyToManyField(
        to='accounts.Organization',
        related_name='users',
        verbose_name=_('Organizations'),
        help_text=_('Organizations to which the user belongs'),
        through='accounts.Member',
        through_fields=('user', 'organization'),
    )
    full_name = GeneratedField(
        expression=_get_user_full_name_expression(),
        output_field=models.CharField(max_length=300),
        db_persist=True,
        verbose_name=_('Full Name'),
        help_text=_('Full name of the user'),
    )
    email_verified_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Email Verified At'),
        help_text=_('When the user proved access to the email address'),
    )
    email_verification_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Email Verification Sent At'),
        help_text=_('When the last verification link was sent'),
    )
    preferred_language = models.CharField(
        max_length=8,
        choices=PreferredLanguageChoices.choices,
        default=PreferredLanguageChoices.EN,
        verbose_name=_('Preferred Language'),
        help_text=_("Language used to render this user's emails."),
    )
    platform_role = models.CharField(
        max_length=16,
        choices=PlatformRoleChoices.choices,
        default=PlatformRoleChoices.NONE,
        db_index=True,
        verbose_name=_('Platform Role'),
        help_text=_('Access to the platform panel, outside any organization'),
    )
    blocked_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name=_('Blocked At'),
        help_text=_('When a platform admin blocked the user'),
    )
    blocked_by = models.ForeignKey(
        to='self',
        on_delete=models.SET_NULL,
        related_name='+',
        null=True,
        blank=True,
        verbose_name=_('Blocked By'),
        help_text=_('Platform admin who blocked the user'),
    )
    blocked_reason = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_('Blocked Reason'),
        help_text=_('Internal reason, never shown to the user'),
    )
    token_version = models.PositiveIntegerField(
        default=0,
        verbose_name=_('Token Version'),
        help_text=_('Tokens issued for another version are refused'),
    )
    sessions_revoked_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Sessions Revoked At'),
        help_text=_('Access tokens issued before this moment are refused'),
    )
    accepted_terms_version = models.PositiveIntegerField(
        default=0,
        verbose_name=_('Accepted Terms Version'),
        help_text=_('Last accepted version of the Terms of Use; 0 for none'),
    )
    accepted_privacy_version = models.PositiveIntegerField(
        default=0,
        verbose_name=_('Accepted Privacy Version'),
        help_text=_('Last accepted version of the Privacy Policy; 0 for none'),
    )
    deletion_scheduled_for = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Deletion Scheduled For'),
        help_text=_('When the account will be anonymized; empty when not scheduled'),
    )
    anonymized_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Anonymized At'),
        help_text=_('When the personal data of the user was erased'),
    )

    objects = UserManager()

    class Meta(AbstractUser.Meta):
        indexes = [models.Index(Upper('email'), name='user_email_upper_idx')]

    @property
    def is_blocked(self) -> bool:
        return self.blocked_at is not None

    @property
    def is_anonymized(self) -> bool:
        return self.anonymized_at is not None

    @property
    def is_platform_staff(self) -> bool:
        return self.platform_role in PlatformRoleChoices.staff_values

    @property
    def is_platform_admin(self) -> bool:
        return self.platform_role == PlatformRoleChoices.ADMIN

    @property
    def email_verified(self) -> bool:
        return self.email_verified_at is not None

    @property
    def active_organizations(self):
        from apps.accounts.models.organization import Organization

        return Organization.objects.filter(
            members__user=self,
            members__is_active=True,
            is_active=True,
        )
