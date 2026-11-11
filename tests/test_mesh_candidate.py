import gzip
import json

from pamha_core.data.mesh import build_mesh_term_candidate


def test_mesh_candidate_extraction_is_deduplicated_and_never_approved(tmp_path):
	source_path = tmp_path / "desc2026.xml.gz"
	xml = b"""<?xml version="1.0" encoding="UTF-8"?>
	<DescriptorRecordSet>
	  <DescriptorRecord>
	    <DescriptorName><String>Psychiatry</String></DescriptorName>
	    <ConceptList><Concept><TermList>
	      <Term><String>Mental health</String></Term>
	      <Term><String>psychiatry</String></Term>
	    </TermList></Concept></ConceptList>
	  </DescriptorRecord>
	</DescriptorRecordSet>"""
	with gzip.open(source_path, "wb") as stream:
		stream.write(xml)
	output = tmp_path / "candidate.json"

	report = build_mesh_term_candidate(source_path, output)

	assert report["status"] == "pending_rights_review"
	assert report["term_count"] == 2
	candidate = json.loads(output.read_text(encoding="utf-8"))
	assert candidate["terms"] == ["Mental health", "psychiatry"]
	assert candidate["source"]["review_status"] == "pending"
	assert candidate["source"]["training_eligible"] is False
