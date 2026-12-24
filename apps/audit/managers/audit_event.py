from functools import reduce
from operator import or_
from typing import TYPE_CHECKING, Any

from django.db import models

from apps.audit.choices import ACCOUNT_ACTION_PREFIXES

if TYPE_CHECKING:
    from apps.audit.anonymization import PersonalData


class AuditEventQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise RuntimeError('Audit events are immutable.')

    def delete(self):
        raise RuntimeError('Audit events are immutable.')

    def purge_organization_events(
        self, *, organization_ids, before, batch_size: int = 5000
    ) -> int:
        """The only deletion path: Organization events older than ``before``."""
        deleted = 0
        matching: models.QuerySet[Any] = models.QuerySet(
            self.model, using=self.db
        ).filter(
            organization_id__in=list(organization_ids),
            organization_id__isnull=False,
            created_at__lt=before,
        )
        while ids := list(matching.values_list('pk', flat=True)[:batch_size]):
            batch: models.QuerySet[Any] = models.QuerySet(
                self.model, using=self.db
            ).filter(pk__in=ids)
            deleted += batch._raw_delete(batch.db)
        return deleted

    def anonymize_user(self, person: PersonalData, *, batch_size: int = 1000) -> int:
        """
        Remove ``person`` from the trail (ADR-018). Their own
        account events go last, because a run that resumes reads the former emails
        and usernames from them.
        """
        from apps.audit.anonymization import (
            clean_event,
            mentions,
            points_to,
            with_json_text,
        )

        raw: models.QuerySet[Any] = models.QuerySet(self.model, using=self.db)
        events = with_json_text(raw).filter(points_to(person) | mentions(person))
        fields = (
            'actor_label',
            'subject_label',
            'target_label',
            'changes',
            'metadata',
            'ip',
        )
        own = models.Q(subject_user_id=person.user_id)
        others = ~own | models.Q(subject_user_id__isnull=True)
        changed_count = 0
        for condition in (others, own):
            last_pk = 0
            while batch := list(
                events.filter(condition, pk__gt=last_pk).order_by('pk')[:batch_size]
            ):
                last_pk = batch[-1].pk
                changed = [event for event in batch if clean_event(event, person)]
                raw.bulk_update(changed, fields)
                changed_count += len(changed)
        return changed_count

    def anonymize_file(self, stored_file) -> int:
        """Remove the names of a private file of a deleted User (ADR-018)."""
        from apps.audit.anonymization import FILE_NAME_FIELDS

        raw: models.QuerySet[Any] = models.QuerySet(self.model, using=self.db)
        events = list(
            raw.filter(target_type='stored_file', target_id=str(stored_file.pk))
        )
        for event in events:
            event.target_label = str(stored_file.uuid)
            event.changes = [
                change
                for change in event.changes
                if change.get('field') not in FILE_NAME_FIELDS
            ]
        return raw.bulk_update(events, ['target_label', 'changes'])

    def expire_access_records(self, before) -> int:
        """Remove the IP that anonymized Users kept in sign-ins older than it."""
        from apps.audit.anonymization import SIGN_IN_ACTIONS

        raw: models.QuerySet[Any] = models.QuerySet(self.model, using=self.db)
        return raw.filter(
            action__in=SIGN_IN_ACTIONS,
            subject_user__anonymized_at__isnull=False,
            created_at__lt=before,
            ip__isnull=False,
        ).update(ip=None)

    def for_organization(self, organization_id: int | None) -> AuditEventQuerySet:
        return self.filter(organization_id=organization_id)

    def account_activity(self, user) -> AuditEventQuerySet:
        """Account events (no organization) that belong to ``user``."""
        actions = reduce(
            or_,
            (models.Q(action__startswith=prefix) for prefix in ACCOUNT_ACTION_PREFIXES),
        )
        return self.filter(actions, organization__isnull=True, subject_user=user)


AuditEventManager = models.Manager.from_queryset(AuditEventQuerySet)
