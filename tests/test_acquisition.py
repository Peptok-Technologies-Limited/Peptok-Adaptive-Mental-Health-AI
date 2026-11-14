import io
import json
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from defusedxml.common import EntitiesForbidden

from pamha_core.data import acquisition


class _Response(io.BytesIO):
	def __init__(self, content: bytes, *, status: int = 200, headers: dict[str, str] | None = None):
		super().__init__(content)
		self.status = status
		self.headers = headers or {}

	def geturl(self):
		return "https://medlineplus.gov/feed.zip"

	def __enter__(self):
		return self

	def __exit__(self, *exc_info):
		self.close()
		return bool(exc_info) and False


def test_download_resumes_verifies_and_records_pending_candidate(tmp_path, monkeypatch):
	manager = acquisition.AcquisitionManager(tmp_path / "tokenizer")
	target = manager.raw_dir / "medlineplus" / "feed.zip"
	target.parent.mkdir(parents=True)
	target.with_name("feed.zip.partial").write_bytes(b"ab")
	requests = []

	def fake_urlopen(request, timeout):
		requests.append(request)
		assert timeout == 60
		assert request.get_header("Range") == "bytes=2-"
		return _Response(
			b"cd",
			status=206,
			headers={"Content-Range": "bytes 2-3/4"},
		)

	monkeypatch.setattr(acquisition, "_urlopen_without_redirects", fake_urlopen)
	record = manager.download(
		source="medlineplus",
		url="https://medlineplus.gov/feed.zip",
		filename="feed.zip",
		allowed_hosts={"medlineplus.gov"},
		expected_bytes=4,
		max_bytes=4,
	)

	assert target.read_bytes() == b"abcd"
	assert record["approval_status"] == "pending"
	assert record["commercial_training_approval"] is False
	assert manager.verify()[0]["valid"] is True
	assert len(requests) == 1


def test_download_rejects_nonofficial_hosts(tmp_path):
	manager = acquisition.AcquisitionManager(tmp_path / "tokenizer")
	with pytest.raises(acquisition.AcquisitionError, match="non-official"):
		manager.download(
			source="medlineplus",
			url="https://example.com/feed.zip",
			filename="feed.zip",
			allowed_hosts={"medlineplus.gov"},
		)


def test_download_refuses_redirect_before_requesting_target(tmp_path):
	target_requests = []

	class TargetHandler(BaseHTTPRequestHandler):
		def do_GET(self):
			target_requests.append(self.path)
			self.send_response(200)
			self.end_headers()

		def log_message(self, *_args):
			pass

	with ThreadingHTTPServer(("127.0.0.1", 0), TargetHandler) as target:
		target_thread = threading.Thread(target=target.serve_forever)
		target_thread.start()

		class RedirectHandler(BaseHTTPRequestHandler):
			def do_GET(self):
				self.send_response(302)
				self.send_header(
					"Location",
					f"http://127.0.0.1:{target.server_port}/target",
				)
				self.end_headers()

			def log_message(self, *_args):
				pass

		try:
			with ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler) as redirect:
				redirect_thread = threading.Thread(target=redirect.serve_forever)
				redirect_thread.start()
				try:
					manager = acquisition.AcquisitionManager(tmp_path / "redirect")
					with pytest.raises(acquisition.AcquisitionError, match="redirects are refused"):
						manager.download(
							source="medlineplus",
							url=f"http://127.0.0.1:{redirect.server_port}/source",
							filename="feed.zip",
							allowed_hosts={"127.0.0.1"},
						)
				finally:
					redirect.shutdown()
					redirect_thread.join()
		finally:
			target.shutdown()
			target_thread.join()

	assert target_requests == []


def test_download_finalizes_a_complete_partial_without_restarting(tmp_path, monkeypatch):
	manager = acquisition.AcquisitionManager(tmp_path / "tokenizer")
	target = manager.raw_dir / "medlineplus" / "feed.zip"
	target.parent.mkdir(parents=True)
	target.with_name("feed.zip.partial").write_bytes(b"abcd")

	def unexpected_request(*_args, **_kwargs):
		assert _args or _kwargs
		raise AssertionError("A complete partial file should not be downloaded again")

	monkeypatch.setattr(acquisition, "_urlopen_without_redirects", unexpected_request)
	record = manager.download(
		source="medlineplus",
		url="https://medlineplus.gov/feed.zip",
		filename="feed.zip",
		allowed_hosts={"medlineplus.gov"},
		expected_bytes=4,
		max_bytes=4,
	)

	assert Path(record["raw_path"]).read_bytes() == b"abcd"
	assert record["reused_existing_file"] is False


def test_medlineplus_extraction_emits_english_summary_candidates_only(tmp_path):
	manager = acquisition.AcquisitionManager(tmp_path / "tokenizer")
	archive_path = manager.raw_dir / "source.zip"
	xml = b"""<?xml version="1.0" encoding="UTF-8"?>
	<health-topics>
	  <health-topic id="1" title="Sleep" language="English">
	    <full-summary>&lt;p&gt;Sleep &lt;a href=&quot;https://example.org&quot;&gt;summary&lt;/a&gt; text.&lt;/p&gt;</full-summary>
	  </health-topic>
	  <health-topic id="2" title="Sueno" language="Spanish">
	    <full-summary>&lt;p&gt;Spanish text.&lt;/p&gt;</full-summary>
	  </health-topic>
	</health-topics>"""
	archive_path.parent.mkdir(parents=True, exist_ok=True)
	with zipfile.ZipFile(archive_path, "w") as archive:
		archive.writestr("topics.xml", xml)

	output_path, count = acquisition._extract_medlineplus(manager, archive_path, "2026-11-10")

	assert count == 1
	records = [json.loads(line) for line in output_path.read_text(encoding="utf-8").splitlines()]
	assert records[0]["document_id"] == "1"
	assert records[0]["text"] == "Sleep summary text."
	assert records[0]["approval_status"] == "pending"
	assert records[0]["training_eligible"] is False


def test_pmc_xml_parser_rejects_entity_declarations():
	payload = b"""<!DOCTYPE article [<!ENTITY expansion "unsafe">]>
	<article><title>&expansion;</title></article>"""

	with pytest.raises(EntitiesForbidden):
		acquisition._pmc_article_from_oai(payload, "PMC123")


def _oai_record(license_url: str, license_text: str = "Open access") -> bytes:
	return f"""<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"
	  xmlns:j="https://jats.nlm.nih.gov/ns/archiving/1.4/"
	  xmlns:ali="http://www.niso.org/schemas/ali/1.0/">
	  <GetRecord><record><metadata><j:article article-type="research-article" xml:lang="en">
	    <j:front><j:article-meta>
	      <j:article-id pub-id-type="pmcid">PMC123</j:article-id>
	      <j:article-id pub-id-type="doi">10.0000/example</j:article-id>
	      <j:title-group><j:article-title>Example study</j:article-title></j:title-group>
	      <j:contrib-group><j:contrib contrib-type="author"><j:name><j:surname>Writer</j:surname></j:name></j:contrib></j:contrib-group>
	      <j:permissions><j:license><j:license-p>{license_text}</j:license-p>
	        <ali:license_ref>{license_url}</ali:license_ref>
	      </j:license></j:permissions>
	    </j:article-meta></j:front>
	  </j:article></metadata></record></GetRecord>
	</OAI-PMH>""".encode()


def test_pmc_metadata_preserves_license_classes_for_authority_review(monkeypatch):
	response = _oai_record(
		"https://creativecommons.org/licenses/by/4.0/",
		"This open access article is licensed under CC BY 4.0.",
	)

	def fake_read_url(url, *, allowed_hosts, limit):
		assert "identifier=oai%3Apubmedcentral.nih.gov%3A123" in url
		assert "metadataPrefix=pmc_fm" in url
		assert allowed_hosts == {"pmc.ncbi.nlm.nih.gov"}
		assert limit == 5 * 1024 * 1024
		return response

	monkeypatch.setattr(acquisition, "_read_url", fake_read_url)

	metadata = acquisition._pmc_package_metadata("pmc123")

	assert metadata["pmcid"] == "PMC123"
	assert metadata["license_classes"] == ["CC BY"]
	assert metadata["title"] == "Example study"
	assert metadata["doi"] == "10.0000/example"

	author_xml = _oai_record("https://creativecommons.org/licenses/by/4.0/").replace(
		b"<j:surname>Writer</j:surname>",
		b"<j:given-names>Example</j:given-names><j:surname>Writer</j:surname><j:suffix>Jr.</j:suffix>",
	)
	_, author_metadata = acquisition._pmc_article_from_oai(author_xml, "PMC123")
	assert author_metadata["authors"] == ["Example Writer Jr."]

	restricted = _oai_record(
		"https://creativecommons.org/licenses/by-nc/4.0/",
		"This open access article is licensed under CC BY-NC 4.0.",
	)
	monkeypatch.setattr(
		acquisition, "_read_url",
		lambda url, *, allowed_hosts, limit: restricted
		if "identifier=oai%3Apubmedcentral.nih.gov%3A123" in url
		and allowed_hosts == {"pmc.ncbi.nlm.nih.gov"}
		and limit == 5 * 1024 * 1024
		else b"",
	)
	assert acquisition._pmc_package_metadata("PMC123")["license_classes"] == [
		"OTHER_CC_LICENSE_REQUIRES_REVIEW"
	]


def test_pmc_extracted_text_excludes_figures_tables_and_references():
	article = acquisition.ET.fromstring(b"""<article>
	  <abstract><p>Abstract text.</p></abstract>
	  <body><sec><title>Results</title><p>Article body sentence.</p>
	    <fig><caption>Third party figure caption.</caption></fig>
	    <table-wrap><p>Table content.</p></table-wrap>
	    <ref-list><ref><mixed-citation>Reference text.</mixed-citation></ref></ref-list>
	  </sec></body>
	</article>""")

	text = acquisition._pmc_training_text(article)

	assert "Abstract text." in text
	assert "Article body sentence." in text
	assert "Third party figure caption." not in text
	assert "Table content." not in text
	assert "Reference text." not in text


def test_pmc_topic_search_writes_incremental_report_and_keeps_all_items_pending(tmp_path, monkeypatch):
	search_config = tmp_path / "topics.json"
	search_config.write_text(
		json.dumps({"topics": [{"id": "sleep", "terms": ["sleep science"]}]}),
		encoding="utf-8",
	)
	manager = acquisition.AcquisitionManager(tmp_path / "tokenizer")
	report_path = tmp_path / "reports" / "pmc.json"

	def search_ids(query, limit):
		assert "sleep science" in query
		assert limit == 10
		progress = json.loads(report_path.read_text(encoding="utf-8"))
		assert progress["status"] == "in_progress"
		return ["123", "456"]

	def package_metadata(pmcid):
		license_class = "CC BY" if pmcid == "PMC123" else "CC BY-NC"
		return {
			"pmcid": pmcid,
			"title": f"Article {pmcid}",
			"license_classes": [license_class],
			"license_references": [],
		}

	def acquire_article(acquisition_manager, pmcid, *, reprocess, verified_metadata):
		assert acquisition_manager is manager
		assert pmcid in {"PMC123", "PMC456"}
		assert reprocess is False
		assert verified_metadata["license_classes"] == [
			"CC BY" if pmcid == "PMC123" else "CC BY-NC"
		]
		return {
			"pmcid": pmcid,
			"license": verified_metadata["license_classes"][0],
			"approval_status": "pending",
			"training_eligible": False,
		}

	monkeypatch.setattr(acquisition, "_pmc_search_ids", search_ids)
	monkeypatch.setattr(acquisition, "_pmc_package_metadata", package_metadata)
	monkeypatch.setattr(acquisition, "acquire_pmc", acquire_article)
	def no_wait(seconds):
		assert seconds >= 0

	monkeypatch.setattr(acquisition.time, "sleep", no_wait)

	report = acquisition.acquire_pmc_search(
		manager,
		search_config,
		report_path,
		per_topic_limit=10,
		max_articles=5,
		max_candidates=10,
	)

	assert report["status"] == "incomplete_candidate_search_exhausted"
	assert report["target_reached"] is False
	assert report["stop_reason"] == "configured_candidate_search_exhausted_before_target"
	assert report["discovered_unique_candidates"] == 2
	assert report["articles_downloaded_and_extracted"] == 2
	assert report["articles_rejected_before_full_text_download"] == 0
	assert report["accepted_articles"][0]["training_eligible"] is False
	assert {item["pmcid"] for item in report["accepted_articles"]} == {"PMC123", "PMC456"}
	assert json.loads(report_path.read_text(encoding="utf-8"))["status"] == (
		"incomplete_candidate_search_exhausted")
	assert manager._read_manifest()["pmc_discovery_runs"][0]["status"] == (
		"incomplete_candidate_search_exhausted")


def test_pmc_topic_search_keeps_in_progress_report_on_interruption(tmp_path, monkeypatch):
	search_config = tmp_path / "topics.json"
	search_config.write_text(
		json.dumps({"topics": [{"id": "sleep", "terms": ["sleep science"]}]}),
		encoding="utf-8",
	)
	manager = acquisition.AcquisitionManager(tmp_path / "tokenizer")
	report_path = tmp_path / "reports" / "pmc.json"

	def interrupt_search(query, limit):
		assert "sleep science" in query
		assert limit == 10
		raise KeyboardInterrupt

	monkeypatch.setattr(acquisition, "_pmc_search_ids", interrupt_search)
	with pytest.raises(KeyboardInterrupt):
		acquisition.acquire_pmc_search(
			manager,
			search_config,
			report_path,
			per_topic_limit=10,
			max_articles=5,
			max_candidates=10,
		)

	report = json.loads(report_path.read_text(encoding="utf-8"))
	assert report["status"] == "in_progress"
	assert report["discovered_unique_candidates"] == 0


def test_pmc_topic_search_resumes_saved_candidates_without_repeating_search(tmp_path, monkeypatch):
	search_config = tmp_path / "topics.json"
	search_config.write_text(
		json.dumps({"topics": [{"id": "sleep", "terms": ["sleep science"]}]}),
		encoding="utf-8",
	)
	manager = acquisition.AcquisitionManager(tmp_path / "tokenizer")
	report_path = tmp_path / "reports" / "pmc.json"
	search_calls = []
	acquire_calls = []

	def search_ids(query, limit):
		search_calls.append((query, limit))
		return ["123", "456"]

	def package_metadata(pmcid):
		return {
			"pmcid": pmcid,
			"title": f"Article {pmcid}",
			"license_classes": ["CC BY"],
			"license_references": ["https://creativecommons.org/licenses/by/4.0"],
		}

	def interrupt_second_article(acquisition_manager, pmcid, *, reprocess, verified_metadata):
		assert acquisition_manager is manager
		acquire_calls.append(pmcid)
		assert reprocess is False
		assert verified_metadata["license_classes"] == ["CC BY"]
		if pmcid == "PMC456" and acquire_calls.count(pmcid) == 1:
			raise KeyboardInterrupt
		return {
			"pmcid": pmcid,
			"license": "CC BY",
			"approval_status": "pending",
			"training_eligible": False,
		}

	monkeypatch.setattr(acquisition, "_pmc_search_ids", search_ids)
	monkeypatch.setattr(acquisition, "_pmc_package_metadata", package_metadata)
	monkeypatch.setattr(acquisition, "acquire_pmc", interrupt_second_article)

	def no_wait(seconds):
		assert seconds >= 0

	monkeypatch.setattr(acquisition.time, "sleep", no_wait)

	with pytest.raises(KeyboardInterrupt):
		acquisition.acquire_pmc_search(
			manager,
			search_config,
			report_path,
			per_topic_limit=10,
			max_articles=5,
			max_candidates=10,
		)

	interrupted = json.loads(report_path.read_text(encoding="utf-8"))
	assert interrupted["status"] == "in_progress"
	assert interrupted["candidate_outcomes"]["PMC123"]["disposition"] == (
		"downloaded_and_extracted_candidate"
	)
	assert search_calls and len(search_calls) == 1

	report = acquisition.acquire_pmc_search(
		manager,
		search_config,
		report_path,
		per_topic_limit=10,
		max_articles=5,
		max_candidates=10,
		resume=True,
	)

	assert report["status"] == "incomplete_candidate_search_exhausted"
	assert report["target_reached"] is False
	assert report["resumed_from_status"] == "in_progress"
	assert len(search_calls) == 1
	assert [article["pmcid"] for article in report["accepted_articles"]] == ["PMC123", "PMC456"]
	assert report["candidate_outcomes"]["PMC456"]["disposition"] == (
		"downloaded_and_extracted_candidate"
	)


def test_pmc_resume_preserves_legacy_unknown_counts_without_duplicate_downloads(
	tmp_path, monkeypatch
):
	search_config = tmp_path / "topics.json"
	search_config.write_text(
		json.dumps({"topics": [{"id": "sleep", "terms": ["sleep science"]}]}),
		encoding="utf-8",
	)
	manager = acquisition.AcquisitionManager(tmp_path / "tokenizer")
	report_path = tmp_path / "reports" / "pmc.json"
	report_path.parent.mkdir(parents=True)
	accepted = [
		{
			"pmcid": f"PMC{pmcid}",
			"approval_status": "pending",
			"training_eligible": False,
			"sha256": f"hash-{pmcid}",
		}
		for pmcid in ("123", "456", "789", "111", "222")
	]
	report_path.write_text(
		json.dumps({
			"report_type": "pmc_bounded_discovery_and_acquisition",
			"status": "interrupted_for_peak_hour_policy",
			"accepted_articles": accepted,
			"articles_downloaded_and_extracted": 5,
			"discovered_unique_candidates": None,
			"metadata_records_inspected": None,
			"articles_rejected_before_full_text_download": None,
			"metadata_or_processing_errors": None,
		}),
		encoding="utf-8",
	)
	monkeypatch.setattr(acquisition, "_pmc_search_ids", lambda query, limit: ["123"])
	monkeypatch.setattr(
		acquisition, "_pmc_package_metadata",
		lambda pmcid: pytest.fail("Existing article metadata should be reused"),
	)
	monkeypatch.setattr(
		acquisition, "acquire_pmc",
		lambda *args, **kwargs: pytest.fail("Verified packages should not redownload"),
	)
	monkeypatch.setattr(acquisition.time, "sleep", lambda seconds: None)

	result = acquisition.acquire_pmc_search(
		manager,
		search_config,
		report_path,
		per_topic_limit=10,
		max_articles=5,
		max_candidates=10,
		resume=True,
	)

	assert result["status"] == "completed"
	assert result["target_reached"] is True
	assert result["articles_downloaded_and_extracted"] == 5
	assert result["metadata_records_inspected"] is None
	assert result["articles_rejected_before_full_text_download"] is None
	assert result["metadata_or_processing_errors"] is None
	assert result["discovered_unique_candidates"] is None
	assert result["discovered_candidates_this_run"] == 1
	assert len(result["accepted_articles"]) == 5
	assert set(result["historical_counts_unknown"]) == {
		"discovered_unique_candidates",
		"metadata_records_inspected",
		"articles_rejected_before_full_text_download",
		"metadata_or_processing_errors",
	}
	assert result["continuation_counters"]["new_unique_candidate_ids_persisted"] == 0
	assert result["continuation_counter_scope"].startswith(
		"Counters accumulate only from the first report")


def test_pmc_resume_persists_known_continuation_counts_without_filling_legacy_unknowns(
	tmp_path, monkeypatch
):
	search_config = tmp_path / "topics.json"
	search_config.write_text(
		json.dumps({"topics": [{"id": "sleep", "terms": ["sleep science"]}]}),
		encoding="utf-8",
	)
	manager = acquisition.AcquisitionManager(tmp_path / "tokenizer")
	report_path = tmp_path / "reports" / "pmc.json"
	report_path.parent.mkdir(parents=True)
	report_path.write_text(
		json.dumps({
			"report_type": "pmc_bounded_discovery_and_acquisition",
			"status": "interrupted_for_peak_hour_policy",
			"accepted_articles": [{
				"pmcid": "PMC123",
				"approval_status": "pending",
				"training_eligible": False,
				"sha256": "verified-hash",
			}],
			"discovered_unique_candidates": None,
			"metadata_records_inspected": None,
			"articles_rejected_before_full_text_download": None,
			"metadata_or_processing_errors": None,
		}),
		encoding="utf-8",
	)
	search_calls = []

	def search_ids(query, limit):
		search_calls.append((query, limit))
		return ["123", "456"]

	def package_metadata(pmcid):
		assert pmcid == "PMC456"
		return {
			"pmcid": pmcid,
			"title": "Noncommercial article",
			"license_classes": ["CC BY-NC"],
			"license_references": ["https://example.invalid/noncommercial"],
		}

	monkeypatch.setattr(acquisition, "_pmc_search_ids", search_ids)
	monkeypatch.setattr(acquisition, "_pmc_package_metadata", package_metadata)
	monkeypatch.setattr(
		acquisition, "acquire_pmc",
		lambda _manager, pmcid, *, reprocess, verified_metadata: {
			"pmcid": pmcid,
			"license": "CC BY-NC",
			"approval_status": "pending",
			"training_eligible": False,
		},
	)
	monkeypatch.setattr(acquisition.time, "sleep", lambda seconds: None)

	result = acquisition.acquire_pmc_search(
		manager,
		search_config,
		report_path,
		per_topic_limit=10,
		max_articles=5,
		max_candidates=10,
		resume=True,
	)

	assert result["discovered_unique_candidates"] is None
	assert result["metadata_records_inspected"] is None
	assert result["articles_rejected_before_full_text_download"] is None
	assert result["metadata_or_processing_errors"] is None
	assert result["continuation_counters"] == {
		"new_unique_candidate_ids_persisted": 1,
		"metadata_records_inspected": 1,
		"articles_rejected_before_full_text_download": 0,
		"verified_extractions_added": 1,
		"download_failures": 0,
		"extraction_failures": 0,
		"search_errors": 0,
		"metadata_or_processing_errors": 0,
	}
	assert result["accepted_articles"][-1]["license"] == "CC BY-NC"

	def no_repeat_search(query, limit):
		pytest.fail("The persisted topic search must not be repeated on resume")

	monkeypatch.setattr(acquisition, "_pmc_search_ids", no_repeat_search)
	resumed = acquisition.acquire_pmc_search(
		manager,
		search_config,
		report_path,
		per_topic_limit=10,
		max_articles=5,
		max_candidates=10,
		resume=True,
	)

	assert resumed["continuation_counters"] == result["continuation_counters"]
	assert resumed["discovered_unique_candidates"] is None
	assert resumed["articles_rejected_before_full_text_download"] is None
	assert [item["pmcid"] for item in resumed["accepted_articles"]] == ["PMC123", "PMC456"]
	assert len(search_calls) == 1


def test_pubmed_records_keep_rights_pending_and_preserve_group_id():
	xml = b"""<PubmedArticleSet>
	  <PubmedArticle><MedlineCitation><PMID>123</PMID><Article>
	    <ArticleTitle>Title</ArticleTitle>
	    <Abstract><AbstractText>Abstract text.</AbstractText></Abstract>
	  </Article></MedlineCitation></PubmedArticle>
	  <PubmedArticle><MedlineCitation><PMID>456</PMID><Article>
	    <ArticleTitle>Second</ArticleTitle>
	    <Abstract><AbstractText>Second abstract.</AbstractText></Abstract>
	  </Article></MedlineCitation></PubmedArticle>
	</PubmedArticleSet>"""

	records, last_pmid = acquisition._pubmed_records(xml, "bounded query")

	assert last_pmid == "456"
	assert len(records) == 2
	assert records[0]["text"] == "Abstract text."
	assert records[0]["approval_status"] == "pending"
	assert records[0]["training_eligible"] is False
	assert records[0]["split_group_id"] == "PMID:123"


def test_all_approved_is_empty_for_current_source_register():
	register = Path("configs/tokenizer-source-register.json")
	assert acquisition.approved_source_ids(register) == set()


def test_source_listing_and_report_include_local_pending_acquisitions(tmp_path):
	register = Path("configs/tokenizer-source-register.json")
	manifest_path = tmp_path / "acquisition-manifest.json"
	manifest_path.write_text(json.dumps({
		"schema_version": 1,
		"records": [{
			"source": "medlineplus",
			"source_id": "MEDLINEPLUS-2026-11-10",
			"file_size_bytes": 100,
			"extracted_size_bytes": 50,
			"document_count": 4,
			"approval_status": "pending",
			"training_eligible": False,
		}],
		"failures": [],
	}), encoding="utf-8")

	sources = acquisition.list_sources(register, manifest_path)
	medlineplus = next(item for item in sources if item["id"] == "MEDLINEPLUS-HEALTH-TOPICS")
	report = acquisition.acquisition_report(
		json.loads(manifest_path.read_text(encoding="utf-8")), manifest_bytes=25)

	assert medlineplus["acquisition_status"] == "candidate_quarantined_pending_review"
	assert medlineplus["downloaded_bytes"] == 100
	assert report["documents_acquired"] == 4
	assert report["downloaded_bytes"] == 100
	assert report["extracted_bytes"] == 50
	assert report["manifest_bytes"] == 25
	assert report["total_bytes"] == 175
	assert report["all_records_training_ineligible"] is True
