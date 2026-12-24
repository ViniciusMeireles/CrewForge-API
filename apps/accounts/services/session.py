from typing import Any

from rest_framework.request import Request

from apps.accounts.models.member import Member
from apps.accounts.models.organization import Organization
from apps.accounts.models.user import User
from apps.billing.selectors import is_read_only, session_subscription
from apps.privacy.services import open_deletion, pending_documents


def session_data(
    request: Request,
    *,
    user: User,
    organization: Organization | None,
    member: Member | None,
) -> dict[str, Any]:
    """Data of ``SessionSerializer`` for the User the request acts as."""
    impersonation = getattr(request, 'impersonation', None)
    deletion = open_deletion(user) if user.deletion_scheduled_for else None
    organizations = user.active_organizations.for_member_cards(user)
    if deletion is not None:
        organizations = organizations.none()
        organization = member = None
    return {
        'user': user,
        'organizations': organizations,
        'organization': organization,
        'member': member,
        'impersonation': impersonation,
        'read_only': is_read_only(member),
        'subscription': session_subscription(member),
        'pending_documents': [] if impersonation else pending_documents(user),
        'account_deletion': deletion,
    }
