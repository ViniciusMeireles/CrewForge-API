# Execution Plan: Privacy · Increment 2 (Data Export, Account Deletion, Ownership Transfer)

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

Increment 2 of `specs/privacy/` (root). Contract: `specs/privacy/tech.md`, rows `I2` (approved 2026-12-24).
Implementation spec: `specs/privacy-account.md`. Decisions: ADR-018. Increment 1 was delivered in #123.

---

## Goal

A User can export their data and delete their account alone, an Owner can hand the Organization over, and the platform can follow
each deletion. An anonymized User leaves no personal data, and nothing of other people changes.

---

## Approach

### Phase 1: Ownership transfer

- [x] Shared service, access area `ownership`, `CurrentPasswordMixin`
- [x] Endpoint, emails, permission matrix

### Phase 2: Models

- [x] `DataExport`, `DeletionRequest`, `User` columns, `StoredFile.owner`
- [x] Migrations, factories, read-only admin

### Phase 3: Data export

- [x] Contents, archive, tasks
- [x] Endpoints, limits, notices

### Phase 4: Account deletion request

- [x] Service, endpoints, session field
- [x] Account states and the test that walks every route

### Phase 5: Anonymization

- [x] Purge registry and its test
- [x] Steps, `AuditEventQuerySet.anonymize_user`, neutral label
- [x] Daily task, interrupted runs
- [x] Ledger and `reapply_deletions`

### Phase 6: Platform panel

- [x] Schedule and cancel for Users
- [x] List and receipt

### Phase 7: Docs

- [x] `django.po`, guides, schema; root `make sync-docs` after merge
- [ ] Root PR: deployment guide (backups, ledger, restore), `CONTEXT.md`
- [x] Move the plan of increment 1 to `completed/`

---

## Progress Log

| Date | Update |
|------|--------|
| 2026-12-24 | Plan created; API built (phases 1–7) |

---

## Decisions

| Decision | Rationale | Alternatives considered |
|----------|-----------|------------------------|
| Transfer first | It is independent and unblocks the refusal of Owners | Start with the export |
| Erase the `User` fields last | A run that resumes still knows what to look for | Keep a copy of the data in the request |
| Own account events cleaned last | They hold the former emails and usernames a resumed run needs | Store them in the request |
| Labels matched by id, never by name | Other people may share the name | Search and replace by text |
| Only emails the User proved to own are removed from the records of other people | Anyone can type the address of somebody else in their profile | Remove every email they ever had |

---

## Done Criteria

- [ ] AC-9–AC-22, AC-33 (User) and AC-34 (account) covered as in the root test plan
- [x] `/code-review` without findings
- [ ] Deployment guide merged before the release
- [x] Tests pass (`make l_test`)
- [x] Lint passes (`make l_format_code`)
- [x] Schema regenerated if API changed (`make l_spectacular`)
- [x] `docs/frontend-integration-guide.md` updated if request/response changed
