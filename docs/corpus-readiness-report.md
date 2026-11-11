# PAMHA foundation-tokenizer corpus readiness

**Snapshot:** 2026-11-10  
**Decision:** Not ready for tokenizer training. No dataset or document is
approved for foundation training.

## Acquired and reviewed candidates

| Source | Acquired / extracted inventory | Rights and disposition |
|---|---:|---|
| MedlinePlus 2026-11-10 | 1,017 English source records; 1,015 extracted summaries; 2,111,962 characters / 352,057 words | All extracted candidates match official XML records and preserve URLs/attribution. NLM identifies health-topic summaries as U.S. public domain; jurisdictional and record-level review remains pending. |
| NLM MeSH 2026 | 31,110 descriptors; 267,023 raw term entries; 267,012 unique terms | Archive hash, complete XML parse, and candidate hash match. NLM attribution/currentness conditions apply; commercial-training permission is unresolved. |
| PMC Open Access | 5 acquired and re-extracted article candidates; 147,239 characters / 21,762 words | Four article notices link CC BY 4.0 and one CC BY 2.0. Raw hashes, source metadata, text extraction, and attribution are verified. Third-party, privacy, and legal review is pending. |
| Google FLEURS English train subset | 2,518 source rows; 1,293 unique English transcripts; 173,867 characters / 28,884 words | Pinned dataset-card revision declares CC BY 4.0. ASR-specific and too narrow for a general foundation corpus. |
| MentalChat16K | 16,084 source rows; 15,239 candidate records | Specialized mental-health material; rights, privacy, and clinical review remain pending. |
| Kaggle Mental Health | 827,224 input rows including a 40,237-row duplicate representation; 786,987 independent source rows; 698,887 candidate records | Specialized, mixed-lineage data. Rights, privacy, and clinical review remain pending. The duplicate JSON representation is not counted as an independent source. |

All parser/candidate counts are technical inventory only, not cleared training
documents. Reddit-derived Kaggle content remains excluded from the current
objective.

## PMC pilot outcome

The first live run downloaded and extracted 5 verified PMC articles, all with
CC BY metadata. It was stopped during the weekday PMC peak window because
the configured candidate workload could exceed 100 requests; PMC advises
running workloads above that threshold outside its weekday 5 a.m.–9 p.m.
Eastern peak hours. This is a partial pilot, not a successful 500-article
pilot.

The interrupted report contains five accepted article records, but has no
persisted candidate-ID/search history. Discovery, rejection, metadata-inspection,
and error totals are therefore **unknown**, not zero. The five raw XML files
and re-extracted records are in the acquisition manifest and pass checksum,
metadata, text-integrity, and attribution checks; the exact per-article
evidence is in the local PMC review report. A partial-run report is at
`data/tokenizer/reports/pmc-topic-pilot-report.json`. The acquisition workflow
now recovers the five persisted successes without double-counting or
redownloading them, retains unknown legacy totals as unknown, writes known
continuation counters (candidate IDs, inspected records, rejections,
verified extractions, and failure classes) incrementally, and spaces PMC OAI
requests by at least 0.34 seconds.
At the last check (Tuesday, 2026-11-10, 08:32 Eastern), it was still inside
PMC's weekday 5 a.m.–9 p.m. Eastern peak window; the high-volume pilot was not
resumed. A subsequent check at 09:11 Eastern was also inside that window, so
no acquisition requests were made. Resume only outside that window. The
500-article target remains unmet.

The five acquired titles cover psychology/clinical psychology, psychiatry,
depression, and youth anxiety. These are preliminary title-level tags, not
validated relevance classifications. Exact E-utilities topic matches were
not retained by the interrupted run.

## Quality, language, and subject summary

- **Language:** The reviewed MedlinePlus candidates are all English (1,015);
  FLEURS is the pinned `en_us` subset (1,293); all five PMC metadata records
  report English. Language distribution for the specialized MentalChat16K
  and Kaggle records has not been established for this foundation objective.
- **Subject/source mix:** 1,015 consumer health-topic summaries; 5 mental
  health/psychology research articles; 1,293 speech-recognition transcripts;
  267,012 controlled-vocabulary terms; and large specialized mental-health
  datasets that remain excluded from foundation pretraining.
- **MedlinePlus integrity:** 1,015/1,015 candidate IDs match their source
  titles, summary text, per-topic URLs, release, and attribution. There are
  no empty or under-80-character candidates, no exact duplicates, and no
  near duplicates at Jaccard 0.90. Two English source records have no full
  summary and were not emitted. Eight candidate documents trigger a
  telephone-pattern screen and require review; this pattern match is not a
  finding that the number belongs to an individual.
- **MeSH integrity:** 31,110/31,110 descriptors have preferred terms;
  235,913 entries are nonpreferred synonyms. There are 11 repeated raw term
  entries, no repeated descriptor names, no Unicode replacement characters,
  and the recomputed candidate-term hash matches the archive extraction.
  Descriptor-name matches within the term list are expected, not duplicates.
- **FLEURS screening:** 916 exact duplicates, 293 short records, 14 telephone
  pattern matches, and 4 non-English records were excluded. Exclusion reasons
  may overlap; the retained 1,293 texts are unique.
- **PMC extraction:** Figure, table, reference, and other excluded XML
  elements are omitted by the text extractor. The five records have no
  detected HTML/XML extraction artifacts or PII-pattern flags; three have
  five total heuristic metadata-marker matches, which require context review.
  No third-party-content review has been completed.

## Full candidate inventory and measured text volume

The refreshed corpus report measures **806,611 independent source
documents/rows** and **716,439 parsed candidate records** across the
document-based sources. Including the 40,237-row duplicate representation in
Kaggle's raw input gives 846,848 input-row observations. The candidate records
contain **253,691,944 characters / 48,290,580 whitespace-delimited words**;
the 63,422,551 character/4 token estimate is only a heuristic. There are zero
empty candidates and zero measured candidate-file parsing/extraction failures.
There are **zero training-eligible documents**.

The 716,439 candidates contain 693,390 unique texts after case-folded,
whitespace-normalized exact deduplication: 23,049 duplicate records (3.217%)
within/across sources. All measured duplicates are in Kaggle candidate rows.
Near duplicates across the complete combined corpus were not measured.

| Dataset | Source inventory | Candidate / extracted | Characters / words | Language measured |
|---|---:|---:|---:|---|
| MedlinePlus | 1,017 | 1,015 | 2,111,962 / 352,057 | 1,015 English |
| PMC | 5 | 5 | 147,239 / 21,762 | 5 English |
| Google FLEURS | 2,518 | 1,293 | 173,867 / 28,884 | 1,293 en-US |
| MentalChat16K | 16,084 | 15,239 | 43,720,825 / 6,683,235 | Not independently measured |
| Kaggle Mental Health | 786,987 independent rows; 827,224 including duplicate representation | 698,887 | 207,538,051 / 41,204,642 | Not independently measured |

Language is established for 2,313 candidates (MedlinePlus, PMC, and FLEURS);
the language of 714,126 specialized candidates remains unknown. Subject counts
are keyword-based, overlapping indicators, not verified labels. MeSH is
reported separately as terminology, not document text: 31,110 descriptors,
267,023 term entries, 267,012 unique normalized terms, and 11 repeated term
entries.

Measured source/candidate storage is **495,332,118 bytes** (including the
MeSH archive and extracted term candidate). This includes raw/processed source
files and the FLEURS candidate subtree, including its quarantined exploratory
artifacts; it excludes report files, registry databases, and unrelated
repository data. The older whole-directory snapshot was approximately
587.3 MiB and has a broader scope. Neither storage total is usable training
volume. Approved usable training text remains **0 words**.

Source-record disposition counts (some screening categories can overlap):
17 invalid, 628 incomplete, 16,122 missing-text, 32 direct-PII-pattern
quarantines, 10,575 sensitive-personal-pattern quarantines, 101,810 exact
duplicate exclusions, and 40,237 duplicate-representation rows not treated
as independent sources. FLEURS separately excluded 1,225 source rows under
reason-coded filters. These are source-processing counts, not additional
extraction failures.

All local review documents retain pending status. See the
[source-specific licensing assessment](corpus-licensing-assessment.md) for
copyright, commercial reuse, attribution, derivative-work conditions, and
open legal questions.

## First tokenizer-corpus acceptance gate

These are proposed measurable project gates, not a published scientific
optimum. They require governance approval before being treated as policy:

1. **Rights:** 100% of included documents have source-specific rights evidence,
   an identified rights holder or defensible public-domain basis, affirmative
   commercial-training permission, reviewed third-party exclusions, and
   recorded attribution obligations. Source reputation or a license label
   alone is insufficient. No unresolved or pending item enters the approved
   count.
2. **Language:** 100% of included documents are independently identified as
   English with a top language-detector probability of at least 0.85. Mixed,
   uncertain, short, and confidently non-English documents remain outside the
   English denominator unless separately reviewed and reclassified.
3. **Relevance and balance:** Every source receives a documented topic and
   genre classification. Report the proposed 40% mental-health/psychology,
   20% biomedical/neuroscience, 25% general-English, 10% conversational-English,
   and 5% terminology mix by usable token volume. This is a sampling proposal,
   not an established optimum; report actual proportions and gaps before
   accepting any deviation.
4. **Extraction and deduplication:** Zero malformed or empty included
   documents; verified source-to-extraction checks for every included record;
   zero unresolved markup/corruption findings; no exact duplicate in the
   included set; and every normalized near-duplicate pair at Jaccard 0.90 or
   above reviewed or removed with a reason recorded.
5. **Attribution and provenance:** 100% of included records link to source
   identifiers, immutable source/version evidence, checksums, processing
   version, rights evidence, and required attribution/change notices.
6. **Privacy:** Screen 100% of records with documented detectors and human
   review of flags. No unresolved direct identifiers, private disclosures,
   sensitive personal narratives, consent issues, or minor-related personal
   content may remain. Pattern screening is not a substitute for review.
7. **Reproducibility:** A clean rerun from preserved source packages and
   versioned configuration produces the same document IDs, text hashes,
   exclusions, rights statuses, and corpus counts.
8. **Minimum usable volume:** Provisional engineering floor: at least
   **10 million unique, rights-cleared English words** after exclusions and
   deduplication, across multiple independent sources, plus the topic/genre
   balance above. This is a proposed floor, not a sufficiency claim or
   scientific consensus; governance must approve or revise it before training.

The current approved corpus cannot support the proposed distribution: approved
volume is zero; MedlinePlus and MeSH remain legally unresolved; the five PMC
articles are too small and not rights-approved; FLEURS is a narrow speech
transcript source with contributor-level rights pending; specialized sources
remain pending rights/privacy review; and no general or conversational English
source has been cleared or acquired. MeSH terminology cannot substitute for
prose or be counted as document word volume.

The source-level register is versioned at
`configs/corpus-rights-register.json`. The generated document-level JSONL
register records per-document provenance, hashes, rights/technical states,
language and quality flags, and reason-coded or aggregate-only exclusions.
Aggregate-only legacy exclusions explicitly disclose when source-record IDs
were not persisted; those records are not presented as document-level review.
Regenerate both inventory artifacts with:

```powershell
python -m pamha_core.data.candidate_review --corpus `
  --output-dir data/tokenizer/reports/corpus-rights-language-2026-11-10
```

Use a new run-specific output directory for later measurements to preserve
earlier evidence snapshots. If an inventory process stops, rerun with the same
output directory: the persistent language-profile cache avoids reclassifying
completed text, while the rights ledger and summary are installed only after
the whole measurement completes.

## Regression results

- Previous full-suite baseline: **302 passed** before this inventory change.
- Focused acquisition and candidate-review tests: **20 passed**, including
  licensing metadata, checksum/integrity, resumability, extraction,
  dispositions, and storage statistics.
- Full regression rerun after implementation: **304 passed**.
- Ruff passed for the changed candidate-review implementation, language
  helper, and tests. Repository-wide Ruff reports pre-existing violations in
  unrelated files; those files were not changed for this task.
- No test assertions were weakened. No tokenizer training was started.

## Rejected and pending sources

- **Rejected for commercial-core use:** OpenStax Psychology 2e is licensed
  CC BY-NC-SA 4.0; it is not acquired. Any different use requires separate
  written commercial permission.
- **Pending:** MedlinePlus, MeSH, PMC, FLEURS, MentalChat16K, and Kaggle
  candidates remain subject to the source-specific rights, privacy, quality,
  and review gates above. The interrupted PMC run's rejected-article count is
  unavailable.
- **Not acquired:** Proposed everyday-English options are recorded in the
  [conversational English acquisition proposal](../configs/conversational-english-acquisition-proposal.json).
  It prioritizes original Peptok-owned or commissioned text with written
  commercial training rights; it does not authorize acquisition.

No tokenizer training was started for this assignment. Existing exploratory
FLEURS tokenizer artifacts remain quarantined and are not selected or
production artifacts.

## Prioritized next actions

1. **Resume the bounded PMC continuation outside the weekday 5 a.m.–9 p.m.
   Eastern peak window.** Keep the five verified packages, preserve unknown
   legacy totals, and use the persisted continuation counters and the
   configured byte/request limits. Do not equate 500 acquired articles with
   rights or training approval.
2. **Resolve rights before adding volume.** Obtain source-specific legal review
   for MedlinePlus's geographic and third-party scope, MeSH commercial and
   derivative-use terms, and each PMC article's licensor authority and
   third-party exclusions. Keep all existing statuses pending until approved
   by the designated reviewer.
3. **Review flagged quality and privacy records.** Human-review direct-ID,
   sensitive-content, uncertain-language, extraction, and duplicate flags;
   preserve record-level decisions and reasons.
4. **Acquire rights-cleared general and conversational English.** Prioritize
   Peptok-owned or commissioned text with written commercial training rights;
   keep external educational corpora conditional until their scope is cleared.
5. **Re-measure the approved subset and balance.** Only after rights and
   quality decisions, compute usable word/token volume and compare the
   proposed 40/20/25/10/5 mix. Resolve the provisional minimum-volume gate
   through governance before any tokenizer training.
6. **Keep training gated.** Training remains prohibited until the complete
   selected dataset list and its commercial rights, quality, provenance,
   privacy, and sampling plan receive explicit approval.

## Evidence reports

- `data/tokenizer/reports/medlineplus-2026-11-10-review.json`
- `data/tokenizer/reports/mesh-2026-review.json`
- `data/tokenizer/reports/pmc-article-review.json`
- `data/tokenizer/reports/corpus-rights-language-2026-11-10/candidate-corpus-statistics.json`
- `data/tokenizer/reports/corpus-rights-language-2026-11-10/document-rights-register.jsonl.gz`
- `data/tokenizer/reports/corpus-rights-language-2026-11-10/document-language-profile-cache.sqlite`
- `data/tokenizer/reports/pmc-topic-pilot-report.json`

These local data reports are Git-ignored. Regenerate the MedlinePlus and MeSH
reports with:

```powershell
python -m pamha_core.data.candidate_review --medlineplus --mesh
python -m pamha_core.data.candidate_review --pmc
python -m pamha_core.data.candidate_review --corpus `
  --output-dir data/tokenizer/reports/corpus-rights-language-2026-11-10
```

See [corpus acquisition governance](corpus-acquisition-governance.md) for
source-specific review and bounded PMC acquisition commands.
