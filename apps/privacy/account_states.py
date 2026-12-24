from apps.accounts.exceptions import LegalAcceptanceRequired
from apps.privacy.services import pending_documents

ALLOWED_WHILE_PENDING = frozenset(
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
        'privacy:legal-acceptances',
        'platform:impersonation-exit',
    }
)


def refuse_pending_acceptance(request, user) -> None:
    """Refuse a User with a pending acceptance on every route not listed above."""
    if not pending_documents(user):
        return
    match = getattr(request, 'resolver_match', None)
    if match is None or match.view_name not in ALLOWED_WHILE_PENDING:
        raise LegalAcceptanceRequired()
