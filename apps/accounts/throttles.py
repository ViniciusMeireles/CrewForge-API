import logging
from collections.abc import Sequence
from typing import Any

from rest_framework.settings import api_settings
from rest_framework.throttling import BaseThrottle, ScopedRateThrottle

from apps.accounts.utils.security_log import log_security_event


class AuthThrottleMixin:
    throttle_scope = 'auth'
    throttle_classes: Sequence[type[BaseThrottle]] = [
        *api_settings.DEFAULT_THROTTLE_CLASSES,
        ScopedRateThrottle,
    ]

    def throttled(self, request, wait):
        log_security_event(
            'auth.throttled', request, level=logging.WARNING, scope=self.throttle_scope
        )
        super().throttled(request, wait)


class SelectiveAuthThrottleMixin(AuthThrottleMixin):
    """The ``auth`` throttle only where ``is_auth_throttled`` says so."""

    request: Any

    def is_auth_throttled(self) -> bool:
        return self.request.method == 'POST'

    def get_throttles(self):
        if self.is_auth_throttled():
            return super().get_throttles()
        return [throttle() for throttle in api_settings.DEFAULT_THROTTLE_CLASSES]


class AuthRefreshThrottleMixin(AuthThrottleMixin):
    throttle_scope = 'auth_refresh'
