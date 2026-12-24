from django.test import RequestFactory, TestCase

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.factories.members import MemberFactory
from apps.accounts.factories.users import UserFactory
from apps.notifications.models import Notification
from apps.notifications.tests.helpers import OrganizationSetupMixin
from apps.platform import services as platform


class PlatformTriggerTestCase(OrganizationSetupMixin, TestCase):
    def setUp(self):
        self.make_organization()
        self.request = RequestFactory().post('/')
        self.request.user = UserFactory(platform_role='admin')
        self.request.session = {}

    def types_for(self, user) -> list[str]:
        return list(
            Notification.objects.filter(user=user).values_list('type', flat=True)
        )

    def test_suspend_and_reactivate_notify_the_owner(self):
        with self.capture_emails():
            platform.suspend_organization(self.request, self.organization, 'x')
            platform.reactivate_organization(self.request, self.organization)
        self.assertEqual(
            sorted(self.types_for(self.owner.user)),
            ['organization.reactivated', 'organization.suspended'],
        )
        rows = Notification.objects.filter(user=self.owner.user)
        self.assertTrue(all(row.organization_id is None for row in rows))
        self.assertEqual(rows.first().params, {'organization': 'Acme Inc'})
        self.assertEqual(self.types_for(self.admin.user), [])

    def test_transfer_notifies_new_and_previous_owner(self):
        new_owner = MemberFactory(
            organization=self.organization, role=MemberRoleChoices.ADMIN
        )
        with self.capture_emails():
            platform.transfer_ownership(
                self.request, self.organization, new_owner, 'Owner left'
            )
        self.assertEqual(
            self.types_for(new_owner.user), ['organization.ownership_received']
        )
        self.assertEqual(
            self.types_for(self.owner.user), ['organization.ownership_transferred']
        )
