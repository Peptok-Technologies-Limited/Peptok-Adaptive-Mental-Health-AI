# PAMHA-Core corpus acquisition and governance

## Current status

- The repository has an implemented local registry and approval-gated corpus
  preparation workflow; see [corpus preparation operations](corpus-preparation.md).
- No Peptok-owned material was supplied for this workstream. The repository's
  `data/` directory contains only its placeholder, not a corpus.
- No external corpus has been downloaded, registered, or approved.
- The leads below are research candidates only. They are not legal clearance,
  source approvals, or authorization to ingest data.

The corpus registry requires a human reviewer, evidence and its checksum,
explicit commercial ML-training and AI-training permission, attribution and
other rights review, privacy screening, and subject-matter review for
health-related content. Preparation also verifies source and output hashes.
Approval remains a documented organizational decision; a public URL, dataset
card, or licence label alone does not satisfy it.

## Initial external-source screening

| Candidate | Potential collection | Official evidence reviewed | Initial disposition |
|---|---|---|---|
| [PMC Open Access Subset](https://pmc.ncbi.nlm.nih.gov/tools/openftlist/) | Psychology, mental-health education, and scientific language | [PMC Article Datasets](https://pmc.ncbi.nlm.nih.gov/tools/textmining/) identifies licence classes it lists as commercial-use allowed and says licence terms vary; [PMC copyright notice](https://pmc.ncbi.nlm.nih.gov/about/copyright/) says to follow each article's copyright and licence statement and restricts automated retrieval to designated services. | **Candidate, not approved.** Consider only individually identified articles whose own licence and complete reuse rights are verified. Initial review should prioritize CC0 or CC BY items; separately escalate other licence classes and any third-party content. Exclude NC, untagged/custom, or unclear records. Screen for personal or sensitive health information and illustrations or quoted third-party works. Follow PMC's authorized retrieval route; do not crawl article pages. |
| [Mozilla Common Voice dataset documentation](https://github.com/common-voice/cv-dataset/blob/main/README.md) | Possible general-language and African-language text coverage | The [scripted-speech dataset documentation](https://github.com/common-voice/cv-dataset/blob/main/datasets/scripted-speech/README.md) describes contributed sentences, source metadata, and optional speaker demographics; downloads are directed to Mozilla Data Collective. The documentation reviewed here did not establish the terms applicable to every sentence or release. | **Hold for terms and provenance review. Not approved.** Obtain the exact release's data card/terms and verify the rights covering each text sentence, source, applicable contributor consent, release version, and any restrictions before acquisition. For a text-only use, assess whether sentence-level provenance and consent can be retained; do not ingest speaker metadata or audio by default. |

These are deliberately narrow leads, not a claim that either resource is ready
for commercial model training. The Creative Commons [CC BY 4.0 deed](https://creativecommons.org/licenses/by/4.0/)
allows commercial sharing and adaptation subject to attribution, but notes
that other rights may still limit use. The [CC0 deed](https://creativecommons.org/publicdomain/zero/1.0/)
likewise warns that it does not verify copyright status or waive privacy and
publicity rights. Review the specific work, licensor authority, privacy, and
other applicable rights rather than treating a licence name as complete
clearance.

No African-language text source has passed this initial documentation and
rights screen. Continue discovery with per-work provenance and licence evidence;
do not use social-media posts, personal conversations, or other user-generated
material merely because it is publicly viewable.

## Approval gates

1. **Identify a source without acquiring its content.** Record the exact
   dataset/release, publisher/rightsholder, official landing page, terms and
   licence version, source type, intended PAMHA collection, acquisition method,
   and expected jurisdictions.
2. **Resolve rights before retrieval.** A designated reviewer documents the
   permitted commercial ML and AI-training uses, text/data-mining terms,
   adaptation, redistribution and attribution obligations, sublicensing/model
   implications, third-party exclusions, privacy and database rights, and any
   expiry or withdrawal conditions. Escalate ambiguity to qualified counsel.
   Do not acquire or ingest a source while this gate is pending.
3. **Approve a bounded acquisition.** Preserve dated copies or stable
   references of the reviewed terms and the reviewer decision. State the
   permitted version, subset, fields, retrieval method, geography, retention,
   and exclusions. Register only after the required evidence exists.
4. **Acquire and screen locally.** Keep originals access-controlled and
   separate from prepared text. Record the acquisition date/method and source
   hashes. Inspect schema and licence metadata, retain item-level provenance,
   exclude restricted records, and review privacy/PII and health-content risks.
5. **Prepare and verify a new version.** Use the existing governed CLI to
   produce a versioned corpus. Review rejection/quarantine and quality reports;
   verify manifest, file/content hashes, legal permissions, PII outcomes, source
   isolation, and category composition. Do not start tokenizer experiments
   until the prepared version and every contributing source are approved.

## Evidence to retain per source

Use the existing [source schema](../configs/corpus-source.schema.json) and
[document schema](../configs/corpus-document.schema.json), including:

- exact source/release name, publisher/rightsholder, origin URL, and acquisition
  method/date;
- licence name/version and evidence at the dataset level and, where rights
  vary, the individual-work level;
- separate explicit commercial-use and AI-training permissions, restrictions,
  attribution obligations, and jurisdiction-specific public-domain evidence
  when applicable;
- named reviewer, review date, review rationale, approval status, and a
  checksum-verified evidence reference;
- original-file checksum, stable item identifiers, privacy/PII screening
  decision, health-content review status, and any exclusions.

The prepared dataset manifest records its version, source inventory, document
outcomes, processing configuration, split and output hashes. A successful
integrity verification proves consistency with recorded data; it is not legal
advice or a substitute for source review.

## Next actions

1. Peptok to provide owned material, rights-holder evidence, and a responsible
   reviewer when such material becomes available.
2. A qualified reviewer to decide whether to pursue a narrowly selected PMC
   article subset and resolve its per-article licence, third-party, privacy,
   and authorized-retrieval requirements.
3. Obtain and review the precise Common Voice release terms and provenance
   documentation before deciding whether any language-specific text subset is
   suitable.
4. Find additional source-specific candidates for general, psychological,
   educational, and African linguistic material; keep each pending until its
   rights and privacy evidence has passed the same gates.
5. Only after approvals, register the sources, acquire approved subsets, and
   prepare a verifiable corpus version.
