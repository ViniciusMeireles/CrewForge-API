# Execution Plan: Billing and Plans · Increment 3 (Delinquency and Platform)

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

Increment 3 of `specs/billing-and-plans/` (root): delinquency, NFS-e and the platform side of billing. Contract: `tech.md` ›
Increment 3 (approved 2026-12-19), ADR-015. Implementation spec: `specs/billing-and-plans-delinquency.md`.

---

## Goal

An overdue payment restricts, suspends and finally closes the Subscription, and paying restores access at once; Platform Admins
manage Plans and negotiated prices and see the billing numbers; every paid Invoice gets its NFS-e. Delinquency and NFS-e ship
switched off.

---

## Approach

### Phase 1: Prices and platform (PR 1)

- [x] Own price: fields, backfill, constraints, services, `next_charge`, proration
- [x] Platform Plans endpoints and their audit events
- [x] Platform Subscription, Invoices and negotiated price
- [x] Overview metrics and `billing_status` filter

### Phase 2: Delinquency (PR 2, `BILLING_DELINQUENCY_ENABLED=false`)

- [x] Statuses, `delinquency.py`, chargeback mapping
- [x] `close_subscription`, cancel now, closure, Organization deletion, daily task
- [x] Enforcement: mixin, `authorize()`, login, Invitations; session and list fields
- [x] Emails, `delinquency_report`, permission matrix, URL walk test

### Phase 3: NFS-e (PR 3, `BILLING_NFSE_ENABLED=false`)

- [x] Gateway operations, `nfse.py`, events, reconciliation, serializers, settings check

### Phase 4: Sandbox and switches

- [ ] Sandbox run of `tech.md` › Rollout with the user's keys
- [ ] Frontend live, `delinquency_report` read, then enable delinquency
- [ ] One real NFS-e checked, then enable NFS-e

---

## Progress Log

| Date | Update |
|------|--------|
| 2026-12-19 | Plan created |
| 2026-12-19 | Phase 1 built and reviewed (PR 1) |
| 2026-12-19 | Phase 2 built, switched off (PR 2) |
| 2026-12-20 | Phase 3 built, switched off (PR 3) |

---

## Decisions

| Decision | Rationale | Alternatives considered |
|----------|-----------|------------------------|
| Billing state enforced in the Organization context mixin | One place covers every endpoint (ADR-015) | A permission class per view |
| Proration charges canceled before the gateway subscription | A failure halfway leaves the subscription charging, so the next attempt completes it | Deleting the subscription first |
| No canceled email when the Organization is deleted | Its text offers a new plan | Same email for every closure |
| Migrations split by PR | Each PR carries only its own fields | One schema migration for the increment |

---

## Done Criteria

- [ ] Every increment 3 row of `specs/billing-and-plans/test-plan.md` with an API test is written and passing
- [ ] Tests pass (`make l_test`)
- [ ] Lint passes (`make l_format_code`), types pass (`make l_typecheck`)
- [ ] Schema regenerated (`make l_spectacular`)
- [ ] `docs/frontend-integration-guide.md` updated
