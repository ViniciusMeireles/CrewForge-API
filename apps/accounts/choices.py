from typing import TYPE_CHECKING

from django.db import models
from django.utils.functional import classproperty
from django.utils.translation import gettext_lazy as _

if TYPE_CHECKING:
    from apps.accounts.models.member import Member


class MemberRoleChoices(models.TextChoices):
    OWNER = 'owner', _('Owner')
    ADMIN = 'admin', _('Admin')
    MANAGER = 'manager', _('Manager')
    MEMBER = 'member', _('Member')

    @classmethod
    def assignable_by(cls, member: Member | None) -> list[str]:
        """Roles the given member may assign (invite with or set on a member)."""
        if member is None:
            return []
        roles = []
        if member.has_owner_permission:
            roles.append(cls.ADMIN)
        if member.has_admin_permission:
            roles.append(cls.MANAGER)
        if member.has_manager_permission:
            roles.append(cls.MEMBER)
        return roles


class PlatformRoleChoices(models.TextChoices):
    NONE = 'none', _('None')
    SUPPORT = 'support', _('Support')
    ADMIN = 'admin', _('Admin')

    @classproperty
    def staff_values(cls) -> list[str]:
        return [cls.SUPPORT, cls.ADMIN]


class OrganizationStatusChoices(models.TextChoices):
    ACTIVE = 'active', _('Active')
    SUSPENDED = 'suspended', _('Suspended')


class OrganizationImageTypeChoices(models.TextChoices):
    LOGO = 'logo', _('Logo')
    COVER = 'cover', _('Cover')
    FAVICON = 'favicon', _('Favicon')
    OG_IMAGE = 'og_image', _('Open Graph Image')
    LOGO_HORIZONTAL = 'logo_horizontal', _('Logo Horizontal')
    LOGO_VERTICAL = 'logo_vertical', _('Logo Vertical')
    LOGO_DARK = 'logo_dark', _('Logo Dark')
    LOGO_LIGHT = 'logo_light', _('Logo Light')


class StoredFileAccess(models.TextChoices):
    OWNERS_ORGANIZATION = 'owners_organization', _('Owners of Organization')
    ADMINS_ORGANIZATION = 'admins_organization', _('Admins of Organization')
    MANAGERS_ORGANIZATION = 'managers_organization', _('Managers of Organization')
    MEMBERS_ORGANIZATION = 'members_organization', _('Members of Organization')
    OWNER = 'owner', _('Owner')
    PUBLIC = 'public', _('Public')

    @classproperty
    def organization_accesses(cls) -> list[StoredFileAccess]:
        return [
            cls.MEMBERS_ORGANIZATION,
            cls.MANAGERS_ORGANIZATION,
            cls.ADMINS_ORGANIZATION,
            cls.OWNERS_ORGANIZATION,
        ]

    @classproperty
    def permissions_for_public(cls) -> list[StoredFileAccess]:
        return [StoredFileAccess.PUBLIC]

    @classproperty
    def permissions_for_owner(cls) -> list[StoredFileAccess]:
        return [StoredFileAccess.OWNER, *cls.permissions_for_public]

    @classproperty
    def permissions_for_owner_organization_updating(cls) -> list[StoredFileAccess]:
        return [StoredFileAccess.OWNERS_ORGANIZATION, *cls.permissions_for_owner]

    @classproperty
    def permissions_for_admin_organization_updating(cls) -> list[StoredFileAccess]:
        return [
            StoredFileAccess.ADMINS_ORGANIZATION,
            *cls.permissions_for_owner_organization_updating,
        ]

    @classproperty
    def permissions_for_manager_organization_updating(cls) -> list[StoredFileAccess]:
        return [
            StoredFileAccess.MANAGERS_ORGANIZATION,
            *cls.permissions_for_admin_organization_updating,
        ]

    @classproperty
    def permissions_for_member_organization_updating(cls) -> list[StoredFileAccess]:
        return [
            StoredFileAccess.MEMBERS_ORGANIZATION,
            *cls.permissions_for_manager_organization_updating,
        ]

    @classproperty
    def permissions_levels_updating(
        cls,
    ) -> dict[StoredFileAccess, list[StoredFileAccess]]:
        public = cls.permissions_for_public
        owner = cls.permissions_for_owner
        owner_organization = cls.permissions_for_owner_organization_updating
        admin_organization = cls.permissions_for_admin_organization_updating
        manager_organization = cls.permissions_for_manager_organization_updating
        member_organization = cls.permissions_for_member_organization_updating
        return {
            cls.PUBLIC: public,
            cls.OWNER: owner,
            cls.OWNERS_ORGANIZATION: owner_organization,
            cls.ADMINS_ORGANIZATION: admin_organization,
            cls.MANAGERS_ORGANIZATION: manager_organization,
            cls.MEMBERS_ORGANIZATION: member_organization,
        }

    @classproperty
    def permissions_for_member_organization_viewing(cls) -> list[StoredFileAccess]:
        return [StoredFileAccess.MEMBERS_ORGANIZATION, *cls.permissions_for_owner]

    @classproperty
    def permissions_for_manager_organization_viewing(cls) -> list[StoredFileAccess]:
        return [
            StoredFileAccess.MANAGERS_ORGANIZATION,
            *cls.permissions_for_member_organization_viewing,
        ]

    @classproperty
    def permissions_for_admin_organization_viewing(cls) -> list[StoredFileAccess]:
        return [
            StoredFileAccess.ADMINS_ORGANIZATION,
            *cls.permissions_for_manager_organization_viewing,
        ]

    @classproperty
    def permissions_for_owner_organization_viewing(cls) -> list[StoredFileAccess]:
        return [
            StoredFileAccess.OWNERS_ORGANIZATION,
            *cls.permissions_for_admin_organization_viewing,
        ]

    @classproperty
    def permissions_levels_viewing(
        cls,
    ) -> dict[StoredFileAccess, list[StoredFileAccess]]:
        public = cls.permissions_for_public
        owner = cls.permissions_for_owner
        owner_organization = cls.permissions_for_owner_organization_viewing
        admin_organization = cls.permissions_for_admin_organization_viewing
        manager_organization = cls.permissions_for_manager_organization_viewing
        member_organization = cls.permissions_for_member_organization_viewing
        return {
            cls.PUBLIC: public,
            cls.OWNER: owner,
            cls.OWNERS_ORGANIZATION: owner_organization,
            cls.ADMINS_ORGANIZATION: admin_organization,
            cls.MANAGERS_ORGANIZATION: manager_organization,
            cls.MEMBERS_ORGANIZATION: member_organization,
        }

    @classmethod
    def max_org_level(cls, member: Member | None) -> StoredFileAccess | None:
        if not member:
            return None
        if member.has_owner_permission:
            return StoredFileAccess.OWNERS_ORGANIZATION
        elif member.has_admin_permission:
            return StoredFileAccess.ADMINS_ORGANIZATION
        elif member.has_manager_permission:
            return StoredFileAccess.MANAGERS_ORGANIZATION
        elif member.has_member_permission:
            return StoredFileAccess.MEMBERS_ORGANIZATION
        return None


class PreferredLanguageChoices(models.TextChoices):
    EN = 'en', 'English'
    PT_BR = 'pt-br', 'Português (Brasil)'


class InvitationStatusChoices(models.TextChoices):
    PENDING = 'pending', _('Pending')
    ACCEPTED = 'accepted', _('Accepted')
    DECLINED = 'declined', _('Declined')
    EXPIRED = 'expired', _('Expired')
    REVOKED = 'revoked', _('Revoked')


class InvitationErrorMessages(models.TextChoices):
    INVITATION_EXPIRED = 'invitation_expired', _('Invitation is expired')
    INVITATION_NOT_FOUND = 'invitation_not_found', _('Invitation not found or expired')
    INVITATION_ACCEPTED = 'invitation_accepted', _('Invitation already accepted')
    INVITATION_DECLINED = (
        'invitation_declined',
        _('The invitation has already been declined.'),
    )
    USER_ALREADY_MEMBER = 'user_already_member', _('User is already a member')
    ORGANIZATION_INACTIVE = (
        'organization_inactive',
        _('The organization is no longer active.'),
    )
    ORGANIZATION_SUSPENDED = (
        'organization_suspended',
        _("This organization is suspended, so the invitation can't be accepted."),
    )
    ORGANIZATION_READ_ONLY = (
        'organization_read_only',
        _("This organization isn't accepting new members right now."),
    )


class OrganizationErrorMessages(models.TextChoices):
    SLUG_TAKEN = 'slug_taken', _('This slug is already in use.')


class MemberErrorMessages(models.TextChoices):
    NICKNAME_TAKEN = (
        'nickname_taken',
        _('This nickname is already in use in this organization.'),
    )


class InvitationEmailErrorMessages(models.TextChoices):
    COOLDOWN_ACTIVE = (
        'cooldown_active',
        _('An invitation email was recently sent. Please wait before resending.'),
    )
    SENT_SUCCESS = 'sent_success', _('Invitation email sent successfully.')
    INVITATION_NOT_ACCEPTABLE = (
        'invitation_not_acceptable',
        _('The invitation is no longer valid.'),
    )
