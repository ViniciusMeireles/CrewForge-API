from django.conf import settings
from django.db import models
from django.db.models.expressions import Case, Value, When
from django.db.models.functions import Concat
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.accounts.access import Action, authorize, has_role
from apps.accounts.choices import MemberRoleChoices
from apps.accounts.managers.member import MemberManager
from apps.generics.models.abstracts import BaseModel


class Member(BaseModel):
    nickname = models.CharField(
        max_length=100,
        verbose_name=_('Nickname'),
        help_text=_('Nickname of the user in the organization'),
        null=True,
        blank=True,
    )
    user = models.ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='members',
        verbose_name=_('User'),
        help_text=_('User that is a member of the team'),
    )
    organization = models.ForeignKey(
        to='accounts.Organization',
        on_delete=models.CASCADE,
        related_name='members',
        verbose_name=_('Organization'),
        help_text=_('Organization to which the user belongs'),
    )
    role = models.CharField(
        max_length=20,
        choices=MemberRoleChoices.choices,
        default=MemberRoleChoices.MEMBER,
        verbose_name=_('Role'),
        help_text=_('User role in the organization'),
    )

    last_login_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Last login at'),
        help_text=_('Last time the member logged into the organization'),
    )
    joined_at = models.DateTimeField(
        default=timezone.now,
        verbose_name=_('Joined at'),
        help_text=_('When the current membership started'),
    )

    objects = MemberManager()

    class Meta:
        ordering = ['-id']
        verbose_name = _('Member')
        verbose_name_plural = _('Members')
        unique_together = [['nickname', 'organization']]
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'organization'],
                name='member_unique_user_organization',
                violation_error_message=_('User is already a member'),
            ),
            models.UniqueConstraint(
                fields=['organization'],
                condition=models.Q(role=MemberRoleChoices.OWNER, is_active=True),
                name='member_single_active_owner',
                violation_error_message=_('The organization already has an owner.'),
            ),
        ]

    def __str__(self):
        return f'{self.user} - {self.organization}'

    @property
    def audit_label(self) -> str:
        """Python counterpart of ``label_expression`` for a loaded member."""
        full_name, nickname = self.user.full_name, self.nickname
        if full_name and nickname:
            return f'{full_name} ({nickname})'
        return full_name or nickname or str(self.get_role_display())

    @property
    def is_owner(self) -> bool:
        return self.role == MemberRoleChoices.OWNER and self.is_active

    @property
    def is_admin(self) -> bool:
        return self.role == MemberRoleChoices.ADMIN and self.is_active

    @property
    def is_manager(self) -> bool:
        return self.role == MemberRoleChoices.MANAGER and self.is_active

    @property
    def is_member(self) -> bool:
        return self.role == MemberRoleChoices.MEMBER and self.is_active

    @property
    def has_owner_permission(self) -> bool:
        return has_role(self, MemberRoleChoices.OWNER)

    @property
    def has_admin_permission(self) -> bool:
        return has_role(self, MemberRoleChoices.ADMIN)

    @property
    def has_manager_permission(self) -> bool:
        return has_role(self, MemberRoleChoices.MANAGER)

    @property
    def has_member_permission(self) -> bool:
        return has_role(self, MemberRoleChoices.MEMBER)

    @property
    def has_members_access(self) -> bool:
        return authorize(self, Action.MEMBER_READ)

    @property
    def has_invitations_access(self) -> bool:
        return authorize(self, Action.INVITATION_MANAGE)

    @property
    def has_teams_access(self) -> bool:
        return authorize(self, Action.TEAM_READ)

    @property
    def has_organization_settings_access(self) -> bool:
        return authorize(self, Action.ORGANIZATION_SETTINGS)

    @property
    def has_audit_access(self) -> bool:
        return authorize(self, Action.AUDIT_READ)

    @property
    def has_billing_access(self) -> bool:
        return authorize(self, Action.BILLING_READ)

    @property
    def has_billing_manage_access(self) -> bool:
        return authorize(self, Action.BILLING_MANAGE)

    @property
    def has_ownership_access(self) -> bool:
        return authorize(self, Action.OWNERSHIP_MANAGE)

    @classmethod
    def label_expression(
        cls, outer_ref: str | None = None
    ) -> models.expressions.Combinable:
        """
        Define the label expression for the member model.
        This is used to generate the label of the member based on
        the nickname, first name, and last name, falling back to the
        translated role label.
        """
        full_name = f'{outer_ref}__user__full_name' if outer_ref else 'user__full_name'
        nickname = f'{outer_ref}__nickname' if outer_ref else 'nickname'
        label_expression = Case(
            When(
                condition=models.Q(
                    ~models.Q(**{full_name: ''}),
                    ~models.Q(**{nickname: ''}),
                    **{f'{full_name}__isnull': False},
                    **{f'{nickname}__isnull': False},
                ),
                then=Concat(
                    full_name,
                    Value(' ('),
                    nickname,
                    Value(')'),
                ),
            ),
            When(
                condition=models.Q(
                    ~models.Q(**{full_name: ''}),
                    **{f'{full_name}__isnull': False},
                ),
                then=full_name,
            ),
            When(
                condition=models.Q(
                    ~models.Q(**{nickname: ''}),
                    **{f'{nickname}__isnull': False},
                ),
                then=nickname,
            ),
            default=cls.role_label_expression(outer_ref=outer_ref),
            output_field=models.CharField(),
        )
        return label_expression

    @classmethod
    def role_label_expression(
        cls, outer_ref: str | None = None
    ) -> models.expressions.Combinable:
        """
        Translated role label. The lazy labels are resolved when the query is
        compiled, so they follow the active language of the request.
        """
        role = f'{outer_ref}__role' if outer_ref else 'role'
        return Case(
            *[
                When(
                    **{role: value},
                    then=Value(label, output_field=models.CharField()),
                )
                for value, label in MemberRoleChoices.choices
            ],
            default=models.F(role),
            output_field=models.CharField(),
        )
