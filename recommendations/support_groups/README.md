# REC-004 Support Groups

The support-groups service provides directory discovery, age-aware group details, membership lifecycle, capacity checks, and safety-report metadata. Search is limited to active, available, moderated groups. Group activation requires safeguarding metadata and an authorized facilitator-eligibility check. Joining requires consent, age eligibility, and available capacity.

Each group declares `leadership_type` as `peer_led` or `professionally_supervised`; the recommendation taxonomy preserves that distinction. Activation, discovery, and detail retrieval require a trusted `CommunitySafetyLookup` to return an approved, unexpired review with decision and moderation-policy references. Missing, stale, or unavailable safety review excludes the group. Geography-scoped groups are withheld from personalized recommendations until the user's jurisdiction is known. For professionally supervised groups, the facilitator verifier must verify the supervisor's relevant professional role and standing.

This is not a discussion platform. Messaging, moderator operations, community safety response, notifications, and facilitator verification need host-platform services and operational ownership. Peer communities are not professional care.

See [pillar implementation](../docs/pillar-implementation.md), [API reference](../docs/api-reference.md), and [security/privacy](../docs/security-and-privacy.md).
