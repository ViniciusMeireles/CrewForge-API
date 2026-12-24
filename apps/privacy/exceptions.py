from django.utils.translation import gettext_lazy as _

from apps.generics.errors import InvalidState

DOCUMENT_OUTDATED = 'document_outdated'


class DocumentOutdated(InvalidState):
    default_detail = _(
        'The documents were just updated. Read the new version and accept again.'
    )
    error_details = {'reason': DOCUMENT_OUTDATED}


class DeletionStarted(InvalidState):
    default_detail = _('This deletion can no longer be canceled.')
    error_details = {'reason': 'deletion_started'}
