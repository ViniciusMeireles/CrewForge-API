# Reliability

This document defines CrewForge's reliability contracts: error handling,
performance guidelines, caching, logging, and observability.

---

## Table of Contents

- [Error Handling](#error-handling)
- [Error Response Format](#error-response-format)
- [Performance Guidelines](#performance-guidelines)
- [Database Transactions](#database-transactions)
- [Caching](#caching)
- [Health Probes](#health-probes)
- [Logging](#logging)
- [Sentry Integration](#sentry-integration)
- [Object Storage](#object-storage)
- [Housekeeping](#housekeeping)
- [Rate Limiting](#rate-limiting)

---

## Error Handling

### Rules

- Never catch bare `Exception`. Catch specific exception types
  (`IOError`, `FileNotFoundError`, `ValueError`, `ObjectDoesNotExist`, etc.).
- Always verify that objects returned by helper functions are not `None` before
  accessing attributes (e.g., `get_member(request)` may return `None`).
- Use Django's built-in exceptions (`Http404`, `PermissionDenied`) for HTTP
  error responses instead of raising generic exceptions.
- Never expose stack traces in production (`DEBUG=False`).
- For permission denied, return 403.
- For resources not found, return **404** (not 403) to avoid resource enumeration.

---

## Error Response Format

All API errors use a standardized JSON envelope implemented by
`apps/generics/exceptions.crewforge_exception_handler`:

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Human readable description",
    "details": {"field": "specific error"}
  }
}
```

`message` and `details` values follow the request `Accept-Language`
(`pt-BR`/`en`, default `en`); `code` and `details` keys are never translated.

### Error Codes

| Error code | HTTP status | `details` |
|---|---|---|
| `VALIDATION_ERROR` | 400 | Per-field dict |
| `AUTHENTICATION_ERROR` | 401 | `null` |
| `PERMISSION_DENIED` | 403 | `null` |
| `ACCOUNT_DELETION_SCHEDULED` | 403 | `null` |
| `NOT_FOUND` | 404 | `null` |
| `PARSE_ERROR` | 400 | `null` (malformed body) |
| `METHOD_NOT_ALLOWED` | 405 | `null` |
| `NOT_ACCEPTABLE` | 406 | `null` |
| `UNSUPPORTED_MEDIA_TYPE` | 415 | `null` |
| `THROTTLED` | 429 | `null` |
| `INTERNAL_ERROR` | 500 | `null` |

---

## Performance Guidelines

### Database Queries

- Add `select_related` for `ForeignKey`/`OneToOneField` in viewset querysets
  to avoid N+1 queries.
- Add `prefetch_related` for `ManyToManyField` in viewset querysets.
- Example:
  ```python
  queryset = Member.objects.select_related('user', 'organization').all()
  ```

### Indexes

- Add `db_index=True` or `Meta.indexes` for fields used in frequent lookups,
  filters, or unique constraints (e.g., `slug`, `email`, `key`).
- Composite indexes should be defined in `Meta.indexes` for fields often
  queried together.

### When to Optimize

- Profile before optimizing; do not add indexes or caching speculatively.
- Cache configuration will be documented in `specs/` when implemented.

---

## Database Transactions

- Use `@transaction.atomic` for operations requiring multi-model consistency.
- For bulk operations, consider `transaction.on_commit()`.
- Always check `connection.atomic_blocks` in sensitive contexts.
- Avoid unnecessary transactions in read-only operations.

---

## Caching

The default cache is Redis (`CACHE_URL`; without it, database 1 of the `CELERY_BROKER_URL` server), shared
by every process, so throttle counters and cooldowns hold across Gunicorn workers
and Celery. Tests use `LocMemCache`. Database connections are reused for
`CONN_MAX_AGE` seconds (default `60`) with health checks.

Response caching is not used yet. When it is:

- Add cache only after profiling identifies bottlenecks.
- Implement cache invalidation on model changes.
- Cache key naming: `crewforge:{app}:{model}:{action}:{identifier}`

### TTL Guidelines

| Data type | TTL |
|---|---|
| List endpoints | 5-15 min |
| Detail endpoints | 5 min |

### Rules

- Never cache sensitive data (passwords, tokens).
- Target cache hit ratio > 80% for hot data.

---

## Health Probes

`HealthCheckMiddleware` (after `RequestIdMiddleware`, before host validation
and the HTTPS redirect) answers two unauthenticated `GET` probes:

| Path | Checks | Response |
|---|---|---|
| `/healthz` | The process answers | `200 {"status": "ok"}` |
| `/readyz` | `SELECT 1` and a cache write read back | `200 {"status": "ok"}` or `503 {"status": "unavailable"}` |

They reveal nothing else, are never throttled and accept any `Host`, so the
image `HEALTHCHECK` and orchestrators can call `127.0.0.1:8000`.

---

## Logging

Django logs one JSON object per line on stdout (`apps.generics.logging.JsonFormatter`):

```json
{"timestamp": "2026-10-30T01:16:01+00:00", "level": "WARNING", "logger": "django.request",
 "message": "Unauthorized: /api/accounts/invitations/999/", "request_id": "smoke-6", "status_code": 401}
```

Extra attributes (`extra={...}`, such as `security_event`) become keys, and
exceptions go under `exception`; extras never override the core keys. Celery
keeps this root logger (`CELERY_WORKER_HIJACK_ROOT_LOGGER = False`). Gunicorn's
own process and access lines keep Gunicorn's format (they do not start with `{`).

### Request ID

`RequestIdMiddleware` keeps an incoming `X-Request-ID` that matches
`[A-Za-z0-9._-]{1,64}` (whole value), otherwise generates a UUID. It echoes the id in the
response and adds it to every log line of the request (`request_id`), including
the `django.request` lines written after the middleware chain returns.

### Standards

- Use `logging.getLogger(__name__)` for all loggers.
- Never log passwords, tokens, or sensitive data.
- Client errors (4xx) log no traceback; the exception handler logs a traceback
  only for 5xx responses.
- Authentication events use `log_security_event()` (`security` logger); see
  [`security.md`](./security.md#security-logging).
- Levels: `LOG_LEVEL` (root, default `INFO`) and `SECURITY_LOG_LEVEL`.

### Log Levels

| Level | Use case |
|---|---|
| `DEBUG` | Query strings, debug variables |
| `INFO` | CRUD operations, login/logout |
| `WARNING` | Unexpected but non-critical situations |
| `ERROR` | Treated exceptions (reach Sentry when enabled) |
| `CRITICAL` | Critical failures (Sentry + alert) |

---

## Sentry Integration

Optional. `config/settings/observability.py` `init_sentry()` runs from the
production settings and initializes Sentry only when `SENTRY_DSN` is set:

- `data_collection` turns off every category that can carry personal data: user identity, cookies, request headers, HTTP bodies, URL query parameters and SQL query data (sentry-sdk 3 replaced `send_default_pii`);
- `SENTRY_ENVIRONMENT` and `SENTRY_RELEASE` (for example the image tag) tag events;
- unhandled exceptions and `ERROR` log records are reported; empty DSN = disabled.

---

## Object Storage

StoredFile content goes to local disk or S3-compatible buckets (`STORED_FILE_STORAGE`, [ADR-015](../../docs/adr/015-object-storage.md)).

| Situation | Behavior |
|---|---|
| Bucket unavailable on StoredFile creation | The request fails (500); no StoredFile is created |
| Object removal after soft-delete, hard delete or replacement fails | Logged as `stored_file.object_remove_failed` (UUID, key); the request succeeds and the object stays as an orphan |
| Copy fails when the viewing permission crosses `PUBLIC` | Logged as `stored_file.object_move_failed`; the request fails and nothing is saved |
| Incomplete object storage settings | `production.py` refuses to start, naming the missing setting |
| A file stops being `PUBLIC` | The object moves to the private bucket; public objects are cached for at most 60 s (`Cache-Control: public, max-age=60`), so an edge cache may serve the old public URL for up to a minute |

Removals run in `transaction.on_commit`, so a rolled-back request never deletes content. `manage.py stored_files_migrate --to=object|disk [--dry-run]` copies content between disk and buckets, verifies size and SHA-256, reports missing sources and orphans, never deletes from the source, and exits 1 on a verification failure.

---

## Housekeeping

Celery beat (`CELERY_BEAT_SCHEDULE` in `config/settings/base.py`) runs:

| Task | Command | Schedule |
|---|---|---|
| `apps.accounts.tasks.flush_expired_tokens` | `flushexpiredtokens` | daily 03:00 |
| `apps.accounts.tasks.clear_sessions` | `clearsessions` | daily 03:15 |
| `apps.accounts.tasks.expire_invitations` | `expire_invites` | hourly |
| `apps.privacy.tasks.expire_exports` | — | hourly at :50 |
| `apps.privacy.tasks.run_due_deletions` | — | daily 05:00 |

**Data exports** run in Celery with a soft limit of 1 hour. A failed one is marked and notified, and an export lost with its
worker is failed after 2 hours. An expired file is removed before its row, so a storage error is retried on the next run.

**Account deletions** ([ADR-018](../../docs/adr/018-anonymization-and-purge.md)) are queued one task per account, under a
PostgreSQL advisory lock. A run that stops keeps the request in `processing` and starts over on the next day; every step can
be repeated and the `User` row is erased last. Watch these logs:

| Log | Meaning |
|---|---|
| `privacy.deletion.failed` | One run stopped: `deletion_id`, `step`, `error` |
| `privacy.deletion.refused` | The User became an Owner or got a platform role: the request stays scheduled |
| `privacy.deletions.summary` | Daily: `completed`, `failed`, `overdue`, `enabled`. It is an ERROR when a request is more than one day late |

`PRIVACY_DELETIONS_ENABLED=False` stops new runs. After restoring a backup, run `manage.py reapply_deletions [--dry-run]`
before the services start: it repeats the deletions listed in `private/deletion-ledger/` of the storage.

`send_email` retries failures to reach the SMTP server (`SMTPConnectError`,
refused connection, DNS) up to 3 times with backoff; failures after the session
started are not retried, so a message the server may have accepted is never sent twice. It refuses email classes outside `ALLOWED_EMAIL_MODULES`.

---

## Rate Limiting

### Invitation Email Cooldown

The `POST /api/accounts/invitations/{id}/send-email/` endpoint enforces a
60-second cooldown between email sends:

| Condition | Response |
|---|---|
| Within cooldown | `429` with `retry_after_seconds` |
| Expired invitation | `400` |
| Already accepted | `400` |
| Success | `200` |

### General Rate Limiting

Rate limiting configuration is planned for future implementation. When
implemented, follow:

- Use Django REST Framework's throttling classes
- Configure per-user and per-organization limits
- Return `429` with `Retry-After` header
