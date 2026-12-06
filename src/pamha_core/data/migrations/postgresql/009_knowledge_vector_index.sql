CREATE TABLE pamha.knowledge_vector_embeddings (
	tenant_id TEXT NOT NULL CHECK (length(btrim(tenant_id)) > 0),
	chunk_id TEXT NOT NULL CHECK (length(btrim(chunk_id)) BETWEEN 1 AND 256),
	embedding_model TEXT NOT NULL CHECK (length(btrim(embedding_model)) BETWEEN 1 AND 256),
	embedding_version TEXT NOT NULL CHECK (length(btrim(embedding_version)) BETWEEN 1 AND 256),
	embedding_values DOUBLE PRECISION[] NOT NULL
		CHECK (
			array_ndims(embedding_values) = 1
			AND cardinality(embedding_values) BETWEEN 1 AND 4096
		),
	updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
	PRIMARY KEY (tenant_id, chunk_id)
);

CREATE INDEX knowledge_vector_embeddings_tenant_model_idx
	ON pamha.knowledge_vector_embeddings (
		tenant_id, embedding_model, embedding_version, chunk_id
	);

ALTER TABLE pamha.knowledge_vector_embeddings ENABLE ROW LEVEL SECURITY;
ALTER TABLE pamha.knowledge_vector_embeddings FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON pamha.knowledge_vector_embeddings
	USING (tenant_id = pamha.current_tenant_id())
	WITH CHECK (tenant_id = pamha.current_tenant_id());

REVOKE ALL ON pamha.knowledge_vector_embeddings FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE
	ON pamha.knowledge_vector_embeddings TO pamha_runtime;
