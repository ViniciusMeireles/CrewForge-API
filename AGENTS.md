# AGENTS.md

## Purpose

CrewForge is a Django REST API for organization-aware access control.

- **Organizations**, **members**, **invitations**, **teams**, **files** (local disk or S3-compatible buckets, [ADR-015](../docs/adr/015-object-storage.md)), **audit trail**, **in-app notifications** (`apps/notifications/`, [ADR-016](../docs/adr/016-in-app-notifications.md)), **plans, limits and payments** (`apps/billing/`, [ADR-013](../docs/adr/013-plans-and-entitlements.md), [ADR-014](../docs/adr/014-payment-gateway.md)), **legal documents and their acceptance, data export, account deletion** (`apps/privacy/`, [ADR-018](../docs/adr/018-anonymization-and-purge.md))
- Organization context via session (`organization_id`) — JWT alone is NOT enough
- Platform panel (`/api/platform/`, `apps/platform/`): staff-only, JWT + `User.platform_role`, the one exception to the Organization context ([ADR-009](../docs/adr/009-platform-access-outside-organization-context.md))
- Role hierarchy: Owner > Admin > Manager > Member

See [`docs/product-sense.md`](./docs/product-sense.md) for domain model and design beliefs.

---

## Stack

Python ≥3.14, Django, DRF, django-filter, simplejwt, drf-spectacular, django-storages (S3),
PostgreSQL, uv, Docker, Gunicorn, Ruff, pytest + factory-boy, gettext
(`makemessages`/`compilemessages`; `make l_test` compiles `locale/pt_BR` first).

---

## Authentication Flow

1. `POST /api/auth/token/` — authenticate user (JWT)
2. `GET /api/accounts/organizations/` — list orgs
3. `POST /api/accounts/organizations/{id}/login/` — set session context

Agents must NOT assume JWT alone is sufficient.

---

## Documentation Map

| Document | Description |
|----------|-------------|
| [`docs/architecture.md`](./docs/architecture.md) | Layered architecture, naming conventions, code organization |
| [`docs/product-sense.md`](./docs/product-sense.md) | Design beliefs, domain model, non-goals |
| [`docs/security.md`](./docs/security.md) | Auth flow, cookie rules, security invariants |
| [`docs/reliability.md`](./docs/reliability.md) | Error handling, performance, caching, logging |
| [`docs/quality.md`](./docs/quality.md) | Coverage targets, quality gates, debt tracking |
| [`docs/frontend-integration-guide.md`](./docs/frontend-integration-guide.md) | Consuming the API from SPA frontends |
| [`docs/legal-documents.md`](./docs/legal-documents.md) | Publishing a version of the Terms of Use or the Privacy Policy |
| [`docs/patterns/`](./docs/patterns/) | Design patterns (structural, behavioral, creational, architectural) |
| [`docs/exec-plans/`](./docs/exec-plans/) | Execution plans, tech debt tracker |
| [`docs/design-docs/index.md`](./docs/design-docs/index.md) | Past architectural decisions with rationale |
| [`docs/references/`](./docs/references/) | LLM-friendly library references |
| [`specs/`](./specs/) | Feature specs and plans |
| [`.github/git-commit-instructions.md`](./.github/git-commit-instructions.md) | Commit conventions |

---

## Non-Negotiable Rules

- Do NOT replace organization-context login with JWT-only assumptions.
- Do NOT switch to SQLite; tests and config are built around PostgreSQL.
- Do NOT bypass existing permission classes when adding new actions.
- Do NOT add comments to code unless explicitly asked.
- Follow MRO: `OrganizationScopedViewSetMixin` → options mixins → `ModelViewSetMixin` → `viewsets.ModelViewSet`.
- New write actions declare `audit_actions` (or call `record_audit_event`) so they land in the audit trail.
- Import generics from `apps/generics/`, not from `apps/accounts/`.
- Permission changes are high-impact: always add tests.
- New public routes are added to `ALLOWED_WHILE_PENDING` (`apps/privacy/account_states.py`); never edit a published legal document.
- New relations to `User` are declared in `apps/privacy/purge_registry.py`, and the anonymization handles their personal data.
- Never commit secrets or put real values in `example.env`.

---

## Definition Of Done

- Code follows existing app boundaries and naming conventions.
- Permissions and organization scoping preserved.
- Tests cover happy path, auth, permissions, inactive, cross-org.
- `make l_format_code` passes.
- `make l_typecheck` passes.
- `make l_test` passes.
- `make l_spectacular` passes (if API changed).
- Migrations created and reviewed (if models changed).
- [`docs/frontend-integration-guide.md`](./docs/frontend-integration-guide.md) updated (if request/response changed).

---

## Required Checks

```bash
make check           # every quality check of CI
make l_format_code   # ruff check + format
make l_typecheck     # mypy
make l_test          # pytest
make l_spectacular   # schema (if API changed)
```

---

## Commit Conventions

Emoji + type prefix. Max 4 words after prefix.

| Type | Emoji | Prefix |
|------|-------|--------|
| Feature | ✨ | `feat` |
| Bug fix | 🐛 | `fix` |
| Docs | 📚 | `docs` |
| Tests | 🧪 | `test` |
| Refactor | ♻️ | `refactor` |
| Chore | 🔧 | `chore` |
| Cleanup | 🧹 | `cleanup` |
| Removal | 🗑️ | `remove` |

Example: `✨ feat: add login page`

See [`.github/git-commit-instructions.md`](./.github/git-commit-instructions.md) for full details.

---

## Agent Skills

| Skill | Purpose |
|-------|---------|
| `scaffold-resource` | Generate complete Django resource (12-step checklist with grilling) |
| `scaffold-permission` | Generate permission class with role-based checks |
| `scaffold-test-matrix` | Generate 8 test files covering 19 scenarios |
| `tdd` | Test-driven development with red-green-refactor loop |
| `code-review` | Review generated code against CrewForge standards (architecture, permissions, tests, naming) |

Skills are in `.agents/skills/`. Reference templates in `references/` subdirectories.
