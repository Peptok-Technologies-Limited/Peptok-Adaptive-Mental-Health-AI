# Stage 8 - Commercial productisation

## Evidence-based status

**Status: Demonstration-ready for a local synthetic technical evaluation only; development-only for real-customer use.** The repository contains a tested reference API, SDK, four pillar service surfaces, a scoped PAMHA-Adapt coordinator, governance contracts, synthetic tests and a local-only sandbox demonstration. It does not contain a hosted service, production identity/tenant administration, commercial entitlement enforcement, durable billing/usage metering, production consent/Safety/Verify integrations, deployment, support operations, or real catalogues. No customers, agreements, revenue, certification, uptime or clinical outcomes are evidenced.

The materials below are commercial planning artifacts, not proof of readiness or commitments. Pricing inputs are explicitly illustrative UK/EU discovery assumptions in GBP, not market research, measured costs, or an offer. Obtain operating quotes, legal advice and executive approval before using them externally.

## Commercial package

- [Stage 1-7 capability audit](stage-8-audit.md)
- [Product definition and capability statement](product-overview.md)
- [Enterprise technical overview](technical-overview.md)
- [Proposed packages and licensing models](packages-and-licensing.md)
- [Pricing assumptions and executable calculator](pricing-framework.md), [JSON inputs](pricing-model.json), [calculator](pricing_model.py)
- [Enterprise onboarding checklist](enterprise-onboarding.md)
- [Local developer sandbox](developer-sandbox.md)
- [Administration and commercial analytics gaps](commercial-operations.md)
- [Legal, contract and IP review register](legal-and-ip-review.md)
- [Non-binding contract term-sheet draft](contract-term-sheet-draft.md)
- [Supervised pilot proposal](pilot-programme.md)
- [UK/EU-first go-to-market hypotheses](go-to-market.md)
- [Commercial release governance](release-governance.md)
- [Sales brief, FAQ, pilot template and proposed service terms](sales-enablement.md)

## Working local demo

The demo in [`integrations/examples/sandbox_demo.py`](../integrations/examples/sandbox_demo.py) sends requests through the actual versioned WSGI API over loopback using the Python SDK. It demonstrates four synthetic pillar results, explanation, feedback, preference update, cross-tenant record isolation, simulated Safety withholding and per-process request metrics.

It uses ephemeral credentials, a temporary SQLite file, and fake consent, Safety, Verify, facilitator, catalogue and group providers. It is not a shared sandbox, tenant provisioning service, real-world directory, safety service, moderated community, or production pilot.

## Recommended next commercial milestone

After the production blockers in the [Stage 7 readiness assessment](../docs/production-readiness.md) are closed for a defined use case, conduct one limited supervised external integration pilot. Until then, demonstrate only the local synthetic sandbox and do not accept real-user production data.
