# Recommendation Intelligence

PAMHA-Adapt is represented here by a platform-neutral orchestration service that coordinates the existing four pillar services. It is a reference implementation, not a clinical decision system, and it does not diagnose, triage, or determine treatment effectiveness.

## Components

- `context.py`: consent-checked aggregation of minimized facts with source provenance and freshness limits.
- `interpretation.py`: labels supplied facts by their declared provenance; it does not infer new facts.
- `candidates.py`: reads available content, coping tools, verified professionals, and moderated groups through existing services.
- `policy.py`: loads platform-specific enabled pillars, categories, population configuration, and output limits.
- `ranking.py`: deterministic reported-need/goal prioritization, unweighted factor matching, and pillar caps.
- `engine.py`: orchestration, Safety gating, eligibility, preferences, repeat filtering, explanations, feedback, and history.
- `contracts.py`: request, fact, provider, policy, Safety, and preference contracts.
- `config/`: example ranking and platform policy JSON. These are configuration examples, not a deployment policy.

See the [architecture](architecture.md), [context aggregation](context-aggregation.md), [candidate generation](candidate-generation.md), [ranking and prioritisation](ranking-and-prioritisation.md), [personalisation and eligibility](personalisation-and-eligibility.md), [explanations](explanations.md), [feedback and evaluation](feedback-and-evaluation.md), and the [API reference](../docs/api-reference.md).

## Integration requirements

Construct `RecommendationIntelligenceService` with the tenant-scoped repository, purpose-specific consent verifier, PAMHA-Safety adapter, candidate generator, tenant policy provider, ranking configuration, and feedback service. Add the instance to `create_wsgi_app(..., intelligence=...)`. All services and adapters must operate on the authenticated tenant; the request body cannot choose a tenant.

Generation requires a current affirmative Safety decision. Missing, invalid, stale, future-dated, failing, withholding, or escalation Safety responses do not produce ordinary recommendations. Optional Insights, Score, Memory, and Knowledge adapters can provide only minimized `ContextFact` values and remain optional; their failures are reported as unavailable. Professional discovery continues to require the existing verification-aware professional service.

Requests may include short, normalized identifier codes only. Do not send free-text journal entries, conversation transcripts, direct identifiers, diagnoses, or raw clinical notes as context. Ranking first prioritizes candidate matches to directly reported needs and goals, then orders by the existing unweighted context-factor match score; per-pillar limits still apply. The response exposes both matching signals and the ordering method. They are deterministic relevance heuristics, not measured wellbeing outcomes, probabilities, confidence, clinical urgency, clinical effectiveness, or treatment outcomes. Engagement is not clinical outcome evidence, and feedback does not automatically optimize ranking.

## Validation

Run the focused tests with:

```shell
python -m pytest tests/test_recommendation_intelligence.py tests/test_recommendation_api.py
```

The tests exercise the deterministic reference behavior and injected test providers. They do not establish clinical validity, production readiness, or availability of external PAMHA integrations.
