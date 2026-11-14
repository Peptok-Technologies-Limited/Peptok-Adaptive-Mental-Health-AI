# Real-corpus processing governance package

**Status:** Pre-processing gate and reviewer package; not a dataset approval,
legal opinion, acquisition authorization, or training authorization. No real
corpus is approved by this document. Current source candidates remain
unapproved; use synthetic fixtures for engineering tests.

## Intended use and boundaries

The current model-development objective is:

1. **Stage A:** train PAMHA from random initialization on broad language with
   an experimentally selected share of approved mental-health knowledge.
2. **Stage B:** continue from Stage A using a separately approved,
   higher-concentration mental-health and psychology knowledge collection.
3. **Independent evaluation:** use separate evaluation-only material under
   `model_evaluation`; evaluation cases must not enter training, tokenizer
   fitting, or model selection.

Supervised conversation, instruction tuning, preference optimization,
clinical decision support, and deployment-specific behavior are outside this
corpus package. They require separate intended-use statements, data decisions,
and evaluations. The base model is not authorized by this package to diagnose,
treat, triage, provide crisis response, or make clinical decisions. Later
products and integrations need their own safety and regulatory review.

The recorded initial language scope is **English only**. This is a data-scope
limit, not evidence that the model performs competently in English or is
validated for English clinical use. Do not process non-English content for a
training release or claim another language without a signed scope update,
source and language expertise, and language-specific evaluation. Mixed-language
sources must be separable at source/document level before any non-English
records are considered.

The recorded population scope is ages **14–68**, but this includes minors aged
14–17 and is not operationally complete. The current jurisdiction entry names
the UK, US, and EU but does not enumerate applicable territories or the
additional “major English-speaking countries” mentioned in the earlier scope.
Before real content is processed, the accountable reviewers must confirm the
age/population boundary and identify the specific jurisdictions relevant to
the source and intended use. A source containing minors' data needs explicit
privacy, consent/legal-basis, ethics, and suitability review; the scope entry
alone does not authorize it.

## Source eligibility requirements

Review the exact source, release, subset, fields, and intended purpose. A
publisher name, public URL, dataset-card label, or software extraction result
does not establish eligibility. Before preparation, the source record and
review packet must identify:

- The source owner/rightsholder, publisher, authoritative landing page,
  immutable release or revision, acquisition method/date, and complete
  upstream provenance, including constituent sources and transformations.
- The exact licence/terms and version, evidence of the licensor's authority,
  intended-use scope, commercial/AI-training and adaptation permissions,
  attribution and redistribution obligations, territorial limits, expiry,
  withdrawal, and other restrictions. Unresolved terms stay unresolved; do not
  infer permission or prohibition from missing paperwork.
- The data origin, collection context, consent/notice or other lawful basis,
  personal/special-category content, minors' content, re-identification and
  linkage risk, minimization, access, retention, withdrawal, and deletion
  requirements.
- The exact fields and records proposed for use, language and population
  coverage, known exclusions and representativeness limits, source quality,
  contamination and safety concerns, and a stable document/group identity
  suitable for provenance, deduplication, and split isolation.
- Required source and document registrations, quality assessment, privacy
  activity, structured governance review, and current purpose-specific
  approvals in the registry.

Apply the registry's dataset-class limits. General-language sources may be
considered for tokenizer fitting and foundation-model pretraining.
Psychology, mental-health education, and clinical-guidance sources require
approved health-content review in addition to purpose-specific decisions.
Conversational and synthetic behavior examples are not substitutes for the
Stage A/Stage B knowledge corpus. Evaluation-only sources are restricted to
`model_evaluation`. These are eligibility limits, not approvals.

## Reviewer responsibilities

Each authority decides independently for the exact document set and purpose;
no reviewer or tool may substitute for another role.

| Reviewer | Required assessment and recorded decision |
|---|---|
| Data Compliance Officer | Verify provenance and rightsholder authority; assess licence, contract, commercial/AI-training scope, territories, privacy/data-protection basis, consent/notice, minors, retention/deletion, and restrictions. Record uncertainties and permitted/prohibited scope. |
| Approved Mental Health Professional | Assess relevance to the proposed knowledge objective, clinical accuracy and quality risks, unsafe or stigmatizing material, crisis/diagnosis/treatment content, population suitability, and required annotation, filtering, or exclusion. |
| Chief Executive Officer | Decide strategic suitability, acquisition/development authorization, resourcing, and final executive acceptance within actual legal and contractual limits. |
| Language/cultural subject-matter reviewer, when applicable | Assess language identification, dialect/script coverage, translation/provenance, cultural context, and representativeness for the proposed language population. This supplements, but does not replace, the three authorities. |

Reviewer identities and qualifications must be verified by the organization
outside the local CLI. Copilot, other software, and dataset maintainers can
assist with evidence preparation but cannot approve a source. Record each
decision, rationale, conditions, identity, date, and expiry separately for
`tokenizer_fitting`, `foundation_model_pretraining`, or
`model_evaluation`, as applicable. One purpose's approval does not authorize
another; Stage A and Stage B must be traceable to their exact approved source
sets and use.

## Evidence required before processing real content

Before extraction, normalization, screening, deduplication, splitting,
tokenizer fitting, or training on a real corpus, the data steward must confirm
that a controlled review packet contains:

1. A versioned intended-use statement covering model stage, language, target
   population, jurisdictions, exclusions, and prohibited claims, with open
   scope questions resolved or the affected source/scope deferred.
2. The exact source/release/subset inventory, provenance chain, source files'
   hashes or authoritative release identifiers, acquisition record, and
   preserved applicable licence/terms evidence.
3. The rights, privacy, consent/notice, sensitive-data/minors, retention and
   deletion assessment, including the Data Compliance Officer's reasoned
   disposition of known uncertainties and restrictions.
4. The Approved Mental Health Professional's documented content-quality,
   relevance, clinical/safety, population, language, and exclusion assessment;
   plus the required source-quality review and reviewer identity/date/rationale.
5. Three current, unexpired authority decisions for each exact document set
   and intended purpose, with conditions recorded and checked. Conditional
   approval is usable only within its explicit conditions. Pending, deferred,
   rejected, or restricted inputs are not promoted.
6. A field/document inventory, grouping strategy, language/age/geography
   limits, and planned quarantine, deduplication, split, and verification
   controls. For evaluation data, establish separation from training and
   tokenizer/model selection before processing.
7. An access-controlled storage and retention plan for source bytes, review
   evidence, prepared output, manifests, and keys. Inject separate manifest
   signing and locked-test-set keys from an external secret store; never put
   keys or confidential source material in Git, command arguments, or logs.

Registry evidence-reference fields are optional in the software schema, but
the underlying material needed to make and audit a real-source decision must
be available to authorized reviewers in controlled storage. Do not fabricate
evidence or treat a checksum, signature, automated screen, or internal
approval as creating third-party rights. An external legal opinion is not
universally required; seek specialist advice when the responsible officer
identifies a material legal question.

## Processing and release stop/go checklist

- **Before content processing:** intended scope is signed off; exact source
  boundaries and evidence are recorded; all required authority approvals for
  the planned operation are current; keys and access controls are ready.
- **During preparation:** process only the approved records and fields; retain
  provenance and reason-coded outcomes; quarantine uncertain, sensitive,
  unsafe, or out-of-scope material; do not silently relabel or promote it.
- **Before a prepared release:** an independent authorized reviewer checks
  accepted/rejected/quarantined/duplicate counts, language and source coverage,
  split-group isolation, test-set protection, source/document mappings, file
  hashes, manifest signature, and current approval snapshot by running
  `python prepare_corpus.py verify --dataset-dir <release>`.
- **No-go:** any missing or changed approval, rights/consent uncertainty,
  unhandled condition, provenance gap, unresolved sensitive/minors issue,
  failed integrity check, split leakage, or source/scope mismatch stops
  promotion. Preserve the affected data in the approved restricted or
  quarantine location and record the reason.

Any change in source revision, fields, language, population, jurisdiction,
purpose, or conditions requires review before reuse. Prepared data and its
manifest are a versioned release; they do not authorize a different use or
deployment.

## Current blockers

- No source release has current three-authority approval for the intended
  Stage A or Stage B use.
- Exact jurisdiction scope and the handling/eligibility of ages 14–17 need
  accountable decisions before any source containing those populations is
  processed.
- Non-English processing is out of scope until language and cultural reviewers,
  source eligibility, and evaluation are separately approved.
- No shared controlled evidence repository or production reviewer-identity
  verification system is established.

Use the [three-authority workflow](three-authority-dataset-approval.md) for
registry operations and the
[corpus acquisition governance record](../corpus-acquisition-governance.md)
for the current scope and source-by-source status. This package is not itself
an approval and does not authorize real corpus processing.
