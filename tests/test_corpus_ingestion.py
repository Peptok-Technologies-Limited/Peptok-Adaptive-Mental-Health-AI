import hashlib
import json
from pathlib import Path

import pytest
from jsonschema import validate

import pamha_core.training.trainer as trainer_module
from pamha_core.configs import ModelConfig, TrainingConfig
from pamha_core.data import (
	DatasetRegistry,
	load_prepared_split,
	prepare_corpus,
	verify_prepared_dataset,
)
from pamha_core.evaluation import evaluate_unseen_corpus
from pamha_core.tokenizer import load_tokenizer, train_tokenizer_experiments
from pamha_core.tokenizer.training import validate_tokenizer_for_dataset
from pamha_core.training import train
from pamha_core.training.checkpoint import load_checkpoint_payload


def _review_details():
	return {
		"copyright_and_ownership": True,
		"license_compatibility": True,
		"commercial_training_permission": True,
		"ai_training_permission": True,
		"attribution_requirements": True,
		"modification_and_redistribution": True,
		"privacy_and_data_protection": True,
		"private_user_content_excluded": True,
		"minors_personal_information_excluded": True,
		"public_domain_verified": False,
		"review_notes": "Synthetic automated test evidence; not legal clearance.",
	}


def _register_source(registry, *, category="general_language"):
	metadata = {
		"dataset_name": "Synthetic test collection",
		"original_source": "Generated synthetic fixture",
		"publisher": "PAMHA-Core test suite",
		"source_url": "",
		"author_rightsholder": "Test generator",
		"license_name": "Synthetic test-only terms",
		"license_version": "1",
		"commercial_ml_training_permission": True,
		"ai_training_permission": True,
		"acquisition_method": "generated_in_test",
		"source_type": "other_approved",
		"modification_restrictions": "Test only",
		"redistribution_restrictions": "Test only",
		"attribution_requirements": "Synthetic test fixture",
		"date_acquired": "2026-01-01",
		"category": category,
	}
	source_schema = json.loads(
		(Path(__file__).parents[1] / "configs" / "corpus-source.schema.json").read_text(encoding="utf-8")
	)
	validate(metadata, source_schema)
	return registry.register_source(**metadata)


def test_synthetic_batch_ingests_only_approved_documents_and_emits_versioned_corpus(
	tmp_path,
	monkeypatch,
):
	registry = DatasetRegistry(tmp_path / "registry.sqlite", tenant_id="synthetic-test")
	general_source = _register_source(registry)
	excluded_source = _register_source(registry, category="educational_material")
	evidence_path = tmp_path / "synthetic-review-evidence.txt"
	evidence_path.write_text("Synthetic review fixture, not legal clearance.", encoding="utf-8")
	evidence_hash = hashlib.sha256(evidence_path.read_bytes()).hexdigest()

	documents = [
		(
			"contact.txt",
			"This synthetic educational passage explains how people learn through practice and reflection. Contact the test author at sample@example.org for a fictional demonstration.",
		),
		(
			"wellbeing.txt",
			"This synthetic educational passage describes calm breathing and supportive routines. It is generated for testing only and contains no personal conversation or medical record.",
		),
		(
			"language.txt",
			"This synthetic educational passage explains clear communication, active listening, and respectful discussion between people in everyday situations.",
		),
		(
			"learning.txt",
			"This synthetic educational passage describes how curiosity, careful reading, and regular practice can support general language understanding.",
		),
	]
	document_ids = []
	for name, text in documents:
		path = tmp_path / name
		path.write_text(text, encoding="utf-8")
		document_id = registry.register_document(general_source, path)
		document_ids.append(document_id)
		registry.review_document(
			document_id,
			status="approved",
			reviewer="synthetic-test-reviewer",
			reviewed_at="2026-01-02",
			evidence_ref=str(evidence_path),
			evidence_sha256=evidence_hash,
			details=_review_details(),
		)

	private_path = tmp_path / "private-narrative.txt"
	private_path.write_text(
		"This synthetic test sentence says I have been discussing a diagnosis with my therapist, "
		"and must always remain outside the training corpus.",
		encoding="utf-8",
	)
	private_id = registry.register_document(general_source, private_path)
	registry.review_document(
		private_id,
		status="approved",
		reviewer="synthetic-test-reviewer",
		reviewed_at="2026-01-02",
		evidence_ref=str(evidence_path),
		evidence_sha256=evidence_hash,
		details=_review_details(),
	)

	excluded_path = tmp_path / "composition-excluded.txt"
	excluded_path.write_text(
		"This synthetic educational collection item is omitted by the configured category composition limit.",
		encoding="utf-8",
	)
	excluded_id = registry.register_document(excluded_source, excluded_path)
	registry.review_document(
		excluded_id,
		status="approved",
		reviewer="synthetic-test-reviewer",
		reviewed_at="2026-01-02",
		evidence_ref=str(evidence_path),
		evidence_sha256=evidence_hash,
		details=_review_details(),
	)

	output = prepare_corpus(
		registry.path,
		tmp_path / "prepared",
		tenant_id="synthetic-test",
		dataset_name="synthetic-corpus",
		min_characters=50,
		vocab_size=64,
		pii_action="redact",
		category_limits={"educational_material": 0},
	)

	manifest = verify_prepared_dataset(output)
	assert manifest["schema_version"] == 3
	prepared_schema = json.loads(
		(Path(__file__).parents[1] / "configs" / "prepared-dataset.schema.json").read_text(encoding="utf-8")
	)
	validate(manifest, prepared_schema)
	assert manifest["counts"]["accepted_text_documents"] == 4
	assert manifest["category_distribution"] == {"general_language": 4}
	assert manifest["source_inventory"][0]["ai_training_permission"] is True
	accepted = [
		json.loads(line)
		for split in ("train", "validation", "test")
		for line in (output / f"{split}.jsonl").read_text(encoding="utf-8").splitlines()
	]
	assert len(accepted) == 4
	assert len(load_prepared_split(output, "train")) == manifest["counts"]["training_records"]
	assert all(len(item["source_file_sha256"]) == 64 for item in accepted)
	assert all(item["approval_status"] == "approved" for item in accepted)
	assert any("[REDACTED_EMAIL]" in item["text"] for item in accepted)
	assert all("sample@example.org" not in item["text"] for item in accepted)
	document_schema = json.loads(
		(Path(__file__).parents[1] / "configs" / "corpus-document.schema.json").read_text(encoding="utf-8")
	)
	for item in accepted:
		validate(item, document_schema)
	assert not list(output.rglob("contact.txt"))
	assert registry.get_document(private_id)["processing_status"] == "quarantined"
	assert registry.get_document(excluded_id)["processing_reason"] == "category_excluded_by_composition_limit"
	report = json.loads((output / "quality_report.json").read_text(encoding="utf-8"))
	assert report["status"] == "complete"
	assert report["counts"]["quarantined_items"] == 1
	assert report["processing_configuration"]["pii_action"] == "redact"

	quarantine_output = prepare_corpus(
		registry.path,
		tmp_path / "prepared",
		tenant_id="synthetic-test",
		dataset_name="synthetic-corpus",
		min_characters=50,
		vocab_size=64,
		category_limits={"educational_material": 0},
	)
	quarantine_manifest = verify_prepared_dataset(quarantine_output)
	assert quarantine_manifest["dataset_identity"] != manifest["dataset_identity"]
	assert quarantine_manifest["counts"]["accepted_text_documents"] == 3
	assert quarantine_manifest["processing_configuration"]["pii_action"] == "quarantine"
	assert all(
		"sample@example.org" not in line
		for split in ("train", "validation", "test")
		for line in (quarantine_output / f"{split}.jsonl").read_text(encoding="utf-8").splitlines()
	)

	experiments_root = tmp_path / "tokenizer-experiments"
	selected = train_tokenizer_experiments(
		output,
		experiments_root,
		algorithms=("bpe", "unigram", "wordpiece"),
		vocab_sizes=(64, 96),
		selected_algorithm="bpe",
		selected_vocab_size=64,
	)
	selected_metadata = validate_tokenizer_for_dataset(selected, output)
	assert selected_metadata["dataset_identity"] == manifest["dataset_identity"]
	assert selected_metadata["pretrained_assets_used"] is False
	evaluation_report = json.loads((experiments_root / "evaluation_report.json").read_text(encoding="utf-8"))
	assert len(evaluation_report["candidates"]) == 6
	assert evaluation_report["selected_candidate"]["algorithm"] == "bpe"
	for algorithm in ("bpe", "unigram", "wordpiece"):
		candidate = experiments_root / "candidates" / f"{algorithm}-vocab-64"
		assert (candidate / "training.log").is_file()
		assert (candidate / "token_to_id.json").is_file()
		metrics = json.loads((candidate / "evaluation.json").read_text(encoding="utf-8"))
		assert 0 <= metrics["unknown_token_frequency"] <= 1
		assert metrics["utf8_bytes_per_content_token"] > 0
		assert metrics["encoding_tokens_per_second"] > 0
		assert 0 <= metrics["decoded_exact_document_rate"] <= 1
		assert metrics["specialist_term_coverage"]["covered_term_count"] >= 0
		loaded = load_tokenizer(candidate)
		assert loaded.vocab_size == metrics["actual_vocab_size"]

	wordpiece_dir = experiments_root / "candidates" / "wordpiece-vocab-64"
	training_config = TrainingConfig(
		model=ModelConfig(vocab_size=8, context_length=8, width=8, layers=1, heads=2, dropout=0),
		steps=2,
		batch_size=1,
		accumulation=2,
		warmup_steps=1,
		validation_fraction=0.1,
		eval_batches=1,
		log_every=1,
		save_every=1,
	)
	monkeypatch.setattr(
		TrainingConfig,
		"validate_model_parameter_count",
		lambda config: config.model.trainable_parameter_count,
	)
	training_output = tmp_path / "trained-with-wordpiece"
	save_checkpoint = trainer_module._save_training_checkpoint

	def interrupt_after_first_step(*args, **kwargs):
		save_checkpoint(*args, **kwargs)
		if args[4] == 1:
			raise RuntimeError("synthetic interruption after checkpoint")

	with monkeypatch.context() as patch:
		patch.setattr(trainer_module, "_save_training_checkpoint", interrupt_after_first_step)
		with pytest.raises(RuntimeError, match="synthetic interruption"):
			train(
				output,
				training_output,
				training_config,
				force_cpu=True,
				tokenizer_dir=wordpiece_dir,
			)
	interrupted_checkpoint = load_checkpoint_payload(training_output / "checkpoint.pt")
	assert interrupted_checkpoint["step"] == 1
	assert interrupted_checkpoint["scheduler"]["completed_steps"] == 1
	assert interrupted_checkpoint["training_state"]["tokens_processed"] == 16
	train(
		output,
		training_output,
		training_config,
		resume=True,
		force_cpu=True,
		tokenizer_dir=wordpiece_dir,
	)
	assert (training_output / "tokenizer.model.json").is_file()
	assert (training_output / "artifact.json").is_file()
	assert (
		validate_tokenizer_for_dataset(training_output, output)["tokenizer_version"]
		== (
			json.loads((training_output / "run_manifest.json").read_text(encoding="utf-8"))["tokenizer"][
				"tokenizer_version"
			]
		)
	)
	assert load_tokenizer(training_output).metadata()["type"] == "wordpiece"
	training_manifest = json.loads((training_output / "run_manifest.json").read_text(encoding="utf-8"))
	assert training_manifest["test_split_used"] is False
	assert training_manifest["training_window_count"] > 0
	validation_report = json.loads((training_output / "validation_report.json").read_text(encoding="utf-8"))
	assert validation_report["final"] is True
	assert validation_report["test_split_used"] is False
	assert validation_report["perplexity"] >= 1
	training_events = [
		json.loads(line)
		for line in (training_output / "training_history.jsonl").read_text(encoding="utf-8").splitlines()
	]
	assert any(event["event"] == "training" and event["tokens_processed"] > 0 for event in training_events)
	checkpoint_events = [
		json.loads(line)
		for line in (training_output / "checkpoint_history.jsonl").read_text(encoding="utf-8").splitlines()
	]
	assert any(event["event"] == "checkpoint" and event["step"] == 2 for event in checkpoint_events)
	checkpoint = load_checkpoint_payload(training_output / "checkpoint.pt")
	assert checkpoint["step"] == 2
	assert checkpoint["epoch"] > 0
	assert checkpoint["dataset_version"] == manifest["dataset_version"]
	assert checkpoint["scheduler"]["completed_steps"] == 2
	assert checkpoint["tokenizer"]["version"]
	assert checkpoint["tokenizer"]["location"] == "."
	assert checkpoint["training_configuration"]["steps"] == 2
	assert checkpoint["software_versions"]["pytorch"]
	assert checkpoint["optimizer"]["state"]
	assert checkpoint["training_state"]["tokens_processed"] == 32
	assert any(event.get("event") == "training" and event.get("training_loss", 0) > 0 for event in training_events)
	checkpoint_index = json.loads(
		(training_output / "checkpoint_index.json").read_text(encoding="utf-8")
	)
	assert checkpoint_index["latest"]["step"] == checkpoint_index["final"]["step"] == 2
	assert checkpoint_index["best"]["path"] == "checkpoint-best.pt"
	assert [item["step"] for item in checkpoint_index["periodic"]] == [1, 2]

	bundled_training_output = tmp_path / "trained-with-prepared-tokenizer"
	train(output, bundled_training_output, training_config, force_cpu=True)
	bundled_metadata = validate_tokenizer_for_dataset(bundled_training_output, output)
	bundled_run_manifest = json.loads(
		(bundled_training_output / "run_manifest.json").read_text(encoding="utf-8")
	)
	assert bundled_metadata == bundled_run_manifest["tokenizer"]
	assert bundled_metadata["type"] == "sentencepiece"
	assert not (bundled_training_output / "artifact.json").exists()
	evaluation = evaluate_unseen_corpus(
		output,
		bundled_training_output,
		tmp_path / "bundled-tokenizer-evaluation",
	)
	assert evaluation["model"]["tokenizer"]["artifact_manifest_sha256"] is None
