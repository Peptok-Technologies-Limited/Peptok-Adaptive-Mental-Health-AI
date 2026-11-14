from __future__ import annotations

import hashlib
from datetime import date

from pamha_core.data import DatasetRegistry
from pamha_core.data.registry import AUTHORITY_ROLES


def _verify_synthetic_authority_identity(identity: str, role: str) -> bool:
	return role in AUTHORITY_ROLES and identity in {
		f"Test {role}",
		f"Synthetic {role}",
		"Synthetic compliance reviewer",
		"Synthetic reviewer",
	}


class SyntheticDatasetRegistry(DatasetRegistry):
	def __init__(self, *args, **kwargs):
		kwargs.setdefault(
			"authority_identity_verifier", _verify_synthetic_authority_identity)
		kwargs.setdefault("test_fixture_registry", True)
		super().__init__(*args, **kwargs)


def register_synthetic_privacy_activity(
	registry: DatasetRegistry,
	activity_id: str = "synthetic-test-activity",
	*,
	personal_data: bool = False,
) -> str:
	evidence_path = registry.path.parent / "synthetic-privacy-review.txt"
	evidence_path.write_text("Synthetic test evidence only.", encoding="utf-8")
	evidence_hash = hashlib.sha256(evidence_path.read_bytes()).hexdigest()
	today = date.today().isoformat()
	registry.record_privacy_activity(
		activity_id,
		{
			"controller": "Synthetic test controller",
			"purpose": "Synthetic non-personal test corpus processing",
			"jurisdictions": ["UGANDA_PDPA"],
			"jurisdiction_assessments": {
				"UGANDA_PDPA": {
					"status": "applicable" if personal_data else "not_applicable",
					"rationale": "Synthetic privacy workflow test assessment.",
					"reviewed_by": "Synthetic privacy reviewer",
				},
			},
			"personal_data_processed": personal_data,
			"minors_data_processed": False,
			"data_categories": ["synthetic personal-data test record" if personal_data else "synthetic non-personal text"],
			"legal_basis_by_jurisdiction": {
				"UGANDA_PDPA": {
					"basis": "consent",
					"rationale": "Synthetic test-only consent record.",
					"reviewed_by": "Synthetic privacy reviewer",
				},
			} if personal_data else {},
			"consent": {
				"required": personal_data,
				"status": "implemented" if personal_data else "not_required",
				"capture_method": "Synthetic test consent ledger." if personal_data
				else "Not applicable to synthetic non-personal fixture.",
				"withdrawal_process": "Synthetic test withdrawal workflow." if personal_data
				else "Not applicable to synthetic non-personal fixture.",
			},
			"children": {
				"coppa_assessment": "assessed_not_applicable",
				"adolescent_safeguards": "Synthetic non-personal fixture; no minors are represented.",
				"adolescent_safeguards_status": "not_applicable",
			},
			"hipaa_assessment": {
				"status": "assessed_not_applicable",
				"rationale": "Synthetic fixture is not health information.",
			},
			"pipeda_assessment": {
				"status": "assessed_not_applicable",
				"provinces_assessed": [],
				"rationale": "No Canadian personal information is processed.",
			},
			"data_subject_rights": {
				"intake_channel": "Not applicable to synthetic non-personal fixture.",
				"procedure_reference": "Synthetic fixture test procedure.",
				"identity_verification": "Not applicable to synthetic non-personal fixture.",
				"deletion_propagation": "Delete the synthetic fixture and all generated copies.",
			},
			"retention": {
				"trigger": "Assessment effective date",
				"effective_from": today,
				"period_days": 3650,
				"disposition": "delete",
				"enforcement_status": "implemented",
				"deletion_owner": "Synthetic test maintainer",
			},
			"access_policy": {
				"roles": ["synthetic-test-maintainer"],
				"least_privilege": True,
				"audit_logging": True,
				"policy_reference": "Synthetic test-only access policy.",
			},
			"cross_border_transfers": {
				"status": "local_only",
				"destinations": [],
				"safeguards": "Synthetic test files remain in the local test workspace.",
			},
			"privacy_impact_assessment": {
				"status": "documented_not_required",
				"rationale": "No personal data is present in the synthetic fixture.",
			},
		},
		reviewer="Synthetic privacy reviewer",
		reviewed_at=today,
		evidence_ref=str(evidence_path),
		evidence_sha256=evidence_hash,
	)
	return activity_id
