# Update and lifecycle policy

Each source and knowledge item has an immutable identifier and versioned metadata. Record publication/acquisition dates when known, last review, next review due date, update status, reviewer, and supersession or withdrawal relationship. Keep an audit trail for changes and decisions; never overwrite provenance in a way that obscures prior versions.

Set review intervals according to risk, source update cadence, and jurisdiction. Recheck guidelines, crisis contacts, laws/standards, medication information, and screening-instrument terms on a suitably short, owner-defined schedule. Flag overdue, unavailable, superseded, or conflicting content; do not silently treat stale content as current. On withdrawal, propagate removal to document stores, chunks, embeddings, caches, and indexes, and record completion.

Before ingestion or retrieval, verify the current rights status, intended use permission, review status, content checksum, taxonomy IDs, and population/geographic relevance. Indexing and embedding are processing operations: confirm that the selected provider, region, retention behavior, and commercial use are permitted before sending content to it. Rebuild derived representations when source content, taxonomy, embedding model, or chunking version changes.

Taxonomy changes require a version increment and a migration note describing affected identifiers and item remapping. Never reuse a retired identifier for a different meaning. Release changes with tests that prove existing references still resolve or are explicitly migrated.
