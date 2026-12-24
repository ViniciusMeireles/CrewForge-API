from apps.accounts.authentication import JWTCookieAuthentication
from apps.platform.impersonation import (
    refuse_writes_while_impersonating,
    resolve_impersonation,
)
from apps.privacy.account_states import refuse_pending_acceptance


class ImpersonationAuthentication(JWTCookieAuthentication):
    def authenticate(self, request):
        if (result := super().authenticate(request)) is None:
            return None
        staff, token = result
        refuse_pending_acceptance(request, staff)
        if (impersonation := resolve_impersonation(request, staff)) is None:
            return result
        refuse_writes_while_impersonating(request)
        request._request.impersonator = staff
        request._request.impersonation = impersonation
        return impersonation.target, token
