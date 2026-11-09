# Pricing and unit-economics framework

**Planning currency:** GBP for initial UK/EU discovery. EUR contracts require an approved exchange-rate, taxation and billing policy. The figures in [`pricing-model.json`](pricing-model.json) are invented planning assumptions for sensitivity analysis only. They are not vendor quotes, actual costs, market research, customer volumes, a validated willingness-to-pay study, or a price offer.

## Model scope

The executable [`pricing_model.py`](pricing_model.py) evaluates four explicitly illustrative workload profiles. Inputs estimate compute/network, database/storage, background processing, monitoring/security, third-party services, support/maintenance, API-processing marginal cost, one-time onboarding, proposed subscription and usage rates. Costs and prices are not based on a deployed PAMHA environment because none exists.

Recurring cost:

`monthly_fixed_cost = compute + database/storage + background + monitoring/security + support/maintenance + third-party`

`monthly_variable_cost = requests / 1,000 * estimated_API_processing_cost_per_1,000`

`monthly_delivery_cost = fixed_cost + variable_cost`

`gross_margin = (license_revenue - recurring_delivery_cost) / license_revenue`

The model reports subscription revenue including overage above the assumed included allowance and a separate pay-as-you-go alternative. It calculates pay-as-you-go break-even requests only when the assumed price per 1,000 exceeds the assumed marginal cost per 1,000. Subscription-only capacity assumes no overage revenue. One-time onboarding is reported separately and excluded from recurring gross margin.

## Scenario assumptions

Run from the repository root:

```powershell
python recommendations/commercial/pricing_model.py
```

Expected output fields include estimated recurring costs, subscription/usage revenue, gross margin and break-even usage. Results are derived from the committed JSON assumptions and should not be quoted as actual unit economics.

| Planning scenario | Assumed monthly requests | What must be measured/quoted before pricing |
|---|---:|---|
| Small application | 100,000 | Shared runtime allocation, storage footprint, operational support hours, onboarding effort and provider costs. |
| Growing wellbeing platform | 1,000,000 | Concurrency, database/index costs, support coverage, security monitoring and API workload mix. |
| Medium enterprise | 5,000,000 | Environment isolation, recovery, integration support, vendor/subprocessor fees and contracted support. |
| Large institution | 20,000,000 | High availability, workload peaks, dedicated controls, incident coverage, regional processing, procurement and recovery costs. |

These are model scenarios only; no such customer or usage has been observed.

## Missing cost inputs and pricing gates

Before any price approval, replace each assumed cost with measured or quoted figures for the chosen hosting/database architecture and include:

- Infrastructure, database, storage, network egress, backups and recovery.
- API processing and peak concurrency, background jobs and queueing.
- Monitoring, security tooling, audit, testing and vulnerability remediation.
- PAMHA-Safety, PAMHA-Verify, consent, content licensing and all other third-party fees.
- Customer onboarding, integration, support, maintenance, incident response and legal/procurement work.
- Sales/customer acquisition, corporate overhead, VAT/tax, foreign exchange, payment costs and contingency.
- Required gross margin and strategic subsidies, with any introductory offer time-boxed and explicitly funded.

Gross margin in this model is not company profit or a forecast. It excludes tax, sales, general overhead and one-time onboarding. Re-run sensitivity analysis using actual provider quotes and a realistic request mix; validate packaging and willingness to pay through qualified customer discovery before approving a rate card.
