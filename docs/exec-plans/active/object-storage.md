# Execution Plan: Object Storage for Stored Files

## Table of Contents

- [Status](#status)
- [Context](#context)
- [Goal](#goal)
- [Approach](#approach)
- [Progress Log](#progress-log)
- [Decisions](#decisions)
- [Done Criteria](#done-criteria)

---

## Status

- [x] Active
- [ ] Completed
- [ ] Cancelled

---

## Context

StoredFile content lives on the API host's disk, which blocks horizontal scaling and leaves orphaned content.
Specs: `specs/object-storage/` (product Ready, tech Approved 2026-12-23, test plan), API spec
[`specs/object-storage.md`](../../../specs/object-storage.md), [ADR-015](../../../../docs/adr/015-object-storage.md).

---

## Goal

StoredFile content in two S3-compatible buckets (R2 in production, MinIO locally), redirects to 5-minute signed URLs
after the existing permission checks, objects removed and moved with their StoredFile, and a two-way migration
command, with local disk still available by configuration.

---

## Approach

### Phase 1: Settings and routing storage

- [ ] `django-storages[s3]`, settings, startup checks, `example.env`
- [ ] `StoredFileStorage` with tests (`test_storage.py`)

### Phase 2: Model and lifecycle

- [ ] Area prefix, `file_url`, callable storage on `StoredFile.file` + state migration
- [ ] Remove on replace / inactivate / `post_delete`; move on area change (`test_storage_lifecycle.py`)

### Phase 3: Download endpoint

- [ ] 302 in object mode, schema, role and tenancy matrix (`test_download.py`)

### Phase 4: Migration command

- [ ] `stored_files_migrate` with tests

### Phase 5: Local stack and docs

- [ ] MinIO in `docker-compose.yml`; frontend integration guide, product-sense, reliability; `AGENTS.md`

### Phase 6: Root follow-up (separate root PR)

- [ ] MinIO in the root `docker-compose.e2e.yml`; e2e journeys with logos pass
- [ ] `docs/deployment.md`: buckets, CORS, public domain with `nosniff`, versioning and lifecycle, migration and
  rollback runbook

---

## Progress Log

| Date | Update |
|------|--------|
| 2026-12-23 | Plan created |

---

## Decisions

| Decision | Rationale | Alternatives considered |
|----------|-----------|------------------------|
| Area prefix in the file name, routing storage | One `FileField`; bucket follows the name; same names on disk | Separate field for the area; two FileFields |
| Callable `storage` on `StoredFile.file` | Migration state does not depend on settings | Setting `STORAGES['default']` |
| Remove on soft-delete | No reactivation flow; quota ignores inactive files (tech TQ-1) | Keep objects of inactive StoredFiles |

---

## Done Criteria

- [ ] Every row of `specs/object-storage/test-plan.md` written and passing (manual rows checked on MinIO)
- [ ] Disk mode suite unchanged and passing
- [ ] Tests pass (`make l_test`)
- [ ] Lint passes (`make l_format_code`)
- [ ] Type check passes (`make l_typecheck`)
- [ ] Schema regenerated if API changed (`make l_spectacular`)
- [ ] `docs/frontend-integration-guide.md` updated if request/response changed
