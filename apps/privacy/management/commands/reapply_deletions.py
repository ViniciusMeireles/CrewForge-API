from django.contrib.auth import get_user_model
from django.core.management import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.privacy import ledger
from apps.privacy.choices import DataSubjectChoices, DeletionRequesterChoices
from apps.privacy.deletion_runs import run_account_deletion
from apps.privacy.models import DeletionRequest
from apps.privacy.services import open_deletion


class Command(BaseCommand):
    help = (
        'Repeat the completed deletions that a restored backup does not have. Run it '
        'after a restore, before the services start.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run', action='store_true', help='List them without deleting.'
        )

    def handle(self, *args, dry_run=False, **options):
        failed = []
        repeated = 0
        for entry in ledger.read_entries():
            if (user := self._pending_user(entry)) is None:
                continue
            repeated += 1
            if dry_run:
                self.stdout.write(f'user {user.pk}: would be deleted again')
                continue
            if self._delete(user, entry):
                self.stdout.write(f'user {user.pk}: deleted again')
            else:
                failed.append(user.pk)
        self.stdout.write(f'{repeated - len(failed)} of {repeated} repeated.')
        if failed:
            raise CommandError(f'Not deleted, check the logs: users {failed}')

    def _pending_user(self, entry: ledger.LedgerEntry):
        if entry.kind != DataSubjectChoices.USER:
            return None
        user = get_user_model().objects.filter(pk=entry.subject_id).first()
        if user is None or user.is_anonymized:
            return None
        if user.date_joined > entry.completed_at:
            self.stdout.write(f'user {user.pk}: another person, created later')
            return None
        return user

    def _delete(self, user, entry: ledger.LedgerEntry) -> bool:
        deletion = open_deletion(user) or DeletionRequest(
            kind=DataSubjectChoices.USER,
            user=user,
            subject_id=user.pk,
            requested_by=DeletionRequesterChoices.SYSTEM,
            requested_at=entry.requested_at,
        )
        deletion.scheduled_for = timezone.now()
        with transaction.atomic():
            deletion.save()
            get_user_model().objects.filter(pk=user.pk).update(
                deletion_scheduled_for=deletion.scheduled_for
            )
        return run_account_deletion(deletion.pk, send_email=False)
