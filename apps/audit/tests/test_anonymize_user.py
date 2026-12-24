from datetime import timedelta

from django.db.models import QuerySet
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.factories.invitations import InvitationFactory
from apps.accounts.factories.members import MemberFactory
from apps.accounts.factories.users import UserFactory
from apps.audit.models.audit_event import AuditEvent
from apps.audit.services import record_audit_event
from apps.privacy.anonymization import personal_data

LABEL = 'Deleted user'
IP = '203.0.113.9'


class AnonymizeUserTestCase(TestCase):
    def setUp(self):
        self.member = MemberFactory(nickname='zq')
        self.user = self.member.user
        self.other = MemberFactory(organization=self.member.organization)
        self.organization_id = self.member.organization_id

    def record(self, action='member.updated', **kwargs):
        return record_audit_event(
            action, organization_id=self.organization_id, **kwargs
        )

    def anonymize(self, *events):
        AuditEvent.objects.anonymize_user(personal_data(self.user))
        for event in events:
            event.refresh_from_db()

    def set_ip(self, event, **fields):
        QuerySet(AuditEvent).filter(pk=event.pk).update(ip=IP, **fields)
        event.refresh_from_db()

    def test_actor(self):
        event = self.record(actor_member=self.member, target=self.other)
        self.set_ip(event)
        target_label = event.target_label
        self.anonymize(event)
        self.assertEqual(event.actor_label, LABEL)
        self.assertIsNone(event.ip)
        self.assertEqual(event.target_label, target_label)
        self.assertEqual(event.actor_user_id, self.user.pk)

    def test_subject_keeps_the_ip_of_the_actor(self):
        staff = UserFactory(platform_role='admin')
        event = record_audit_event(
            'user.blocked',
            actor_user=staff,
            actor_type='platform',
            subject_user_id=self.user.pk,
            target=self.user,
            metadata={'reason': 'zq'},
        )
        self.set_ip(event)
        actor_label = event.actor_label
        self.anonymize(event)
        self.assertEqual(
            (event.subject_label, event.target_label, event.actor_label),
            (LABEL, LABEL, actor_label),
        )
        self.assertEqual((event.ip, event.metadata), (IP, {}))

    def test_target(self):
        event = self.record(
            actor_member=self.other,
            target=self.member,
            changes=[{'field': 'nickname', 'before': 'former', 'after': 'zq'}],
        )
        self.anonymize(event)
        self.assertEqual(event.target_label, LABEL)
        self.assertEqual(
            event.changes, [{'field': 'nickname', 'before': LABEL, 'after': LABEL}]
        )

    def test_impersonator(self):
        event = self.record(actor_member=self.other, target=self.other)
        self.set_ip(event, impersonator=self.user)
        self.anonymize(event)
        self.assertIsNone(event.ip)
        self.assertNotEqual(event.actor_label, LABEL)

    def test_reference_in_the_changes_of_another_event(self):
        event = self.record(
            'organization.ownership_transferred',
            actor_member=self.other,
            target=self.member.organization,
            changes=[
                {
                    'field': 'owner',
                    'before': {'id': self.other.pk, 'label': 'Other'},
                    'after': {'id': self.member.pk, 'label': 'zq'},
                },
                {
                    'field': 'image',
                    'before': None,
                    'after': {'id': self.member.pk, 'label': 'logo.png'},
                },
            ],
        )
        self.anonymize(event)
        self.assertEqual(event.changes[0]['after']['label'], LABEL)
        self.assertEqual(event.changes[0]['before']['label'], 'Other')
        self.assertEqual(event.changes[1]['after']['label'], 'logo.png')

    def test_homonym(self):
        homonym = MemberFactory(
            organization=self.member.organization,
            user__first_name=self.user.first_name,
            user__last_name=self.user.last_name,
        )
        event = self.record(
            actor_member=self.member,
            target=homonym.user,
            changes=[
                {
                    'field': 'first_name',
                    'before': None,
                    'after': homonym.user.first_name,
                }
            ],
        )
        target_label = event.target_label
        self.anonymize(event)
        self.assertEqual(event.actor_label, LABEL)
        self.assertEqual(event.target_label, target_label)
        self.assertEqual(event.changes[0]['after'], homonym.user.first_name)

    def test_former_email_of_a_new_holder_is_untouched(self):
        holder = UserFactory(email='shared@example.com')
        record_audit_event(
            'user.profile.updated',
            actor_user=self.user,
            changes=[
                {'field': 'email', 'before': holder.email, 'after': self.user.email}
            ],
        )
        event = record_audit_event(
            'user.profile.updated',
            actor_user=holder,
            changes=[{'field': 'email', 'before': None, 'after': holder.email}],
        )
        self.anonymize(event)
        self.assertEqual(event.changes[0]['after'], holder.email)

    def test_username_equal_to_a_role_changes_no_role(self):
        type(self.user).objects.filter(pk=self.user.pk).update(
            username='ADMIN', first_name='admin'
        )
        self.user.refresh_from_db()
        changes = [{'field': 'role', 'before': 'member', 'after': 'admin'}]
        events = [
            self.record(actor_member=self.other, target=target, changes=changes)
            for target in (self.other, self.member)
        ]
        self.anonymize(*events)
        for event in events:
            self.assertEqual(event.changes, changes)

    def test_unverified_email_is_untouched_in_events_of_other_people(self):
        type(self.user).objects.filter(pk=self.user.pk).update(
            email='victim@example.com', email_verified_at=None
        )
        self.user.refresh_from_db()
        changes = [{'field': 'email', 'before': None, 'after': 'victim@example.com'}]
        invitation = InvitationFactory(
            email='victim@example.com', organization=self.member.organization
        )
        event = self.record(
            'invitation.created',
            actor_member=self.other,
            target=invitation,
            changes=changes,
        )
        own = record_audit_event('auth.logout', actor_user=self.user)
        self.assertIn('victim@example.com', own.subject_label)
        self.anonymize(event, own)
        self.assertEqual(event.changes, changes)
        self.assertEqual(own.subject_label, LABEL)

    def test_former_verified_email_is_removed_everywhere(self):
        type(self.user).objects.filter(pk=self.user.pk).update(email='old@example.com')
        self.user.refresh_from_db()
        record_audit_event('auth.email.verified', actor_user=self.user)
        type(self.user).objects.filter(pk=self.user.pk).update(email='new@example.com')
        self.user.refresh_from_db()
        event = self.record(
            actor_member=self.other,
            target=self.member.organization,
            metadata={'email': 'Old@example.com'},
        )
        self.anonymize(event)
        self.assertEqual(event.metadata, {'email': LABEL})

    @override_settings(ACCESS_RECORD_RETENTION_DAYS=180)
    def test_access_records_are_kept_for_the_period(self):
        recent = record_audit_event('auth.login.succeeded', actor_user=self.user)
        self.set_ip(recent)
        self.anonymize(recent)
        self.assertEqual((recent.ip, recent.actor_label), (IP, LABEL))
        now = timezone.now()
        type(self.user).objects.filter(pk=self.user.pk).update(anonymized_at=now)
        AuditEvent.objects.expire_access_records(now - timedelta(days=180))
        recent.refresh_from_db()
        self.assertEqual(recent.ip, IP)
        AuditEvent.objects.expire_access_records(now + timedelta(days=1))
        recent.refresh_from_db()
        self.assertIsNone(recent.ip)

    def test_events_stay_immutable(self):
        event = self.record(actor_member=self.member, target=self.other)
        with self.assertRaises(RuntimeError):
            AuditEvent.objects.filter(pk=event.pk).update(actor_label='x')
        with self.assertRaises(RuntimeError):
            event.save()
        with self.assertRaises(RuntimeError):
            event.delete()
