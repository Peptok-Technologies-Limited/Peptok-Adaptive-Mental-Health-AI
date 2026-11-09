# Developer sandbox and demonstration

## What is actually available

The local demo [`integrations/examples/sandbox_demo.py`](../integrations/examples/sandbox_demo.py) exercises the real recommendation WSGI application over loopback HTTP using the actual Python SDK. It constructs a temporary local SQLite repository and a single-process demo composition. It demonstrates:

1. Two fixture tenant principals with separate demo bearer tokens.
2. A pseudonymous synthetic subject and fixture-only consent reference.
3. Recommendation generation across all four pillar service contracts.
4. Structured recommendation explanation.
5. Feedback and a preference update through the SDK.
6. Cross-tenant record lookup returning not found.
7. Fail-closed Safety withholding using a deliberately switched test provider.
8. A tenant-scoped sample of optional in-process request counters.

Professional verification, facilitator eligibility, content rights/source status, consent and Safety are test fixtures. The listing, professional and group are clearly synthetic. Their presence does not mean they are genuine, licensed, verified, safe, moderated or available. Request metrics are volatile and are not billing or customer-usage evidence.

## Run locally

Install the package without resolving the repository's unrelated heavyweight model dependency, then run the demo:

```powershell
python -m pip install --no-deps -e .
python recommendations/integrations/examples/sandbox_demo.py
```

The WSGI listener binds only to `127.0.0.1` on an ephemeral port. The SQLite database is temporary and removed when the process exits. No real user data, cloud endpoint, internet call, production credential or external provider is used.

## Existing SDK/API contract

An external integrator must use a server-side bearer token and `PAMHAClient` (or conform to the [API reference](../docs/api-reference.md)). Representative usage:

```python
from pamha_core.recommendations import PAMHAClient

client = PAMHAClient("https://<operator-host>", token="<server-side-secret>")
result = client.generate({
    "subject_ref": "customer-user:opaque",
    "consent_ref": "customer-consent:opaque",
    "focus_pillars": ["REC-001", "REC-002"],
    "facts": [],
})
```

The placeholder is not a real endpoint or credential. Do not copy secrets into browser/mobile clients. The customer owns its identity mapping and consent authority; the deployed service operator must bind credentials to tenants and use trusted provider adapters.

## Not supplied

- Shared hosted sandbox, self-service tenant creation, credential issuance or rotation.
- Durable tenant configuration, entitlement enforcement, commercial quota or billing.
- A production Safety, consent or Verify provider.
- Live content, clinician/provider inventory, group, facilitator or moderation service.
- Production monitoring, backups, support/on-call, data retention/export or service commitment.

The existing deploy-again examples require an operator-hosted API and provisioned tenant integration. They do not create an account or simulate a successful live connection.
