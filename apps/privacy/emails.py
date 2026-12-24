from typing import Any

from django.utils.translation import gettext_lazy as _

from apps.accounts.emails import frontend_link
from apps.generics.mails.bases import CTAEmail, EmailBase
from apps.generics.utils.formats import format_date


class PrivacyNoticeEmail(EmailBase):
    """Mandatory notice about the data or the account of the recipient."""

    template_name = 'accounts/emails/base.html'
    cta_path: str = ''
    cta_text: Any = ''
    subject_template: Any = ''
    content_template: Any = ''

    def __init__(self, *, date: str = '', **kwargs):
        super().__init__(**kwargs)
        self.date = date

    def _format(self, text) -> str:
        return str(text).format(
            date=format_date(self.date), system=self.get_system_title()
        )

    def get_subject(self) -> str:
        return self._format(self.subject_template)

    def get_title(self) -> str:
        return self._format(self.subject_template)

    def get_content(self) -> str:
        return self._format(self.content_template)

    def get_cta(self) -> CTAEmail | None:
        if not self.cta_path:
            return None
        return CTAEmail(
            url=frontend_link(self.cta_path), text=self._format(self.cta_text)
        )

    @classmethod
    def get_preview_kwargs(cls, view=None) -> dict:
        return {**super().get_preview_kwargs(view), 'date': '2026-01-31'}


class DataExportReadyEmail(PrivacyNoticeEmail):
    subject_template = _('Your data export is ready')
    content_template = _(
        'The file is available until {date}. Sign in to download it. If you '
        "didn't request it, change your password."
    )
    cta_path = '/profile/privacy'
    cta_text = _('Open export')


class DataExportFailedEmail(PrivacyNoticeEmail):
    subject_template = _("We couldn't prepare your data export")
    content_template = _(
        'Something went wrong while preparing the file. Request the export again.'
    )
    cta_path = '/profile/privacy'
    cta_text = _('Try again')


class AccountDeletionScheduledEmail(PrivacyNoticeEmail):
    subject_template = _('Your account will be deleted on {date}')
    content_template = _(
        'Your account and personal data will be permanently erased on {date}. To '
        "keep your account, sign in before then. If you didn't request this, sign "
        'in, keep your account and change your password.'
    )
    cta_path = '/account/deletion'
    cta_text = _('Keep my account')


class AccountKeptEmail(PrivacyNoticeEmail):
    subject_template = _('Your account will not be deleted')
    content_template = _('The deletion was canceled and your account works as before.')
    cta_path = '/dashboard'
    cta_text = _('Open {system}')


class AccountDeletedEmail(PrivacyNoticeEmail):
    subject_template = _('Your account was deleted')
    content_template = _(
        'Your account and personal data were permanently erased. This is the last '
        'email we send you.'
    )
