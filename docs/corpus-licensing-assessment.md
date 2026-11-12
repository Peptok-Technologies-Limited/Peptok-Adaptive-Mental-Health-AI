# PAMHA candidate corpus licensing assessment

**Review date:** 2026-11-10  
**Disposition:** Technical review only; no source or document is approved for
training.

This assessment separates source-level license evidence from PAMHA's legal
approval. It is not legal advice. The exact candidate records, attribution,
source hashes, and review flags remain in the local Git-ignored acquisition
and candidate reports.

## MedlinePlus English health-topic summaries

- **Reviewed material:** 1,015 extracted English summary candidates matched to
  official XML records; two additional English records had no summary text.
- **Copyright / rights evidence:** NLM's [content-use policy](https://medlineplus.gov/about/using/usingcontent/)
  expressly identifies health-topic-page summaries as public domain under
  U.S. law. It also distinguishes those summaries from copyrighted content
  hosted on MedlinePlus, including A.D.A.M. encyclopedia articles, drug
  monographs, and certain images.
- **Commercial use:** The page says U.S. public-domain content may be
  reproduced and redistributed freely, including commercially. This is a
  U.S.-law statement, not an express worldwide license or a blanket grant for
  every item appearing on the site.
- **Attribution / endorsement:** NLM requests one of the source phrases
  “Courtesy of MedlinePlus from the National Library of Medicine” or “Source:
  MedlinePlus, National Library of Medicine.” Do not imply NLM endorsement.
- **Share-alike / derivatives:** No share-alike term is stated for the
  identified public-domain summaries. Public-domain status under U.S. law
  permits reuse there; the policy does not settle foreign copyright,
  database, moral, privacy, or third-party rights.
- **Tokenizer suitability:** The selected summary text is useful short-form
  consumer-health English, but its measured volume is small and not a
  representative general-language corpus. Eight candidates triggered
  telephone-pattern screening; those are review flags, not proof of personal
  data. All 1,015 remain pending.
- **Human review required:** Confirm each candidate is only an eligible
  summary field and contains no copied/embedded third-party material; resolve
  rights in target jurisdictions and the eight flagged records. Public-domain
  status does not establish health-content suitability or approval.

## NLM MeSH 2026

- **Reviewed material:** The verified 2026 descriptor archive and its
  extracted terminology candidate: 31,110 descriptors, 267,023 raw term
  entries, and 267,012 unique normalized terms.
- **Copyright / rights evidence:** The [NLM data terms and conditions](https://www.nlm.nih.gov/databases/download/terms_and_conditions.html)
  apply to downloads from NLM FTP servers. They state that no usage fees or
  royalties are paid to NLM, but do not expressly grant a comprehensive
  commercial-training or adaptation license for every component of MeSH.
  MeSH may also contain terminology whose provenance is not equivalent to a
  single-authored public-domain work.
- **Commercial use:** Not conclusively established by the general terms.
  “No charges, usage fees or royalties” is not treated here as a complete
  affirmative commercial-training license grant.
- **Attribution / endorsement / currency:** Users must conspicuously say
  “Courtesy of the U.S. National Library of Medicine,” must not imply NLM
  endorsement, and must either distribute current data or clearly disclose
  that a product does not reflect the latest/most accurate NLM data.
- **Share-alike / derivatives:** The cited terms state no share-alike
  condition, but also do not clearly resolve derivative-database or
  redistribution rights for this use. The currentness condition applies if
  data are redistributed.
- **Tokenizer suitability:** MeSH can be considered as a supplementary
  specialist vocabulary source after approval. Its terms are not prose and
  are not included in document, word, or token-volume totals.
- **Human review required:** Obtain a MeSH-specific determination covering
  commercial model training, derived vocabularies, redistribution, provenance
  of contributed terms, and the required attribution/currentness notices.
  The archive hash and complete extraction establish technical provenance,
  not those legal permissions.

## PubMed Central Open Access articles

- **Reviewed material:** Five acquired and re-extracted article XML records:
  four article notices link to CC BY 4.0 and one links to CC BY 2.0. Their raw
  checksums, PMCID, title, DOI, authors, language, license references,
  extracted text, and attribution were independently rechecked. All five are
  pending.
- **Per-article license record:** PMC5756279, PMC4396192, PMC4422873, and
  PMC5243875 cite CC BY 4.0; PMC3968440 cites CC BY 2.0. The independent
  technical checks are in `data/tokenizer/reports/pmc-article-review.json`;
  per-document rights decisions and text hashes are also emitted to the
  run-specific document register.
- **Copyright holder / license evidence:** Rights are article-specific; the
  article notice, not PMC's collection label, controls. PMC's [OAI-PMH
  guidance](https://pmc.ncbi.nlm.nih.gov/tools/oai/) says license terms vary
  and directs users to each article's statement. The [Open Access Subset
  page](https://pmc.ncbi.nlm.nih.gov/tools/openftlist/) likewise warns that
  article terms vary.
- **Commercial use / adaptation:** The official [CC BY 4.0 deed](https://creativecommons.org/licenses/by/4.0/)
  and [CC BY 2.0 deed](https://creativecommons.org/licenses/by/2.0/) permit
  sharing and adaptation for commercial purposes, subject to the license
  terms. Neither license is share-alike.
- **Attribution / changes / endorsement:** Credit the authors and source,
  link the applicable license, indicate changes, and do not imply endorsement.
  The refreshed candidate records retain authors, title, DOI, article license
  URL, PMC URL, and a notice that abstract/body text was extracted, non-prose
  XML elements were omitted, and whitespace was normalized.
- **Other rights / exclusions:** A CC BY notice does not necessarily cover
  third-party figures, tables, quotations, trademarks, privacy, publicity, or
  moral rights. The extractor omits figures, tables, references, and other
  non-prose XML elements, but this is not a complete rights or quotation
  review of article prose. PMC states users are responsible for complying
  with copyright restrictions.
- **Tokenizer suitability:** Five specialist full-text articles are a useful
  technical pilot, but are far too small to represent the requested corpus.
  Article-level CC BY evidence is not PAMHA approval.
- **Human review required:** Check each article's licensor authority and
  exclusions, review quoted/third-party material and applicable privacy or
  publicity rights, and verify that attribution/change notices remain with
  any redistributed derivative. Keep the four 4.0 and one 2.0 license records
  separate; do not normalize them into one blanket corpus license.

## Decision

No source is approved for tokenizer training. MedlinePlus's identified
U.S.-public-domain summaries and the five CC BY articles have promising
commercial-use evidence within their stated scopes, but still require
source-specific human review. MeSH's general NLM terms do not resolve
commercial-training rights. Technical integrity, public availability, and
license labels are not interchangeable with PAMHA's approval gate.

## Rights-register status and record-level controls

The machine-readable source register is
[`corpus-rights-register.json`](../configs/corpus-rights-register.json).
It records the evidence, scope, attribution, share-alike terms, exclusions,
restrictions, review date, reviewer, status, and reason for each source.
Source-level status does not automatically flow into an approval for every
document.

The prior Founder-only workflow described in the 2026-11-10 assessment is
superseded. Current internal decisions are recorded separately by the Data
Compliance Officer, Approved Mental Health Professional, and CEO for each
specific use. The governance workflow does not grant third-party rights or
waive applicable law or contractual limits; missing evidence is an unresolved
assessment for the responsible officer, not proof of prohibition. See the
[current three-authority workflow](./data-governance/three-authority-dataset-approval.md).

The corpus inventory also writes `document-rights-register.jsonl` beside its
JSON report. Each candidate record includes its source/document identifier,
text hashes, applicable license evidence, attribution, language result,
technical source/extraction verification, quality/privacy flags, disposition,
and `training_eligible: false`. The five PMC records retain their individual
license labels and article-level evidence; their technical verification does
not approve them. MedlinePlus's two source records with no summary and
reason-coded FLEURS exclusions are represented as excluded source records.
For legacy specialized datasets whose processor kept aggregate rejection
counts but not rejected-record IDs, the register records each known reason
count as an aggregate limitation rather than inventing document identities.

The status vocabulary is Pending review, Technically verified, Rights
verified, Approved for commercial tokenizer training, Rejected, and Requires
further investigation. Technical verification concerns integrity and
provenance only. No entry currently has status Approved for commercial
tokenizer training.

## Preserved source documents

The source-specific preserved-document inventory is
[`source-register.json`](./data-governance/licenses/source-register.json).
It records retrieval URLs, source revisions, retrieval status, and SHA-256
hashes for the publisher license files, dataset cards, and official NLM,
MedlinePlus, PMC, and Apache documents under
[`docs/data-governance/licenses/`](./data-governance/licenses/). The five
existing PMC article license reviews are preserved separately at
[`article-license-register.json`](./data-governance/licenses/pmc/article-license-register.json);
their article-specific terms remain controlling.

The Synthetic Mental Health SFT repository's pinned file listing and direct
`LICENSE` request did not provide a separate licence file. PAMHA's tokenizer
pipeline does not require that conventional filename: a reviewer can register
the official licence URL or actual locally preserved licence text and record
its checksum. The repository's Apache-2.0 metadata declaration alone is still
not licence evidence and must not be treated as verification.
The pinned Common Corpus card describes document-level `license` and
`identifier`/source fields, but its technical-report link is a literal
`[link]` placeholder and the row-level Parquet data was not acquired for this
documentation task. Those report and document-level records therefore remain
outstanding rather than being represented as preserved or cleared. Each
source-level licence review is distinct from approval: tokenizer fitting and
foundation-model pretraining require separate, current authority decisions.
This evidence capture does not change any source or document approval status.
