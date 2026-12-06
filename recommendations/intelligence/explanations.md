# Recommendation explanations

Each result contains the recommendation record, opaque `resource_ref`, `priority_label`, eligibility result, decision ID, explanation, and limitations. Explanations identify matched factors, source/classification provenance for those factors, applicable eligibility conditions, and evidence references already attached to the candidate.

Context values themselves are not echoed in the explanation. The `why` text describes a match against supplied support focus or user-authorized preferences; it must not be presented as a diagnosis, clinical assessment, or proof of need.

The response exposes `ranking.factor_match_score` as an uncalibrated heuristic, not a probability, clinical urgency, or treatment effectiveness, and states that engagement/user-reported usefulness is not clinical benefit. `contextual_confidence` is explicitly `not_calibrated`. An empty evidence-reference list means the source candidate had no linked evidence reference; it does not imply evidence exists elsewhere.

Applications should display the recommendation's source and limits in user-appropriate language, avoid implying professional endorsement unless the source contract supports it, and preserve the Safety-directed response without adding ordinary recommendations.
