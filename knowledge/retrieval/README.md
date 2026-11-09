# Knowledge retrieval contract

No retrieval, embedding, vector-store, or semantic-search implementation is included. This directory defines constraints for future implementations.

A retrieval result must carry item and source identifiers, source locator, taxonomy assignment, source/item versions, publication and review dates, evidence classification/quality/confidence, applicable population and locale, clinical-review status, and a stable provenance reference. Apply tenant, purpose, jurisdiction, language, population, rights, review, and freshness filters before ranking. Exclude pending, restricted, rejected, withdrawn, stale, or unlicensed records from production results.

Return evidence and limitations separately from model-generated explanation. Do not imply that similarity ranking is evidence quality or clinical suitability. Preserve the retrieval trace needed to explain which version was used. Module declarations in `taxonomy/module_mappings.json` are not authorization to retrieve; each module must enforce its own policy and must not bypass PAMHA-Safety controls.
