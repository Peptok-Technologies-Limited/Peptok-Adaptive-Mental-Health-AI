# PAMHA Commercial Enforcement

PAMHA-Core contains the backend commercial enforcement implementation. It is independent of Peptok and can serve Peptok and third-party operators as separate tenants.

## Pricing state

The values in `pamha_core.commercial.INITIAL_PLANS`, operation weights, token rates, and MAU tiers are draft commercial configuration. They are returned only through the draft-administration route and are never published until:

1. a separate administrator records a draft;
2. a different administrator approves it;
3. an authorized publisher publishes it.

No bundled configuration activates a live plan or creates a customer.

## Enforcement

`CommercialEnforcementMiddleware` wraps existing PAMHA WSGI applications. It authenticates through the existing trusted `Authenticator`, verifies the tenant's published subscription and endpoint entitlement, reserves credits atomically, executes the existing service, consumes actual credits, or releases reservations on failure.

Generation routes must provide tokenizer-backed input estimation and output ceilings. The response's actual token fields are preferred for settlement; actual usage can never exceed the reservation.

Billable writes require `Idempotency-Key`. Repeated requests with the same key and matching operation data are replay-safe.

## MAU metering

Qualifying longitudinal operations record a tenant-bound HMAC-SHA256 subject digest. The plaintext subject identifier is not stored in commercial records. Each tenant and month has one row per digest. MAU fees are calculated separately from intelligence credits.

More than 50,000 MAUs requires a subscription custom-agreement approval and agreement reference.

## API customer management

The commercial WSGI API exposes:

- customer organization registration;
- published-pricing inspection;
- subscriptions and customer usage;
- API-key creation, rotation, history, and revocation;
- invoice history;
- subscription lifecycle and administrator approval;
- verified payment-webhook handling.

Administrative routes require `pamha_commercial_admin` and MFA verification. API-key creation requires the caller to hold every scope requested for the key.

The repository does not provide an account identity provider or browser console. The existing trusted authenticator remains responsible for bearer identities and key-directory integration.

## Payments

No payment provider is configured by this repository. Deployments must supply a `PaymentEventVerifier` adapter that authenticates provider signatures and returns verified event data.

A verified event must include `tenant_id`, `event_id`, `event_type`, and, for successful payments, `invoice_id`, `subscription_id` if applicable, `amount_minor`, and `currency`. Provider event IDs and payload digests are stored for duplicate protection.

Deployment configuration still required:

- provider account and API credentials;
- webhook signing secret;
- customer-facing base URL and TLS;
- provider-to-PAMHA tenant/invoice mapping;
- tax calculation integration;
- invoice numbering policy;
- reconciliation and settlement reporting;
- approved manual-activation role and MFA integration.

The system never records a successful payment merely because a webhook route was called. Signature verification and exact invoice/subscription reconciliation are mandatory.

## Peptok development arrangement

Peptok must be provisioned as a normal PAMHA tenant and customer with independent API credentials, subscription, entitlements, PIC allowance, longitudinal-MAU meter, usage events, and invoices.

This repository does not create or seed Peptok. A deployment operator must approve:

- the Peptok tenant and organization;
- an authorized complimentary/trial or contracted arrangement;
- a tenant pseudonym secret;
- endpoint entitlements;
- the agreed credit and MAU treatment;
- internal service-cost reconciliation.

Peptok consumption must remain visible in its own records. It must not control, underwrite, or depend on third-party customer billing.
