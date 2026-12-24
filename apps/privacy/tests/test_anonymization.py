from datetime import timedelta

from django.apps import apps
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.core import mail
from django.db import connection
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone, translation
from rest_framework import status as http_status
from rest_framework.test import APIClient
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.factories.invitations import InvitationFactory
from apps.accounts.factories.members import MemberFactory
from apps.accounts.factories.users import DEFAULT_PASSWORD, UserFactory
from apps.audit.services import record_audit_event
from apps.generics.utils.people import person_label
from apps.notifications.factories import (
    NotificationFactory,
    NotificationPreferenceFactory,
)
from apps.platform.models import Impersonation
from apps.platform.tests.test_impersonation import signed_in
from apps.platform.tests.test_user_actions import sign_in
from apps.privacy import ledger
from apps.privacy.deletion_runs import run_account_deletion
from apps.privacy.factories import (
    DataExportFactory,
    DeletionRequestFactory,
    LegalAcceptanceFactory,
)
from apps.privacy.models import DeletionRequest
from apps.privacy.purge_registry import (
    USER_RELATIONS,
    relations_to,
    unclassified_user_relations,
)
from apps.privacy.tasks import run_due_deletions
from apps.teams.factories.team_members import TeamMemberFactory

TEXT_TYPES = ('CharField', 'TextField', 'EmailField', 'JSONField', 'FileField')
MARKERS = ('quintanilha', 'zoraide', 'zq-nick', 'zq-old', 'zq-reason', '203.0.113.9')


def columns_with(markers) -> dict[str, list[str]]:
    """Every column of the database that still holds one of ``markers``."""
    found = {}
    with connection.cursor() as cursor:
        tables = {
            model._meta.db_table: model
            for model in apps.get_models(include_auto_created=True)
            if model._meta.managed and not model._meta.proxy
        }
        for table, model in tables.items():
            for field in model._meta.concrete_fields:
                cursor.execute(
                    f'SELECT "{field.column}"::text FROM "{table}" '
                    f'WHERE "{field.column}"::text ILIKE ANY(%s)',
                    [[f'%{marker}%' for marker in markers]],
                )
                if rows := [row[0] for row in cursor.fetchall()]:
                    found[f'{table}.{field.column}'] = rows
    return found


class AnonymizationTestCase(TestCase):
    def setUp(self):
        self.user = UserFactory(
            username='quintanilha.z',
            email='zoraide@quintanilha.example',
            first_name='Zoraide',
            last_name='Quintanilha',
        )
        self.member = MemberFactory(
            user=self.user, nickname='zq-nick', role=MemberRoleChoices.ADMIN
        )
        self.organization = self.member.organization
        self.other = MemberFactory(organization=self.organization)
        mail.outbox.clear()

    def fill(self):
        user, other = self.user, self.other.user
        staff = UserFactory(platform_role='admin')
        invitation = InvitationFactory(
            email=user.email, organization=self.organization, user=user
        )
        InvitationFactory(email=user.email.upper())
        TeamMemberFactory(member=self.member, organization=self.organization)
        NotificationFactory(user=user)
        NotificationPreferenceFactory(user=user)
        NotificationFactory(
            user=other,
            type='invitation.accepted',
            params={'email': user.email, 'role': 'member'},
        )
        LegalAcceptanceFactory(user=user, ip='203.0.113.9')
        Impersonation.objects.create(
            staff=staff, target=user, reason='zq-reason', expires_at=timezone.now()
        )
        DeletionRequestFactory(user=user, status='canceled', reason='zq-reason')
        DataExportFactory(requester=user, failed=True)
        signed_in(user)
        LogEntry.objects.create(
            user=staff,
            content_type=ContentType.objects.get_for_model(user),
            object_id=str(user.pk),
            object_repr=str(user),
            action_flag=CHANGE,
            change_message='Changed zoraide',
        )
        record_audit_event(
            'user.profile.updated',
            actor_user=user,
            changes=[
                {
                    'field': 'email',
                    'before': 'zq-old@example.com',
                    'after': user.email,
                },
                {'field': 'username', 'before': 'zq-old', 'after': user.username},
                {'field': 'first_name', 'before': 'Zoraide', 'after': 'Zoraide'},
            ],
        )
        record_audit_event(
            'user.blocked',
            actor_user=staff,
            actor_type='platform',
            subject_user_id=user.pk,
            target=user,
            metadata={'reason': 'zq-reason'},
        )
        record_audit_event(
            'invitation.created',
            organization_id=self.organization.pk,
            actor_member=self.other,
            target=invitation,
            changes=[{'field': 'email', 'before': None, 'after': user.email}],
        )
        record_audit_event(
            'organization.ownership_transferred',
            organization_id=self.organization.pk,
            target=self.organization,
            changes=[
                {
                    'field': 'owner',
                    'before': {'id': self.member.pk, 'label': 'zq-nick'},
                    'after': {'id': self.other.pk, 'label': str(self.other)},
                }
            ],
        )

    def anonymize(self, **kwargs) -> DeletionRequest:
        deletion = DeletionRequestFactory(user=self.user, due=True, **kwargs)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertTrue(run_account_deletion(deletion.pk))
        deletion.refresh_from_db()
        self.user.refresh_from_db()
        return deletion

    def test_every_relation_is_classified(self):
        self.assertEqual(unclassified_user_relations(), [])
        self.assertLessEqual(set(USER_RELATIONS), set(relations_to(type(self.user))))

    def test_no_personal_data_in_any_column(self):
        self.fill()
        self.assertGreater(len(columns_with(MARKERS)), 10)
        self.anonymize()
        self.assertEqual(columns_with(MARKERS), {})

    def test_user_is_erased(self):
        self.fill()
        deletion = self.anonymize()
        user = self.user
        self.assertEqual(user.username, f'deleted-{user.pk}')
        self.assertEqual((user.first_name, user.last_name), ('Deleted user', ''))
        self.assertEqual(user.email, '')
        self.assertFalse(user.is_active)
        self.assertFalse(user.has_usable_password())
        self.assertIsNone(user.deletion_scheduled_for)
        self.assertIsNotNone(user.anonymized_at)
        self.member.refresh_from_db()
        self.assertFalse(self.member.is_active)
        self.assertFalse(OutstandingToken.objects.filter(user=user).exists())
        self.assertEqual(deletion.status, 'completed')
        self.assertIsNotNone(deletion.completed_at)
        self.assertEqual(deletion.counts['members'], 1)
        self.assertEqual(deletion.counts['team_members'], 1)
        self.assertEqual(deletion.counts['data_exports'], 1)

    def test_last_email(self):
        email = self.user.email
        self.anonymize()
        self.assertEqual([m.to for m in mail.outbox], [[email]])
        self.assertEqual(mail.outbox[0].subject, 'Your account was deleted')

    def test_same_email_signs_up_again(self):
        email = self.user.email
        self.anonymize()
        response = APIClient().post(
            reverse('accounts:signup-list'),
            {
                'user': {
                    'username': 'quintanilha.z',
                    'email': email,
                    'password': DEFAULT_PASSWORD,
                    'first_name': 'Zoraide',
                    'last_name': 'Quintanilha',
                },
                'organization': {'name': 'New one', 'slug': 'new-one'},
            },
            format='json',
        )
        self.assertEqual(
            response.status_code, http_status.HTTP_201_CREATED, response.data
        )
        self.assertNotEqual(type(self.user).objects.get(email=email).pk, self.user.pk)

    def test_sign_in_is_refused(self):
        self.anonymize()
        response = sign_in(self.user)
        self.assertEqual(response.status_code, http_status.HTTP_401_UNAUTHORIZED)

    def test_same_name_of_another_user_is_untouched(self):
        homonym = MemberFactory(
            organization=self.organization,
            nickname='',
            user__first_name='Zoraide',
            user__last_name='Quintanilha',
        )
        event = record_audit_event(
            'member.updated',
            organization_id=self.organization.pk,
            actor_member=self.other,
            target=homonym,
        )
        self.anonymize()
        homonym.user.refresh_from_db()
        event.refresh_from_db()
        self.assertEqual(homonym.user.first_name, 'Zoraide')
        self.assertIn('Zoraide', event.target_label)

    def test_member_list_shows_the_neutral_label(self):
        self.anonymize()
        api = signed_in(self.other.user)
        api.post(reverse('accounts:organizations-login', args=[self.organization.pk]))
        with translation.override('pt-br'):
            self.assertEqual(person_label('Deleted user'), 'Usuário excluído')
        self.assertEqual(person_label('Someone'), 'Someone')
        response = api.get(reverse('accounts:members-detail', args=[self.other.pk]))
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)

    def test_not_due_yet(self):
        deletion = DeletionRequestFactory(user=self.user)
        self.assertFalse(run_account_deletion(deletion.pk))
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_anonymized)

    def test_canceled_is_not_run(self):
        deletion = DeletionRequestFactory(user=self.user, due=True, status='canceled')
        self.assertFalse(run_account_deletion(deletion.pk))

    def test_new_owner_or_staff_stays_scheduled(self):
        deletion = DeletionRequestFactory(user=self.user, due=True)
        self.user.platform_role = 'support'
        self.user.save()
        with self.assertLogs('apps.privacy.deletion_runs', 'ERROR'):
            self.assertFalse(run_account_deletion(deletion.pk))
        self.user.platform_role = ''
        self.user.save()
        MemberFactory(user=self.user, replace_owner=True, role=MemberRoleChoices.OWNER)
        with self.assertLogs('apps.privacy.deletion_runs', 'ERROR'):
            self.assertFalse(run_account_deletion(deletion.pk))
        deletion.refresh_from_db()
        self.assertEqual(deletion.status, 'scheduled')

    def test_daily_task_runs_only_due_ones(self):
        due = DeletionRequestFactory(user=self.user, due=True)
        later = DeletionRequestFactory()
        run_due_deletions()
        due.refresh_from_db()
        later.refresh_from_db()
        self.assertEqual((due.status, later.status), ('completed', 'scheduled'))

    def test_disabled(self):
        deletion = DeletionRequestFactory(user=self.user, due=True)
        with self.settings(PRIVACY_DELETIONS_ENABLED=False):
            with self.assertLogs('apps.privacy.deletion_runs', 'INFO') as logs:
                run_due_deletions()
        self.assertFalse(logs.records[0].enabled)
        deletion.refresh_from_db()
        self.assertEqual(deletion.status, 'scheduled')

    def test_ledger_entry(self):
        deletion = self.anonymize()
        entry = next(e for e in ledger.read_entries() if e.subject_id == self.user.pk)
        self.assertEqual(entry.kind, 'user')
        self.assertEqual(entry.completed_at, deletion.completed_at)
        self.assertLess(timezone.now() - entry.completed_at, timedelta(minutes=1))
