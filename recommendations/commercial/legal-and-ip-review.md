# Legal, contractual and intellectual-property review register

**Drafting status:** review register and non-binding term-sheet outline for qualified counsel. The [term-sheet draft](contract-term-sheet-draft.md) is incomplete, not approved legal advice, not a final contract, privacy notice or ready-to-sign agreement. Obtain advice for each intended jurisdiction, product purpose, population and data flow.

## Contract documents to prepare for counsel

| Document | Questions and drafting points |
|---|---|
| Master Services Agreement | Contracting parties, scope, permitted use, term/renewal, fees/tax, suspension/termination, confidentiality, liability/indemnity, dispute law/venue and precedence. |
| Software/API License | Grant, modules/environments, usage limits, restrictions, white-label/sub-licensing rights, IP ownership, modifications, SDK/source distribution, audit, deprecation and exit. |
| Data Processing Agreement | Controller/processor roles, documented instructions, data categories, purposes, data subjects, security, subprocessors, international transfer, rights requests, deletion and audit. Roles must be determined from actual operations, not assumed in template text. |
| Security Schedule | Credential and tenant controls, encryption, vulnerability handling, incident notification, access, logs, backups, recovery, testing and shared responsibility. No certification is claimed. |
| Content/Directory Schedule | Customer-supplied versus PAMHA/third-party content; provenance, license scope, attribution, verification source/date, rights withdrawal, refresh and removal. |
| Service Schedule | Support coverage, incident definitions, response commitments, maintenance/deprecation notice, service objectives and remedies only after infrastructure and operations can substantiate them. |

The agreements must distinguish customer IP, customer data, PAMHA software, customer configuration, third-party content/directory data, derived metadata and platform-owned user records. Do not claim ownership of content simply because it is indexed or referenced.

## Repository evidence and unresolved IP risks

| Area | Observed evidence | Required verification |
|---|---|---|
| Product positioning/ownership | Root README states PAMHA is proprietary and developed/owned by Peptok Technologies Limited. | Corporate records, invention assignment, contractor/employee assignments, founding agreements, contributor history and counsel confirmation. A README is not proof of title. |
| Software license | No tracked root `LICENSE` file was present in the repository review. | Decide the intended proprietary license and prepare customer/SDK terms; verify all distributions and notices. |
| Contributors | Git history exists, but this review did not verify signed contributor/contractor assignments or all contribution provenance. | Reconcile every contributor and external contribution with written IP rights and confidentiality agreements. |
| Dependencies | `pyproject.toml` declares mandatory `torch>=2.0`; optional corpus dependencies include datasets, pandas, SentencePiece, parsers and language tooling. No lockfile or dependency-license inventory is supplied. | Generate and review a complete license/SBOM inventory for the exact release, confirm commercial use/distribution obligations and preserve notices. |
| Model/dataset | Root docs describe a local governed corpus workflow and say no external pretrained model is used. No prepared production corpus or model rights review is evidenced by the recommendation demo. | Verify each actual corpus/model artifact, data rights, model provenance and intended commercial use separately. |
| Recommendation content | No live commercial catalogue is included. Sandbox resources are synthetic. | Obtain item-level platform delivery, commercial use, modification, attribution and removal rights, plus clinical/content review as appropriate. |
| Branding/trademarks | PAMHA and Peptok names are used in repository documentation. | Search relevant trademark/company registers and obtain brand clearance/advice in launch jurisdictions. |
| Portability | Recommendation contracts use platform-neutral references; the SDK uses Python standard-library transport. The full distribution metadata still includes Torch as a core dependency. | Verify package split, build/install footprint, licensing and customer hosting portability before committing to a deployment option. |

## Release gate

Do not grant an enterprise license or issue a customer artifact until corporate ownership, contributor assignments, software/dependency rights, branding, content permissions and applicable privacy/contract terms have been reviewed by authorized legal/IP professionals.
