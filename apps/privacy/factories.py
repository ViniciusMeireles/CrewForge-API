import uuid
from datetime import timedelta

import factory
from django.utils import timezone

from apps.accounts.factories.users import UserFactory
from apps.privacy.models import DataExport, DeletionRequest, LegalAcceptance


class LegalAcceptanceFactory(factory.django.DjangoModelFactory):
    user = factory.SubFactory(UserFactory)
    document = 'terms'
    version = 1
    language = 'en'
    ip = '127.0.0.1'

    class Meta:
        model = LegalAcceptance


class DataExportFactory(factory.django.DjangoModelFactory):
    kind = 'user'
    requester = factory.SubFactory(UserFactory)
    uuid = factory.LazyFunction(uuid.uuid4)

    class Meta:
        model = DataExport

    class Params:
        ready = factory.Trait(
            status='ready',
            finished_at=factory.LazyFunction(timezone.now),
            expires_at=factory.LazyFunction(lambda: timezone.now() + timedelta(days=7)),
            size=1,
            file_name=factory.LazyAttribute(lambda o: f'private/exports/{o.uuid}.zip'),
        )
        failed = factory.Trait(
            status='failed',
            finished_at=factory.LazyFunction(timezone.now),
            failure='error',
        )


class DeletionRequestFactory(factory.django.DjangoModelFactory):
    """A scheduled deletion; the User is marked as its service does."""

    kind = 'user'
    user = factory.SubFactory(UserFactory)
    subject_id = factory.SelfAttribute('user.pk')
    requested_by = 'holder'
    requester = factory.SelfAttribute('user')
    scheduled_for = factory.LazyFunction(lambda: timezone.now() + timedelta(days=7))

    class Meta:
        model = DeletionRequest
        skip_postgeneration_save = True

    class Params:
        due = factory.Trait(
            scheduled_for=factory.LazyFunction(
                lambda: timezone.now() - timedelta(minutes=1)
            )
        )

    @factory.post_generation
    def mark_user(self, create, extracted, **kwargs):
        if create and self.status in DeletionRequest.OPEN_STATUSES:
            self.user.deletion_scheduled_for = self.scheduled_for
            self.user.save(update_fields=['deletion_scheduled_for'])
