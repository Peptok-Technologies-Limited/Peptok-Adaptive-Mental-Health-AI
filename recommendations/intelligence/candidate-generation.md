# Candidate generation

Candidate generation queries the existing tenant-scoped pillar services. It does not create resources or bypass their lifecycle and provider gates.

| Pillar | Candidate source | Additional eligibility |
| --- | --- | --- |
| REC-001 Content | Governed content catalog search | Active/available and approved rights/source gates; age suitability, language, and applicable geography are checked. |
| REC-002 Coping Tools | Service-reported available tool IDs | Each tool must have tenant-configured supported populations and the user's age must be known and covered. |
| REC-003 Professional Help | Professional service's verification-aware matching | Current verifier status, explicit supported population, relevant need, and required consent; the engine does not certify qualifications. |
| REC-004 Support Groups | Existing group discovery service | Active, available, moderated groups; required age eligibility, language, geography, and safeguarding controls. |

The candidate generator maps resource formats and service identifiers to existing taxonomy IDs. Candidates outside the tenant-enabled pillars/categories or user-disabled preferences are removed. A missing or unrecognized mapping does not become an invented recommendation.

Source permission/safety errors remain explicit. Optional unavailable source results can be reported by pillar; authorization failures are not silently converted to positive eligibility. Safety directives can restrict pillars or block opaque resource references after source retrieval and before ranking.

The engine can recommend a platform's own eligible catalogue entry through its opaque `resource_ref`; it does not depend on a particular content feed or resolve that reference into a user interface.
