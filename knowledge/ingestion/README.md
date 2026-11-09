# Knowledge ingestion contract

No ingestion pipeline is implemented. A future importer must preserve the original source and immutable source/item identifiers; verify rights and use permissions before extraction; record a content checksum and source locator; classify domain and subdomain; retain dates, population, geography, language, evidence, and review metadata; and quarantine invalid, unreviewed, restricted, stale, or rights-unclear material.

Do not treat registration as approval. Do not ingest private user conversations or personal data as knowledge. Do not send content to third-party extraction, embedding, or indexing services until the source license, data-processing terms, region, and retention are reviewed. Keep provenance attached through parsing, chunking, and derived representations. A production eligibility gate must require both source permission and item-specific review; schema validity alone is insufficient.

The current corpus-preparation pipeline is for separately approved model-training data; it is not a knowledge ingestion implementation. See [the corpus-preparation guide](../../docs/corpus-preparation.md).
