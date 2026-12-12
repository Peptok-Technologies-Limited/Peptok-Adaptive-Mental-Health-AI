from __future__ import annotations

import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import urlparse

from ..integration import TenantPrincipal, authorize_tenant

RESOURCE_READ_SCOPE = "recommendations:content:read"


class SupportResourceDirectory:
	"""Serve only explicitly configured, current, eligible practical-support resources."""

	_FIELDS: ClassVar[set[str]] = {
		"resource_id", "title", "description", "category", "language", "locale",
		"jurisdiction", "region", "cultural_contexts", "source", "verified_at",
		"verification_status", "verification_ref", "eligibility", "status",
		"resource_url", "resource_ref",
	}
	_REQUIRED: ClassVar[set[str]] = _FIELDS - {"resource_url", "resource_ref"}

	def __init__(
		self, records: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None = None,
		*, max_verification_age_days: int = 90,
	):
		if (not isinstance(max_verification_age_days, int)
				or isinstance(max_verification_age_days, bool)
				or not 1 <= max_verification_age_days <= 3650):
			raise ValueError("max_verification_age_days must be between 1 and 3650")
		if records is not None and not isinstance(records, (list, tuple)):
			raise TypeError("resources must be an array")
		self.max_verification_age = timedelta(days=max_verification_age_days)
		self.records = tuple(self._validate_record(record) for record in deepcopy(records or ()))
		ids = [record["resource_id"] for record in self.records]
		if len(ids) != len(set(ids)):
			raise ValueError("resource_id values must be unique")

	@classmethod
	def from_json(
		cls, path: str | Path, *, max_verification_age_days: int = 90,
	) -> SupportResourceDirectory:
		with Path(path).open(encoding="utf-8") as file:
			config = json.load(file)
		if not isinstance(config, dict) or set(config) != {
			"max_verification_age_days", "resources",
		}:
			raise ValueError("Support resource config must declare only resources and max_verification_age_days")
		age = config["max_verification_age_days"]
		records = config["resources"]
		if not isinstance(records, list):
			raise TypeError("resources must be an array")
		return cls(
			records,
			max_verification_age_days=(
				max_verification_age_days if age is None else age
			),
		)

	def search(
		self, principal: TenantPrincipal, tenant_id: str, *, language: str,
		jurisdiction: str, region: str, locale: str | None = None,
		category: str | None = None, cultural_context: str | None = None,
	) -> dict[str, Any]:
		authorize_tenant(principal, tenant_id, RESOURCE_READ_SCOPE)
		for value, field in (
			(language, "language"), (jurisdiction, "jurisdiction"), (region, "region"),
		):
			self._non_empty(value, field)
		if locale is not None:
			self._non_empty(locale, "locale")
		if category is not None:
			self._non_empty(category, "category")
		if cultural_context is not None:
			self._non_empty(cultural_context, "cultural_context")

		if not self.records:
			return {"status": "no_match", "reason": "no_eligible_matches", "items": []}

		now = datetime.now(timezone.utc)
		items = []
		for record in self.records:
			verified_at = datetime.fromisoformat(record["verified_at"].replace("Z", "+00:00"))
			if (
				record["status"] != "active"
				or record["verification_status"] != "verified"
				or record["eligibility"]["status"] != "eligible"
				or verified_at > now
				or now - verified_at > self.max_verification_age
				or record["language"].casefold() != language.casefold()
				or (locale is not None and record["locale"].casefold() != locale.casefold())
				or record["jurisdiction"].casefold() != jurisdiction.casefold()
				or record["region"].casefold() != region.casefold()
				or (category is not None and record["category"].casefold() != category.casefold())
				or (cultural_context is not None and cultural_context.casefold() not in {
					context.casefold() for context in record["cultural_contexts"]
				})
			):
				continue
			items.append(deepcopy(record))
		if not items:
			return {"status": "no_match", "reason": "no_eligible_matches", "items": []}
		return {"status": "available", "items": items}

	@classmethod
	def _validate_record(cls, data: Any) -> dict[str, Any]:
		if not isinstance(data, dict):
			raise TypeError("Each support resource must be an object")
		missing = cls._REQUIRED.difference(data)
		unknown = set(data).difference(cls._FIELDS)
		if missing or unknown:
			details = []
			if missing:
				details.append(f"missing fields: {', '.join(sorted(missing))}")
			if unknown:
				details.append(f"unsupported fields: {', '.join(sorted(unknown))}")
			raise ValueError(f"Support resource has {'; '.join(details)}")
		record = dict(data)
		for field in (
			"resource_id", "title", "description", "category", "language", "locale",
			"jurisdiction", "region", "verification_status", "verification_ref", "status",
		):
			record[field] = cls._non_empty(record[field], field)
		contexts = record["cultural_contexts"]
		if (not isinstance(contexts, list)
				or any(not isinstance(item, str) or not item.strip() for item in contexts)
				or len(contexts) != len(set(contexts))):
			raise ValueError("cultural_contexts must be an array of unique non-empty strings")
		if not isinstance(record["source"], dict) or set(record["source"]) != {"name", "reference"}:
			raise ValueError("source must declare name and reference")
		record["source"]["name"] = cls._non_empty(record["source"]["name"], "source.name")
		record["source"]["reference"] = cls._non_empty(
			record["source"]["reference"], "source.reference",
		)
		if not isinstance(record["eligibility"], dict) or set(record["eligibility"]) != {
			"status", "criteria",
		}:
			raise ValueError("eligibility must declare status and criteria")
		if record["eligibility"]["status"] not in {"eligible", "ineligible", "unknown"}:
			raise ValueError("Unsupported eligibility status")
		if (not isinstance(record["eligibility"]["criteria"], list)
				or any(not isinstance(item, str) or not item.strip()
					for item in record["eligibility"]["criteria"])):
			raise ValueError("eligibility.criteria must be an array of non-empty strings")
		if record["status"] not in {"active", "inactive"}:
			raise ValueError("status must be active or inactive")
		if record["verification_status"] not in {"verified", "unverified", "revoked"}:
			raise ValueError("Unsupported verification_status")
		if not isinstance(record["verified_at"], str):
			raise TypeError("verified_at must be a timezone-aware timestamp")
		try:
			verified_at = datetime.fromisoformat(record["verified_at"].replace("Z", "+00:00"))
		except ValueError as error:
			raise ValueError("verified_at must be a timezone-aware timestamp") from error
		if verified_at.tzinfo is None or verified_at.utcoffset() is None:
			raise ValueError("verified_at must be a timezone-aware timestamp")
		for field in ("resource_url", "resource_ref"):
			if field in record:
				cls._non_empty(record[field], field)
		if not record.get("resource_url") and not record.get("resource_ref"):
			raise ValueError("resource_url or resource_ref is required")
		if record.get("resource_url"):
			parsed = urlparse(record["resource_url"])
			if parsed.scheme != "https" or not parsed.netloc:
				raise ValueError("resource_url must be an absolute HTTPS URL")
		return record

	@staticmethod
	def _non_empty(value: Any, field: str) -> str:
		if not isinstance(value, str) or not value.strip() or len(value) > 512:
			raise ValueError(f"{field} must be a non-empty string of at most 512 characters")
		return value.strip()


__all__ = ["RESOURCE_READ_SCOPE", "SupportResourceDirectory"]
