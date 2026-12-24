from contextlib import contextmanager
from unittest import mock

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.factories.members import MemberFactory
from apps.accounts.factories.organizations import OrganizationFactory

APPLY_ASYNC = 'apps.generics.tasks.send_email.apply_async'


def queued(apply_async) -> list[tuple[str, list[str], dict]]:
    return [
        (
            call.kwargs['kwargs']['email_class_path'].rsplit('.', 1)[-1],
            call.kwargs['kwargs']['recipient_list'],
            call.kwargs['kwargs']['kwargs'],
        )
        for call in apply_async.call_args_list
    ]


class OrganizationSetupMixin:
    def make_organization(self, **kwargs):
        self.organization = OrganizationFactory(name='Acme Inc', **kwargs)
        self.owner = self.organization.owner
        self.admin = MemberFactory(
            organization=self.organization, role=MemberRoleChoices.ADMIN
        )
        self.manager = MemberFactory(
            organization=self.organization, role=MemberRoleChoices.MANAGER
        )
        self.member = MemberFactory(
            organization=self.organization, role=MemberRoleChoices.MEMBER
        )
        return self.organization

    @contextmanager
    def capture_emails(self):
        with mock.patch(APPLY_ASYNC) as apply_async:
            with self.captureOnCommitCallbacks(execute=True):
                yield apply_async
