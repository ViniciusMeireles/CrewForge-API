from rest_framework.permissions import SAFE_METHODS

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.exceptions import (
    AccountDeletionScheduled,
    LegalAcceptanceRequired,
)
from apps.accounts.models.member import Member
from apps.privacy.services import pending_documents

ALLOWED_WHILE_DELETION_SCHEDULED = frozenset(
    {
        'accounts:session',
        'accounts:session-config',
        'accounts:token_obtain_pair',
        'accounts:token_refresh',
        'accounts:token_verify',
        'accounts:logout',
        'accounts:password_reset',
        'accounts:password_reset_confirm',
        'accounts:email_verify',
        'accounts:email_verify_resend',
        'accounts:signup-list',
        'accounts:invitations-by-key',
        'accounts:members-create-with-invite',
        'privacy:user-export',
        'privacy:export-file',
        'privacy:account-deletion',
        'privacy:account-deletion-cancel',
        'platform:impersonation-exit',
    }
)

ALLOWED_WHILE_PENDING = ALLOWED_WHILE_DELETION_SCHEDULED | {
    'privacy:legal-acceptances',
}

OWNER_ROUTES_WHILE_PENDING = frozenset(
    {
        'accounts:organizations-login',
        'accounts:organizations-transfer-ownership',
    }
)
OWNER_READS_WHILE_PENDING = frozenset({'accounts:members-list'})


def _is_owner(user, organization_id) -> bool:
    if organization_id is None or not str(organization_id).isdigit():
        return False
    return Member.objects.filter(
        user=user,
        organization_id=organization_id,
        organization__is_active=True,
        role=MemberRoleChoices.OWNER,
        is_active=True,
    ).exists()


def _is_allowed_to_owner(request, user, match) -> bool:
    """What an Owner needs to leave their Organizations (BR-6)."""
    if match is None:
        return False
    if match.view_name in OWNER_ROUTES_WHILE_PENDING:
        return _is_owner(user, match.kwargs.get('pk'))
    if match.view_name in OWNER_READS_WHILE_PENDING and request.method in SAFE_METHODS:
        return _is_owner(user, request.session.get('organization_id'))
    return False


def refuse_account_state(request, user) -> None:
    """
    Refuse a User scheduled for deletion, or with a pending acceptance, on every
    route not listed above.
    """
    match = getattr(request, 'resolver_match', None)
    name = match.view_name if match is not None else None
    if user.deletion_scheduled_for is not None:
        if name in ALLOWED_WHILE_DELETION_SCHEDULED:
            return
        raise AccountDeletionScheduled()
    if not pending_documents(user) or name in ALLOWED_WHILE_PENDING:
        return
    if not _is_allowed_to_owner(request, user, match):
        raise LegalAcceptanceRequired()
