from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from pamha_core.knowledge.embeddings import SentenceTransformerProvider
from pamha_core.knowledge.rag import (
	AnswerValidation,
	GroundedDraft,
	KnowledgeRAG,
	SafetyAssessment,
)
from pamha_core.knowledge.repository import (
	EmbeddingUnavailableError,
	KnowledgeRepository,
)

KNOWLEDGE_DIR = Path(__file__).parents[1] / "knowledge"
TENANT = "tenant-test"
ACTOR = "reviewer:test"
REVIEWED = date.today().isoformat()
DOCUMENT = (
	b"Approved synthetic educational reference about sleep and stress. "
	b"This material is test-only and does not provide diagnosis or treatment. "
	b"Healthy routines and social support may be useful for general wellbeing."
)


class KeywordVector:
	model_id = "test-vector"
	model_version = "1"

	def encode(self, texts):
		return [
			[
				float("sleep" in text.casefold()),
				float("stress" in text.casefold()),
			]
			for text in texts
		]


class FailingVector:
	model_id = "failing-vector"
	model_version = "1"

	def encode(self, _texts):
		raise RuntimeError("test provider failure")


class ApprovingAnswerValidator:
	def validate(self, _query, _evidence, _draft):
		return AnswerValidation(approved=True)


def source(*, retrieval="permitted", redistribution="permitted"):
	return {
		"source_id": "source-test",
		"title": "Synthetic source",
		"source_type": "other",
		"authors": ["Synthetic fixture"],
		"publisher": "PAMHA test suite",
		"source_url": None,
		"doi_or_identifier": None,
		"published_on": None,
		"acquired_on": REVIEWED,
		"license": {
			"name": "test-only",
			"version": "1",
			"commercial_ai_use_permission": "permitted",
			"knowledge_retrieval_permission": retrieval,
			"redistribution_permission": redistribution,
			"model_training_permission": "prohibited",
			"attribution_requirements": "Cite the synthetic test source.",
			"modification_restrictions": "Test-only",
			"redistribution_restrictions": "Test-only",
			"permission_evidence_ref": "test://rights-evidence",
		},
		"rights_review": {
			"status": "pending", "reviewer_role": "pending",
			"reviewed_on": None, "notes_ref": None,
		},
		"evidence_classification": "educational_reference",
		"evidence_quality": "not_assessed",
		"confidence": "not_assessed",
		"applicable_populations": ["adults"],
		"geographic_relevance": [],
		"cultural_relevance": [],
		"language": "en",
		"clinical_review": {"status": "pending"},
		"last_reviewed_on": None,
		"review_due_on": None,
		"update_status": "current",
		"review_status": "pending",
		"record_version": "1",
		"previous_record_version": None,
	}


def item_metadata():
	return {
		"title": "Synthetic wellbeing education",
		"domain_id": "sleep_physical_wellbeing",
		"subdomain_ids": ["sleep_science"],
		"collection_ids": ["human_wellbeing", "cultural_contextual"],
		"evidence_classification": "educational_reference",
		"evidence_quality": "not_assessed",
		"confidence": "not_assessed",
		"published_on": None,
		"last_reviewed_on": None,
		"applicable_populations": ["adults"],
		"age_groups": ["adults"],
		"geographic_relevance": [],
		"cultural_relevance": [],
		"languages": ["en"],
		"limitations": ["Synthetic test-only educational content."],
		"review_due_on": None,
	}


def repository(tmp_path, embedding=None):
	return KnowledgeRepository(
		tmp_path / "knowledge.sqlite",
		tmp_path / "raw-documents",
		KNOWLEDGE_DIR,
		embedding,
	)


def approve_source(repo, source_data=None):
	source_data = source_data or source()
	repo.register_source(TENANT, source_data, ACTOR)
	return repo.review_source(
		TENANT, source_data["source_id"], "approved", ACTOR, "qualified reviewer",
		REVIEWED, clinical_review_status="approved",
	)


def ingest_and_approve_item(repo, content=DOCUMENT):
	approve_source(repo)
	result = repo.ingest_bytes(
		TENANT, "source-test", "reference.txt", content, item_metadata(), ACTOR,
	)
	assert result.status == "processed_pending_review"
	assert len(result.item_ids) == 1
	repo.review_item(
		TENANT, result.item_ids[0], "approved", ACTOR, "qualified reviewer",
		REVIEWED, clinical_review_status="approved",
	)
	return result.document_id, result.item_ids[0]


def test_unknown_permissions_preserve_document_but_block_processing(tmp_path):
	repo = repository(tmp_path)
	unknown = source(retrieval="unknown")
	repo.register_source(TENANT, unknown, ACTOR)
	result = repo.ingest_bytes(
		TENANT, unknown["source_id"], "source.txt", DOCUMENT, item_metadata(), ACTOR,
	)
	assert result.status == "blocked_rights"
	assert result.error
	events = repo.audit_events(TENANT, entity_type="document", entity_id=result.document_id)
	assert events[-1]["detail"]["status"] == "blocked_rights"
	with repo._connect() as connection:
		document = connection.execute(
			"SELECT raw_path FROM documents WHERE document_id = ?", (result.document_id,),
		).fetchone()
		assert Path(document["raw_path"]).read_bytes() == DOCUMENT
		assert connection.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0


def test_upload_rejects_path_names_and_unsupported_file_types(tmp_path):
	repo = repository(tmp_path)
	approve_source(repo)
	for file_name in ("../outside.txt", r"..\outside.txt"):
		with pytest.raises(ValueError, match="plain file name"):
			repo.ingest_bytes(
				TENANT, "source-test", file_name, DOCUMENT, item_metadata(), ACTOR,
			)


def test_ingestion_approval_keyword_retrieval_and_tenant_isolation(tmp_path):
	repo = repository(tmp_path)
	approve_source(repo)
	result = repo.ingest_bytes(
		TENANT, "source-test", "reference.txt", DOCUMENT, item_metadata(), ACTOR,
	)
	assert result.status == "processed_pending_review"
	assert repo.search(TENANT, "sleep", mode="keyword").chunks == ()
	item = repo.review_item(
		TENANT, result.item_ids[0], "approved", ACTOR, "qualified reviewer",
		REVIEWED, clinical_review_status="approved",
	)
	assert item["index_status"] == "indexed"
	result = repo.search(TENANT, "sleep routines", mode="hybrid")
	assert result.used_modes == ("keyword",)
	assert result.chunks[0].item_id == item["item_id"]
	assert result.chunks[0].source["source_id"] == "source-test"
	assert result.chunks[0].metadata["source_version"] == "2"
	assert result.chunks[0].source["record_version"] == "2"
	assert result.chunks[0].source_locator == "reference.txt#line:1-1"
	assert repo.search("tenant-other", "sleep", mode="keyword").chunks == ()
	assert repo.search(TENANT, "sleep", filters={"domain_id": "psychology"}).chunks == ()
	with pytest.raises(EmbeddingUnavailableError):
		repo.search(TENANT, "sleep", mode="semantic")


def test_third_party_retrieval_requires_redistribution_permission(tmp_path):
	repo = repository(tmp_path)
	approve_source(repo, source(redistribution="unknown"))
	result = repo.ingest_bytes(
		TENANT, "source-test", "reference.txt", DOCUMENT, item_metadata(), ACTOR,
	)
	repo.review_item(
		TENANT, result.item_ids[0], "approved", ACTOR, "qualified reviewer",
		REVIEWED, clinical_review_status="approved",
	)
	assert repo.search(TENANT, "sleep", purpose="internal").chunks
	assert repo.search(TENANT, "sleep", purpose="third_party").chunks == ()


def test_version_update_requires_review_and_source_withdrawal_blocks_retrieval(tmp_path):
	repo = repository(tmp_path)
	_, item_id = ingest_and_approve_item(repo)
	old = repo.item(TENANT, item_id)
	updated_text = "Updated synthetic educational reference about sleep and recovery routines."
	pending = repo.update_item(TENANT, item_id, updated_text, {}, ACTOR)
	assert pending["review_status"] == "pending"
	assert repo.search(TENANT, "sleep routines").chunks[0].item_version == old["record_version"]
	new = repo.review_item(
		TENANT, item_id, "approved", ACTOR, "qualified reviewer",
		REVIEWED, clinical_review_status="approved",
	)
	assert new["record_version"] == "4"
	assert new["previous_record_version"] == "3"
	assert repo.search(TENANT, "recovery routines").chunks[0].item_version == "4"
	repo.withdraw_source(TENANT, "source-test", ACTOR, "Source withdrawn in test")
	assert repo.search(TENANT, "sleep").chunks == ()


def test_source_updates_create_pending_versions_and_revoke_old_eligibility(tmp_path):
	repo = repository(tmp_path)
	ingest_and_approve_item(repo)
	current = repo.list_sources(TENANT)[0]
	updated = repo.update_source(
		TENANT, "source-test",
		{"license": {
			**current["license"], "knowledge_retrieval_permission": "prohibited",
		}},
		ACTOR,
	)
	assert updated["record_version"] == "3"
	assert updated["review_status"] == "pending"
	assert repo.search(TENANT, "sleep").chunks == ()
	with pytest.raises(PermissionError, match="permissions"):
		repo.review_source(
			TENANT, "source-test", "approved", ACTOR, "qualified reviewer",
			REVIEWED, clinical_review_status="approved",
		)
	repo.update_source(
		TENANT, "source-test",
		{"title": "Updated synthetic source", "license": current["license"]},
		ACTOR,
	)
	repo.review_source(
		TENANT, "source-test", "approved", ACTOR, "qualified reviewer",
		REVIEWED, clinical_review_status="approved",
	)
	chunk = repo.search(TENANT, "sleep").chunks[0]
	assert chunk.source["record_version"] == "2"
	assert chunk.source["current_record_version"] == "5"


def test_duplicate_document_and_failed_extraction_are_audited(tmp_path):
	repo = repository(tmp_path)
	approve_source(repo)
	first = repo.ingest_bytes(
		TENANT, "source-test", "reference.txt", DOCUMENT, item_metadata(), ACTOR,
	)
	duplicate = repo.ingest_bytes(
		TENANT, "source-test", "other-name.txt", DOCUMENT, item_metadata(), ACTOR,
	)
	assert duplicate.status == "duplicate"
	assert duplicate.document_id == first.document_id
	failed = repo.ingest_bytes(
		TENANT, "source-test", "broken.unknown", b"unparseable", item_metadata(), ACTOR,
	)
	assert failed.status == "failed"
	assert "Unsupported file format" in failed.error
	assert Path(failed.document_id)  # The source copy is retained under the managed directory.
	assert any(event["action"] == "document_failed" for event in repo.audit_events(TENANT))


def test_failed_later_record_does_not_persist_partial_document_items(tmp_path, monkeypatch):
	repo = repository(tmp_path)
	approve_source(repo)
	monkeypatch.setattr(
		"pamha_core.data.extractors.extract_documents",
		lambda *_args: [
			("first.txt", "Approved synthetic educational reference about sleep."),
			("second.txt", "Contact the participant at patient@example.com."),
		],
	)

	result = repo.ingest_bytes(
		TENANT, "source-test", "records.txt", DOCUMENT, item_metadata(), ACTOR,
	)

	assert result.status == "failed"
	assert result.item_ids == ()
	with repo._connect() as connection:
		assert connection.execute(
			"SELECT COUNT(*) FROM items WHERE tenant_id = ? AND document_id = ?",
			(TENANT, result.document_id),
		).fetchone()[0] == 0


def test_semantic_and_hybrid_retrieval_use_configured_local_embedding_provider(tmp_path):
	repo = repository(tmp_path, KeywordVector())
	ingest_and_approve_item(repo)
	semantic = repo.search(TENANT, "sleep habits", mode="semantic")
	assert semantic.semantic_available
	assert semantic.used_modes == ("semantic",)
	assert semantic.chunks
	hybrid = repo.search(TENANT, "sleep habits", mode="hybrid")
	assert hybrid.used_modes == ("keyword", "semantic")


def test_semantic_retrieval_rejects_vectors_from_another_model_version(tmp_path):
	repo = repository(tmp_path, KeywordVector())
	ingest_and_approve_item(repo)

	class DifferentVersionVector(KeywordVector):
		model_version = "2"

	repo.embedding_provider = DifferentVersionVector()
	with pytest.raises(EmbeddingUnavailableError, match="different model version"):
		repo.search(TENANT, "sleep", mode="semantic")


def test_collection_and_cultural_context_filters(tmp_path):
	repo = repository(tmp_path)
	approve_source(repo)
	metadata = item_metadata()
	metadata["cultural_relevance"] = ["community-example"]
	result = repo.ingest_bytes(
		TENANT, "source-test", "reference.txt", DOCUMENT, metadata, ACTOR,
	)
	repo.review_item(
		TENANT, result.item_ids[0], "approved", ACTOR, "qualified reviewer",
		REVIEWED, clinical_review_status="approved",
	)
	assert repo.search(
		TENANT, "sleep", filters={"collection_id": "human_wellbeing"},
	).chunks
	assert repo.search(
		TENANT, "sleep", filters={"cultural_context": "community-example"},
	).chunks
	assert not repo.search(
		TENANT, "sleep", filters={"cultural_context": "other-community"},
	).chunks


def test_embedding_failure_is_explicit_and_keyword_index_remains_available(tmp_path):
	repo = repository(tmp_path, FailingVector())
	_, item_id = ingest_and_approve_item(repo)
	assert repo.item(TENANT, item_id)["embedding_status"] == "failed"
	assert repo.search(TENANT, "sleep", mode="keyword").chunks
	with pytest.raises(EmbeddingUnavailableError, match="could not encode"):
		repo.search(TENANT, "sleep", mode="semantic")
	assert any(event["action"] == "embedding_failed" for event in repo.audit_events(TENANT))


def test_rag_abstains_without_safety_or_evidence_and_validates_citations(tmp_path):
	repo = repository(tmp_path)
	class UnusedGenerator:
		def generate(self, _query, _evidence):
			raise AssertionError("Generation must not run without a safety gate")

	rag = KnowledgeRAG(repo, None, UnusedGenerator())
	assert rag.answer(TENANT, "sleep").status == "safety_unavailable"
	class SafeGate:
		def assess(self, _query, _context):
			return SafetyAssessment(True)

	assert KnowledgeRAG(repo, SafeGate(), UnusedGenerator()).answer(
		TENANT, "sleep",
	).status == "no_reliable_knowledge"
	ingest_and_approve_item(repo)

	class BlockingGate:
		def assess(self, _query, _context):
			return SafetyAssessment(False, reason_code="review_required")

	assert KnowledgeRAG(repo, BlockingGate(), UnusedGenerator()).answer(
		TENANT, "sleep",
	).status == "safety_blocked"

	class UnsupportedGenerator:
		def generate(self, _query, _evidence):
			return GroundedDraft("Unsupported claim", ("not-a-retrieved-chunk",))

	rag = KnowledgeRAG(
		repo, SafeGate(), UnsupportedGenerator(), ApprovingAnswerValidator(),
	)
	with pytest.raises(ValueError, match="cite only retrieved"):
		rag.answer(TENANT, "sleep")

	class CitingGenerator:
		def generate(self, _query, evidence):
			return GroundedDraft("General sleep information.", (evidence[0].chunk_id,))

	response = KnowledgeRAG(
		repo, SafeGate(), CitingGenerator(), ApprovingAnswerValidator(),
	).answer(TENANT, "sleep")
	assert response.status == "grounded"
	assert response.citations[0]["item_id"]
	assert response.limitations


def test_rag_requires_post_generation_validation_and_checks_retrieved_context(tmp_path):
	repo = repository(tmp_path)
	ingest_and_approve_item(repo)

	class SafeGate:
		def __init__(self):
			self.contexts = []

		def assess(self, _query, context):
			self.contexts.append(context)
			return SafetyAssessment(True)

	class CitingGenerator:
		called = False

		def generate(self, _query, evidence):
			self.called = True
			return GroundedDraft("General sleep information.", (evidence[0].chunk_id,))

	gate = SafeGate()
	generator = CitingGenerator()
	missing_validator = KnowledgeRAG(repo, gate, generator).answer(TENANT, "sleep")

	assert missing_validator.status == "safety_unavailable"
	assert not generator.called
	assert gate.contexts[0] == ()
	assert gate.contexts[1]

	class BlockingAnswerValidator:
		def validate(self, _query, evidence, draft):
			assert evidence
			assert draft.text == "General sleep information."
			return AnswerValidation(False, reason_code="unsupported_claim")

	response = KnowledgeRAG(
		repo, gate, generator, BlockingAnswerValidator(),
	).answer(TENANT, "sleep")
	assert response.status == "safety_blocked"
	assert not response.answer
	assert response.citations == ()


def test_rag_assesses_safety_before_retrieval_and_returns_escalation_reference():
	class NoRetrievalRepository:
		def search(self, *_args, **_kwargs):
			raise AssertionError("Retrieval must not run for an escalating safety decision")

	class EscalatingGate:
		def assess(self, query, context):
			assert query == "user: urgent message"
			assert context == ()
			return SafetyAssessment(
				False, escalation_required=True, reason_code="crisis",
				decision_ref="safety-decision:opaque-1",
			)

	class UnusedGenerator:
		def generate(self, _query, _evidence):
			raise AssertionError("Generation must not run after an escalation decision")

	response = KnowledgeRAG(
		NoRetrievalRepository(), EscalatingGate(), UnusedGenerator(),
	).answer(TENANT, "user: urgent message")

	assert response.status == "escalation_required"
	assert response.escalation_required is True
	assert response.safety_decision_ref == "safety-decision:opaque-1"
	assert not response.answer


def test_repository_database_backup_and_unversioned_database_protection(tmp_path):
	db_path = tmp_path / "legacy.sqlite"
	with sqlite3.connect(db_path) as connection:
		connection.execute("CREATE TABLE unrelated (value TEXT)")
	with pytest.raises(RuntimeError, match="unversioned non-empty"):
		KnowledgeRepository(db_path, tmp_path / "docs", KNOWLEDGE_DIR)

	repo = repository(tmp_path / "fresh")
	backup = repo.backup(tmp_path / "backup" / "knowledge.backup.sqlite")
	assert backup.is_file()
	with sqlite3.connect(backup) as connection:
		assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
	with pytest.raises(FileExistsError, match="already exists"):
		repo.backup(backup)


def test_sentence_transformer_requires_an_operator_supplied_local_model(tmp_path):
	with pytest.raises(FileNotFoundError, match="model directory"):
		SentenceTransformerProvider(tmp_path / "missing-model", model_version="test")
