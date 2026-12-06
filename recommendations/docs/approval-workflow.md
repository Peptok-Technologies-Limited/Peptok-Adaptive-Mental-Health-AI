# Recommendation approval workflow

`RecommendationApprovalWorkflow` is the legacy in-memory lifecycle reference. `DurableRecommendationApprovalService` adds a tenant-scoped approval authority backed by `RecommendationRepository`: it requires a trusted `TenantPrincipal`, checks action scopes and approval roles, rejects self-approval, and uses optimistic version checks to prevent concurrent transitions from overwriting one another. It persists each transition's event sequence and retains version history in the repository.

The durable service is not wired into the public WSGI API or a deployed production application. Principal construction and role/scope claims remain the responsibility of the host authenticator. Repository history is not cryptographically tamper-proof and remains subject to database privileges and retention/deletion controls.

## States and allowed progression

| From | Allowed destinations |
| --- | --- |
| draft | pending_review, archived |
| pending_review | approved, draft (changes requested), archived |
| approved | active, suspended, archived |
| active | suspended, archived |
| suspended | approved, archived |
| archived | none |

Every successful transition emits an `ApprovalEvent` with recommendation ID, old/new status, decision, actor reference/role, timestamp, reason, and optional change references. Events can be exported as JSON and follow `approval-event.schema.json`.

## Roles

- Editors/admins submit records for review.
- Reviewers, clinical reviewers, Safety reviewers, or admins approve and request changes.
- Publishers/admins activate approved records.
- Safety reviewers/admins suspend records.
- Admins archive records.

Professional/clinical review requirements and review/permission metadata are checked before approval. Activation checks the approval-ready contract again. An authorization failure or invalid transition raises an error and does not change stored state.

## Production requirements

Do not use the in-memory workflow as an approval authority. Before deployment, wire the durable service to a production repository and authenticated host identity, enforce database-level history protection and retention, and complete privacy/access controls. Never treat a caller-provided `ApprovalActor` as authentication.
