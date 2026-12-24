# Architecture

This document defines CrewForge's layered architecture, naming conventions,
code organization rules, and complexity guidelines. It is the primary
reference for agents adding or modifying code.

---

## Table of Contents

- [Layered Architecture](#layered-architecture)
- [Data Flow](#data-flow)
- [ViewSet Composition](#viewset-composition)
- [Naming Conventions](#naming-conventions)
- [Code Organization Rules](#code-organization-rules)
- [Complexity Guidelines](#complexity-guidelines)
- [New Resource Checklist](#new-resource-checklist)

---

## Layered Architecture

CrewForge follows a strict layered architecture with clear separation of concerns.

### Layer Stack

```
┌─────────────────────────────────┐
│  Views / ViewSets               │  ← HTTP interface
├─────────────────────────────────┤
│  Permissions                    │  ← Access control
├─────────────────────────────────┤
│  Serializers                    │  ← Validation & serialization
├─────────────────────────────────┤
│  Filters                        │  ← Query filtering
├─────────────────────────────────┤
│  Mixins (accounts)              │  ← Reusable view/serializer/filter behaviors
├─────────────────────────────────┤
│  Models / Managers / QuerySets  │  ← Data layer
├─────────────────────────────────┤
│  Generics (cross-app)           │  ← BaseModel, BaseManager, fields, utils
├─────────────────────────────────┤
│  Database (PostgreSQL)          │  ← Persistence
└─────────────────────────────────┘
```

### Layer Responsibilities

| Layer | Location Pattern | Responsibility |
|-------|-----------------|----------------|
| Views | `apps/*/views/` | HTTP handling, routing, response formatting |
| Services | `apps/*/services` | Operations with side effects: transactions, locks, emails, audit events |
| Selectors | `apps/*/selectors` | Read-only querysets with business meaning |
| Permissions | `apps/*/permissions/` | Access control, role-based authorization |
| Serializers | `apps/*/serializers/` | Input validation, output serialization |
| Filters | `apps/*/filters/` | Query parameter filtering via django-filter |
| Mixins | `apps/*/mixins/` | Reusable view/serializer/filter/field behaviors |
| Managers | `apps/*/managers/` | Custom query methods, bulk operations |
| Models | `apps/*/models/` | Domain entities, field definitions, relationships |
| Generics | `apps/generics/` | BaseModel, BaseManager, fields, utils, mails |
| Factories | `apps/*/factories/` | Test data factories (factory-boy) |
| Choices | `apps/*/choices.py` | Enum definitions for roles, permissions, types |
| Fields | `apps/*/fields/` | Custom DRF field classes |
| Emails | `apps/generics/mails/` | EmailBase, CTAEmail, EmailView |
| Settings | `apps/*/settings.py` | App-specific API settings |
| Utils | `apps/generics/utils/` | Schema helpers, serializers, shortcuts, models |

---

### Services and Selectors

Operations with side effects live in `services`, and reads with business meaning live in `selectors` (`apps/accounts/services/`,
`apps/accounts/selectors/`, following `apps/platform`).

- A service owns the transaction, row locks, emails (`on_commit`) and audit events of an operation. A view parses input,
  calls one service and serializes output. A serializer validates and represents.
- Signatures are keyword-only and fully typed (mypy checks them). `request` is optional, so a test can call the service
  without HTTP. An object permission check that must run under a row lock arrives as a `check` callback.
- Services raise domain exceptions, such as `InvitationRefusedError`, and the view maps them to the response.
- Modules migrated to this split are listed in `apps/generics/tests/test_architecture.py`, which rejects `transaction`
  and audit calls in them.

### Access Policy

`apps/accounts/access.py` is the single decision for Organization access: `authorize(actor, action, target=None)`.
`MINIMUM_ROLE` maps an `Action` to the lowest Role allowed, and `TARGET_RULES` holds actions that depend on the target
(the Owner, the same Organization, one's own record). Permission classes keep the DRF entry points and the 401/403 split
and delegate to it, and `Member` access properties do the same. Identity checks that need no Member (accepting an
invitation by email) and platform access (ADR-009) stay outside. Queryset visibility (`filter_visible_to`) and role choices
(`assignable_by`) are filters, not decisions, so they also stay outside: change them together with the matching rule. A new rule is one `Action` plus its table row in
`apps/accounts/tests/test_access.py`.

## Data Flow

A typical request flows through:

1. **URL Router** → dispatches to the correct ViewSet
2. **ViewSet** → applies `get_queryset()` with organization scoping
3. **Permission** → checks authentication, membership, and role
4. **Filter** → applies query parameter filters
5. **Serializer** → validates input or serializes output
6. **Model/Manager** → executes database operations

All layers depend on the **generics foundation** (`BaseModel`, `BaseManager`,
`BaseQuerySet`, `RequestUserMixin`, `AuthUserFieldMixin`, schema utils, etc.).

---

## ViewSet Composition

### Standard MRO

The most common viewset MRO follows a fixed order with an inherited mixin chain:

```
RequestUserMixin                            (apps/generics/mixins/mixins.py)
  └── OrganizationScopedRequestMixin        (apps/accounts/mixins/requests.py)
        ├── ModelViewSetMixin               (apps/accounts/mixins/views.py)
        └── OrganizationScopedViewSetMixin  (apps/accounts/mixins/views.py)
              │
              └── concrete ViewSet
```

Standard declaration:

```python
class MyViewSet(
    OrganizationScopedViewSetMixin,  # 1st: scope by org
    ModelViewSetMixin,  # 2nd: soft-delete + form/filter options
    viewsets.ModelViewSet,  # 3rd: DRF base
):
    serializer_class = MySerializer
    queryset = MyModel.objects.all()
    permission_classes = [MyPermission]
    filterset_class = MyFilter
```

### ViewSet Attributes

| Attribute | Purpose | Example |
|-----------|---------|---------|
| `filter_backends` | DRF filter backends | `[backends.DjangoFilterBackend]` |
| `http_method_names` | Restrict allowed verbs | `['get', 'post']` |
| `base_filters` | Additional fixed filters | `{'is_active': True}` |
| `organization_filter` | FK traversal override | `'team__organization_id'` |
| `lookup_field` | Non-default PK field | `'uuid'` for StoredFile |
| `parser_classes` | Request parsing | `[MultiPartParser, FormParser]` |
| `options_custom_actions` | Custom actions with a declared options route | `{'update_role': 'form_options_update_role'}` |
| `audit_actions` | DRF action → audit action recorded by `ModelViewSetMixin` (same transaction); omitted actions are not audited | `{'create': AuditActionChoices.TEAM_CREATED}` |
| `audit_exclude_fields` | Fields left out of audit snapshots and diffs | `('key',)` |

### MRO Variations

**Viewsets without `OrganizationScopedViewSetMixin`:**

- `OrganizationViewSet` — uses `ModelViewSetMixin` only (the model IS the org)
- `StoredFileViewSet` — uses `ModelViewSetMixin` only (per-file permission model)
- `OrganizationImageViewSet` — uses `ModelViewSetMixin` only (images are globally visible)

**Viewsets with completely different patterns:**

- `SignupViewSet` — extends `viewsets.ModelViewSet` directly, no mixins, uses `AllowAny` permission
- `TokenObtainPairView` — extends SimpleJWT's `TokenObtainPairView`
- `PasswordResetRequestView` / `PasswordResetConfirmView` — extend `APIView`

### ViewSet Base Inheritance Chain

```
MyViewSet
  → OrganizationScopedViewSetMixin
      → OrganizationScopedRequestMixin
          → RequestUserMixin              (generics)
  → ModelViewSetMixin
      → OrganizationScopedRequestMixin   (via C3 linearization)
  → viewsets.ModelViewSet
      → GenericViewSet
          → ViewSetMixin
      → CreateModelMixin, ListModelMixin, RetrieveModelMixin,
        UpdateModelMixin, DestroyModelMixin
```

---

## Naming Conventions

### Models

- Use **singular** names: `Organization`, `Member`, `Team`, `TeamMember`.
- All domain models inherit from `apps.generics.models.abstracts.BaseModel`
  (exception: the append-only `AuditEvent`, which has no `is_active`).
- Field names use `snake_case`.
- `ForeignKey`/`OneToOneField` always specify `related_name` explicitly.
- Use `verbose_name` and `verbose_name_plural` in `Meta` classes.

### Files

- One model per file inside `models/`. File name matches the model in singular:
  `member.py`, `organization.py`, `team.py`.
- Serializers mirror the model file name: `member.py`, `organization.py`.
- Permissions, filters, managers, and factories follow the same convention.

### URLs

- URL path segments are **plural** and **hyphenated**: `team-members`, `stored-files`.
- Router basenames use `snake_case`: `team_members`, `stored_files`.
- `app_name` namespace matches the app: `accounts`, `teams`.

### Tests

- Follow the modular test pattern in [`patterns/test-patterns.md`](./patterns/test-patterns.md).
- Test files live in `tests/test_{resource}/`.
- One file per concern: `test_model.py`, `test_serializer.py`, `test_crud.py`,
  `test_permission.py`, `test_filter.py`, `test_choices.py`, `test_integration.py`.
- Test classes: `{Resource}{Category}TestCase`.
- Test methods: `test_{scenario}` (no docstrings).

---

## Code Organization Rules

- Put organization, membership, invitation, file, and auth logic in
  `apps/accounts/`.
- Put team and team membership logic in `apps/teams/`.
- Put read-only cross-app aggregates (Organization overview) in `apps/dashboard/`.
- Put the audit trail (`AuditEvent`, recording service, read API) in `apps/audit/`.
- Put the platform panel (staff-only, Organization-less read API and account actions) in `apps/platform/`.
- Put in-app notifications (`Notification`, `NotificationPreference`, the type catalog in `catalog.py`, `notify()` and
  the user-level read API) in `apps/notifications/` ([ADR-016](../../docs/adr/016-in-app-notifications.md)).
- Put reusable cross-app code in `apps/generics/`.
- Avoid duplicating shared helpers in feature apps when a generic helper belongs
  in `apps/generics/`.
- View mixins that depend on domain models (`ModelViewSetMixin`,
  `OrganizationScopedViewSetMixin`, `FilterSetMixin`) live in
  `apps/accounts/mixins/`. Import from there — they will not be migrated to
  `apps/generics/` because `generics` must remain app-agnostic.

### Dependency Rules

- `apps/generics/` must remain app-agnostic (no imports from `accounts` or `teams`).
- `apps/accounts/` and `apps/teams/` can import from `apps/generics/`.
- `apps/teams/` can import from `apps/accounts/` (for Member, Organization).
- `apps/accounts/` must NOT import from `apps/teams/`.
- `apps/dashboard/` may import from `apps/accounts/`, `apps/teams/` and
  `apps/generics/`; no app imports from `apps/dashboard/`.
- `apps/platform/` may import from `apps/accounts/`, `apps/teams/`, `apps/audit/`
  and `apps/generics/`; no app imports from `apps/platform/` (account-level helpers
  such as `set_platform_role` live in `apps/accounts/utils/`).
- `apps/audit/` has a **recording layer** (`choices`, `models`, `managers`,
  `services`) that `apps/accounts/` and `apps/teams/` may import; it imports only
  `apps/generics/` and `apps.accounts.utils.requests`, and its model relations use
  string references. Its **read layer** (`views`, `permissions`, `serializers`,
  `filters`) may import from `apps/accounts/`; `apps/accounts/` only imports
  `AuditEventSerializer` from it (account activity) and never `apps.audit.views`.
- `apps/notifications/` imports `apps/accounts/` models and utils, the `apps/audit/` recording layer and
  `apps/generics/`. `apps/accounts/`, `apps/billing/` and `apps/platform/` create notifications only through
  `apps.notifications.services` (and read `apps.notifications.catalog`, which imports nothing of theirs), never its
  views or serializers; `apps/billing/` and `apps/platform/` import the services inside the function that queues the
  email.
- `apps/privacy/` imports `apps/accounts/` models, choices and utils, the `apps/audit/` recording layer,
  `apps/notifications/` services and `apps/generics/`. `apps/accounts/` uses its `services` and `serializers` (sign-ups and
  session) and `apps/platform/` its `services`, `models` and `account_states`; its `views` are imported by nobody.
- When `apps/teams/` must react to an `apps/accounts/` change (e.g. ending team
  memberships of a removed member), it does so with a signal receiver in
  `apps/teams/signals.py` (connected in `TeamsConfig.ready()`), never by
  importing `apps/teams/` from `apps/accounts/`.

---

## Complexity Guidelines

- Keep functions under **40 lines**. Refactor longer functions into smaller helpers.
- Limit **cyclomatic complexity** to 4 conditional paths per function. Extract
  nested logic into named helpers or use early returns.
- Avoid duplicating logic across models. If two models share the same
  property/method pattern (e.g., permission hierarchies), extract it into a
  mixin in the same app.

---

## New Resource Checklist

When adding a new API resource, follow this checklist:

- [ ] Model (inheriting `BaseModel`)
- [ ] Manager/queryset (extending `BaseManager.from_queryset(BaseQuerySet)`)
- [ ] Choice enums (in `choices.py` if applicable)
- [ ] Serializer (extending `ModelSerializerMixin`)
- [ ] Filter (extending `FilterSetMixin`)
- [ ] Permission (extending `OrganizationScopedPermission` or `BasePermission`)
- [ ] ViewSet (extending `OrganizationScopedViewSetMixin`, `ModelViewSetMixin`,
      and `viewsets.ModelViewSet`)
- [ ] Factory (extending `ModelFactoryMixin` and `DjangoModelFactory`)
- [ ] URL registration in `urls.py` via `DefaultRouter`
- [ ] Schema decoration with `@extend_schema_model_view_set(model=...)`
- [ ] Tests covering CRUD, permissions, auth, and inactive member scenarios
- [ ] Migration (run `make makemigrations` or `make l_makemigrations`)

When adding tests for a new resource, create the following files inside
`apps/{app}/tests/test_{resource}/`:

- [ ] `__init__.py`
- [ ] `test_model.py`
- [ ] `test_serializer.py`
- [ ] `test_crud.py`
- [ ] `test_permission.py`
- [ ] `test_filter.py`
- [ ] `test_choices.py`
- [ ] `test_integration.py`

See [`patterns/test-patterns.md`](./patterns/test-patterns.md) for the detailed conventions.

---

## Related Patterns

For design pattern details, see:

- [`patterns/structural-patterns.md`](./patterns/structural-patterns.md) — Mixin, Abstract Model, Module
- [`patterns/behavioral-patterns.md`](./patterns/behavioral-patterns.md) — Template Method, Strategy, Validation
- [`patterns/creational-patterns.md`](./patterns/creational-patterns.md) — Factory Method, Builder
- [`patterns/architectural-patterns.md`](./patterns/architectural-patterns.md) — Layered, Facade, Test Infrastructure
- [`patterns/test-patterns.md`](./patterns/test-patterns.md) — Modular test structure, coverage matrix
