# Product Sense

This document captures the design beliefs, domain rationale, and non-goals
that shape CrewForge. Agents should consult this before making architectural
or product decisions.

---

## Table of Contents

- [Core Beliefs](#core-beliefs)
- [Domain Model](#domain-model)
- [Design Decisions](#design-decisions)
- [Non-Goals](#non-goals)
- [Analogies](#analogies)

---

## Core Beliefs

1. **Organization-aware access control is the heartbeat.** Every protected
   resource belongs to an organization. The session-based organization context
   (`organization_id` in the Django session) is the primary scoping mechanism.

2. **JWT alone is not "logged in."** A JWT authenticates the user, but the
   organization context must be established separately via
   `POST /api/accounts/organizations/{id}/login/`. Agents must never assume
   that obtaining a JWT is enough.

3. **Soft-delete over hard-delete.** Most domain models use `is_active` for
   soft-deletion. This preserves referential integrity, enables undo, and
   simplifies audit trails. Only `StoredFile` performs hard deletes (physical
   file removal), and `AuditEvent` is append-only (never updated; deleted only by
   the Plan's retention purge).

4. **Role hierarchy is sacred.** Owner > Admin > Manager > Member. This
   hierarchy is enforced at the permission layer, serializer layer, and
   queryset layer. Changing role logic requires tests and careful review.

5. **Parse, don't validate.** We parse data shapes at system boundaries
   (serializers, permissions) rather than validating ad-hoc throughout the
   codebase. This makes constraints explicit and machine-checkable.

6. **Boring technology wins.** We favor well-understood, composable libraries
   (Django, DRF, django-filter, simplejwt) over trendy alternatives. Agents
   can reason about boring tech more reliably because of training set
   representation and API stability.

7. **Repository-local knowledge only.** Anything not in the codebase does not
   exist for agents. Design decisions, architectural rationale, and product
   principles must be encoded in markdown or code.

---

## Domain Model

### Organization

A workspace or tenant. Every member, team, invitation, and file belongs to one
organization. Organizations have owners, profiles, and images.

### Member

A user's membership within an organization. A single `User` can be a `Member`
of multiple organizations, each with an independent role. The `Member` is the
unit of permission checking.

### Role Hierarchy

```
Owner   — full control, can modify any member, manages billing
Admin   — can manage members, invitations, teams
Manager — can manage teams, limited member operations
Member  — basic access, can update own record
```

### Team

A grouping within an organization. Teams have their own role hierarchy
(Owner, Admin, Member) independent of the org-level role. A `TeamMember`
links a `Member` to a `Team` with a team-level role.

### Invitation

An email-based invite to join an organization. Invitations are role-scoped:
admins see MANAGER+MEMBER invites, owners see all roles. Invitations have
expiry, acceptance status, and a 60-second email cooldown.

### StoredFile

A file uploaded by a user. Files have granular access levels (`PUBLIC`,
`OWNER`, `MEMBERS_ORGANIZATION`, etc.) via `StoredFileAccess` enum. Content
lives on local disk or S3-compatible object storage. Download URLs point to the
API (`SELF_URL`), which checks access and, on object storage, redirects to a
short-lived signed URL or the public URL ([ADR-015](../../docs/adr/015-object-storage.md)).

### AuditEvent

An immutable record of a write or security event: actor, Organization (none for
account events), action (`domain.action`), target snapshot, field changes and IP.
Recorded in the same transaction as the write. OWNER and ADMIN read their
Organization's events; each User reads their own account activity.

### Plan / Subscription

A **Plan** values the Entitlement catalog defined in code (`apps/billing/entitlements.py`): member, team and storage
limits, the Audit flag and its retention. Every Organization has exactly one **Subscription** to a Plan: a new
Organization starts a 14-day trial of the default Plan (or the free Plan when its Owner already owns a trialing one),
and existing Organizations got a complimentary one (`courtesy`). Limits refuse new creations and never remove data.

Platform admins manage the Plans. A paid Subscription stores its **own price**, so editing a Plan never reprices it. A
**negotiated price** replaces the own price from the next charge until it is removed or the Plan or cycle changes.

### Delinquency

An overdue Invoice of a paid Subscription makes it `past_due` (day 1, notices only), `restricted` (day 8, read-only),
`suspended` (day 22, only the Owner, only billing) and closes it on day 60 (free Plan, data kept). A disputed payment restricts at
once. Paying restores access at once; the Owner can also cancel with immediate effect. The billing state lives in
`Subscription.status`, apart from the platform's manual suspension (`Organization.status`), which always prevails. The rules are
one pure function (`apps/billing/delinquency.py`); `apps/billing/enforcement.py` answers what applies now.

### NFS-e

Every Invoice paid while `BILLING_NFSE_ENABLED` is on gets one fiscal document (NFS-e) issued through the gateway
(`apps/billing/nfse.py`). The Invoice mirrors its status, number and link. Canceling or reissuing it happens in the Asaas
dashboard, and a replacement issued there is adopted.

### Payments: Invoice / Billing Profile / Gateway Event

Paid Plans are charged through a payment gateway (Asaas) behind an interface (`apps/billing/gateways/`, ADR-014). The
Owner fills the **Billing Profile** (legal name, CPF/CNPJ, billing email, address) before the first charge. Each
gateway charge is mirrored as an **Invoice** (`recurring` or `proration`). A paid change from Free or a trial is a
**pending change** until its Invoice is paid; a downgrade or cancellation is a **scheduled change** applied at the
period end. Webhooks are stored once as **Gateway Events** and processed by re-reading the payment from the gateway.

### Legal Document / Acceptance

The Terms of Use and the Privacy Policy are files of the repository (`apps/privacy/documents/`), published by the deploy as
immutable versions. A **relevant** version blocks every User until they accept it; a **minor** one only notifies them. An
**Acceptance** (`LegalAcceptance`) keeps the version, moment, language and IP, and is never edited. See
[Legal documents](./legal-documents.md).

### Data Export / Account Deletion

A User exports their own data as a ZIP (`DataExport`) and deletes their account alone (`DeletionRequest`). The deletion waits
7 days, in which signing in only allows to cancel or export. Then the account is **anonymized**: the `User` row stays as
"Deleted user" so that what belongs to the Organizations keeps its references, and no personal data is left. An Owner must
transfer the Organization first; Platform Staff must lose the platform role first.

### OrganizationProfile / OrganizationImage

Extended metadata for an organization. Profile holds website/description.
Images (LOGO, COVER) reference `StoredFile` records.

---

## Design Decisions

### Why session-based organization context?

JWT tokens are stateless and can't carry mutable server-side state. The
organization context needs to be verified against the database (is the user
still an active member?). The Django session provides a server-side store that
can be invalidated, rotated, and verified on every request.

### Why soft-delete?

- Preserves foreign key references (no cascading hard deletes)
- Enables undo/reactivate workflows
- Simplifies audit trails (`is_active` changes are tracked)
- Consistent pattern across all domain models

### Why 4-level role hierarchy?

Three levels (Admin, Manager, Member) were insufficient for the invitation
scoping problem: admins should invite managers and members, but only owners
should invite other admins. The 4-level hierarchy (Owner, Admin, Manager,
Member) provides clean separation of concerns.

### Why `gettext_lazy` everywhere?

User-facing strings (error messages, schema descriptions, choice labels, email
content) use `gettext_lazy` so they resolve per request language. This is not
aspirational: `LocaleMiddleware` negotiates the language from `Accept-Language`
(pt-BR/en) and the `locale/pt_BR` catalog covers the API surface. This is a
project-wide convention — every new user-facing string goes through
`gettext`/`gettext_lazy` so it is extractable by `makemessages`.

Anything evaluated at import time — class attributes, `Meta`, `AppConfig`,
`@extend_schema(...)` arguments (tags, descriptions, example names) — must use
`gettext_lazy` and must not be forced with `str()`, `.capitalize()`, f-strings
or `%`: forcing it freezes the text in whatever language is active when the
module is imported (the first request's), not the request's. Use
`django.utils.functional.lazy` or a lazy-aware helper (`capfirst`,
`format_lazy`) when the text needs transforming.

---

## Non-Goals

CrewForge is **not**:

- A finished end-user product: it is the base that SaaS products are built on, and product-specific features
  belong to those products
- An OAuth/OpenID Connect provider (consuming one, such as social login, is compatible)
- A file storage service (StoredFiles are attachments of the domain; content lives on local disk or S3-compatible object storage, [ADR-015](../../docs/adr/015-object-storage.md))
- A workflow engine or task scheduler
- A real-time communication system (no WebSockets)

CrewForge **is**:

- A multi-tenant SaaS foundation: each Organization is a tenant, and new products reuse its accounts, access control,
  plans, billing, audit trail and platform panel
- A Django REST API for organization management
- An invitation-based team management system
- A file management layer with granular permissions
- A reference implementation of organization-aware access control

---

## Analogies

| CrewForge concept | Real-world analogy |
|---|---|
| Organization | A company workspace (like Slack workspace) |
| Member | A user's membership in that workspace |
| Role | Permission level within the workspace |
| Team | A channel or project group within the workspace |
| Invitation | An email invite to join the workspace |
| StoredFile | A file uploaded to the workspace's drive |
