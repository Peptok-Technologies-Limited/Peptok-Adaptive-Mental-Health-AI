from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path

from ..auth.cognito import (
	CognitoAuthenticator,
	TokenRevocationChecker,
	load_shared_token_revocation_checker,
)
from .preparation import prepare_corpus, verify_prepared_dataset
from .registry import (
	APPROVAL_STATUSES,
	AUTHORITY_DECISIONS,
	AUTHORITY_ROLES,
	DATASET_APPROVAL_PURPOSES,
	LICENSE_VERIFICATION_STATUSES,
	DatasetRegistry,
)
from .specialized import discover_specialized_datasets, prepare_specialized_datasets

logger = logging.getLogger(__name__)


def _json_object(path: Path) -> dict:
	value = json.loads(path.read_text(encoding="utf-8"))
	if not isinstance(value, dict):
		raise ValueError(f"Expected a JSON object in {path}")
	return value


def _json_array(path: Path) -> list:
	value = json.loads(path.read_text(encoding="utf-8"))
	if not isinstance(value, list):
		raise ValueError(f"Expected a JSON array in {path}")
	return value


def main(
	argv: list[str] | None = None,
	*,
	revocation_checker: TokenRevocationChecker | None = None,
) -> None:
	parser = argparse.ArgumentParser(description="Register, review, prepare, and verify PAMHA-Core datasets")
	commands = parser.add_subparsers(dest="command", required=True)

	command = commands.add_parser("init", help="Create the SQLite registry")
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)

	command = commands.add_parser("register-source", help="Register source rights and provenance metadata")
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--metadata-json", type=Path, required=True,
					 help="JSON source metadata; see configs/registry-demonstration.json")

	command = commands.add_parser(
		"record-license-review",
		help="Record source-level licence verification; this does not authorize training",
	)
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--source-id", required=True)
	command.add_argument("--status", choices=LICENSE_VERIFICATION_STATUSES, required=True)
	command.add_argument("--reviewer", required=True)
	command.add_argument("--reviewed-at", required=True, help="ISO date")
	command.add_argument("--rationale", required=True)
	command.add_argument("--evidence-ref", required=True, help="Local evidence file or HTTPS URL")
	command.add_argument(
		"--evidence-sha256",
		help="Required for a local evidence file; omit for the registered HTTPS licence URL",
	)

	command = commands.add_parser(
		"show-license-review-history",
		help="Show append-only source-level licence review history",
	)
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--source-id", required=True)

	command = commands.add_parser(
		"record-source-quality",
		help="Append a scored source-quality assessment; this does not approve data",
	)
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--source-id", required=True)
	command.add_argument("--dimensions-json", type=Path, required=True,
					 help="JSON object of the five source-quality dimensions, each scored 0-5")
	command.add_argument("--reviewer", required=True)
	command.add_argument("--assessed-at", required=True, help="ISO date")
	command.add_argument("--rationale", required=True)
	command.add_argument("--evidence-references-json", type=Path)

	command = commands.add_parser("show-source-quality", help="Show source-quality assessment history")
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--source-id", required=True)

	command = commands.add_parser(
		"record-privacy-activity",
		help="Record a reviewed privacy-processing activity and jurisdictional assessment",
	)
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--activity-id", required=True)
	command.add_argument("--record-json", type=Path, required=True)
	command.add_argument("--reviewer", required=True)
	command.add_argument("--reviewed-at", required=True, help="ISO date")
	command.add_argument("--evidence-ref", required=True, help="Local evidence file or HTTP(S) source")
	command.add_argument("--evidence-sha256", required=True)

	command = commands.add_parser(
		"revoke-privacy-activity", help="Suspend a processing activity and block linked training data",
	)
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--activity-id", required=True)
	command.add_argument("--reviewer", required=True)
	command.add_argument("--reviewed-at", required=True, help="ISO date")
	command.add_argument("--reason", required=True)
	command.add_argument("--evidence-ref", required=True, help="Local evidence file or HTTP(S) source")
	command.add_argument("--evidence-sha256", required=True)

	command = commands.add_parser(
		"show-privacy-activity-history", help="Show append-only privacy activity revisions",
	)
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--activity-id", required=True)

	command = commands.add_parser(
		"show-privacy-activity", help="Show the current approved privacy activity record",
	)
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--activity-id", required=True)

	command = commands.add_parser("record-consent", help="Append a subject consent or withdrawal record")
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--activity-id", required=True)
	command.add_argument("--subject-token", required=True, help="Opaque random token; never a direct identifier")
	command.add_argument("--purpose", required=True)
	command.add_argument("--status", choices=("granted", "withdrawn", "revoked"), required=True)
	command.add_argument("--recorded-at", required=True, help="ISO date")
	command.add_argument("--reviewer", required=True)
	command.add_argument("--evidence-ref", required=True, help="Local evidence file or HTTP(S) source")
	command.add_argument("--evidence-sha256", required=True)

	command = commands.add_parser(
		"open-subject-request", help="Open a rights request using an opaque subject token",
	)
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--activity-id", required=True)
	command.add_argument("--subject-token", required=True, help="Opaque random token; never a direct identifier")
	command.add_argument(
		"--request-type",
		choices=("access", "rectification", "erasure", "restriction", "objection", "portability", "withdraw_consent"),
		required=True,
	)
	command.add_argument("--updated-at", required=True, help="ISO date")
	command.add_argument("--updated-by", required=True)
	command.add_argument("--evidence-ref", required=True, help="Local evidence file or HTTP(S) source")
	command.add_argument("--evidence-sha256", required=True)

	command = commands.add_parser(
		"update-subject-request", help="Advance a rights request and append an audit event",
	)
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--request-id", required=True)
	command.add_argument(
		"--status", choices=("identity_verified", "in_progress", "completed", "rejected"), required=True,
	)
	command.add_argument("--updated-at", required=True, help="ISO date")
	command.add_argument("--updated-by", required=True)
	command.add_argument("--evidence-ref", required=True, help="Local evidence file or HTTP(S) source")
	command.add_argument("--evidence-sha256", required=True)

	command = commands.add_parser(
		"show-subject-request", help="Show append-only status history for a rights request",
	)
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--request-id", required=True)

	command = commands.add_parser("register-document", help="Register and checksum a local source document")
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--source-id", required=True)
	command.add_argument("--path", type=Path, required=True)
	command.add_argument("--name")
	command.add_argument("--text-field", help="Required for JSON/JSONL/CSV structured inputs")
	command.add_argument("--name-field", help="Optional display-name field for structured inputs")
	command.add_argument(
		"--split-group-id",
		help="Optional opaque document/conversation/person group ID; do not use identifying personal data",
	)
	command.add_argument(
		"--subject-tokens-json",
		type=Path,
		help="Optional JSON array of opaque random subject tokens; never include direct identifiers",
	)

	command = commands.add_parser(
		"review-document", help="Record a legacy document-level review; this is not dataset authorization")
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--document-id", required=True)
	command.add_argument("--status", choices=APPROVAL_STATUSES, required=True)
	command.add_argument("--reviewer", required=True)
	command.add_argument("--reviewed-at", required=True, help="ISO date")
	command.add_argument("--evidence-ref", required=True, help="Local evidence file or source URL")
	command.add_argument("--evidence-sha256", required=True)
	command.add_argument("--details-json", type=Path, required=True)
	command.add_argument("--approval-expires-at", help="Optional ISO reassessment date")

	command = commands.add_parser(
		"review-dataset",
		help="Record a legacy management decision; it does not satisfy the three-authority workflow",
	)
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--source-id", required=True)
	command.add_argument("--document-ids-json", type=Path, required=True,
					 help="JSON array of exact document IDs covered by this decision")
	command.add_argument("--status", choices=APPROVAL_STATUSES, required=True)
	command.add_argument("--decision-maker", required=True, help="Name/identity to preserve in the audit record")
	command.add_argument("--decision-role", default="Founder and Project Owner")
	command.add_argument("--decided-at", required=True, help="ISO date")
	command.add_argument("--evidence-ref", required=True, help="Local evidence file or source URL")
	command.add_argument("--evidence-sha256", required=True)
	command.add_argument("--details-json", type=Path, required=True,
					 help="Rationale, allowed_uses, evidence_reviewed, and risk_assessment")
	command.add_argument("--approval-expires-at", help="Optional ISO reassessment date")

	command = commands.add_parser("show-dataset-decisions", help="Show append-only dataset decision history")
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--source-id", required=True)

	command = commands.add_parser(
		"record-authority-decision",
		help="Record one authority's use-specific dataset decision",
	)
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--source-id", required=True)
	command.add_argument("--document-ids-json", type=Path, required=True)
	command.add_argument("--purpose", choices=DATASET_APPROVAL_PURPOSES, required=True)
	command.add_argument("--authority-role", choices=AUTHORITY_ROLES, required=True)
	command.add_argument("--decision", choices=AUTHORITY_DECISIONS, required=True)
	command.add_argument(
		"--identity-token-file",
		type=Path,
		required=True,
		help="File containing a short-lived Cognito access token for the authenticated approver",
	)
	command.add_argument("--decided-at", required=True, help="ISO date")
	command.add_argument("--rationale", required=True)
	command.add_argument("--conditions-json", type=Path, help="Optional JSON array of use-specific conditions")
	command.add_argument("--evidence-references-json", type=Path,
					 help="Optional JSON array of evidence references; legal opinions are not mandatory")
	command.add_argument("--expires-at", help="Optional ISO reassessment date")

	command = commands.add_parser("show-authority-decisions", help="Show append-only authority decision history")
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--source-id", required=True)
	command.add_argument("--document-id")
	command.add_argument("--purpose", choices=DATASET_APPROVAL_PURPOSES)

	command = commands.add_parser("show-approval-status", help="Show current authority status for one use")
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--document-id", required=True)
	command.add_argument("--purpose", choices=DATASET_APPROVAL_PURPOSES, required=True)

	command = commands.add_parser("prepare", help="Build an approved, versioned corpus")
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--output", type=Path, required=True)
	command.add_argument("--dataset-name", required=True)
	command.add_argument("--dataset-version")
	command.add_argument("--seed", type=int, default=42)
	command.add_argument("--validation-fraction", type=float, default=0.1)
	command.add_argument("--test-fraction", type=float, default=0.1)
	command.add_argument("--vocab-size", type=int, default=21255)
	command.add_argument("--min-characters", type=int, default=80)
	command.add_argument("--near-duplicate-threshold", type=float, default=0.9)
	command.add_argument("--composition-json", type=Path,
					 help="Optional JSON object mapping categories to maximum source-document counts")
	command.add_argument(
		"--compare-dataset",
		type=Path,
		action="append",
		default=[],
		help="Previously verified prepared corpus to include in cross-corpus duplicate screening; repeatable",
	)
	command.add_argument("--pii-action", choices=("quarantine", "redact"), default="quarantine",
					 help="Quarantine direct-PII hits by default; redaction is opt-in")

	command = commands.add_parser("verify", help="Verify a prepared dataset before training")
	command.add_argument("--dataset-dir", type=Path, required=True)

	command = commands.add_parser(
		"prepare-specialized",
		help="Normalize and screen configured domain datasets into a training-blocked quarantine",
	)
	command.add_argument("--catalog", type=Path, required=True)
	command.add_argument("--workspace-root", type=Path, default=Path.cwd())

	command = commands.add_parser(
		"discover-specialized",
		help="List configured domain datasets and their approval-gated availability",
	)
	command.add_argument("--catalog", type=Path, required=True)
	command.add_argument("--workspace-root", type=Path, default=Path.cwd())

	command = commands.add_parser("show-document", help="Show a document's approval and processing state")
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--document-id", required=True)

	command = commands.add_parser(
		"show-document-dispositions",
		help="Show append-only preparation dispositions for source documents or runs",
	)
	command.add_argument("--registry", type=Path, required=True)
	command.add_argument("--tenant-id", required=True)
	command.add_argument("--document-id")
	command.add_argument("--run-id")

	args = parser.parse_args(argv)
	if args.command == "init":
		DatasetRegistry(args.registry, tenant_id=args.tenant_id)
		print(f"Initialized registry: {args.registry.resolve()}")
	elif args.command == "register-source":
		registry = DatasetRegistry(args.registry, tenant_id=args.tenant_id)
		metadata = _json_object(args.metadata_json)
		if metadata.pop("demonstration_only", False):
			parser.error("Demonstration metadata cannot be registered; create a real source record after review")
		allowed = {
			"dataset_name", "original_source", "publisher", "source_url", "author_rightsholder",
			"license_name", "license_version", "license_identifier", "license_url",
			"license_text_path", "license_text_sha256", "commercial_use_permission",
			"modification_permission", "redistribution_permission",
			"commercial_ml_training_permission",
			"ai_training_permission", "acquisition_method", "source_type",
			"public_domain_jurisdiction", "public_domain_verification",
			"modification_restrictions", "redistribution_restrictions", "attribution_requirements",
			"date_acquired", "category", "health_content_review_status", "tokenizer_category",
			"privacy_activity_id", "dataset_class", "synthetic_provenance",
			"synthetic_quality_assessment",
		}
		unknown = set(metadata) - allowed
		if unknown:
			parser.error(f"Unknown source metadata fields: {', '.join(sorted(unknown))}")
		source_id = registry.register_source(**metadata)
		print(source_id)
	elif args.command == "record-license-review":
		review_id = DatasetRegistry(args.registry, tenant_id=args.tenant_id).record_license_review(
			args.source_id, status=args.status, reviewer=args.reviewer,
			reviewed_at=args.reviewed_at, rationale=args.rationale,
			evidence_ref=args.evidence_ref, evidence_sha256=args.evidence_sha256,
		)
		print(review_id)
	elif args.command == "show-license-review-history":
		history = DatasetRegistry(args.registry, tenant_id=args.tenant_id).license_review_history(
			args.source_id)
		print(json.dumps(history, indent=2, default=str))
	elif args.command == "record-source-quality":
		evidence_references = (
			_json_array(args.evidence_references_json)
			if args.evidence_references_json else []
		)
		review_id = DatasetRegistry(
			args.registry, tenant_id=args.tenant_id
		).record_source_quality_assessment(
			args.source_id, dimensions=_json_object(args.dimensions_json),
			reviewer=args.reviewer, assessed_at=args.assessed_at,
			rationale=args.rationale, evidence_references=evidence_references,
		)
		print(review_id)
	elif args.command == "show-source-quality":
		history = DatasetRegistry(args.registry, tenant_id=args.tenant_id).source_quality_history(
			args.source_id)
		print(json.dumps(history, indent=2, default=str))
	elif args.command == "record-privacy-activity":
		revision = DatasetRegistry(args.registry, tenant_id=args.tenant_id).record_privacy_activity(
			args.activity_id, _json_object(args.record_json), reviewer=args.reviewer,
			reviewed_at=args.reviewed_at, evidence_ref=args.evidence_ref,
			evidence_sha256=args.evidence_sha256)
		print(f"Recorded privacy activity {args.activity_id} revision {revision}")
	elif args.command == "revoke-privacy-activity":
		revision = DatasetRegistry(args.registry, tenant_id=args.tenant_id).revoke_privacy_activity(
			args.activity_id, reviewer=args.reviewer, reviewed_at=args.reviewed_at,
			reason=args.reason, evidence_ref=args.evidence_ref,
			evidence_sha256=args.evidence_sha256)
		print(f"Revoked privacy activity {args.activity_id} at revision {revision}")
	elif args.command == "show-privacy-activity-history":
		history = DatasetRegistry(args.registry, tenant_id=args.tenant_id).privacy_activity_history(
			args.activity_id)
		print(json.dumps(history, indent=2, default=str))
	elif args.command == "show-privacy-activity":
		result = DatasetRegistry(args.registry, tenant_id=args.tenant_id).privacy_activity_snapshot(
			args.activity_id)
		print(json.dumps(result, indent=2, default=str))
	elif args.command == "record-consent":
		consent_id = DatasetRegistry(args.registry, tenant_id=args.tenant_id).record_data_subject_consent(
			args.activity_id, args.subject_token, purpose=args.purpose, status=args.status,
			recorded_at=args.recorded_at, reviewer=args.reviewer, evidence_ref=args.evidence_ref,
			evidence_sha256=args.evidence_sha256)
		print(consent_id)
	elif args.command == "open-subject-request":
		request_id = DatasetRegistry(args.registry, tenant_id=args.tenant_id).record_data_subject_request(
			args.activity_id, args.subject_token, args.request_type, status="received",
			updated_at=args.updated_at, updated_by=args.updated_by, evidence_ref=args.evidence_ref,
			evidence_sha256=args.evidence_sha256)
		print(request_id)
	elif args.command == "update-subject-request":
		DatasetRegistry(args.registry, tenant_id=args.tenant_id).update_data_subject_request(
			args.request_id, status=args.status, updated_at=args.updated_at,
			updated_by=args.updated_by, evidence_ref=args.evidence_ref,
			evidence_sha256=args.evidence_sha256)
		print(f"Updated subject request {args.request_id} to {args.status}")
	elif args.command == "show-subject-request":
		history = DatasetRegistry(args.registry, tenant_id=args.tenant_id).data_subject_request_history(
			args.request_id)
		print(json.dumps(history, indent=2, default=str))
	elif args.command == "register-document":
		document_id = DatasetRegistry(args.registry, tenant_id=args.tenant_id).register_document(
			args.source_id, args.path, args.name, args.text_field, args.name_field, args.split_group_id,
			subject_tokens=_json_array(args.subject_tokens_json) if args.subject_tokens_json else None)
		print(document_id)
	elif args.command == "review-document":
		DatasetRegistry(args.registry, tenant_id=args.tenant_id).review_document(
			args.document_id, status=args.status, reviewer=args.reviewer,
			reviewed_at=args.reviewed_at, evidence_ref=args.evidence_ref,
			evidence_sha256=args.evidence_sha256, details=_json_object(args.details_json),
			approval_expires_at=args.approval_expires_at)
		print(f"Recorded {args.status} review for {args.document_id}")
	elif args.command == "review-dataset":
		document_ids = json.loads(args.document_ids_json.read_text(encoding="utf-8"))
		if not isinstance(document_ids, list) or any(not isinstance(item, str) for item in document_ids):
			parser.error("document-ids-json must contain a JSON array of document ID strings")
		decision_id = DatasetRegistry(args.registry, tenant_id=args.tenant_id).review_dataset(
			args.source_id, document_ids, status=args.status, decision_maker=args.decision_maker,
			decision_role=args.decision_role, decided_at=args.decided_at,
			evidence_ref=args.evidence_ref, evidence_sha256=args.evidence_sha256,
			details=_json_object(args.details_json), approval_expires_at=args.approval_expires_at)
		print(f"Recorded {args.status} dataset decision {decision_id} for {len(document_ids)} documents")
	elif args.command == "show-dataset-decisions":
		history = DatasetRegistry(args.registry, tenant_id=args.tenant_id).dataset_decision_history(args.source_id)
		print(json.dumps(history, indent=2, default=str))
	elif args.command == "record-authority-decision":
		document_ids = json.loads(args.document_ids_json.read_text(encoding="utf-8"))
		if not isinstance(document_ids, list) or any(not isinstance(item, str) for item in document_ids):
			parser.error("document-ids-json must contain a JSON array of document ID strings")
		identity_token = args.identity_token_file.read_text(encoding="utf-8").strip()
		if not identity_token:
			raise ValueError("The Cognito access token file is empty")
		if os.environ.get("PAMHA_ENVIRONMENT") == "production" and revocation_checker is None:
			revocation_checker = load_shared_token_revocation_checker()
		authenticator = CognitoAuthenticator.from_environment(
			revocation_checker=revocation_checker)
		try:
			identity = authenticator.authenticate(identity_token)
		except PermissionError:
			logger.warning(
				"authority_identity_rejected tenant_id=%s authority_role=%s",
				args.tenant_id, args.authority_role,
			)
			raise
		if identity.tenant_id != args.tenant_id:
			logger.warning(
				"authority_tenant_mismatch tenant_id=%s authority_role=%s",
				args.tenant_id, args.authority_role,
			)
			raise PermissionError("Authenticated Cognito identity belongs to a different tenant")
		if args.authority_role not in identity.roles:
			logger.warning(
				"authority_role_mismatch tenant_id=%s authority_role=%s",
				args.tenant_id, args.authority_role,
			)
			raise PermissionError("Authenticated Cognito identity lacks the requested authority role")
		if not identity.mfa_verified:
			logger.warning(
				"authority_mfa_missing tenant_id=%s authority_role=%s",
				args.tenant_id, args.authority_role,
			)
			raise PermissionError("Recent MFA authentication is required for authority decisions")
		verified_identity = f"{authenticator.issuer}#{identity.subject}"
		identity_verifier = lambda subject, role: (
			subject == verified_identity
			and role == args.authority_role
			and identity.mfa_verified
		)
		conditions = json.loads(args.conditions_json.read_text(encoding="utf-8")) if args.conditions_json else []
		evidence_references = (
			json.loads(args.evidence_references_json.read_text(encoding="utf-8"))
			if args.evidence_references_json else []
		)
		decision_id = DatasetRegistry(
			args.registry,
			tenant_id=args.tenant_id,
			authority_identity_verifier=identity_verifier,
		).record_authority_decision(
			args.source_id, document_ids, purpose=args.purpose, authority_role=args.authority_role,
			decision=args.decision, identity=verified_identity, decided_at=args.decided_at,
			rationale=args.rationale, conditions=conditions,
			evidence_references=evidence_references, expires_at=args.expires_at)
		print(f"Recorded {args.decision} from authenticated {args.authority_role}: {decision_id}")
	elif args.command == "show-authority-decisions":
		history = DatasetRegistry(args.registry, tenant_id=args.tenant_id).authority_decision_history(
			args.source_id, document_id=args.document_id, purpose=args.purpose)
		print(json.dumps(history, indent=2, default=str))
	elif args.command == "show-approval-status":
		status = DatasetRegistry(args.registry, tenant_id=args.tenant_id).training_approval_status(
			args.document_id, purpose=args.purpose)
		print(json.dumps(status, indent=2, default=str))
	elif args.command == "prepare":
		composition = _json_object(args.composition_json) if args.composition_json else {}
		category_limits = composition.get("category_limits", composition)
		if not isinstance(category_limits, dict):
			parser.error("Composition JSON must be a category-to-limit object or contain category_limits")
		result = prepare_corpus(
			args.registry, args.output, tenant_id=args.tenant_id, dataset_name=args.dataset_name, seed=args.seed,
			validation_fraction=args.validation_fraction, test_fraction=args.test_fraction,
			vocab_size=args.vocab_size, min_characters=args.min_characters,
			near_duplicate_threshold=args.near_duplicate_threshold, dataset_version=args.dataset_version,
			category_limits=category_limits, pii_action=args.pii_action,
			comparison_dataset_dirs=args.compare_dataset)
		print(result)
	elif args.command == "verify":
		manifest = verify_prepared_dataset(args.dataset_dir)
		print(f"Verified {manifest['dataset_name']} {manifest['dataset_version']} ({manifest['dataset_identity']})")
	elif args.command == "prepare-specialized":
		report = prepare_specialized_datasets(args.catalog, args.workspace_root)
		print(json.dumps({
			"status": report["status"],
			"training_eligible": report["training_eligible"],
			"datasets": [
				{
					"dataset_id": item["dataset_id"],
					"files": len(item["files"]),
					"candidate_roles": item["candidate_roles"],
				}
				for item in report["datasets"]
			],
		}, indent=2))
	elif args.command == "discover-specialized":
		print(json.dumps(discover_specialized_datasets(args.catalog, args.workspace_root), indent=2))
	elif args.command == "show-document":
		result = DatasetRegistry(args.registry, tenant_id=args.tenant_id).get_document(args.document_id)
		if result is None:
			parser.error(f"Unknown document_id: {args.document_id}")
			return
		print(json.dumps(result, indent=2, default=str))
	elif args.command == "show-document-dispositions":
		history = DatasetRegistry(args.registry, tenant_id=args.tenant_id).document_disposition_history(
			args.document_id, run_id=args.run_id)
		print(json.dumps(history, indent=2, default=str))


if __name__ == "__main__":
	main()
