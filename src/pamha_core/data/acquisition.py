from __future__ import annotations

import argparse
import hashlib
import html as html_lib
import html.parser
import http.client
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .mesh import (
	MESH_DESCRIPTOR_EXPECTED_BYTES,
	MESH_DESCRIPTOR_URL,
	build_mesh_term_candidate,
)

DEFAULT_SOURCE_REGISTER = Path("configs/tokenizer-source-register.json")
MEDLINEPLUS_INDEX_URL = "https://medlineplus.gov/xml.html"
MEDLINEPLUS_ORIGIN = "https://medlineplus.gov"
MEDLINEPLUS_RIGHTS_URL = "https://medlineplus.gov/about/using/usingcontent/"
PMC_OAI_API = "https://pmc.ncbi.nlm.nih.gov/api/oai/v1/mh/"
PMC_ARTICLE_URL = "https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/"
PUBMED_EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
OPENSTAX_URL = "https://openstax.org/books/psychology-2e/pages/preface"
DOWNLOAD_USER_AGENT = "PAMHA-Corpus-Acquisition/1.0"
DOWNLOAD_RETRIES = 3
MAX_MEDLINEPLUS_XML_BYTES = 100 * 1024 * 1024
MAX_PMC_PACKAGE_BYTES = 250 * 1024 * 1024
MAX_PUBMED_RECORDS = 1000
ALLOWED_PMC_LICENSES = {"CC0", "CC BY"}
PMC_MAX_DISCOVERY_CANDIDATES = 2000
PMC_MIN_REQUEST_INTERVAL_SECONDS = 0.34
_last_pmc_request_at = 0.0

SOURCE_POLICIES: dict[str, dict[str, str]] = {
	"pmc": {
		"source_id": "PMC-OA-ARTICLES",
		"status": "pending_article_and_third_party_rights_checks",
		"license": "Article-specific; only CC0 and CC BY packages are considered; pending review",
	},
	"pubmed": {
		"source_id": "PUBMED-RECORDS",
		"status": "pending_record_rights_checks",
		"license": "Record-specific; abstracts are not presumed reusable",
	},
	"mesh": {
		"source_id": "MESH-2026",
		"status": "pending_rights_and_attribution_review",
		"license": "NLM Terms and Conditions; attribution and jurisdictional review pending",
	},
	"medlineplus": {
		"source_id": "MEDLINEPLUS-HEALTH-TOPICS",
		"status": "candidate_for_whitelisted_subset_only",
		"license": "Public-domain summary subset candidate; jurisdictional review pending",
	},
	"openstax": {
		"source_id": "OPENSTAX-PSYCHOLOGY-2E",
		"status": "rejected_for_commercial_core",
		"license": "CC BY-NC-SA 4.0",
	},
}


class AcquisitionError(RuntimeError):
	"""Raised when a source cannot be acquired within its safety constraints."""


def _utc_now() -> str:
	return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
	digest = hashlib.sha256()
	with path.open("rb") as stream:
		for chunk in iter(lambda: stream.read(1024 * 1024), b""):
			digest.update(chunk)
	return digest.hexdigest()


def _write_json_atomic(path: Path, value: Any) -> None:
	path.parent.mkdir(parents=True, exist_ok=True)
	temporary: Path | None = None
	try:
		with tempfile.NamedTemporaryFile(
			mode="w", encoding="utf-8", dir=path.parent, delete=False,
			prefix=f".{path.name}.",
		) as stream:
			temporary = Path(stream.name)
			json.dump(value, stream, ensure_ascii=False, indent=2)
			stream.write("\n")
			stream.flush()
			os.fsync(stream.fileno())
		os.replace(temporary, path)
	except Exception:
		if temporary is not None:
			temporary.unlink(missing_ok=True)
		raise


def _local_name(tag: str) -> str:
	return tag.rsplit("}", 1)[-1].casefold().replace("_", "-")


def _direct_child_text(element: ET.Element, *names: str) -> str | None:
	accepted = {name.casefold().replace("_", "-") for name in names}
	for child in element:
		if _local_name(child.tag) in accepted:
			value = " ".join("".join(child.itertext()).split())
			return value or None
	return None


class _SummaryTextParser(html.parser.HTMLParser):
	def __init__(self) -> None:
		super().__init__(convert_charrefs=True)
		self.parts: list[str] = []

	def handle_data(self, data: str) -> None:
		self.parts.append(data)

	def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
		del attrs
		if tag.casefold() in {"p", "br", "li", "div", "ul", "ol"}:
			self.parts.append(" ")

	def handle_endtag(self, tag: str) -> None:
		if tag.casefold() in {"p", "br", "li", "div", "ul", "ol"}:
			self.parts.append(" ")

	def text(self) -> str:
		return " ".join("".join(self.parts).split())


def _allowed_url(url: str, hosts: set[str]) -> str:
	parsed = urllib.parse.urlparse(url)
	if parsed.scheme not in {"https", "http"} or parsed.hostname not in hosts:
		raise AcquisitionError(f"Refusing non-official or unsupported download URL: {url}")
	if parsed.username or parsed.password:
		raise AcquisitionError("Credentials are not allowed in acquisition URLs")
	return url


class AcquisitionManager:
	"""Bounded downloader with resumable files and an auditable local manifest."""

	def __init__(
		self,
		root: Path,
		*,
		max_file_bytes: int = 1024 * 1024 * 1024,
		max_total_bytes: int = 1024 * 1024 * 1024,
		retries: int = DOWNLOAD_RETRIES,
	):
		if max_file_bytes <= 0:
			raise ValueError("max_file_bytes must be positive")
		if max_total_bytes <= 0:
			raise ValueError("max_total_bytes must be positive")
		if retries < 1:
			raise ValueError("retries must be at least one")
		self.root = root.resolve()
		self.raw_dir = self.root / "raw"
		self.extracted_dir = self.root / "extracted"
		self.manifest_path = self.root / "acquisition-manifest.json"
		self.max_file_bytes = max_file_bytes
		self.max_total_bytes = max_total_bytes
		self.retries = retries
		self.raw_dir.mkdir(parents=True, exist_ok=True)
		self.extracted_dir.mkdir(parents=True, exist_ok=True)

	def _read_manifest(self) -> dict[str, Any]:
		if not self.manifest_path.exists():
			return {"schema_version": 1, "records": [], "failures": []}
		with self.manifest_path.open(encoding="utf-8") as stream:
			manifest = json.load(stream)
		if manifest.get("schema_version") != 1 or not isinstance(manifest.get("records"), list):
			raise AcquisitionError(f"Invalid acquisition manifest: {self.manifest_path}")
		manifest.setdefault("failures", [])
		return manifest

	def _save_manifest(self, manifest: dict[str, Any]) -> None:
		_write_json_atomic(self.manifest_path, manifest)

	def download(
		self,
		*,
		source: str,
		url: str,
		filename: str,
		allowed_hosts: set[str],
		max_bytes: int | None = None,
		expected_bytes: int | None = None,
		expected_sha256: str | None = None,
	) -> dict[str, Any]:
		if source not in SOURCE_POLICIES:
			raise ValueError(f"Unknown acquisition source: {source}")
		url = _allowed_url(url, allowed_hosts)
		if Path(filename).name != filename or filename in {"", ".", ".."}:
			raise ValueError("filename must be a simple file name")
		requested_limit = self.max_file_bytes if max_bytes is None else max_bytes
		if requested_limit <= 0:
			raise ValueError("max_bytes must be positive")
		limit = min(requested_limit, self.max_file_bytes)
		if expected_bytes is not None and not 0 < expected_bytes <= limit:
			raise AcquisitionError("Expected file size is outside the configured download limit")

		target = self.raw_dir / source / filename
		partial = target.with_name(f"{target.name}.partial")
		target.parent.mkdir(parents=True, exist_ok=True)
		if target.exists():
			actual_bytes = target.stat().st_size
			if actual_bytes > limit:
				raise AcquisitionError(f"Existing file exceeds the configured download limit: {target}")
			actual_sha256 = sha256_file(target)
			if expected_bytes is not None and actual_bytes != expected_bytes:
				raise AcquisitionError(f"Existing file has an unexpected size: {target}")
			if expected_sha256 and actual_sha256 != expected_sha256:
				raise AcquisitionError(f"Existing file has an unexpected checksum: {target}")
			return self._record_file(source, url, target, actual_sha256, reused=True)
		if partial.exists() and expected_bytes is not None and partial.stat().st_size == expected_bytes:
			actual_sha256 = sha256_file(partial)
			if expected_sha256 and actual_sha256 != expected_sha256:
				raise AcquisitionError("Completed partial file has an unexpected SHA-256")
			os.replace(partial, target)
			return self._record_file(source, url, target, actual_sha256, reused=False)

		for attempt in range(self.retries):
			offset = partial.stat().st_size if partial.exists() else 0
			if offset > limit or (expected_bytes is not None and offset > expected_bytes):
				raise AcquisitionError(f"Partial download exceeds its limit: {partial}")
			free_bytes = shutil.disk_usage(target.parent).free
			remaining = (expected_bytes - offset) if expected_bytes is not None else (limit - offset)
			if free_bytes < min(remaining, 1024 * 1024):
				raise AcquisitionError(
					f"Insufficient free disk space to continue download: {free_bytes} bytes available")
			headers = {"User-Agent": DOWNLOAD_USER_AGENT}
			if offset:
				headers["Range"] = f"bytes={offset}-"
			request = urllib.request.Request(url, headers=headers)
			try:
				with urllib.request.urlopen(request, timeout=60) as response:
					_allowed_url(response.geturl(), allowed_hosts)
					status = getattr(response, "status", None)
					if offset and status == 206:
						content_range = response.headers.get("Content-Range", "")
						if not content_range.startswith(f"bytes {offset}-"):
							raise AcquisitionError("Resumed response has an invalid Content-Range")
					elif status == 200:
						offset = 0
						partial.unlink(missing_ok=True)
					else:
						raise AcquisitionError(f"Unexpected download HTTP status: {status}")
					mode = "ab" if offset else "wb"
					written = offset
					last_reported = written
					with partial.open(mode) as destination:
						while chunk := response.read(1024 * 1024):
							written += len(chunk)
							if written > limit or (expected_bytes is not None and written > expected_bytes):
								raise AcquisitionError(f"Download exceeded configured size: {url}")
							other_bytes = sum(
								item.stat().st_size
								for item in self.raw_dir.rglob("*")
								if item.is_file() and item != partial
							)
							if other_bytes + written > self.max_total_bytes:
								raise AcquisitionError(
									"Download exceeded the configured total acquisition storage limit")
							destination.write(chunk)
							if written - last_reported >= 10 * 1024 * 1024:
								print(f"{source}: {written:,} bytes downloaded", file=sys.stderr)
								last_reported = written
				actual_bytes = partial.stat().st_size
				if expected_bytes is not None and actual_bytes != expected_bytes:
					if attempt + 1 < self.retries:
						time.sleep(0.5 * (2 ** attempt))
						continue
					raise AcquisitionError(
						f"Download size mismatch: received {actual_bytes}, expected {expected_bytes}")
				actual_sha256 = sha256_file(partial)
				if expected_sha256 and actual_sha256 != expected_sha256:
					raise AcquisitionError("Downloaded file SHA-256 did not match the pinned checksum")
				os.replace(partial, target)
				return self._record_file(source, url, target, actual_sha256, reused=False)
			except AcquisitionError:
				raise
			except (
				urllib.error.URLError, http.client.IncompleteRead, TimeoutError, OSError,
			) as exc:
				if attempt + 1 == self.retries:
					raise AcquisitionError(f"Download failed after {self.retries} attempts: {exc}") from exc
				time.sleep(0.5 * (2 ** attempt))
		raise AcquisitionError("Download retry loop ended unexpectedly")

	def _record_file(
		self, source: str, url: str, path: Path, checksum: str, *, reused: bool
	) -> dict[str, Any]:
		record = {
			"source": source,
			"source_id": SOURCE_POLICIES[source]["source_id"],
			"source_url": url,
			"downloaded_at": _utc_now(),
			"raw_path": str(path),
			"file_size_bytes": path.stat().st_size,
			"sha256": checksum,
			"document_count": None,
			"processing_status": "downloaded_candidate",
			"approval_status": "pending",
			"commercial_training_approval": False,
			"license": SOURCE_POLICIES[source]["license"],
			"license_status": SOURCE_POLICIES[source]["status"],
			"reused_existing_file": reused,
		}
		manifest = self._read_manifest()
		duplicate = next(
			(item for item in manifest["records"]
			 if item.get("sha256") == checksum and item.get("raw_path") != str(path)),
			None,
		)
		if duplicate:
			record["duplicate_of"] = duplicate.get("raw_path")
		manifest["records"] = [
			item for item in manifest["records"]
			if not (item.get("source") == source and item.get("sha256") == checksum)
		]
		manifest["records"].append(record)
		self._save_manifest(manifest)
		return record

	def record_failure(self, source: str, error: Exception) -> None:
		manifest = self._read_manifest()
		manifest["failures"].append({
			"source": source,
			"failed_at": _utc_now(),
			"error": f"{type(error).__name__}: {error}",
		})
		self._save_manifest(manifest)

	def resolve_failures(self, source: str) -> None:
		manifest = self._read_manifest()
		for failure in manifest["failures"]:
			if failure.get("source") == source and "resolved_at" not in failure:
				failure["resolved_at"] = _utc_now()
		self._save_manifest(manifest)

	def verify(self) -> list[dict[str, Any]]:
		results = []
		for record in self._read_manifest()["records"]:
			path = Path(record["raw_path"])
			exists = path.is_file()
			actual_hash = sha256_file(path) if exists else None
			results.append({
				"source": record["source"],
				"path": str(path),
				"exists": exists,
				"expected_sha256": record["sha256"],
				"actual_sha256": actual_hash,
				"valid": exists and actual_hash == record["sha256"],
			})
		return results


class _DownloadLinkParser(html.parser.HTMLParser):
	def __init__(self) -> None:
		super().__init__()
		self.links: list[str] = []

	def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
		if tag.casefold() != "a":
			return
		href = dict(attrs).get("href")
		if href:
			self.links.append(urllib.parse.urljoin(MEDLINEPLUS_INDEX_URL, href))


def _read_url(url: str, *, allowed_hosts: set[str], limit: int) -> bytes:
	url = _allowed_url(url, allowed_hosts)
	for attempt in range(DOWNLOAD_RETRIES):
		request = urllib.request.Request(url, headers={"User-Agent": DOWNLOAD_USER_AGENT})
		try:
			with urllib.request.urlopen(request, timeout=60) as response:
				_allowed_url(response.geturl(), allowed_hosts)
				content = response.read(limit + 1)
			if len(content) > limit:
				raise AcquisitionError(f"Response exceeds {limit} byte limit: {url}")
			return content
		except AcquisitionError:
			raise
		except (
			urllib.error.URLError, http.client.IncompleteRead, TimeoutError, OSError,
		) as exc:
			if attempt + 1 == DOWNLOAD_RETRIES:
				raise AcquisitionError(
					f"Source metadata request failed after {DOWNLOAD_RETRIES} attempts: {exc}") from exc
			time.sleep(0.5 * (2 ** attempt))
	raise AcquisitionError("Metadata retry loop ended unexpectedly")


def _medlineplus_zip_url() -> tuple[str, str]:
	page = _read_url(
		MEDLINEPLUS_INDEX_URL,
		allowed_hosts={"medlineplus.gov"},
		limit=2 * 1024 * 1024,
	).decode("utf-8", errors="replace")
	parser = _DownloadLinkParser()
	parser.feed(page)
	matches = [
		url for url in parser.links
		if re.fullmatch(
			r"https://medlineplus\.gov/xml/mplus_topics_compressed_\d{4}-\d{2}-\d{2}\.zip",
			url,
		)
	]
	if not matches:
		raise AcquisitionError("No official MedlinePlus compressed health-topic XML link was found")
	url = max(matches, key=lambda value: re.search(r"\d{4}-\d{2}-\d{2}", value).group())
	date_match = re.search(r"\d{4}-\d{2}-\d{2}", url)
	if date_match is None:
		raise AcquisitionError("Could not determine MedlinePlus release date")
	return url, date_match.group()


def _extract_medlineplus(
	manager: AcquisitionManager, archive_path: Path, release: str, *, reprocess: bool = False
) -> tuple[Path, int]:
	output = manager.extracted_dir / "medlineplus" / release
	output.mkdir(parents=True, exist_ok=True)
	xml_path = output / f"mplus_topics_{release}.xml"
	jsonl_path = output / f"english_public_domain_summary_candidates_{release}.jsonl"
	if xml_path.exists() and jsonl_path.exists() and not reprocess:
		with jsonl_path.open(encoding="utf-8") as stream:
			count = sum(1 for _ in stream)
		return jsonl_path, count
	if (xml_path.exists() or jsonl_path.exists()) and not reprocess:
		raise FileExistsError(f"Refusing to overwrite MedlinePlus extraction: {output}")
	if reprocess:
		xml_path.unlink(missing_ok=True)
		jsonl_path.unlink(missing_ok=True)

	with zipfile.ZipFile(archive_path) as archive:
		entries = [
			item for item in archive.infolist()
			if not item.is_dir() and item.filename.casefold().endswith(".xml")
		]
		if len(entries) != 1:
			raise AcquisitionError("Expected exactly one XML file in the MedlinePlus archive")
		entry = entries[0]
		if entry.file_size > MAX_MEDLINEPLUS_XML_BYTES:
			raise AcquisitionError("MedlinePlus XML exceeds the configured extraction limit")
		if entry.file_size > max(1, archive_path.stat().st_size) * 200:
			raise AcquisitionError("MedlinePlus XML compression ratio exceeds the safety limit")
		with archive.open(entry) as source, xml_path.open("wb") as target:
			shutil.copyfileobj(source, target, length=1024 * 1024)
	if xml_path.stat().st_size != entries[0].file_size:
		xml_path.unlink(missing_ok=True)
		raise AcquisitionError("Extracted MedlinePlus XML size mismatch")

	count = 0
	try:
		with jsonl_path.open("x", encoding="utf-8") as output_stream:
			for _, element in ET.iterparse(xml_path, events=("end",)):
				if _local_name(element.tag) not in {"health-topic", "healthtopic"}:
					continue
				language = (
					_direct_child_text(element, "language", "lang")
					or element.attrib.get("language")
					or element.attrib.get("lang")
				)
				title = element.attrib.get("title") or _direct_child_text(element, "title")
				summary_html = _direct_child_text(element, "full-summary", "fullsummary")
				summary_parser = _SummaryTextParser()
				summary_parser.feed(html_lib.unescape(summary_html or ""))
				summary = summary_parser.text()
				if language and language.casefold() in {"english", "en"} and title and summary:
					record = {
						"document_id": element.attrib.get("id") or _direct_child_text(element, "id") or title,
						"title": title,
						"text": summary,
						"source": "MedlinePlus",
						"source_url": element.attrib.get("url") or MEDLINEPLUS_ORIGIN,
						"release": release,
						"license": "Public-domain summary candidate; jurisdictional review pending",
						"attribution": "Source: MedlinePlus, National Library of Medicine.",
						"approval_status": "pending",
						"training_eligible": False,
					}
					output_stream.write(json.dumps(record, ensure_ascii=False) + "\n")
					count += 1
				element.clear()
	except Exception:
		jsonl_path.unlink(missing_ok=True)
		raise
	if count == 0:
		jsonl_path.unlink(missing_ok=True)
		raise AcquisitionError(
			"No English MedlinePlus full-summary records were extracted; inspect the pinned XML format")
	return jsonl_path, count


def acquire_medlineplus(
	manager: AcquisitionManager, *, reprocess: bool = False
) -> dict[str, Any]:
	url, release = _medlineplus_zip_url()
	archive = manager.download(
		source="medlineplus",
		url=url,
		filename=f"mplus_topics_compressed_{release}.zip",
		allowed_hosts={"medlineplus.gov"},
		max_bytes=25 * 1024 * 1024,
	)
	jsonl_path, count = _extract_medlineplus(
		manager, Path(archive["raw_path"]), release, reprocess=reprocess)
	archive["source_id"] = SOURCE_POLICIES["medlineplus"]["source_id"]
	archive["release"] = release
	archive["document_count"] = count
	archive["extracted_path"] = str(jsonl_path)
	archive["extracted_size_bytes"] = (
		jsonl_path.stat().st_size
		+ (jsonl_path.parent / f"mplus_topics_{release}.xml").stat().st_size
	)
	archive["extraction_status"] = "english_summary_candidates_pending_review"
	archive["rights_url"] = MEDLINEPLUS_RIGHTS_URL
	archive["training_eligible"] = False
	manifest = manager._read_manifest()
	for item in manifest["records"]:
		if item.get("sha256") == archive["sha256"]:
			item.update({key: value for key, value in archive.items() if key != "reused_existing_file"})
	manager._save_manifest(manifest)
	return archive


def _license_classes(article: ET.Element) -> tuple[list[str], list[str]]:
	licenses: set[str] = set()
	license_refs: set[str] = set()
	for element in article.iter():
		name = _local_name(element.tag)
		if name == "license-ref":
			value = (element.text or "").strip().casefold()
			if value:
				license_refs.add(value.rstrip("/"))
		elif name == "license":
			text = " ".join("".join(element.itertext()).split()).casefold()
			for value in re.findall(r"https?://creativecommons\.org/(?:licenses|publicdomain)/[^)\s\"']+", text):
				license_refs.add(value.rstrip("/"))
	for reference in license_refs:
		if re.fullmatch(r"https?://creativecommons\.org/publicdomain/zero/1\.0", reference):
			licenses.add("CC0")
		elif re.fullmatch(r"https?://creativecommons\.org/licenses/by/\d+(?:\.\d+)?", reference):
			licenses.add("CC BY")
		elif "creativecommons.org/" in reference:
			licenses.add("INCOMPATIBLE_OR_UNSUPPORTED_CC")
	if not licenses:
		return ["UNKNOWN"], sorted(license_refs)
	return sorted(licenses), sorted(license_refs)


def _pmc_article_from_oai(data: bytes, pmcid: str) -> tuple[ET.Element, dict[str, Any]]:
	root = ET.fromstring(data)
	error = next((node for node in root.iter() if _local_name(node.tag) == "error"), None)
	if error is not None:
		raise AcquisitionError(
			f"PMC OAI returned {error.attrib.get('code', 'error')}: {''.join(error.itertext()).strip()}")
	article = next((node for node in root.iter() if _local_name(node.tag) == "article"), None)
	if article is None:
		raise AcquisitionError(f"PMC OAI response contains no article metadata for {pmcid}")
	found_ids = {
		"".join(node.itertext()).strip().upper()
		for node in article.iter()
		if _local_name(node.tag) == "article-id"
		and node.attrib.get("pub-id-type", "").casefold() == "pmcid"
	}
	if pmcid.upper() not in found_ids:
		raise AcquisitionError(f"PMC OAI response PMCID does not match requested {pmcid}")
	licenses, license_refs = _license_classes(article)
	title = next(
		(" ".join("".join(node.itertext()).split())
		 for node in article.iter() if _local_name(node.tag) == "article-title"),
		"",
	)
	doi = next(
		("".join(node.itertext()).strip()
		 for node in article.iter()
		 if _local_name(node.tag) == "article-id"
		 and node.attrib.get("pub-id-type", "").casefold() == "doi"),
		"",
	)
	authors = []
	for contrib in article.iter():
		if _local_name(contrib.tag) != "contrib" or contrib.attrib.get("contrib-type", "").casefold() != "author":
			continue
		name = next((node for node in contrib if _local_name(node.tag) == "name"), None)
		if name is not None:
			given_names = next(
				(" ".join("".join(node.itertext()).split())
				 for node in name
				 if _local_name(node.tag) == "given-names"),
				"",
			)
			surname = next(
				(" ".join("".join(node.itertext()).split())
				 for node in name
				 if _local_name(node.tag) == "surname"),
				"",
			)
			suffix = next(
				(" ".join("".join(node.itertext()).split())
				 for node in name
				 if _local_name(node.tag) == "suffix"),
				"",
			)
			formatted = " ".join(part for part in (given_names, surname, suffix) if part)
			if formatted:
				authors.append(formatted)
		else:
			collaboration = next((node for node in contrib if _local_name(node.tag) == "collab"), None)
			if collaboration is not None:
				authors.append(" ".join("".join(collaboration.itertext()).split()))
	metadata = {
		"pmcid": pmcid.upper(),
		"title": title,
		"doi": doi,
		"authors": authors,
		"license_classes": licenses,
		"license_references": license_refs,
		"language": article.attrib.get("{http://www.w3.org/XML/1998/namespace}lang", ""),
		"article_type": article.attrib.get("article-type", ""),
	}
	return article, metadata


def _pmc_oai_url(pmcid: str, metadata_prefix: str) -> str:
	numeric_id = pmcid.upper().removeprefix("PMC")
	if not numeric_id.isdigit():
		raise ValueError(f"Invalid PMCID: {pmcid}")
	parameters = {
		"verb": "GetRecord",
		"identifier": f"oai:pubmedcentral.nih.gov:{numeric_id}",
		"metadataPrefix": metadata_prefix,
	}
	return f"{PMC_OAI_API}?{urllib.parse.urlencode(parameters)}"


def _pmc_package_metadata(pmcid: str) -> dict[str, Any]:
	pmcid = pmcid.upper()
	if not re.fullmatch(r"PMC\d+", pmcid):
		raise ValueError(f"Invalid PMCID: {pmcid}")
	_wait_for_pmc_request_slot()
	data = _read_url(
		_pmc_oai_url(pmcid, "pmc_fm"),
		allowed_hosts={"pmc.ncbi.nlm.nih.gov"},
		limit=5 * 1024 * 1024,
	)
	_, metadata = _pmc_article_from_oai(data, pmcid)
	metadata["metadata_sha256"] = hashlib.sha256(data).hexdigest()
	metadata["metadata_source_url"] = _pmc_oai_url(pmcid, "pmc_fm")
	return metadata


def _wait_for_pmc_request_slot() -> None:
	global _last_pmc_request_at
	now = time.perf_counter()
	delay = PMC_MIN_REQUEST_INTERVAL_SECONDS - (now - _last_pmc_request_at)
	if delay > 0:
		time.sleep(delay)
	_last_pmc_request_at = time.perf_counter()


def _extract_pmc_package(
	manager: AcquisitionManager, archive_path: Path, pmcid: str, license_name: str,
	*, reprocess: bool = False,
) -> tuple[Path, int]:
	output_dir = manager.extracted_dir / "pmc"
	output_dir.mkdir(parents=True, exist_ok=True)
	output_path = output_dir / f"{pmcid}.json"
	if output_path.exists() and not reprocess:
		with output_path.open(encoding="utf-8") as stream:
			existing = json.load(stream)
		return output_path, int(bool(existing.get("text")))
	if reprocess:
		output_path.unlink(missing_ok=True)
	if output_path.exists():
		raise FileExistsError(f"Refusing to overwrite PMC extraction: {output_path}")
	if archive_path.stat().st_size > MAX_PMC_PACKAGE_BYTES:
		raise AcquisitionError(f"PMC full-text XML exceeds the size limit: {pmcid}")
	data = archive_path.read_bytes()
	article, metadata = _pmc_article_from_oai(data, pmcid)
	if license_name not in metadata["license_classes"]:
		raise AcquisitionError(f"PMC license changed between metadata and full-text retrieval: {pmcid}")
	if len(metadata["license_classes"]) != 1 or metadata["license_classes"][0] not in ALLOWED_PMC_LICENSES:
		raise AcquisitionError(f"PMC full-text response has mixed or incompatible licenses: {pmcid}")
	text = _pmc_training_text(article)
	if not text:
		raise AcquisitionError(f"PMC article XML contains no text: {pmcid}")
	record = {
		"document_id": pmcid,
		"title": metadata["title"],
		"doi": metadata["doi"],
		"authors": metadata["authors"],
		"language": metadata["language"],
		"article_type": metadata["article_type"],
		"text": text,
		"source": "PubMed Central Open Access",
		"source_url": f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/",
		"license": license_name,
		"license_references": metadata["license_references"],
		"license_status": "article CC0/CC BY license verified; third-party content review pending",
		"attribution": _pmc_attribution(metadata, pmcid),
		"third_party_content_review": "pending",
		"approval_status": "pending",
		"training_eligible": False,
		"split_group_id": pmcid,
	}
	_write_json_atomic(output_path, record)
	return output_path, 1


_PMC_TEXT_EXCLUDED_ELEMENTS = {
	"fig", "table-wrap", "table-wrap-foot", "disp-formula", "inline-formula",
	"supplementary-material", "media", "graphic", "ref-list", "fn-group",
	"ack", "permissions", "license",
}


def _append_pmc_element_text(element: ET.Element, parts: list[str]) -> None:
	if _local_name(element.tag) in _PMC_TEXT_EXCLUDED_ELEMENTS:
		return
	if element.text:
		parts.append(element.text)
	for child in element:
		_append_pmc_element_text(child, parts)
		if child.tail:
			parts.append(child.tail)


def _pmc_training_text(article: ET.Element) -> str:
	blocks: list[str] = []
	for node in article.iter():
		if _local_name(node.tag) not in {"abstract", "body"}:
			continue
		parts: list[str] = []
		_append_pmc_element_text(node, parts)
		text = " ".join("".join(parts).split())
		if text:
			blocks.append(text)
	return "\n\n".join(blocks)


def _pmc_attribution(metadata: dict[str, Any], pmcid: str) -> str:
	authors = "; ".join(metadata.get("authors", []))
	attribution = f"{authors}. {metadata.get('title', '')}.".strip()
	if metadata.get("doi"):
		attribution += f" DOI: {metadata['doi']}."
	license_references = metadata.get("license_references", [])
	if license_references:
		attribution += f" {metadata.get('license_classes', ['License'])[0]}: {license_references[0]}."
	attribution += (
		" Adapted: abstract/body text extracted; non-prose XML elements excluded "
		"and whitespace normalized."
	)
	return f"{attribution} Source: {PMC_ARTICLE_URL.format(pmcid=pmcid)}"


def acquire_pmc(
	manager: AcquisitionManager,
	pmcid: str,
	*,
	reprocess: bool = False,
	verified_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
	pmcid = pmcid.upper()
	metadata = verified_metadata or _pmc_package_metadata(pmcid)
	licenses = metadata["license_classes"]
	if len(licenses) != 1 or licenses[0] not in ALLOWED_PMC_LICENSES:
		raise AcquisitionError(
			f"PMC package {pmcid} has non-eligible, mixed, or unknown license metadata: {licenses}")
	license_name = licenses[0]
	_wait_for_pmc_request_slot()
	record = manager.download(
		source="pmc",
		url=_pmc_oai_url(pmcid, "pmc"),
		filename=f"{pmcid}.xml",
		allowed_hosts={"pmc.ncbi.nlm.nih.gov"},
		max_bytes=MAX_PMC_PACKAGE_BYTES,
	)
	record["license"] = license_name
	extracted_path, count = _extract_pmc_package(
		manager, Path(record["raw_path"]), pmcid, license_name, reprocess=reprocess)
	record.update({
		"document_count": count,
		"extracted_path": str(extracted_path),
		"extracted_size_bytes": extracted_path.stat().st_size,
		"article_metadata": metadata,
		"extraction_status": "article_candidate_pending_review",
		"training_eligible": False,
	})
	manifest = manager._read_manifest()
	for item in manifest["records"]:
		if item.get("sha256") == record["sha256"]:
			item.update({key: value for key, value in record.items() if key != "reused_existing_file"})
	manager._save_manifest(manifest)
	return record


def _pmc_topic_query(terms: list[str]) -> str:
	if not terms or any(not term.strip() for term in terms):
		raise ValueError("PMC search topic terms must be non-empty strings")
	expressions = " OR ".join(f'"{term.strip()}"[Title/Abstract]' for term in terms)
	return f"({expressions}) AND English[Language] AND open access[filter]"


def _pmc_search_ids(query: str, limit: int) -> list[str]:
	parameters = {
		"db": "pmc",
		"term": query,
		"retmax": str(limit),
		"retmode": "json",
		"sort": "relevance",
	}
	data = _read_url(
		f"{PUBMED_EUTILS}/esearch.fcgi?{urllib.parse.urlencode(parameters)}",
		allowed_hosts={"eutils.ncbi.nlm.nih.gov"},
		limit=2 * 1024 * 1024,
	)
	response = json.loads(data)
	return [str(value) for value in response.get("esearchresult", {}).get("idlist", [])]


def acquire_pmc_search(
	manager: AcquisitionManager,
	search_config_path: Path,
	report_path: Path,
	*,
	per_topic_limit: int,
	max_articles: int,
	max_candidates: int,
	reprocess: bool = False,
	resume: bool = False,
) -> dict[str, Any]:
	if not 1 <= per_topic_limit <= 500:
		raise ValueError("per_topic_limit must be between 1 and 500")
	if not 1 <= max_articles <= 500:
		raise ValueError("max_articles must be between 1 and 500")
	if not 1 <= max_candidates <= PMC_MAX_DISCOVERY_CANDIDATES:
		raise ValueError(f"max_candidates must be between 1 and {PMC_MAX_DISCOVERY_CANDIDATES}")
	with search_config_path.open(encoding="utf-8") as stream:
		config = json.load(stream)
	topics = config.get("topics")
	if not isinstance(topics, list) or not topics:
		raise ValueError(f"PMC topic config must contain a non-empty topics array: {search_config_path}")

	config_sha256 = sha256_file(search_config_path)
	started_at = _utc_now()
	resumed_from_status = None
	prior_report: dict[str, Any] = {}
	if resume and report_path.is_file():
		prior_report = json.loads(report_path.read_text(encoding="utf-8"))
		if prior_report.get("report_type") != "pmc_bounded_discovery_and_acquisition":
			raise AcquisitionError(f"Cannot resume from an unrelated report: {report_path}")
		prior_hash = prior_report.get("search_config_sha256")
		if prior_hash and prior_hash != config_sha256:
			raise AcquisitionError("PMC search configuration changed since the saved report")
		resumed_from_status = prior_report.get("status")
		started_at = prior_report.get("started_at", started_at)

	def saved_list(name: str) -> list[Any]:
		value = prior_report.get(name, [])
		return value if isinstance(value, list) else []

	def saved_dict(name: str) -> dict[str, Any]:
		value = prior_report.get(name, {})
		return value if isinstance(value, dict) else {}

	matches: dict[str, set[str]] = {
		pmcid.removeprefix("PMC"): set(topic_ids)
		for pmcid, topic_ids in saved_dict("candidate_topic_matches").items()
		if pmcid.upper().startswith("PMC") and isinstance(topic_ids, list)
	}
	searches: list[dict[str, Any]] = saved_list("searches")
	search_errors: list[dict[str, str]] = saved_list("search_errors")
	accepted: list[dict[str, Any]] = saved_list("accepted_articles")
	rejected: list[dict[str, Any]] = saved_list("rejected_articles")
	metadata_errors: list[dict[str, str]] = saved_list("errors")
	prior_discovered_count = prior_report.get("discovered_unique_candidates")
	discovered_count_known = not prior_report or isinstance(prior_discovered_count, int)
	prior_inspected = prior_report.get("metadata_records_inspected")
	inspected_count_known = not prior_report or isinstance(prior_inspected, int)
	prior_rejected_count = prior_report.get("articles_rejected_before_full_text_download")
	rejected_count_known = not prior_report or isinstance(prior_rejected_count, int)
	prior_error_count = prior_report.get("metadata_or_processing_errors")
	error_count_known = not prior_report or isinstance(prior_error_count, int)
	prior_continuation_counters = prior_report.get("continuation_counters", {})
	if not isinstance(prior_continuation_counters, dict):
		prior_continuation_counters = {}

	def prior_continuation_count(name: str) -> int:
		value = prior_continuation_counters.get(name, 0)
		return value if isinstance(value, int) and value >= 0 else 0

	candidate_ids = [
		pmcid.removeprefix("PMC")
		for pmcid in saved_list("candidate_ids")
		if isinstance(pmcid, str) and pmcid.upper().startswith("PMC")
	]
	for article in accepted + rejected:
		pmcid = article.get("pmcid") or article.get("article_metadata", {}).get("pmcid")
		if isinstance(pmcid, str) and pmcid.upper().startswith("PMC"):
			uid = pmcid.upper().removeprefix("PMC")
			if uid not in candidate_ids:
				candidate_ids.append(uid)
			matches.setdefault(uid, set(article.get("topic_matches", [])))
	for uid in matches:
		if uid not in candidate_ids:
			candidate_ids.append(uid)
	candidate_ids = candidate_ids[:max_candidates]
	outcomes: dict[str, dict[str, Any]] = saved_dict("candidate_outcomes")
	inspected_this_run = 0
	rejected_this_run = 0
	errors_this_run = 0
	download_failures_this_run = 0
	extraction_failures_this_run = 0
	verified_extractions_this_run = 0
	search_errors_this_run = 0
	discovered_this_run: set[str] = set()
	new_candidate_ids_this_run: set[str] = set()
	for record in accepted:
		pmcid = record.get("pmcid") or record.get("article_metadata", {}).get("pmcid")
		if isinstance(pmcid, str) and pmcid.upper().startswith("PMC"):
			outcomes.setdefault(pmcid.upper(), {
				"disposition": "downloaded_and_extracted_candidate",
				"reason": "preserved from the prior acquisition report",
				"raw_sha256": record.get("sha256"),
				"topic_matches": record.get("topic_matches", []),
			})
	for record in rejected:
		pmcid = record.get("pmcid")
		if isinstance(pmcid, str) and pmcid.upper().startswith("PMC"):
			outcomes.setdefault(pmcid.upper(), record)

	def write_progress(status: str) -> dict[str, Any]:
		discovered_total = (
			len(candidate_ids) if discovered_count_known else None
		)
		inspected_total = (
			int(prior_inspected or 0) + inspected_this_run
			if inspected_count_known else None
		)
		rejected_total = (
			int(prior_rejected_count or 0) + rejected_this_run
			if rejected_count_known else None
		)
		error_total = (
			int(prior_error_count or 0) + errors_this_run
			if error_count_known else None
		)
		report = {
			"schema_version": 1,
			"report_type": "pmc_bounded_discovery_and_acquisition",
			"status": status,
			"started_at": started_at,
			"generated_at": _utc_now(),
			"retrieval_service": "PMC OAI-PMH GetRecord (official automated retrieval service)",
			"retrieval_policy_url": "https://pmc.ncbi.nlm.nih.gov/tools/oai/",
			"search_config": str(search_config_path.resolve()),
			"search_config_sha256": config_sha256,
			"resumed_from_status": resumed_from_status,
			"per_topic_search_limit": per_topic_limit,
			"candidate_limit": max_candidates,
			"accepted_article_target": max_articles,
			"searches": searches,
			"search_errors": search_errors,
			"candidate_ids": [f"PMC{uid}" for uid in candidate_ids],
			"candidate_topic_matches": {
				f"PMC{uid}": sorted(matches[uid]) for uid in candidate_ids
			},
			"candidate_outcomes": outcomes,
			"discovered_unique_candidates": discovered_total,
			"discovered_candidates_this_run": len(discovered_this_run),
			"candidate_ids_persisted": len(candidate_ids),
			"metadata_records_inspected": inspected_total,
			"metadata_records_inspected_this_run": inspected_this_run,
			"articles_downloaded_and_extracted": len(accepted),
			"articles_rejected_before_full_text_download": rejected_total,
			"articles_rejected_this_run": rejected_this_run,
			"metadata_or_processing_errors": error_total,
			"metadata_or_processing_errors_this_run": errors_this_run,
			"continuation_counters": {
				"new_unique_candidate_ids_persisted": (
					prior_continuation_count("new_unique_candidate_ids_persisted")
					+ len(new_candidate_ids_this_run)),
				"metadata_records_inspected": (
					prior_continuation_count("metadata_records_inspected")
					+ inspected_this_run),
				"articles_rejected_before_full_text_download": (
					prior_continuation_count("articles_rejected_before_full_text_download")
					+ rejected_this_run),
				"verified_extractions_added": (
					prior_continuation_count("verified_extractions_added")
					+ verified_extractions_this_run),
				"download_failures": (
					prior_continuation_count("download_failures")
					+ download_failures_this_run),
				"extraction_failures": (
					prior_continuation_count("extraction_failures")
					+ extraction_failures_this_run),
				"search_errors": (
					prior_continuation_count("search_errors") + search_errors_this_run),
				"metadata_or_processing_errors": (
					prior_continuation_count("metadata_or_processing_errors")
					+ errors_this_run),
			},
			"historical_counts_unknown": [
				name for name, known in (
					("discovered_unique_candidates", discovered_count_known),
					("metadata_records_inspected", inspected_count_known),
					("articles_rejected_before_full_text_download", rejected_count_known),
					("metadata_or_processing_errors", error_count_known),
				) if not known
			],
			"continuation_counter_scope": (
				"Counters accumulate only from the first report containing this schema; "
				"when legacy totals are unknown, they exclude unrecorded pre-continuation history."),
			"accepted_articles": accepted,
			"rejected_articles": rejected,
			"errors": metadata_errors,
			"all_downloaded_articles_pending_review": bool(accepted) and all(
				item.get("approval_status") == "pending"
				and item.get("training_eligible") is False
				for item in accepted
			),
			"limitations": [
				"Topic search results are discovery candidates, not a relevance or clinical-quality judgment.",
				"Only front-matter metadata with an unambiguous CC0 or CC BY license is allowed to proceed to full-text retrieval.",
				"Article license does not necessarily cover third-party figures, tables, quotations, or embedded content; those remain pending review.",
				"Downloaded articles are not approved or training-eligible.",
				"An in_progress report after process termination is an incomplete run, not a successful acquisition.",
			],
		}
		if status == "completed":
			report["completed_at"] = report["generated_at"]
		report_path.parent.mkdir(parents=True, exist_ok=True)
		_write_json_atomic(report_path, report)
		return report

	write_progress("in_progress")
	for topic in topics:
		topic_id = topic.get("id")
		terms = topic.get("terms")
		if not isinstance(topic_id, str) or not topic_id.strip() or not isinstance(terms, list):
			raise ValueError(f"Invalid PMC topic record in {search_config_path}: {topic}")
		if any(item.get("topic_id") == topic_id for item in searches):
			continue
		query = _pmc_topic_query(terms)
		try:
			ids = _pmc_search_ids(query, per_topic_limit)
		except (
			AcquisitionError,
			OSError,
			ValueError,
			urllib.error.URLError,
			json.JSONDecodeError,
		) as exc:
			search_errors_this_run += 1
			search_errors.append({
				"topic_id": topic_id,
				"error": f"{type(exc).__name__}: {exc}",
			})
			write_progress("in_progress")
			continue
		searches.append({
			"topic_id": topic_id,
			"query": query,
			"result_count_returned": len(ids),
		})
		prior_candidate_ids = set(candidate_ids)
		for uid in ids:
			matches.setdefault(uid, set()).add(topic_id)
			discovered_this_run.add(uid)
		candidate_ids = list(matches)[:max_candidates]
		new_candidate_ids_this_run.update(set(candidate_ids) - prior_candidate_ids)
		write_progress("in_progress")
		time.sleep(PMC_MIN_REQUEST_INTERVAL_SECONDS)
		if len(matches) >= max_candidates:
			break

	cached_metadata = {
		Path(record.get("raw_path", "")).stem.upper(): record["article_metadata"]
		for record in manager._read_manifest().get("records", [])
		if record.get("source") == "pmc"
		and isinstance(record.get("article_metadata"), dict)
		and Path(record.get("raw_path", "")).stem.upper().startswith("PMC")
	}
	for uid in candidate_ids:
		pmcid = f"PMC{uid}"
		if outcomes.get(pmcid, {}).get("disposition") in {
			"downloaded_and_extracted_candidate",
			"rejected_before_full_text_download",
		}:
			continue
		inspected_this_run += 1
		outcomes[pmcid] = {
			"disposition": "metadata_license_verification_in_progress",
			"reason": "metadata and individual article license are being checked",
			"topic_matches": sorted(matches.get(uid, set())),
		}
		write_progress("in_progress")
		try:
			metadata = cached_metadata.get(pmcid) or _pmc_package_metadata(pmcid)
		except (
			AcquisitionError,
			OSError,
			ValueError,
			urllib.error.URLError,
			ET.ParseError,
			json.JSONDecodeError,
		) as exc:
			error = {
				"pmcid": pmcid,
				"phase": "metadata_license_verification",
				"error": f"{type(exc).__name__}: {exc}",
				"topic_matches": sorted(matches.get(uid, set())),
			}
			metadata_errors.append(error)
			errors_this_run += 1
			outcomes[pmcid] = {
				"disposition": "metadata_error",
				"reason": error["error"],
				"failure_phase": error["phase"],
				"topic_matches": error["topic_matches"],
			}
			write_progress("in_progress")
			continue
		licenses = metadata["license_classes"]
		if len(licenses) != 1 or licenses[0] not in ALLOWED_PMC_LICENSES:
			record = {
				"pmcid": pmcid,
				"title": metadata["title"],
				"license_classes": licenses,
				"license_references": metadata["license_references"],
				"topic_matches": sorted(matches.get(uid, set())),
				"disposition": "rejected_before_full_text_download",
				"reason": (
					"license_not_exclusively_cc0_or_cc_by: "
					f"license_classes={licenses!r}; references={metadata['license_references']!r}"
				),
			}
			rejected.append(record)
			rejected_this_run += 1
			outcomes[pmcid] = record
		else:
			try:
				outcomes[pmcid] = {
					"disposition": "full_text_acquisition_in_progress",
					"reason": "license verified; package download and extraction are in progress",
					"topic_matches": sorted(matches.get(uid, set())),
				}
				write_progress("in_progress")
				record = acquire_pmc(
					manager,
					pmcid,
					reprocess=reprocess,
					verified_metadata=metadata,
				)
				record["topic_matches"] = sorted(matches.get(uid, set()))
				accepted.append(record)
				verified_extractions_this_run += 1
				outcomes[pmcid] = {
					"disposition": "downloaded_and_extracted_candidate",
					"reason": "unambiguous_cc0_or_cc_by_metadata; package and extraction succeeded",
					"raw_sha256": record.get("sha256"),
					"topic_matches": record["topic_matches"],
				}
			except (
				AcquisitionError,
				OSError,
				ValueError,
				urllib.error.URLError,
				ET.ParseError,
				json.JSONDecodeError,
			) as exc:
				raw_path = manager.raw_dir / "pmc" / f"{pmcid}.xml"
				phase = "full_text_validation_or_extraction" if raw_path.is_file() else "full_text_download"
				error = {
					"pmcid": pmcid,
					"phase": phase,
					"error": f"{type(exc).__name__}: {exc}",
					"topic_matches": sorted(matches.get(uid, set())),
				}
				metadata_errors.append(error)
				errors_this_run += 1
				if phase == "full_text_download":
					download_failures_this_run += 1
				else:
					extraction_failures_this_run += 1
				outcomes[pmcid] = {
					"disposition": "processing_error",
					"reason": error["error"],
					"failure_phase": phase,
					"topic_matches": error["topic_matches"],
				}
		write_progress("in_progress")
		if len(accepted) >= max_articles:
			break

	target_reached = len(accepted) >= max_articles
	if target_reached:
		status = "completed"
		stop_reason = "accepted_article_target_reached"
	elif errors_this_run or search_errors:
		status = "incomplete_with_errors"
		stop_reason = "search_or_processing_errors_before_target"
	else:
		status = "incomplete_candidate_search_exhausted"
		stop_reason = "configured_candidate_search_exhausted_before_target"
	report = write_progress(status)
	report["target_reached"] = target_reached
	report["stop_reason"] = stop_reason
	_write_json_atomic(report_path, report)
	manifest = manager._read_manifest()
	manifest.setdefault("pmc_discovery_runs", []).append({
		"generated_at": report["generated_at"],
		"report_path": str(report_path.resolve()),
		"status": report["status"],
		"discovered_unique_candidates": report["discovered_unique_candidates"],
		"metadata_records_inspected": report["metadata_records_inspected"],
		"continuation_counters": report["continuation_counters"],
		"historical_counts_unknown": report["historical_counts_unknown"],
		"articles_downloaded": len(accepted),
		"articles_rejected_before_download": report[
			"articles_rejected_before_full_text_download"],
		"errors": report["metadata_or_processing_errors"],
		"target_reached": target_reached,
		"stop_reason": stop_reason,
		"all_downloaded_articles_pending_review": report["all_downloaded_articles_pending_review"],
	})
	manager._save_manifest(manifest)
	return report


def _pubmed_records(xml_data: bytes, release_query: str) -> tuple[list[dict[str, str]], str | None]:
	root = ET.fromstring(xml_data)
	records: list[dict[str, str]] = []
	last_pmid = None
	for article in root.iter():
		if _local_name(article.tag) != "pubmedarticle":
			continue
		pmid = next(
			("".join(node.itertext()).strip()
			 for node in article.iter() if _local_name(node.tag) == "pmid"),
			"",
		)
		title = next(
			(" ".join("".join(node.itertext()).split())
			 for node in article.iter() if _local_name(node.tag) == "articletitle"),
			"",
		)
		abstract_parts = [
			" ".join("".join(node.itertext()).split())
			for node in article.iter() if _local_name(node.tag) == "abstracttext"
		]
		if pmid:
			last_pmid = pmid
			records.append({
				"document_id": f"PMID:{pmid}",
				"title": title,
				"text": " ".join(part for part in abstract_parts if part),
				"source": "PubMed",
				"source_url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
				"license": "Record-specific; rights review pending",
				"approval_status": "pending",
				"training_eligible": False,
				"split_group_id": f"PMID:{pmid}",
				"query": release_query,
			})
	return records, last_pmid


def acquire_pubmed(
	manager: AcquisitionManager, query: str, *, limit: int, contact_email: str | None = None,
	reprocess: bool = False,
) -> list[dict[str, Any]]:
	query = query.strip()
	if not query:
		raise ValueError("PubMed requires an explicit non-empty search query")
	if not 1 <= limit <= MAX_PUBMED_RECORDS:
		raise ValueError(f"PubMed limit must be between 1 and {MAX_PUBMED_RECORDS}")
	parameters: dict[str, str] = {"db": "pubmed", "term": query, "retmax": str(limit), "retmode": "json"}
	if contact_email:
		parameters["email"] = contact_email
	search = _read_url(
		f"{PUBMED_EUTILS}/esearch.fcgi?{urllib.parse.urlencode(parameters)}",
		allowed_hosts={"eutils.ncbi.nlm.nih.gov"},
		limit=2 * 1024 * 1024,
	)
	id_list = json.loads(search).get("esearchresult", {}).get("idlist", [])
	if not id_list:
		raise AcquisitionError("PubMed query returned no record identifiers")
	output_dir = manager.extracted_dir / "pubmed"
	output_dir.mkdir(parents=True, exist_ok=True)
	query_hash = hashlib.sha256(query.encode("utf-8")).hexdigest()[:12]
	results: list[dict[str, Any]] = []
	for start in range(0, len(id_list), 200):
		time.sleep(0.34)
		ids = id_list[start:start + 200]
		parameters = {"db": "pubmed", "id": ",".join(ids), "retmode": "xml"}
		if contact_email:
			parameters["email"] = contact_email
		fetch_url = f"{PUBMED_EUTILS}/efetch.fcgi?{urllib.parse.urlencode(parameters)}"
		raw_record = manager.download(
			source="pubmed",
			url=fetch_url,
			filename=f"pubmed_records_{query_hash}_{start // 200 + 1:04d}.xml",
			allowed_hosts={"eutils.ncbi.nlm.nih.gov"},
			max_bytes=50 * 1024 * 1024,
		)
		xml_data = Path(raw_record["raw_path"]).read_bytes()
		records, _ = _pubmed_records(xml_data, query)
		if not records:
			continue
		file_path = output_dir / f"pubmed_candidates_{query_hash}_{start // 200 + 1:04d}.jsonl"
		if file_path.exists() and reprocess:
			file_path.unlink()
		if file_path.exists():
			raise FileExistsError(f"Refusing to overwrite PubMed candidate output: {file_path}")
		with file_path.open("x", encoding="utf-8") as stream:
			for record in records:
				stream.write(json.dumps(record, ensure_ascii=False) + "\n")
		raw_path = Path(raw_record["raw_path"])
		file_record = {
			"source": "pubmed",
			"source_id": SOURCE_POLICIES["pubmed"]["source_id"],
			"source_url": f"{PUBMED_EUTILS}/efetch.fcgi",
			"downloaded_at": _utc_now(),
			"raw_path": str(raw_path),
			"file_size_bytes": len(xml_data),
			"sha256": hashlib.sha256(xml_data).hexdigest(),
			"extracted_path": str(file_path),
			"extracted_size_bytes": file_path.stat().st_size,
			"document_count": len(records),
			"query": query,
			"processing_status": "abstract_candidates_pending_rights_review",
			"approval_status": "pending",
			"commercial_training_approval": False,
			"license": SOURCE_POLICIES["pubmed"]["license"],
			"license_status": SOURCE_POLICIES["pubmed"]["status"],
			"training_eligible": False,
		}
		manifest = manager._read_manifest()
		for item in manifest["records"]:
			if item.get("sha256") == file_record["sha256"]:
				item.update({key: value for key, value in file_record.items()
					if key != "reused_existing_file"})
		manager._save_manifest(manifest)
		results.append(file_record)
	return results


def _load_source_register(path: Path) -> dict[str, Any]:
	with path.open(encoding="utf-8") as stream:
		value = json.load(stream)
	if not isinstance(value.get("sources"), list):
		raise AcquisitionError(f"Invalid source register: {path}")
	return value


def list_sources(
	register_path: Path, manifest_path: Path | None = None
) -> list[dict[str, Any]]:
	register = _load_source_register(register_path)
	records: list[dict[str, Any]] = []
	if manifest_path is not None and manifest_path.is_file():
		with manifest_path.open(encoding="utf-8") as stream:
			records = json.load(stream).get("records", [])
	output = [
		{
			"id": item.get("id"),
			"name": item.get("name"),
			"commercial_ml_status": item.get("commercial_ml_status", "unresolved"),
			"acquisition_status": item.get("acquisition_status", "not_acquired"),
			"official_url": item.get("official_url"),
		}
		for item in register["sources"]
	]
	for source in output:
		matches = [
			record for record in records
			if record.get("source_id") == source["id"]
			or (
				source["id"] == "MEDLINEPLUS-HEALTH-TOPICS"
				and record.get("source") == "medlineplus"
			)
		]
		if matches:
			source["acquisition_status"] = "candidate_quarantined_pending_review"
			source["acquired_files"] = len(matches)
			source["downloaded_bytes"] = sum(
				int(record.get("file_size_bytes", 0)) for record in matches)
			source["download_dates"] = sorted({
				str(record.get("downloaded_at", ""))[:10] for record in matches
			})
	return output


def acquisition_report(
	manifest: dict[str, Any], *, manifest_bytes: int = 0
) -> dict[str, Any]:
	records = manifest.get("records", [])
	by_source: dict[str, dict[str, int]] = {}
	for record in records:
		source = record["source"]
		summary = by_source.setdefault(
			source, {"files": 0, "raw_bytes": 0, "extracted_bytes": 0, "documents": 0})
		summary["files"] += 1
		summary["raw_bytes"] += int(record.get("file_size_bytes", 0))
		summary["extracted_bytes"] += int(record.get("extracted_size_bytes", 0))
		summary["documents"] += int(record.get("document_count") or 0)
	raw_bytes = sum(int(record.get("file_size_bytes", 0)) for record in records)
	extracted_bytes = sum(int(record.get("extracted_size_bytes", 0)) for record in records)
	return {
		"generated_at": _utc_now(),
		"total_files": len(records),
		"downloaded_bytes": raw_bytes,
		"extracted_bytes": extracted_bytes,
		"manifest_bytes": manifest_bytes,
		"total_bytes": raw_bytes + extracted_bytes + manifest_bytes,
		"documents_acquired": sum(int(record.get("document_count") or 0) for record in records),
		"all_records_training_ineligible": all(
			record.get("training_eligible") is not True for record in records),
		"by_source": by_source,
		"unresolved_failures": [
			failure for failure in manifest.get("failures", [])
			if "resolved_at" not in failure
		],
	}


def approved_source_ids(register_path: Path) -> set[str]:
	return {
		item["id"] for item in _load_source_register(register_path)["sources"]
		if item.get("commercial_ml_status") == "approved_for_commercial_training"
		and item.get("acquisition_status") != "rejected"
	}


def main(argv: list[str] | None = None) -> int:
	parser = argparse.ArgumentParser(
		description="Acquire bounded official-source data into candidate storage; never self-approve training data")
	parser.add_argument("--list", action="store_true", help="List source and current license status")
	parser.add_argument("--status", action="store_true", help="Show local acquisition manifest")
	parser.add_argument("--report", action="store_true", help="Summarize files, bytes, documents, and failures")
	parser.add_argument("--verify", action="store_true", help="Re-hash every manifested raw file")
	parser.add_argument("--all-approved", action="store_true", help="Acquire only explicitly training-approved sources")
	parser.add_argument(
		"--resume", action="store_true",
		help="Resume a partial download; repeat the required --source and source arguments",
	)
	parser.add_argument("--source", choices=tuple(SOURCE_POLICIES), help="Acquire one source as a candidate")
	parser.add_argument(
		"--pmc-search", action="store_true",
		help="Search topic queries, check article licenses, and acquire a bounded PMC pilot",
	)
	parser.add_argument("--pmcid", action="append", default=[], help="Explicit PMC article ID; repeatable")
	parser.add_argument(
		"--search-config", type=Path, default=Path("configs/pmc-search-queries.json"))
	parser.add_argument(
		"--per-topic-limit", type=int, default=100,
		help="Maximum E-utilities results per configured topic (1-500)",
	)
	parser.add_argument(
		"--max-candidates", type=int, default=2000,
		help=f"Maximum unique PMC candidates checked (1-{PMC_MAX_DISCOVERY_CANDIDATES})",
	)
	parser.add_argument(
		"--max-articles", type=int, default=500,
		help="Maximum license-verified PMC articles to acquire (1-500)",
	)
	parser.add_argument("--pmc-report", type=Path, help="PMC discovery report path")
	parser.add_argument("--query", help="Explicit PubMed query; abstracts remain rights-pending candidates")
	parser.add_argument("--limit", type=int, default=100, help="Maximum PubMed records (1-1000)")
	parser.add_argument("--email", help="Contact email for NCBI E-utilities")
	parser.add_argument(
		"--reprocess", action="store_true",
		help="Rebuild extracted candidates from existing raw files without changing originals",
	)
	parser.add_argument("--output-dir", type=Path, default=Path("data/tokenizer"))
	parser.add_argument("--source-register", type=Path, default=DEFAULT_SOURCE_REGISTER)
	parser.add_argument("--max-file-bytes", type=int, default=1024 * 1024 * 1024)
	parser.add_argument("--max-total-bytes", type=int, default=1024 * 1024 * 1024)
	args = parser.parse_args(argv)

	if args.list:
		print(json.dumps(
			list_sources(args.source_register, args.output_dir / "acquisition-manifest.json"),
			ensure_ascii=False,
			indent=2,
		))
		return 0
	manager = AcquisitionManager(
		args.output_dir,
		max_file_bytes=args.max_file_bytes,
		max_total_bytes=args.max_total_bytes,
	)
	if args.status:
		print(json.dumps(manager._read_manifest(), ensure_ascii=False, indent=2))
		return 0
	if args.report:
		print(json.dumps(
			acquisition_report(
				manager._read_manifest(),
				manifest_bytes=manager.manifest_path.stat().st_size
				if manager.manifest_path.exists() else 0,
			),
			ensure_ascii=False,
			indent=2,
		))
		return 0
	if args.verify:
		results = manager.verify()
		print(json.dumps(results, ensure_ascii=False, indent=2))
		return 0 if all(item["valid"] for item in results) else 1
	if args.all_approved:
		approved = approved_source_ids(args.source_register)
		if not approved:
			print("No sources are explicitly approved for commercial training; nothing downloaded.")
			return 0
		print("Approved sources require a source-specific bounded acquisition command:", sorted(approved))
		return 0
	if not args.source and not args.pmc_search:
		parser.error(
			"select an operation: --list, --status, --report, --verify, --all-approved, --source, or --pmc-search")
	if args.pmc_search and args.source:
		parser.error("--pmc-search cannot be combined with --source")
	if args.pmc_search and args.pmcid:
		parser.error("--pmc-search cannot be combined with --pmcid")
	if args.resume and args.source in {"pmc", "pubmed"} and not (args.pmcid or args.query):
		parser.error("--resume requires the same --pmcid or --query used for the interrupted acquisition")

	try:
		if args.pmc_search:
			report_path = args.pmc_report or (
				args.output_dir / "reports" / "pmc-topic-pilot-report.json")
			result = acquire_pmc_search(
				manager,
				args.search_config,
				report_path,
				per_topic_limit=args.per_topic_limit,
				max_articles=args.max_articles,
				max_candidates=args.max_candidates,
				reprocess=args.reprocess,
				resume=args.resume,
			)
			print(json.dumps({
				key: value for key, value in result.items()
				if key not in {"accepted_articles", "rejected_articles", "errors"}
			}, ensure_ascii=False, indent=2))
			manager.resolve_failures("pmc")
			return 0
		if args.source == "openstax":
			raise AcquisitionError(
				"OpenStax Psychology 2e is CC BY-NC-SA 4.0 and is blocked for commercial-core acquisition "
				f"unless separately licensed in writing: {OPENSTAX_URL}")
		if args.source == "mesh":
			record = manager.download(
				source="mesh",
				url=MESH_DESCRIPTOR_URL,
				filename="desc2026.gz",
				allowed_hosts={"nlmpubs.nlm.nih.gov"},
				max_bytes=MESH_DESCRIPTOR_EXPECTED_BYTES,
				expected_bytes=MESH_DESCRIPTOR_EXPECTED_BYTES,
			)
			candidate_path = manager.extracted_dir / "mesh" / "mesh-terms-candidate.json"
			if args.reprocess:
				candidate_path.unlink(missing_ok=True)
			if candidate_path.exists():
				with candidate_path.open(encoding="utf-8") as stream:
					existing_candidate = json.load(stream)
				if existing_candidate.get("source", {}).get("source_file_sha256") != record["sha256"]:
					raise AcquisitionError(
						"Existing MeSH candidate does not match the verified raw file; use --reprocess")
				candidate_report = {
					"term_count": existing_candidate["term_count"],
					"terms_sha256": existing_candidate["terms_sha256"],
				}
			else:
				candidate_report = build_mesh_term_candidate(
					Path(record["raw_path"]), candidate_path)
			record["extracted_path"] = str(candidate_path)
			record["extracted_size_bytes"] = candidate_path.stat().st_size
			record["document_count"] = candidate_report["term_count"]
			record["extraction_status"] = "terms_candidate_pending_rights_review"
			record["training_eligible"] = False
			manifest = manager._read_manifest()
			for item in manifest["records"]:
				if item.get("sha256") == record["sha256"]:
					item.update({key: value for key, value in record.items() if key != "reused_existing_file"})
			manager._save_manifest(manifest)
			result: Any = record
		elif args.source == "medlineplus":
			result = acquire_medlineplus(manager, reprocess=args.reprocess)
		elif args.source == "pmc":
			if not args.pmcid:
				raise ValueError("PMC acquisition requires one or more explicit --pmcid values")
			result = [
				acquire_pmc(manager, pmcid, reprocess=args.reprocess)
				for pmcid in args.pmcid
			]
		elif args.source == "pubmed":
			if not args.query:
				raise ValueError("PubMed acquisition requires an explicit --query")
			result = acquire_pubmed(
				manager, args.query, limit=args.limit, contact_email=args.email,
				reprocess=args.reprocess)
		else:
			raise AcquisitionError(f"Unsupported source: {args.source}")
		print(json.dumps(result, ensure_ascii=False, indent=2))
		manager.resolve_failures(args.source)
		return 0
	except Exception as exc:
		manager.record_failure(args.source, exc)
		raise


if __name__ == "__main__":
	raise SystemExit(main())
