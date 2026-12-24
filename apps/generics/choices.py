from django.db import models
from django.utils.translation import gettext_lazy as _


class ErrorCode(models.TextChoices):
    AUTHENTICATION_ERROR = 'AUTHENTICATION_ERROR', _('Authentication error')
    PERMISSION_DENIED = 'PERMISSION_DENIED', _('Permission denied')
    NOT_FOUND = 'NOT_FOUND', _('Not found')
    METHOD_NOT_ALLOWED = 'METHOD_NOT_ALLOWED', _('Method not allowed')
    PARSE_ERROR = 'PARSE_ERROR', _('Malformed request')
    UNSUPPORTED_MEDIA_TYPE = 'UNSUPPORTED_MEDIA_TYPE', _('Unsupported media type')
    NOT_ACCEPTABLE = 'NOT_ACCEPTABLE', _('Not acceptable')
    THROTTLED = 'THROTTLED', _('Throttled')
    VALIDATION_ERROR = 'VALIDATION_ERROR', _('Validation error')
    ACCOUNT_BLOCKED = 'ACCOUNT_BLOCKED', _('Account blocked')
    LEGAL_ACCEPTANCE_REQUIRED = (
        'LEGAL_ACCEPTANCE_REQUIRED',
        _('Legal acceptance required'),
    )
    ACCOUNT_DELETION_SCHEDULED = (
        'ACCOUNT_DELETION_SCHEDULED',
        _('Account deletion scheduled'),
    )
    ORGANIZATION_SUSPENDED = 'ORGANIZATION_SUSPENDED', _('Organization suspended')
    BILLING_RESTRICTED = 'BILLING_RESTRICTED', _('Organization is read-only')
    BILLING_SUSPENDED = 'BILLING_SUSPENDED', _('Organization unavailable')
    INVALID_STATE = 'INVALID_STATE', _('Invalid state')
    READ_ONLY_IMPERSONATION = 'READ_ONLY_IMPERSONATION', _('Read-only impersonation')
    IMPERSONATION_ENDED = 'IMPERSONATION_ENDED', _('Impersonation ended')
    PLAN_LIMIT_REACHED = 'PLAN_LIMIT_REACHED', _('Plan limit reached')
    PLAN_FEATURE_UNAVAILABLE = 'PLAN_FEATURE_UNAVAILABLE', _('Plan feature unavailable')
    BILLING_PROFILE_REQUIRED = 'BILLING_PROFILE_REQUIRED', _('Billing profile required')
    GATEWAY_UNAVAILABLE = 'GATEWAY_UNAVAILABLE', _('Payment service unavailable')
    INTERNAL_ERROR = 'INTERNAL_ERROR', _('Internal error')
