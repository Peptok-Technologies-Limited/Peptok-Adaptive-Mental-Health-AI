# Ranking and prioritisation

## Reference algorithm

`unweighted_match_proportion_v1` checks configured factors from the JSON ranking configuration: `need`, `interest`, `goal`, `language`, `geography`, and `format`. A factor is considered only when both the context and candidate provide comparable data. The API returns `ranking.factor_match_score`: the number of matching available factors divided by the number of available factors. It also returns the method and configuration version, and marks the value as uncalibrated. The central record's optional `relevance_score` is not used to store this ranking result.

Candidates without a match are omitted unless the user explicitly selected the candidate's pillar; focused candidates may then receive a zero score. Ties are ordered deterministically by match count, pillar ID, and opaque resource reference. Selection round-robins across pillars and enforces the tenant's total and per-pillar limits.

The configured high-relevance threshold labels a heuristic match proportion; it is not clinical urgency or treatment suitability. No factor weights, clinical score, risk score, or effectiveness score are inferred.

## Configuration

`config/default-ranking.json` defines algorithm version and supported factors. The separate platform policy JSON controls enabled pillars/categories, coping-tool age populations, output limits, repeat window, and context freshness. Deployments must validate policies against the repository taxonomy and manage changes through review and version control.

`repeat_window` bounds recommendation history considered for repeat suppression. Separately, dismissed, not-relevant, and not-helpful feedback can suppress the associated resource during the configured ranking repeat-exclusion period. User preferences can disable personalization, pillars, or categories.

## Safety and eligibility ordering

Safety authorization and resource eligibility run before rank calculations. They must not be weakened to improve relevance. Safety restriction is not a score; a withholding or escalation decision returns no ordinary candidates.
