from django.test import TestCase

from apps.accounts.choices import StoredFileAccess
from apps.accounts.factories.files import StoredFileFactory
from apps.accounts.factories.members import MemberFactory
from apps.accounts.factories.organization_image import OrganizationImageFactory
from apps.accounts.models.files import StoredFile
from apps.accounts.storages import stored_file_storage
from apps.audit.services import diff_instance, record_audit_event
from apps.privacy.deletion_runs import run_account_deletion
from apps.privacy.factories import DeletionRequestFactory
from apps.privacy.models import DataExport
from apps.privacy.tests.test_export_views import stored_export


class AnonymizationFilesTestCase(TestCase):
    def setUp(self):
        self.member = MemberFactory()
        self.user = self.member.user
        self.organization = self.member.organization

    def anonymize(self):
        deletion = DeletionRequestFactory(user=self.user, due=True)
        self.assertTrue(run_account_deletion(deletion.pk))
        deletion.refresh_from_db()
        return deletion

    def file(self, **kwargs):
        return StoredFileFactory(
            **{'owner': self.user, 'organization': self.organization, **kwargs}
        )

    def test_files(self):
        gone = {
            'personal': self.file(organization=None, public=True),
            'only the owner': self.file(),
            'inactive': self.file(is_active=False),
        }
        kept = {
            'shared': self.file(org_members=True),
            'of another user': StoredFileFactory(organization=None),
        }
        self.assertEqual(gone['inactive'].viewing_permission, StoredFileAccess.OWNER)
        deletion = self.anonymize()
        for name, stored_file in gone.items():
            with self.subTest(name):
                self.assertFalse(StoredFile.objects.filter(pk=stored_file.pk).exists())
                self.assertFalse(stored_file_storage().exists(stored_file.file.name))
        for name, stored_file in kept.items():
            with self.subTest(name):
                self.assertTrue(StoredFile.objects.filter(pk=stored_file.pk).exists())
                self.assertTrue(stored_file_storage().exists(stored_file.file.name))
        self.assertEqual(deletion.counts['stored_files'], 3)

    def test_names_of_deleted_files_leave_the_audit(self):
        private = self.file(name='passport-zoraide.pdf')
        shared = self.file(name='report.pdf', org_members=True)
        events = [
            record_audit_event(
                'stored_file.uploaded',
                actor_member=self.member,
                organization_id=self.organization.pk,
                target=target,
                changes=diff_instance({}, target),
            )
            for target in (private, shared)
        ]
        self.anonymize()
        for event in events:
            event.refresh_from_db()
        self.assertEqual(events[0].target_label, str(private.uuid))
        self.assertNotIn('passport', str(events[0].changes))
        self.assertIn('content_type', str(events[0].changes))
        self.assertIn('report.pdf', events[1].target_label)

    def test_image_of_an_organization_stays(self):
        image = OrganizationImageFactory()
        StoredFile.objects.filter(pk=image.image_id).update(
            owner=self.user, viewing_permission=StoredFileAccess.OWNER
        )
        self.anonymize()
        self.assertTrue(StoredFile.objects.filter(pk=image.image_id).exists())

    def test_exports(self):
        export = stored_export(self.user)
        self.anonymize()
        self.assertFalse(DataExport.objects.exists())
        self.assertFalse(stored_file_storage().exists(export.file_name))
