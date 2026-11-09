# Recommendation approval workflow

`RecommendationApprovalWorkflow` implements an in-memory lifecycle state machine with pseudonymous actor references and exported audit events. It is an executable reference implementation; it is not a production persistence or authentication service.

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

The current implementation uses process-local dictionaries and a list: state disappears on restart, has no concurrent-write protection, and does not authenticate actor claims. Before deployment, integrate a durable transactional store, authenticated role/capability claims, append-only audit retention, concurrency controls, and privacy/access controls. Never treat a caller-provided `ApprovalActor` as authentication.
