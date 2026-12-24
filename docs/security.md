# Security

This document defines CrewForge's security invariants, authentication flow,
cookie configuration, and threat model. Agents must follow these rules without
exception.

---

## Table of Contents

- [Authentication Flow](#authentication-flow)
- [Cookie Configuration](#cookie-configuration)
- [Security Invariants](#security-invariants)
- [Password Handling](#password-handling)
- [Token Management](#token-management)
- [Endpoint Security Model](#endpoint-security-model)
- [Security Logging](#security-logging)
- [Audit Trail](#audit-trail)
- [Production Infrastructure](#production-infrastructure)
- [Secrets Management](#secrets-management)

---

## Authentication Flow

User login is a **3-step process**:

1. **Authenticate the user:**
   ```
   POST /api/auth/token/
   Body: { "email": "...", "password": "..." }
   Response: { "access": "...", "refresh": "...", "user": {...} }
   ```

2. **List available organizations:**
   ```
   GET /api/accounts/organizations/
   Headers: Authorization: Bearer <access>
   Response: { "results": [{ "id": 1, "name": "...", ... }] }
   ```

3. **Set organization context:**
   ```
   POST /api/accounts/organizations/{id}/login/
   Headers: Authorization: Bearer <access>
   Response: { "user": {...}, "organization": {...}, "member": {...} }
   ```

**Critical:** Step 1 authenticates the user but does NOT establish the
organization context. Agents must not assume that obtaining a JWT alone
represents a fully logged-in user.

---

## Cookie Configuration

The organization context relies on the session cookie being sent from the SPA
to the API. This requires explicit CORS and SameSite configuration.

### Production Defaults (`config/settings/base.py`)

```python
CORS_ALLOW_CREDENTIALS = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_SECURE = True
AUTH_COOKIE_ACCESS_NAME = '__Host-access'
AUTH_COOKIE_REFRESH_NAME = '__Secure-refresh'
AUTH_COOKIE_SECURE = True
AUTH_COOKIE_SAMESITE = 'Lax'
```

### Local Development (`config/settings/local.py`)

```python
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
AUTH_COOKIE_ACCESS_NAME = 'access'
AUTH_COOKIE_REFRESH_NAME = 'refresh'
AUTH_COOKIE_SECURE = False
CSRF_TRUSTED_ORIGINS = ['http://localhost:4200', 'http://127.0.0.1:4200']
```

The `__Host-`/`__Secure-` prefixes require HTTPS, so development uses plain
names.

### Configuration Matrix

| Scenario | `SameSite` | Extra config |
|---|---|---|
| Same domain (`app.com/api`) | `Lax` or `None` | none |
| Subdomains (`app.com` + `api.app.com`) | `Lax` | `SESSION_COOKIE_DOMAIN=.app.com` |
| Different domains (`app.com` + `api.com`) | `None` | `CSRF_TRUSTED_ORIGINS=https://app.com` |

### Environment Variables

| Variable | Purpose | Default |
|---|---|---|
| `CORS_ALLOWED_ORIGINS` | Comma-separated allowed origins | — |
| `SESSION_COOKIE_SAMESITE` | `Lax` or `None` | `Lax` |
| `CSRF_COOKIE_SAMESITE` | `Lax` or `None` | `Lax` |
| `SESSION_COOKIE_DOMAIN` | Shared cookie domain | — |
| `CSRF_TRUSTED_ORIGINS` | Comma-separated CSRF origins | — |

**Rule:** `SameSite=None` requires `Secure=True` (HTTPS). Local dev (HTTP)
must use `SameSite=Lax` + `Secure=False` or the browser silently drops the
session cookie.

---

## Security Invariants

These rules are non-negotiable:

1. **Never commit secrets.** Use environment variables via `.env`.
2. **`SECRET_KEY`** must be set via `DJANGO_SECRET_KEY` env var. There is no
   fallback outside development: `production.py` — and `local.py` when
   `ENVIRONMENT` is not `local_development`/`devcontainer`/`test` — refuse to
   start without a key of at least 50 characters (`config/settings/checks.py`).
   `run.sh` exports `ENVIRONMENT=production` by default.
   JWTs are signed with `JWT_SIGNING_KEY` when set (same rules), else with the
   secret key.
3. **`ALLOWED_HOSTS`** must be restricted in production.
4. **`CSRF_COOKIE_SECURE`** and **`SESSION_COOKIE_SECURE`** are `True` by
   default. Only `local.py` relaxes these.
5. **Never log or return** passwords, tokens, or secrets in API responses.
6. **Passwords are always `write_only`** in serializers and handled via
   `set_password()`.
7. **Permission changes** are high-impact: always add tests and review carefully.
8. **Never put real secrets** in `example.env`. Use placeholder values only.
9. **Tenant scope is fail-closed.** `OrganizationScopedViewSetMixin` filters by the
   Organization of the caller's **active Member** (`get_member`), never by the raw
   `organization_id` left in the session; with no active Member the queryset is
   empty. Organizations are never listed or retrieved for anonymous callers or
   non-Members (`OrganizationViewSet` scopes every action but `create`).
10. **The Owner is protected.** No one, including the Owner, deletes the Owner
    Member or changes its role through the members API (`403`, security event
    `member.owner_protected`); ownership moves only through the transfer, by the Owner with the current password or by the platform.
11. **Identity belongs to the User.** Member update never writes the nested User;
    only the User changes their own profile (`/api/accounts/users/me/`).
12. **A pending legal acceptance closes the API.** `ImpersonationAuthentication` refuses
    the signed-in User (never the impersonated one) on every route outside
    `ALLOWED_WHILE_PENDING` (`apps/privacy/account_states.py`) with 403, never 401.
    A view with its own authentication, or a new public route, fails
    `apps/privacy/tests/test_account_states.py` until it is decided there. An Owner keeps the login, the Member list and the
    ownership transfer of their Organizations.
13. **A scheduled deletion closes the account.** The same check refuses every route outside
    `ALLOWED_WHILE_DELETION_SCHEDULED`, before the acceptance. The request ends every session and impersonation, and only the
    User or a platform `admin` cancels it.
14. **Exports are private.** The file is served only to its requester, never during an impersonation, with `no-store`; each
    download is an Audit Event. No secret, invitation key or data of other people goes into it.

---

## Password Handling

- Passwords are never serialized in read operations (`write_only=True`).
- Passwords are set via `user.set_password()` (Django's hashing).
- Password reset uses a 2-step flow:
  1. `POST /api/auth/password/reset/` — sends email with `uid` + `token`
  2. `POST /api/auth/password/reset/confirm/` — with `uid`, `token`, `new_password`
- Signup (also signup by invitation key), reset confirm and change password run
  Django's `AUTH_PASSWORD_VALIDATORS` (`validate_new_password` in
  `apps/accounts/serializers/user.py`); the signup password is required.
- The reset request answers the same message whether or not the email exists
  (no user enumeration); the email is sent asynchronously.

## Email Verification

- `User.email_verified_at` records when the user proved access to the email.
  Signup users start unverified and get a link
  (`apps/accounts/utils/email_verification.py`; token hash includes the email
  and the verification date, so links die after use or email change).
  Invitation-link signups are verified on creation; changing the email resets it.
- Verification emails are limited to one per user every 5 minutes
  (`EMAIL_VERIFICATION_COOLDOWN_SECONDS`, `User.email_verification_sent_at`), so
  resend and email changes cannot be used to spam inboxes.
- Stored file responses expose the owner as id/username/name only (no email).
- Invitations are matched by email **only for verified users**
  (`filter_received_by_user`, `InvitationAcceptDeclinePermission`), so
  registering someone else's address does not expose or accept their
  invitations.

---

## Token Management

- JWT access tokens are used for API authentication.
- Browsers use **HttpOnly cookies** (`JWTCookieAuthentication`,
  `apps/accounts/authentication.py`): an `Authorization` header wins; otherwise
  the access cookie authenticates and Django CSRF is enforced for unsafe
  methods. Cookie mode (`X-Auth-Transport: cookie`, or a request authenticated
  by cookie) never returns tokens in response bodies; a refresh read from the
  cookie never does either. Cookies: `__Host-access` (path `/`) and
  `__Secure-refresh` (path `/api/auth/`), HttpOnly, Secure, `SameSite=Lax`.
- Access tokens live 15 minutes by default (`ACCESS_TOKEN_LIFETIME`).
- Behind a TLS-terminating proxy, cookie-mode CSRF needs Django to see HTTPS:
  set `SECURE_PROXY_SSL_HEADER=True` and forward the original
  `X-Forwarded-Proto`, or set `CSRF_TRUSTED_ORIGINS` to the public origin.
- Changing or resetting the password calls `revoke_sessions`: every access token
  issued before it stops working and every refresh token is blacklisted. Password
  change then issues fresh cookies to the current browser session; bearer
  clients sign in again.
- **Blocking and revocation** (platform admin actions, ADR-009, ADR-010): every token carries the User's
  `token_version` as the claim `tv` (`apps/accounts/tokens.py` › `VersionedRefreshToken`, the only class allowed to
  mint tokens — a test scans the code). `JWTCookieAuthentication.get_user` first treats a token whose `tv` differs from
  `User.token_version` as invalid (a missing claim counts as 0; a stale cookie is ignored, so logout and public routes
  keep working), then refuses a blocked User with `401 ACCOUNT_BLOCKED` (bearer and cookie paths). Block, end sessions,
  force password reset, password reset and password change call `revoke_sessions` (`apps/accounts/utils/sessions.py`):
  `token_version + 1` and `sessions_revoked_at = now` in one update, plus every refresh token blacklisted. Revocation
  is exact: a token minted in the same second before it is refused, one minted after it works. Sign-in and refresh use
  `USER_AUTHENTICATION_RULE = user_authentication_rule`: only after the password (or refresh token) is accepted does a
  blocked account get `ACCOUNT_BLOCKED`; a wrong password keeps the generic error (no account enumeration).
- **View as a user** (ADR-009, BR-26…BR-35): `apps.platform.authentication.ImpersonationAuthentication` (the default
  authentication class; it extends `JWTCookieAuthentication`, so `apps/accounts` never imports `apps/platform`) reads
  `impersonation_id` from the staff member's Django session and, for an active `Impersonation` of that staff member,
  returns the target as `request.user` and sets `request.impersonator`. It is also the single read-only enforcement
  point: unsafe methods are refused with `403 READ_ONLY_IMPERSONATION` unless the resolved view is the Organization
  login, logout or the exit route, so no view can forget a permission class. Expired sessions, blocked or deleted
  targets and staff who lost their platform role end the impersonation on the next request (`403 IMPERSONATION_ENDED`).
  One active impersonation per staff member (partial unique constraint); logout ends it through `user_logged_out`.
- **Suspended Organizations** (BR-11): `get_organization` / `get_member` ignore them, and
  `OrganizationScopedRequestMixin.check_permissions` refuses a request whose session Organization is suspended with
  `403 ORGANIZATION_SUSPENDED`, dropping it from the session, before any permission runs. The status query runs only
  when the request has no Member (`get_member` is memoized per request, User and Organization). User-level actions are
  exempt through `organization_context_exempt_actions` (Organization list/create/login, received invitations, accept,
  decline, signup by invitation), together with their `filter-options` / `form-options` routes; the Organization login and invitation acceptance refuse suspended Organizations
  themselves.
- **NFS-e:** the reason of a failed issue (`Invoice.nfse_error`) and the `failed` status reach Platform Staff only; the
  Organization serializer shows `processing`. Logs carry the Invoice id, never tax data. The fiscal settings
  (`ASAAS_NFSE_*`) live in the environment and production refuses to start with `BILLING_NFSE_ENABLED` and one missing.
- **Billing state** (ADR-017, behind `BILLING_DELINQUENCY_ENABLED`): the same `check_permissions` calls
  `refuse_billing_state` right after the manual suspension, which always wins. `restricted` refuses unsafe methods with
  `403 BILLING_RESTRICTED`; `suspended` refuses everything with `403 BILLING_SUSPENDED` and drops the context of everyone but
  the Owner. Every Organization-scoped view is covered; only the billing views set `billing_state_exempt`
  (`test_enforcement.py` walks the URLs and fails on a view outside the mixin or an unexpected opt-out). `authorize()` allows
  only the billing actions while suspended. The refusals carry no billing data, because every Role receives them.
- Organization login rotates the session key (`cycle_key`) to prevent session
  fixation.
- Login, signup and password reset use the `auth` throttle scope; refresh uses
  `auth_refresh`.
- Refresh tokens are rotated on every refresh (`ROTATE_REFRESH_TOKENS=True`).
- Old refresh tokens are blacklisted after rotation.
- Logout blacklists the current refresh token and flushes the session.
- Token obtain endpoint: `POST /api/auth/token/`
- Token refresh endpoint: `POST /api/auth/token/refresh/`
- Token verify endpoint: `POST /api/auth/token/verify/`

---

## Endpoint Security Model

### Authentication Levels

| Level | Description | Example |
|---|---|---|
| `AllowAny` | No authentication required | Signup, Swagger UI |
| `IsAuthenticated` | JWT required, no org context | Token endpoints |
| `IsActiveMember` | JWT + active member in session | Most list endpoints |
| `OrganizationScopedPermission` | JWT + active member + org match | Object-level access |
| `IsPlatformStaff` / `IsPlatformAdmin` | JWT + `User.platform_role` (`support`/`admin` or `admin`), **no** org context | `/api/platform/` ([ADR-009](../../docs/adr/009-platform-access-outside-organization-context.md)) |

The platform role is granted only with `manage.py set_platform_role <user> <none|support|admin>` or the Django admin;
every change is an account Audit Event (`user.platform_role_changed`). `is_superuser` grants nothing inside an
Organization: Organization permissions follow the Member's Role only. Organization status and suspension fields are
read-only for Organization endpoints, and the internal suspension reason is never serialized to Members.

### Role-Based Access

| Action | Owner | Admin | Manager | Member |
|---|---|---|---|---|
| Read org resources | ✅ | ✅ | ✅ | ✅ |
| Create resources | ✅ | ✅ | ✅ | ✅ |
| Update own record | ✅ | ✅ | ✅ | ✅ |
| Update any member | ✅ | ✅ | ❌ | ❌ |
| Delete members | ✅ | ✅ | ❌ | ❌ |
| Manage invitations | ✅ | ✅ | ❌ | ❌ |
| Manage teams | ✅ | ✅ | ✅ | ❌ |
| Modify org settings | ✅ | ❌ | ❌ | ❌ |

### Plan Gates

`authorize()` (`apps/accounts/access.py`) also asks the Plan for the actions in `FEATURE_REQUIRED` (Audit), and
`billing.services.ensure_within_limit` refuses creations over a limit with `403 PLAN_LIMIT_REACHED`
([ADR-013](../../docs/adr/013-plans-and-entitlements.md)). Order of checks: authentication → Organization context →
Role → payload validation → Plan limit, so a Role without the permission never learns the usage. A missing
Subscription fails closed to the free Plan. Platform endpoints ignore Plans.

### Payments

- **No card data** reaches CrewForge: every charge is paid on the Asaas invoice page
  ([ADR-014](../../docs/adr/014-payment-gateway.md)).
- **Webhook** `/api/billing/webhooks/asaas/` is the one endpoint outside JWT and the Organization context besides the
  platform: `AsaasWebhookAuthentication` compares the `asaas-access-token` header with `ASAAS_WEBHOOK_TOKEN` in
  constant time (401 otherwise; an unset token refuses everything). It only stores the event; processing re-reads the
  payment from Asaas with our key, so a forged event changes nothing.
- **Owner-only writes:** `Action.BILLING_MANAGE` (OWNER). ADMIN reads without payment links and with a masked tax id.
- **Personal data:** the Billing Profile holds CPF/CNPJ, email and address. They are never logged; the
  `billing.profile.updated` audit event carries field names only; the Django admin shows the masked tax id.
- **Secrets:** `ASAAS_API_KEY` and `ASAAS_WEBHOOK_TOKEN` live only in the environment; production refuses the fake
  gateway and missing secrets at startup.

### Cross-Org Isolation

Accessing another organization's resources returns **404** (not 403) because
`OrganizationScopedViewSetMixin` filters the queryset before the view executes.
This prevents resource enumeration. The same applies to Organizations themselves
and to Organization images; the stored-file list shows only the caller's own
files and the current Organization's files (a PUBLIC file is still served by
uuid to anyone).

### Default Permission

`DEFAULT_PERMISSION_CLASSES` is `IsAuthenticated`: a view without explicit
`permission_classes` is closed. Public endpoints must declare `AllowAny`, and
`apps/generics/tests/test_default_permissions.py` pins the list of public
routes — adding one requires updating that allowlist on purpose.

### Diagnostics Endpoint

`GET /api/accounts/session/config/` is public and sets the CSRF cookie. It only
returns cookie, CORS and debug diagnostics when `DEBUG=True`.

### API Docs and Admin

- `/api/schema/`, `/api/schema/swagger-ui/` and `/api/schema/redoc/` use
  `ApiDocsPermission` (`apps/generics/permissions.py`): public when
  `API_DOCS_PUBLIC=True`, or when it is unset and `DEBUG=True`; otherwise only
  staff users (Django admin session or JWT) can read them.
- The Django admin is served at `ADMIN_URL` (default `admin/`). The Frontend
  nginx only forwards `/api/`, so the admin is not reachable through the public
  proxy; expose it only on an internal network or VPN.

### Stored Files

- Uploads are limited by `STORED_FILE_MAX_SIZE`: `UploadSizeLimitMixin` rejects
  an oversized `Content-Length` after authentication and before parsing, and
  `MaxSizeUploadHandler` (first in `FILE_UPLOAD_HANDLERS`, so it also covers
  the admin) stops storing a file as soon as it passes the limit; the
  serializers then report it as too large (`UploadTooLargeMixin`). The type is detected from the file bytes
  (`apps/accounts/utils/files.py`); the extension must match.
- `StoredFile.save()` recomputes `content_type` from the bytes whenever the file
  is replaced, so the stored type never goes stale.
  Allowed types: `STORED_FILE_ALLOWED_CONTENT_TYPES`; organization images only
  accept `STORED_FILE_IMAGE_CONTENT_TYPES` (raster images).
- Downloads are attachments unless the type is in
  `STORED_FILE_INLINE_CONTENT_TYPES` (raster images). Every file response sets
  `X-Content-Type-Options: nosniff` and `Content-Security-Policy: sandbox;
  default-src 'none'`, so an uploaded file can never run script on the API
  origin.

---

## Security Logging

Authentication events go to the `security` logger
(`apps/accounts/utils/security_log.py`), one line per event in `key=value`
form, also attached to the record as `security_event` for structured handlers.
Records carry the event, `user_id` (when known), the client `ip` and
event-specific ids — never emails, passwords or tokens.

| Event | Level | Persisted |
|---|---|---|
| `auth.login.succeeded` / `auth.login.failed` | INFO / WARNING | Yes |
| `auth.throttled` (with `scope`) | WARNING | No |
| `auth.refresh.rejected` | WARNING | No |
| `auth.logout`, `auth.signup` | INFO | Yes |
| `auth.password.changed` / `auth.password_change.failed` | INFO / WARNING | Yes |
| `auth.password_confirmation.failed` (export, account deletion, ownership transfer) | WARNING | No |
| `auth.password_reset.requested` / `.completed` / `.failed` | INFO / INFO / WARNING | Yes |
| `auth.email.verified` / `auth.email_verification.failed` | INFO / WARNING | Yes |
| `organization.login`, `invitation.accepted`, `member.readmitted` | INFO | Yes |
| `account.blocked_sign_in` | WARNING | No |
| `organization.suspended_context_refused` (with `organization_id`) | INFO | No |
| `billing.write_refused` (with `organization_id` and `status`; every request while `suspended`) | INFO | No |
| `impersonation.started` / `impersonation.ended` / `impersonation.expired` | INFO | No (the account events are recorded separately) |

**Persisted** events are also stored as Audit Events (`apps/audit`) whenever the event name
is an `AuditActionChoices` value: account events (`auth.*`) with no Organization and the
User as `subject_user` (shown in `GET /api/accounts/users/me/activity/`), Organization
events with the Organization. A failed sign-in is linked to the targeted account when the
username exists — in the database only; the log line keeps `user_id` empty. Extra fields
go to the event `metadata`, never `email`, `username`, `password` or `token`. Failure
events must be logged outside any transaction that is rolled back, or they are lost.

## Audit Trail

Business writes are recorded by `record_audit_event` (`apps/audit/services.py`) in the
**same transaction** as the write: a rolled-back write leaves no event, and a failed event
write fails the request. Standard ViewSet writes are declared per ViewSet with
`audit_actions` (see [architecture](./architecture.md#viewset-attributes)); custom actions
(`send-email`, `accept`, `decline`, profile update) call the service explicitly.

- Audit Events are append-only: no write endpoints, `save()` refuses updates and `delete()`
  refuses deletion; the admin is read-only.
- **Anonymization:** the only update paths are `AuditEventQuerySet.anonymize_user`, `anonymize_file` (names of their
  private files) and `expire_access_records`. The first replaces the name and email of a deleted
  User by a neutral label, matched by id, and removes their IPs; in the events of other people it looks only for emails the User
  proved to own. With `ACCESS_RECORD_RETENTION_DAYS`, sign-in events keep the
  IP until the period ends.
- Snapshots exclude `password`, `key`, `token`, `last_login`, `session_key` and bookkeeping
  fields (`id`, `is_active`, timestamps, `created_by`/`updated_by`); Invitations also exclude `key` and `last_email_sent_at`; the profile never stores
  email values.
- Organization events are readable by OWNER and ADMIN (`has_audit_access`) of that
  Organization only, when its Plan includes `audit`; account events only by their `subject_user`. IPs are personal
  data.
- **Retention purge:** `AuditEventQuerySet.purge_organization_events` is the only deletion path. The daily
  `apps.billing.tasks.purge_audit_events` deletes Organization events older than the Plan's `audit_retention_days`
  (never account events, never with a `null` retention). It runs only when `AUDIT_RETENTION_PURGE_ENABLED` is true;
  production keeps it off until the deploy counts are reviewed and a backup exists.

The level is set by `SECURITY_LOG_LEVEL` (default `INFO`); the handler writes to
stderr, so the container logs collect it.

The client IP is resolved like the throttles (DRF `get_ident`): set
`NUM_PROXIES` to the number of trusted proxies in front of the API (1 behind
the Frontend nginx). Without it, a client-supplied `X-Forwarded-For` is
trusted, which lets a client dodge the `auth` throttle and fake its logged IP.

---

## Production Infrastructure

The `docker-compose.yml` of this repository is for development only: it
mounts the source code, runs `runserver`, starts Mailpit and publishes ports
on `127.0.0.1`. A production deployment must:

- Expose only the Frontend nginx (HTTPS at the edge). PostgreSQL, Redis,
  Flower and the API port stay on a private network with no published ports.
- Run with `DJANGO_SETTINGS_MODULE=config.settings.production`,
  `ENVIRONMENT=production`, a 50+ character `DJANGO_SECRET_KEY`, a restricted
  `ALLOWED_HOSTS`, `SECURE_PROXY_SSL_HEADER=True` and `NUM_PROXIES` matching
  the proxy chain (`production.py` refuses to start without `NUM_PROXIES`).
- Keep HSTS at one year (`SECURE_HSTS_SECONDS=31536000`, the default) once
  HTTPS works on every subdomain; enable `SECURE_HSTS_PRELOAD` only after
  deciding to submit the domain to the preload list.
- Protect Flower with `FLOWER_BASIC_AUTH` (the compose refuses to start it
  without one) and keep it internal.
- Use strong, unique credentials for PostgreSQL, Redis and SMTP.

Dependencies are checked by Dependabot (`.github/dependabot.yml`: uv and GitHub
Actions) and by `pip-audit` in CI, which fails the build on a known
vulnerability. The Dockerfile base images use floating tags, so they get updates
on rebuild rather than through Dependabot.

---

## Secrets Management

| Secret | Storage | Notes |
|---|---|---|
| `DJANGO_SECRET_KEY` | `.env` file | Never commit real value; required (50+ chars) outside local/test |
| `JWT_SIGNING_KEY` | `.env` file | Optional; signs JWTs (50+ chars) |
| `POSTGRES_PASSWORD` | `.env` file | Docker compose reads from `.env` |
| `FLOWER_BASIC_AUTH` | `.env` file | `user:password` for Flower; required to start it |
| `SENTRY_DSN` | `.env` file | Empty = disabled |
| `FROM_MAIL` | `.env` file | Email sender address |
| `SELF_URL` | `.env` file | Required for file download URLs |
| `FRONTEND_URL` | `.env` file | Required for invitation links |

**Rule:** `example.env` must contain only placeholder values. Real secrets
must never appear in committed files.
