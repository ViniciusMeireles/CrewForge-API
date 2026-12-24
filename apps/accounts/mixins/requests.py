import logging

from django.contrib.auth import get_user_model
from django.utils.functional import cached_property
from rest_framework.permissions import SAFE_METHODS

from apps.accounts.exceptions import (
    BillingRestricted,
    BillingSuspended,
    OrganizationSuspended,
)
from apps.accounts.models.member import Member
from apps.accounts.models.organization import Organization
from apps.accounts.utils.requests import (
    clear_billing_suspended_context,
    clear_suspended_organization_context,
    get_member,
    get_organization,
    get_organization_id,
)
from apps.accounts.utils.security_log import log_security_event
from apps.billing.enforcement import RESTRICTED, SUSPENDED, organization_status
from apps.generics.mixins.mixins import RequestUserMixin

logger = logging.getLogger(__name__)

User = get_user_model()


class OrganizationScopedRequestMixin(RequestUserMixin):
    """
    Mixin for views to add user, member, and organization properties.

    Requests made while the session's Organization is suspended are refused with
    ``ORGANIZATION_SUSPENDED`` (and the context is dropped) before the permission
    checks, except for the user-level actions listed in
    ``organization_context_exempt_actions``.

    The billing state is checked next (ADR-017): writes are refused with
    ``BILLING_RESTRICTED`` while the Organization is read-only, and every request
    with ``BILLING_SUSPENDED`` while it is suspended. Views that set
    ``billing_state_exempt`` stay available, for the Owner only while suspended.
    """

    organization_context_exempt_actions: tuple[str, ...] = ()
    billing_state_exempt = False

    def get_organization_context_exempt_actions(self) -> set[str]:
        """The exempt actions plus their options routes (``filter-options`` …)."""
        exempt = set(self.organization_context_exempt_actions)
        if options_map := getattr(self, 'get_options_actions_map', None):
            exempt |= {
                options_action
                for action, options_action in options_map().items()
                if action in exempt
            }
        return exempt

    def check_permissions(self, request):
        exempt = self.get_organization_context_exempt_actions()
        if getattr(self, 'action', None) not in exempt:
            self.refuse_suspended_organization_context(request)
            self.refuse_billing_state(request)
        super().check_permissions(request)

    def refuse_suspended_organization_context(self, request) -> None:
        if organization_id := clear_suspended_organization_context(request):
            log_security_event(
                'organization.suspended_context_refused',
                request,
                organization_id=organization_id,
            )
            raise OrganizationSuspended()

    def refuse_billing_state(self, request) -> None:
        if (member := get_member(request)) is None:
            return
        status = organization_status(member.organization)
        if status == SUSPENDED:
            dropped = clear_billing_suspended_context(request)
            if dropped is None and self.billing_state_exempt:
                return
            self._log_billing_refusal(member, status)
            raise BillingSuspended()
        if (
            status == RESTRICTED
            and request.method not in SAFE_METHODS
            and not self.billing_state_exempt
        ):
            self._log_billing_refusal(member, status)
            raise BillingRestricted()

    def _log_billing_refusal(self, member: Member, status: str) -> None:
        logger.info(
            'billing.write_refused',
            extra={'organization_id': member.organization_id, 'status': status},
        )

    @cached_property
    def auth_member(self) -> Member | None:
        """Get the member from the context."""
        return get_member(self.request)

    @cached_property
    def auth_organization(self) -> Organization | None:
        """Get the organization from the context."""
        return get_organization(self.request)

    @cached_property
    def auth_organization_id(self) -> int | None:
        """Get the organization ID from the context."""
        return get_organization_id(self.request)
