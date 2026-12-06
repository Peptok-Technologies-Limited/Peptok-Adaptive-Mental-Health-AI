# Clinical and safety review

Clinical review is a human governance decision, not a software-generated status. Record reviewer role, date, scope, decision, and an access-controlled reference to review notes. A reviewer must have appropriate subject-matter competence for the jurisdiction, population, and risk of the material.

Require review before approving material that makes clinical or treatment claims, describes screening instruments or medication, or may affect crisis response, suicide/self-harm safeguards, safeguarding, or referral. Crisis and safeguarding material requires an additional safety-policy owner and verification of local referral details. Reviewers must check scope, evidence, population, language, cultural context, harms, limitations, and escalation wording.

The authenticated Knowledge API binds review actions to principal claims and scopes; request JSON cannot assert reviewer roles. Source-rights review requires `knowledge_rights_reviewer` with `knowledge:review:rights`; source and item clinical review requires `knowledge_clinical_reviewer` with `knowledge:review:clinical`; item safety review requires `knowledge_safety_reviewer` with `knowledge:review:safety`. General item content review requires `knowledge:review`. The host authenticator must issue these claims only after verifying reviewer competence and authorization; the local service does not independently verify credentials or qualifications.

Rights and clinical source decisions must be made by different people. Item content, clinical, and safety decisions are separately versioned and must also have distinct reviewers; reviewers cannot approve their own submitted or updated material. Review requests include the expected record version, and stale decisions are rejected. Items start with `safety_review_status: pending`, which prevents retrieval. Only an authorized Safety reviewer can mark safety review `approved` or `not_required`; missing safety state in legacy records is also ineligible for retrieval.

Use `pending` until review is complete. `restricted`, `rejected`, or `withdrawn` items must not be served by a production retrieval flow. Approval applies only to the reviewed item version and intended use; it is not an endorsement of the system, a diagnosis, or a substitute for qualified care. Changes to content, source, intended population, or safety behavior require review again.

No material in the initial source registry is approved. A knowledge item must not become production-eligible merely because its metadata validates.
