from django.utils.translation import gettext_lazy as _
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied

from apps.generics.choices import ErrorCode
from apps.generics.errors import CodedErrorMixin


class AccountBlocked(CodedErrorMixin, AuthenticationFailed):
    default_detail = _('Your account is blocked. Contact support.')
    default_code = 'account_blocked'
    error_code = ErrorCode.ACCOUNT_BLOCKED


class LegalAcceptanceRequired(CodedErrorMixin, PermissionDenied):
    default_detail = _('Accept the updated terms to continue.')
    default_code = 'legal_acceptance_required'
    error_code = ErrorCode.LEGAL_ACCEPTANCE_REQUIRED


class AccountDeletionScheduled(CodedErrorMixin, PermissionDenied):
    default_detail = _('This account is scheduled for deletion.')
    default_code = 'account_deletion_scheduled'
    error_code = ErrorCode.ACCOUNT_DELETION_SCHEDULED


class OrganizationSuspended(CodedErrorMixin, PermissionDenied):
    default_detail = _('This organization is suspended. Contact support.')
    default_code = 'organization_suspended'
    error_code = ErrorCode.ORGANIZATION_SUSPENDED


class BillingRestricted(CodedErrorMixin, PermissionDenied):
    default_detail = _('This organization is read-only. Ask its owner for details.')
    default_code = 'billing_restricted'
    error_code = ErrorCode.BILLING_RESTRICTED


class BillingSuspended(CodedErrorMixin, PermissionDenied):
    default_detail = _(
        'This organization is unavailable right now. Ask its owner for details.'
    )
    default_code = 'billing_suspended'
    error_code = ErrorCode.BILLING_SUSPENDED
