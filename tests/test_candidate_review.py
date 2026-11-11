import gzip
import hashlib
import json
import zipfile
from pathlib import Path

from pamha_core.data.acquisition import (
	_pmc_article_from_oai,
	_pmc_attribution,
	_pmc_training_text,
)
from pamha_core.data.candidate_review import (
	_candidate_text,
	build_candidate_corpus_statistics,
	review_medlineplus,
	review_mesh_candidate,
	review_pmc_candidates,
)
from pamha_core.data.cleaning import identify_language_profile
from pamha_core.data.mesh import build_mesh_term_candidate


def test_medlineplus_review_verifies_each_document_without_approving(tmp_path):
	archive_path = tmp_path / "medlineplus.zip"
	xml = """<?xml version="1.0" encoding="UTF-8"?>
	<health-topics>
	  <health-topic id="100" title="Sleep Health" language="English"
	    url="https://medlineplus.gov/sleephealth.html">
	    <full-summary>&lt;p&gt;Sleep health supports daily functioning. People can learn about healthy sleep routines and when to seek reliable information.&lt;/p&gt;</full-summary>
	  </health-topic>
	  <health-topic id="200" title="Salud" language="Spanish"
	    url="https://medlineplus.gov/spanish/">
	    <full-summary>&lt;p&gt;Contenido en español.&lt;/p&gt;</full-summary>
	  </health-topic>
	  <health-topic id="300" title="No summary" language="English"
	    url="https://medlineplus.gov/no-summary.html"/>
	</health-topics>""".encode()
	with zipfile.ZipFile(archive_path, "w") as archive:
		archive.writestr("mplus_topics_2026-11-10.xml", xml)
	candidate_path = tmp_path / "candidates.jsonl"
	candidate = {
		"document_id": "100",
		"title": "Sleep Health",
		"text": "Sleep health supports daily functioning. People can learn about healthy sleep routines and when to seek reliable information.",
		"source": "MedlinePlus",
		"source_url": "https://medlineplus.gov/sleephealth.html",
		"release": "2026-11-10",
		"attribution": "Source: MedlinePlus, National Library of Medicine.",
		"approval_status": "pending",
		"training_eligible": False,
	}
	candidate_path.write_text(json.dumps(candidate) + "\n", encoding="utf-8")

	report = review_medlineplus(
		archive_path, candidate_path, tmp_path / "review.json")

	document = report["documents"][0]
	assert report["summary"]["candidate_documents"] == 1
	assert report["summary"]["source_xml_english_records"] == 2
	assert report["summary"]["source_matched_candidates"] == 1
	assert report["summary"]["missing_source_records_without_summary"] == 1
	assert report["missing_candidate_source_records"][0]["disposition"] == "not_extracted_no_full_summary"
	assert document["source_verified"] is True
	assert document["commercial_use_status"].startswith("US_public_domain_statement_verified")
	assert document["approval_status"] == "pending"
	assert document["training_eligible"] is False


def test_mesh_review_recomputes_candidate_hash_and_counts_synonyms(tmp_path):
	archive_path = tmp_path / "desc2026.xml.gz"
	xml = b"""<?xml version="1.0" encoding="UTF-8"?>
	<DescriptorRecordSet>
	  <DescriptorRecord>
	    <DescriptorName><String>Sleep</String></DescriptorName>
	    <ConceptList><Concept><TermList>
	      <Term RecordPreferredTermYN="Y"><String>Sleep</String></Term>
	      <Term RecordPreferredTermYN="N"><String>Sleep health</String></Term>
	    </TermList></Concept></ConceptList>
	  </DescriptorRecord>
	</DescriptorRecordSet>"""
	with gzip.open(archive_path, "wb") as stream:
		stream.write(xml)
	candidate_path = tmp_path / "mesh-candidate.json"
	build_mesh_term_candidate(archive_path, candidate_path)

	report = review_mesh_candidate(
		archive_path, candidate_path, tmp_path / "mesh-review.json")

	assert report["extraction"]["descriptor_records"] == 1
	assert report["extraction"]["descriptor_records_with_record_preferred_term"] == 1
	assert report["extraction"]["nonpreferred_synonym_entries"] == 1
	assert report["extraction"]["candidate_hash_and_extraction_match"] is True
	assert report["extraction"]["descriptor_name_entries_already_in_term_list"] == 1
	assert report["extraction"]["duplicate_extra_occurrences"] == 0
	assert report["training_eligible"] is False


def test_pmc_review_verifies_raw_extract_license_and_attribution(tmp_path):
	raw_path = tmp_path / "PMC123.xml"
	raw_path.write_text(
		"""<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"
		  xmlns:j="https://jats.nlm.nih.gov/ns/archiving/1.4/"
		  xmlns:ali="http://www.niso.org/schemas/ali/1.0/">
		  <GetRecord><record><metadata><j:article article-type="research-article" xml:lang="en">
		    <j:front><j:article-meta>
		      <j:article-id pub-id-type="pmcid">PMC123</j:article-id>
		      <j:article-id pub-id-type="doi">10.0000/example</j:article-id>
		      <j:title-group><j:article-title>Sleep and anxiety study</j:article-title></j:title-group>
		      <j:contrib-group><j:contrib contrib-type="author"><j:name>
		        <j:given-names>Ada</j:given-names><j:surname>Writer</j:surname>
		      </j:name></j:contrib></j:contrib-group>
		      <j:permissions><j:license><ali:license_ref>
		        https://creativecommons.org/licenses/by/4.0/
		      </ali:license_ref></j:license></j:permissions>
		    </j:article-meta></j:front>
		    <j:abstract><j:p>Sleep and anxiety require careful clinical research.</j:p></j:abstract>
		    <j:body><j:sec><j:p>Psychiatry and treatment are relevant.</j:p></j:sec></j:body>
		  </j:article></metadata></record></GetRecord>
		</OAI-PMH>""",
		encoding="utf-8",
	)
	raw_data = raw_path.read_bytes()
	article, metadata = _pmc_article_from_oai(raw_data, "PMC123")
	text = _pmc_training_text(article)
	assert metadata["authors"] == ["Ada Writer"]
	assert "Adapted:" in _pmc_attribution(metadata, "PMC123")
	extracted_path = tmp_path / "PMC123.json"
	extracted_path.write_text(
		json.dumps({
			"document_id": "PMC123",
			"title": metadata["title"],
			"doi": metadata["doi"],
			"authors": metadata["authors"],
			"language": metadata["language"],
			"text": text,
			"source_url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC123/",
			"license": "CC BY",
			"attribution": _pmc_attribution(metadata, "PMC123"),
			"approval_status": "pending",
			"training_eligible": False,
		}),
		encoding="utf-8",
	)
	manifest_path = tmp_path / "acquisition-manifest.json"
	manifest_path.write_text(
		json.dumps({
			"schema_version": 1,
			"records": [{
				"source": "pmc",
				"raw_path": str(raw_path),
				"extracted_path": str(extracted_path),
				"file_size_bytes": len(raw_data),
				"sha256": hashlib.sha256(raw_data).hexdigest(),
				"article_metadata": metadata,
				"extracted_size_bytes": extracted_path.stat().st_size,
			}],
		}),
		encoding="utf-8",
	)

	report = review_pmc_candidates(manifest_path, tmp_path / "review.json")

	document = report["documents"][0]
	assert all(document["checks"].values())
	assert report["summary"]["source_documents"] == 1
	assert report["summary"]["extracted_documents"] == 1
	assert report["summary"]["training_eligible_documents"] == 0
	assert report["summary"]["specialist_term_counts"]["anxiety"]["documents"] == 1
	assert document["license_use_assessment"] == "pending_data_compliance_officer_review"


def test_candidate_text_extracts_nested_dialogue_content_not_metadata():
	record = {
		"messages": [
			{"role": "user", "content": "I need sleep advice."},
			{"role": "assistant", "content": "Try a consistent sleep routine."},
		],
		"source_file": "dialogue.jsonl",
		"task_type": "wellbeing",
	}

	assert _candidate_text(record) == (
		"I need sleep advice.\nTry a consistent sleep routine."
	)


def test_language_profile_separates_english_mixed_and_uncertain_documents():
	english = (
		"This English passage discusses health, education, families, and daily life. "
		"People can read useful information and make informed decisions for their future. "
	) * 12
	spanish = (
		"Este texto en español habla de salud, educación, familias y la vida cotidiana. "
		"Las personas pueden leer información útil y tomar decisiones informadas para su futuro. "
	) * 12

	assert identify_language_profile(english)["language"] == "en"
	mixed = identify_language_profile(english + spanish + english)
	assert mixed["status"] == "mixed"
	assert identify_language_profile("Short text.")["status"] == "uncertain"


def test_corpus_statistics_separate_inventory_candidates_and_failures(tmp_path):
	data_root = tmp_path / "data"
	reports = data_root / "tokenizer" / "reports"
	medline_path = (
		data_root / "tokenizer" / "extracted" / "medlineplus" / "2026-11-10"
		/ "english_public_domain_summary_candidates_2026-11-10.jsonl"
	)
	medline_path.parent.mkdir(parents=True)
	medline_path.write_text(
		json.dumps({
			"document_id": "100",
			"text": "Public health information.",
			"attribution": "Source: MedlinePlus, National Library of Medicine.",
		}) + "\n",
		encoding="utf-8",
	)
	reports.mkdir(parents=True)
	medline_source = data_root / "raw" / "medlineplus.zip"
	medline_source.parent.mkdir(parents=True)
	medline_source.write_bytes(b"medline source fixture")
	(reports / "medlineplus-2026-11-10-review.json").write_text(
		json.dumps({
			"source": {"source_archive_sha256": hashlib.sha256(
				medline_source.read_bytes()).hexdigest()},
			"summary": {
				"source_xml_english_records": 2,
				"missing_source_records_without_summary": 1,
			},
			"documents": [{"document_id": "100", "source_verified": True}],
			"missing_candidate_source_records": [{
				"document_id": "200",
				"source_url": "https://medlineplus.gov/no-summary.html",
				"summary_character_count": 0,
				"disposition": "not_extracted_no_full_summary",
			}],
		}),
		encoding="utf-8",
	)
	(data_root / "tokenizer" / "acquisition-manifest.json").write_text(
		json.dumps({"records": [{
			"source": "medlineplus",
			"raw_path": str(medline_source),
			"sha256": hashlib.sha256(medline_source.read_bytes()).hexdigest(),
			"file_size_bytes": medline_source.stat().st_size,
			"extracted_size_bytes": medline_path.stat().st_size,
		}]}),
		encoding="utf-8")

	fleurs_root = (
		data_root / "quarantine" / "candidates" / "google-fleurs"
		/ "70bb2e84b976b7e960aa89f1c648e09c59f894dd"
	)
	fleurs_root.mkdir(parents=True)
	fleurs_text = (
		"This is a clear English transcript about families, education, and public health. "
		"It contains enough everyday words to identify the language with confidence."
	)
	fleurs_candidate = {"record_id": "1", "text": fleurs_text,
		"text_sha256": hashlib.sha256(fleurs_text.encode()).hexdigest()}
	(fleurs_root / "candidate_records.jsonl").write_text(
		json.dumps(fleurs_candidate) + "\n", encoding="utf-8")
	fleurs_source = (
		data_root / "raw" / "candidates" / "google-fleurs"
		/ "70bb2e84b976b7e960aa89f1c648e09c59f894dd" / "data" / "en_us"
	)
	fleurs_source.mkdir(parents=True)
	fleurs_train = fleurs_source / "train.tsv"
	fleurs_train.write_bytes(b"pinned source fixture")
	(fleurs_root / "candidate_manifest.json").write_text(
		json.dumps({
			"counts": {"input_rows": 3, "excluded_records": 2},
			"source": {"source_file_sha256": hashlib.sha256(
				fleurs_train.read_bytes()).hexdigest()},
		}),
		encoding="utf-8")

	specialized_root = data_root / "quarantine" / "mental_health" / "specialized"
	processed = specialized_root / "sample" / "candidate.jsonl.gz"
	processed.parent.mkdir(parents=True)
	with gzip.open(processed, "wt", encoding="utf-8") as stream:
		stream.write(json.dumps({"text": "A specialized candidate text."}) + "\n")
	source_file = data_root / "raw" / "sample.csv"
	source_file.parent.mkdir(parents=True, exist_ok=True)
	source_file.write_text("source", encoding="utf-8")
	source_hash = hashlib.sha256(source_file.read_bytes()).hexdigest()
	processed_hash = hashlib.sha256(processed.read_bytes()).hexdigest()
	manifest = {
		"datasets": [{
			"dataset_id": "sample",
			"files": [{
				"source_file": "data/raw/sample.csv",
				"source_file_sha256": source_hash,
				"records": 4,
				"accepted_records": 2,
				"incomplete_records": 1,
				"invalid_records": 1,
				"exact_duplicate_records_excluded": 1,
				"processed_file": "data/quarantine/mental_health/specialized/sample/candidate.jsonl.gz",
				"processed_file_sha256": processed_hash,
			}, {
				"source_file": "data/raw/sample_duplicate.json",
				"records": 4,
				"accepted_records": 0,
				"processing": "audited_but_not_emitted_duplicate_representation",
			}],
		}],
	}
	(specialized_root / "dataset_manifest.json").write_text(
		json.dumps(manifest), encoding="utf-8")

	report = build_candidate_corpus_statistics(
		data_root, reports / "corpus-statistics.json")

	assert report["combined_candidate_documents"]["source_documents"] == 9
	assert report["combined_candidate_documents"][
		"source_input_records_including_duplicate_representations"] == 13
	assert report["combined_candidate_documents"]["candidate_records"] == 3
	assert report["combined_candidate_documents"]["extracted_documents"] == 3
	assert report["combined_candidate_documents"]["extraction_failures"] == 0
	assert report["datasets"]["sample"]["source_records_by_disposition"][
		"incomplete"] == 1
	assert report["datasets"]["sample"]["source_records_by_disposition"][
		"invalid"] == 1
	assert report["datasets"]["sample"]["source_records_by_disposition"][
		"exact_duplicate_excluded"] == 1
	assert report["datasets"]["sample"]["source_records_by_disposition"][
		"duplicate_representation_not_independent"] == 4
	assert report["datasets"]["medlineplus"]["source_records_by_disposition"][
		"missing_text"] == 1
	assert report["combined_candidate_documents"]["documents_pending_rights_review"] == 3
	assert report["combined_candidate_documents"][
		"documents_approved_for_commercial_tokenizer_training"] == 0
	register = Path(report["document_level_rights_register"]["path"])
	with gzip.open(register, "rt", encoding="utf-8") as stream:
		entries = [json.loads(line) for line in stream]
	assert len(entries) == 7
	document_entries = [
		entry for entry in entries
		if entry["record_type"] == "document_rights_review"
	]
	assert len(document_entries) == 3
	assert all(entry["training_eligible"] is False for entry in document_entries)
	assert all("document_text_sha256" in entry for entry in document_entries)
	missing_medline_record = next(
		entry for entry in entries
		if entry.get("source_record_id") == "200"
	)
	assert missing_medline_record["exclusion_reasons"] == [
		"not_extracted_no_full_summary"
	]
	assert report["language_measurement_cache"]["cache_misses_this_run"] == 3
	repeated_report = build_candidate_corpus_statistics(
		data_root, reports / "corpus-statistics.json")
	assert repeated_report["language_measurement_cache"]["cache_hits_this_run"] == 3
	assert repeated_report["combined_candidate_documents"] == (
		report["combined_candidate_documents"])
