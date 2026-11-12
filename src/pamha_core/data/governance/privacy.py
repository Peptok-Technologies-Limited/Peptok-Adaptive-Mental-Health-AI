from __future__ import annotations

import re
from datetime import date
from typing import Any

PRIVACY_JURISDICTIONS = (
	"EU_GDPR",
	"UK_GDPR",
	"UGANDA_PDPA",
	"US",
	"CANADA_PIPEDA",
)
_SUBJECT_TOKEN = re.compile(r"[0-9a-f]{64}")
_REQUIRED_ACTIVITY_FIELDS = {
	"controller",
	"purpose",
	"jurisdictions",
	"jurisdiction_assessments",
	"personal_data_processed",
	"minors_data_processed",
	"data_categories",
	"legal_basis_by_jurisdiction",
	"consent",
	"children",
	"hipaa_assessment",
	"pipeda_assessment",
	"data_subject_rights",
	"retention",
	"access_policy",
	"cross_border_transfers",
	"privacy_impact_assessment",
}


def validate_privacy_activity(activity: dict[str, Any]) -> None:
	if not isinstance(activity, dict):
		raise TypeError("Privacy activity must be a JSON object")
	missing = _REQUIRED_ACTIVITY_FIELDS - activity.keys()
	if missing:
		raise ValueError(f"Privacy activity is missing fields: {', '.join(sorted(missing))}")
	for field in ("controller", "purpose"):
		if not isinstance(activity[field], str) or not activity[field].strip():
			raise ValueError(f"Privacy activity {field} must be a non-empty string")
	jurisdictions = activity["jurisdictions"]
	if (
		not isinstance(jurisdictions, list)
		or not jurisdictions
		or any(item not in PRIVACY_JURISDICTIONS for item in jurisdictions)
		or len(jurisdictions) != len(set(jurisdictions))
	):
		raise ValueError(
			f"jurisdictions must be unique values from: {', '.join(PRIVACY_JURISDICTIONS)}")
	jurisdiction_assessments = activity["jurisdiction_assessments"]
	if not isinstance(jurisdiction_assessments, dict) or set(jurisdiction_assessments) != set(jurisdictions):
		raise ValueError("Every jurisdiction requires an applicability assessment")
	applicable_jurisdictions = set()
	for jurisdiction, assessment in jurisdiction_assessments.items():
		if (
			not isinstance(assessment, dict)
			or assessment.get("status") not in ("applicable", "not_applicable", "blocked")
			or any(
				not isinstance(assessment.get(field), str) or not assessment[field].strip()
				for field in ("rationale", "reviewed_by")
			)
		):
			raise ValueError(f"{jurisdiction} applicability needs a reviewed status and rationale")
		if assessment["status"] == "blocked":
			raise ValueError(f"{jurisdiction} assessment is blocked")
		if assessment["status"] == "applicable":
			applicable_jurisdictions.add(jurisdiction)
	if not isinstance(activity["personal_data_processed"], bool):
		raise TypeError("personal_data_processed must be a boolean")
	if not isinstance(activity["minors_data_processed"], bool):
		raise TypeError("minors_data_processed must be a boolean")
	if not isinstance(activity["data_categories"], list) or not activity["data_categories"] or any(
		not isinstance(item, str) or not item.strip() for item in activity["data_categories"]
	):
		raise ValueError("data_categories must list the data processed")

	bases = activity["legal_basis_by_jurisdiction"]
	if not isinstance(bases, dict):
		raise TypeError("legal_basis_by_jurisdiction must be a JSON object")
	if activity["personal_data_processed"]:
		if not applicable_jurisdictions:
			raise ValueError("Personal data requires an applicable jurisdiction and legal-basis assessment")
		if set(bases) != applicable_jurisdictions:
			raise ValueError("A documented legal-basis assessment is required for every applicable jurisdiction")
		for jurisdiction, assessment in bases.items():
			if not isinstance(assessment, dict) or any(
				not isinstance(assessment.get(field), str) or not assessment[field].strip()
				for field in ("basis", "rationale", "reviewed_by")
			):
				raise ValueError(
					f"Legal-basis assessment for {jurisdiction} needs basis, rationale, and reviewer")
	elif bases:
		raise ValueError("Non-personal activities must not claim a personal-data legal basis")

	consent = activity["consent"]
	if not isinstance(consent, dict) or not isinstance(consent.get("required"), bool):
		raise ValueError("consent must document whether consent is required")
	if consent.get("status") not in ("implemented", "not_required", "blocked"):
		raise ValueError("consent.status must be implemented, not_required, or blocked")
	if consent["status"] == "blocked":
		raise ValueError("Blocked consent processing prevents activity approval")
	for field in ("capture_method", "withdrawal_process"):
		if not isinstance(consent.get(field), str) or not consent[field].strip():
			raise ValueError(f"consent.{field} must be documented")
	if consent["required"] and consent["status"] != "implemented":
		raise ValueError("Required consent must be implemented before personal data is processed")
	if not consent["required"] and consent["status"] != "not_required":
		raise ValueError("Consent not required must be recorded as not_required")

	children = activity["children"]
	if not isinstance(children, dict) or children.get("coppa_assessment") not in (
		"assessed_applicable", "assessed_not_applicable", "blocked",
	):
		raise ValueError("children.coppa_assessment must record an applicability assessment")
	if not isinstance(children.get("adolescent_safeguards"), str) or not children["adolescent_safeguards"].strip():
		raise ValueError("Children/adolescent privacy safeguards must be documented")
	if children.get("adolescent_safeguards_status") not in ("implemented", "not_applicable", "blocked"):
		raise ValueError("adolescent_safeguards_status must be assessed")
	if activity["minors_data_processed"]:
		if not activity["personal_data_processed"]:
			raise ValueError("Minor data cannot be processed by an activity assessed as non-personal")
		if children["coppa_assessment"] == "blocked" or children.get("adolescent_safeguards_status") != "implemented":
			raise ValueError("Minor data requires a completed COPPA assessment and implemented safeguards")
	elif children["adolescent_safeguards_status"] == "blocked":
		raise ValueError("Blocked adolescent safeguards prevent activity approval")

	hipaa = activity["hipaa_assessment"]
	if not isinstance(hipaa, dict) or hipaa.get("status") not in (
		"assessed_applicable", "assessed_not_applicable", "blocked",
	) or not isinstance(hipaa.get("rationale"), str) or not hipaa["rationale"].strip():
		raise ValueError("HIPAA applicability must be assessed with a rationale")
	pipeda = activity["pipeda_assessment"]
	if not isinstance(pipeda, dict) or pipeda.get("status") not in (
		"assessed_applicable", "assessed_not_applicable", "blocked",
	) or not isinstance(pipeda.get("provinces_assessed"), list) or not isinstance(
		pipeda.get("rationale"), str
	) or not pipeda["rationale"].strip():
		raise ValueError("PIPEDA/provincial applicability must list assessed provinces and rationale")
	if any(not isinstance(item, str) or not item.strip() for item in pipeda["provinces_assessed"]):
		raise ValueError("PIPEDA/provincial assessment entries must be non-empty strings")
	if pipeda["status"] == "assessed_applicable" and not pipeda["provinces_assessed"]:
		raise ValueError("Applicable Canadian processing must identify the province(s) assessed")

	rights = activity["data_subject_rights"]
	if not isinstance(rights, dict) or any(
		not isinstance(rights.get(field), str) or not rights[field].strip()
		for field in ("intake_channel", "procedure_reference", "identity_verification", "deletion_propagation")
	):
		raise ValueError("Data-subject rights intake, procedures, verification, and deletion must be documented")
	retention = activity["retention"]
	if (
		not isinstance(retention, dict)
		or not isinstance(retention.get("trigger"), str) or not retention["trigger"].strip()
		or not isinstance(retention.get("effective_from"), str)
		or isinstance(retention.get("period_days"), bool)
		or not isinstance(retention.get("period_days"), int) or retention["period_days"] < 1
		or retention.get("disposition") not in ("delete", "anonymize")
		or retention.get("enforcement_status") != "implemented"
		or not isinstance(retention.get("deletion_owner"), str)
		or not retention["deletion_owner"].strip()
	):
		raise ValueError("Retention requires a trigger, period, enforced disposition, and accountable owner")
	try:
		effective_from = date.fromisoformat(retention["effective_from"])
	except ValueError as exc:
		raise ValueError("retention.effective_from must use ISO date format YYYY-MM-DD") from exc
	if effective_from.isoformat() != retention["effective_from"]:
		raise ValueError("retention.effective_from must use ISO date format YYYY-MM-DD")
	if effective_from > date.today():
		raise ValueError("retention.effective_from cannot be in the future")
	access = activity["access_policy"]
	if (
		not isinstance(access, dict)
		or not isinstance(access.get("roles"), list) or not access["roles"]
		or any(not isinstance(role, str) or not role.strip() for role in access["roles"])
		or access.get("least_privilege") is not True
		or access.get("audit_logging") is not True
		or not isinstance(access.get("policy_reference"), str)
		or not access["policy_reference"].strip()
	):
		raise ValueError("Access policy must document least-privilege roles, audit logging, and policy reference")
	transfers = activity["cross_border_transfers"]
	if not isinstance(transfers, dict) or transfers.get("status") not in (
		"local_only", "assessed", "blocked",
	) or not isinstance(transfers.get("destinations"), list) or not isinstance(
		transfers.get("safeguards"), str
	) or not transfers["safeguards"].strip():
		raise ValueError("Cross-border transfer destinations and safeguards must be assessed")
	if any(not isinstance(item, str) or not item.strip() for item in transfers["destinations"]):
		raise ValueError("Cross-border transfer destinations must be non-empty strings")
	if transfers["status"] == "local_only" and transfers["destinations"]:
		raise ValueError("local_only transfers cannot list external destinations")
	if transfers["status"] == "assessed" and not transfers["destinations"]:
		raise ValueError("assessed cross-border transfers must list destinations")
	impact = activity["privacy_impact_assessment"]
	if not isinstance(impact, dict) or impact.get("status") not in (
		"completed", "documented_not_required", "blocked",
	) or not isinstance(impact.get("rationale"), str) or not impact["rationale"].strip():
		raise ValueError("Privacy impact assessment status and rationale must be documented")
	if any(item.get("status") == "blocked" for item in (hipaa, pipeda, transfers, impact)) or (
		children["coppa_assessment"] == "blocked"
	):
		raise ValueError("A blocked privacy assessment prevents approval")
	if activity["personal_data_processed"] and any(
		bases[jurisdiction].get("basis", "").casefold() in ("", "unknown", "undetermined")
		for jurisdiction in applicable_jurisdictions
	):
		raise ValueError("Unknown or undetermined legal basis prevents approval")


def validate_subject_token(value: Any) -> str:
	if not isinstance(value, str) or not _SUBJECT_TOKEN.fullmatch(value):
		raise ValueError("subject tokens must be opaque 64-character lowercase hexadecimal values")
	return value
