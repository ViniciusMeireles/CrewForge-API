import io
import json
import zipfile

from django.core.files.base import ContentFile
from django.test import TestCase, override_settings

from apps.accounts.factories.files import StoredFileFactory
from apps.accounts.factories.invitations import InvitationFactory
from apps.accounts.factories.members import MemberFactory
from apps.accounts.factories.users import UserFactory
from apps.audit.services import record_audit_event
from apps.notifications.factories import (
    NotificationFactory,
    NotificationPreferenceFactory,
)
from apps.privacy.exports.archive import (
    ExportTooLargeError,
    safe_name,
    unique_name,
    write_user_archive,
)
from apps.privacy.factories import LegalAcceptanceFactory
from apps.teams.factories.team_members import TeamMemberFactory

FILES = {
    'profile.json',
    'memberships.json',
    'teams.json',
    'invitations.json',
    'activity.json',
    'notifications.json',
    'notification_preferences.json',
    'acceptances.json',
    'files.json',
}


class ExportContentTestCase(TestCase):
    def setUp(self):
        self.user = UserFactory(first_name='Ana', last_name='Lima')
        self.member = MemberFactory(user=self.user, nickname='ana-nick')
        self.other = MemberFactory(organization=self.member.organization)

    def archive(self, user=None) -> zipfile.ZipFile:
        output = io.BytesIO()
        write_user_archive(user or self.user, output)
        return zipfile.ZipFile(output)

    def content(self, name):
        return json.loads(self.archive().read(name))

    def test_files_of_the_archive(self):
        self.assertEqual(set(self.archive().namelist()), FILES)

    def test_profile(self):
        profile = self.content('profile.json')
        self.assertEqual(profile['email'], self.user.email)
        self.assertEqual(profile['first_name'], 'Ana')

    def test_memberships_include_ended_ones(self):
        MemberFactory(user=self.user, is_active=False)
        entries = self.content('memberships.json')
        self.assertEqual([entry['is_active'] for entry in entries], [True, False])
        self.assertEqual(entries[0]['nickname'], 'ana-nick')

    def test_teams(self):
        team_member = TeamMemberFactory(
            member=self.member, organization=self.member.organization
        )
        TeamMemberFactory(member=self.other, organization=self.member.organization)
        entries = self.content('teams.json')
        self.assertEqual([entry['team'] for entry in entries], [team_member.team.name])

    def test_invitations(self):
        InvitationFactory(email=self.user.email.upper())
        InvitationFactory()
        self.assertEqual(len(self.content('invitations.json')), 1)
        self.user.email_verified_at = None
        self.user.save()
        self.assertEqual(self.content('invitations.json'), [])

    def test_activity_hides_the_staff(self):
        staff = UserFactory(platform_role='admin', first_name='Zuleika')
        record_audit_event(
            'user.blocked',
            subject_user_id=self.user.pk,
            target=self.user,
            metadata={'reason': 'Internal remark'},
            actor_type='platform',
            actor_user=staff,
        )
        record_audit_event('user.profile.updated', actor_user=self.user)
        entries = self.content('activity.json')
        self.assertEqual(
            [entry['performed_by'] for entry in entries], ['Platform support', None]
        )
        text = json.dumps(entries)
        self.assertNotIn('Zuleika', text)
        self.assertNotIn('Internal remark', text)

    def test_notifications_in_the_language_of_the_user(self):
        NotificationFactory(user=self.user, type='organization.ownership_received')
        NotificationFactory()
        english = self.content('notifications.json')
        self.assertEqual(english[0]['title'], 'You are now the owner of Acme')
        self.user.preferred_language = 'pt-br'
        self.user.save()
        translated = self.content('notifications.json')
        self.assertEqual(len(translated), 1)
        self.assertNotEqual(translated[0]['title'], english[0]['title'])

    def test_notification_preferences(self):
        NotificationPreferenceFactory(user=self.user)
        entries = self.content('notification_preferences.json')
        chosen = {entry['type']: entry['email'] for entry in entries}
        self.assertIs(chosen['billing.payment_confirmed'], False)

    def test_acceptances(self):
        LegalAcceptanceFactory(user=self.user)
        LegalAcceptanceFactory()
        self.assertEqual(len(self.content('acceptances.json')), 1)

    def test_files(self):
        for name in ('report.txt', 'report.txt', '../../etc/passwd'):
            StoredFileFactory(
                owner=self.user, name=name, file=ContentFile(b'mine', 'a.txt')
            )
        StoredFileFactory(owner=self.other.user)
        archive = self.archive()
        manifest = json.loads(archive.read('files.json'))
        paths = [entry['path'] for entry in manifest]
        self.assertEqual(len(set(paths)), 3)
        for path in paths:
            self.assertEqual(path.count('/'), 1)
            self.assertEqual(archive.read(path), b'mine')

    def test_missing_object_does_not_stop_the_export(self):
        stored_file = StoredFileFactory(owner=self.user)
        stored_file.file.storage.delete(stored_file.file.name)
        manifest = self.content('files.json')
        self.assertTrue(manifest[0]['missing'])
        self.assertNotIn('path', manifest[0])

    @override_settings(DATA_EXPORT_MAX_MB=0)
    def test_too_large(self):
        StoredFileFactory(owner=self.user)
        with self.assertRaises(ExportTooLargeError):
            self.archive()

    def test_no_secret_and_no_other_person(self):
        invitation = InvitationFactory(
            email=self.user.email, organization=self.member.organization
        )
        archive = self.archive()
        text = ''.join(archive.read(name).decode() for name in archive.namelist())
        for secret in (
            self.user.password,
            str(invitation.key),
            self.other.user.email,
            self.other.nickname,
        ):
            self.assertNotIn(secret, text)

    def test_names_inside_the_archive(self):
        self.assertEqual(safe_name('a/b\\c.txt'), 'a_b_c.txt')
        self.assertEqual(safe_name('..'), 'file')
        self.assertEqual(safe_name(''), 'file')
        self.assertLessEqual(len(safe_name('x' * 400 + '.txt')), 150)
        used = set()
        names = [unique_name(name, used) for name in ('a.txt', 'A.txt', 'a (2).txt')]
        self.assertEqual(len({name.lower() for name in names}), 3)
