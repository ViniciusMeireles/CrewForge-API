# Execution Plan: Privacy · Increment 1 (Terms Acceptance)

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

- [ ] Active
- [x] Completed
- [ ] Cancelled

---

## Context

Increment 1 of `specs/privacy/` (root). Contract: `specs/privacy/tech.md`, rows `I1` (approved 2026-12-24).
Implementation spec: `specs/privacy.md`. Decisions: ADR-018.

---

## Goal

Both sign-ups record the acceptance of the current documents, a relevant version blocks the API until it is accepted, and a
minor one only notifies. With no version published, nothing changes.

---

## Approach

### Phase 1: Registry

- [x] Loader, choices, system check, command `legal_checksums`
- [x] Sample documents

### Phase 2: Acceptance

- [x] Models and migrations
- [x] `pending_documents`, `accept_documents`, audit action
- [x] Document and acceptance endpoints; both sign-ups

### Phase 3: Refusal

- [x] State check at authentication, error code
- [x] Session field, shared session helper
- [x] Test that walks every route

### Phase 4: Announcement and docs

- [x] Notification category, types, hourly task
- [x] `django.po`, guides, schema; root `make sync-docs` after merge


---

## Progress Log

| Date | Update |
|------|--------|
| 2026-12-24 | Plan created |
| 2026-12-24 | Phases 1–4 implemented |

---

## Decisions

| Decision | Rationale | Alternatives considered |
|----------|-----------|------------------------|
| Ship an empty registry | The code can be deployed before the legal texts | A setting to turn the rule on |

---

## Done Criteria

- [ ] AC-1–AC-8 covered as in the root test plan
- [ ] `/code-review` without findings
- [ ] Tests pass (`make l_test`)
- [ ] Lint passes (`make l_format_code`)
- [ ] Schema regenerated if API changed (`make l_spectacular`)
- [ ] `docs/frontend-integration-guide.md` updated if request/response changed
