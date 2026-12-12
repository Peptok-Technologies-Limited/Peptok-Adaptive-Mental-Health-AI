from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from psycopg.types.json import Jsonb

from .commercial import (
	EMPLOYER_INSIGHTS_ENTITLEMENT,
	EMPLOYER_INSIGHTS_OPERATION_WEIGHTS,
	INITIAL_INPUT_PIC_PER_1000_TOKENS,
	INITIAL_OPERATION_WEIGHTS,
	INITIAL_OUTPUT_PIC_PER_1000_TOKENS,
	CommercialError,
	Plan,
	generate_api_key,
	initial_pricing_catalogue,
	invoice_total,
	new_event_id,
	pseudonymous_subject_digest,
	verify_api_key,
)
from .data.postgres import PostgresDatabase


@dataclass(frozen=True)
class CreditReservation:
	event_id: uuid.UUID
	status: str
	reserved_credits: int


@dataclass(frozen=True)
class InvoiceLine:
	item_type: str
	description: str
	quantity: Decimal
	unit_amount_minor: int
	amount_minor: int
	metadata: Mapping[str, Any]


class PostgresCommercialStore:
	"""Tenant-scoped durable commercial operations using the existing PAMHA database."""

	def __init__(self, database: PostgresDatabase):
		if not isinstance(database, PostgresDatabase):
			raise TypeError("database must be a PostgresDatabase")
		self.database = database

	def register_organisation(self, tenant_id: str, name: str) -> None:
		with self.database.connection_for_tenant(tenant_id) as connection:
			connection.execute(
				"""
				INSERT INTO pamha.commercial_organisations (tenant_id, organisation_name)
				VALUES (%s, %s)
				ON CONFLICT (tenant_id) DO NOTHING
				""",
				(tenant_id, name),
			)
			row = connection.execute(
				"SELECT organisation_name FROM pamha.commercial_organisations WHERE tenant_id = %s",
				(tenant_id,),
			).fetchone()
			if row is None:
				raise RuntimeError("Organisation registration could not be verified")
			if row["organisation_name"] != name:
				raise CommercialError("An organisation is already registered for this tenant")

	def create_pricing_draft(
		self,
		tenant_id: str,
		actor: str,
		catalogue: Mapping[str, Any],
	) -> int:
		encoded = json.dumps(dict(catalogue), allow_nan=False)
		with self.database.connection_for_tenant(tenant_id) as connection:
			with connection.transaction():
				connection.execute(
					"SELECT pg_advisory_xact_lock(hashtext(%s))",
					(f"commercial-pricing:{tenant_id}",),
				)
				row = connection.execute(
					"""
					INSERT INTO pamha.commercial_pricing_versions
						(tenant_id, version, catalogue, status, created_by)
					VALUES (
						%s,
						COALESCE((
							SELECT MAX(version) + 1
							FROM pamha.commercial_pricing_versions
							WHERE tenant_id = %s
						), 1),
						%s, 'draft', %s
					)
					RETURNING version
					""",
					(tenant_id, tenant_id, Jsonb(json.loads(encoded)), actor),
				).fetchone()
				version = row["version"]
				self._audit(
					connection, tenant_id, actor, "pricing_draft_created",
					"pricing_version", str(version), {},
				)
				return version

	def approve_pricing(self, tenant_id: str, actor: str, version: int) -> None:
		with self.database.connection_for_tenant(tenant_id) as connection:
			with connection.transaction():
				result = connection.execute(
					"""
					UPDATE pamha.commercial_pricing_versions
					SET status = 'approved', approved_by = %s, approved_at = clock_timestamp()
					WHERE tenant_id = %s AND version = %s AND status IN ('draft', 'pending_approval')
						AND created_by <> %s
					""",
					(actor, tenant_id, version, actor),
				)
				if result.rowcount != 1:
					raise CommercialError(
						"Pricing approval requires a draft created by another administrator",
					)
				self._audit(
					connection, tenant_id, actor, "pricing_approved",
					"pricing_version", str(version), {},
				)

	def publish_pricing(self, tenant_id: str, actor: str, version: int) -> None:
		with self.database.connection_for_tenant(tenant_id) as connection:
			with connection.transaction():
				connection.execute(
					"""
					UPDATE pamha.commercial_pricing_versions
					SET status = 'retired'
					WHERE tenant_id = %s AND status = 'published'
					""",
					(tenant_id,),
				)
				result = connection.execute(
					"""
					UPDATE pamha.commercial_pricing_versions
					SET status = 'published', published_by = %s, published_at = clock_timestamp()
					WHERE tenant_id = %s AND version = %s AND status = 'approved'
						AND approved_by <> %s
					""",
					(actor, tenant_id, version, actor),
				)
				if result.rowcount != 1:
					raise CommercialError(
						"Only separately approved pricing may be published",
					)
				self._audit(
					connection, tenant_id, actor, "pricing_published",
					"pricing_version", str(version), {},
				)

	def published_pricing(self, tenant_id: str) -> dict[str, Any] | None:
		with self.database.connection_for_tenant(tenant_id) as connection:
			row = connection.execute(
				"""
				SELECT version, catalogue, published_at
				FROM pamha.commercial_pricing_versions
				WHERE tenant_id = %s AND status = 'published'
				""",
				(tenant_id,),
			).fetchone()
		return None if row is None else dict(row)

	def create_api_key(
		self,
		tenant_id: str,
		actor: str,
		label: str,
		*,
		rotates_key_id: uuid.UUID | None = None,
		scopes: Sequence[str] = (),
	) -> tuple[uuid.UUID, str]:
		if not isinstance(scopes, (tuple, list)) or any(
			not isinstance(scope, str) or not scope.strip() for scope in scopes
		):
			raise ValueError("scopes must contain non-empty strings")
		key, prefix, key_hash = generate_api_key()
		key_id = uuid.uuid4()
		with self.database.connection_for_tenant(tenant_id) as connection:
			with connection.transaction():
				if rotates_key_id is not None:
					result = connection.execute(
						"""
						UPDATE pamha.commercial_api_keys
						SET revoked_at = clock_timestamp()
						WHERE tenant_id = %s AND key_id = %s AND revoked_at IS NULL
						""",
						(tenant_id, rotates_key_id),
					)
					if result.rowcount != 1:
						raise CommercialError("The API key to rotate is not active")
				connection.execute(
					"""
					INSERT INTO pamha.commercial_api_keys
						(tenant_id, key_id, key_prefix, key_hash, label, scopes, created_by, rotated_from)
					VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
					""",
					(
						tenant_id, key_id, prefix, key_hash, label, Jsonb(list(scopes)),
						actor, rotates_key_id,
					),
				)
				self._audit(
					connection, tenant_id, actor, "api_key_created",
					"api_key", str(key_id), {"label": label, "rotated": rotates_key_id is not None},
				)
		return key_id, key

	def authenticate_api_key(self, tenant_id: str, key: str) -> dict[str, Any] | None:
		if not isinstance(key, str) or not key.startswith("pamha_"):
			return None
		prefix = key[:14]
		with self.database.connection_for_tenant(tenant_id) as connection:
			row = connection.execute(
				"""
				SELECT key_id, key_hash, scopes, expires_at
				FROM pamha.commercial_api_keys
				WHERE tenant_id = %s AND key_prefix = %s AND revoked_at IS NULL
					AND (expires_at IS NULL OR expires_at > clock_timestamp())
				""",
				(tenant_id, prefix),
			).fetchone()
		if row is None or not verify_api_key(key, bytes(row["key_hash"])):
			return None
		return {"key_id": row["key_id"], "scopes": tuple(row["scopes"])}

	def revoke_api_key(self, tenant_id: str, actor: str, key_id: uuid.UUID) -> None:
		with self.database.connection_for_tenant(tenant_id) as connection:
			with connection.transaction():
				result = connection.execute(
					"""
					UPDATE pamha.commercial_api_keys
					SET revoked_at = clock_timestamp()
					WHERE tenant_id = %s AND key_id = %s AND revoked_at IS NULL
					""",
					(tenant_id, key_id),
				)
				if result.rowcount != 1:
					raise CommercialError("API key not found or already revoked")
				self._audit(
					connection, tenant_id, actor, "api_key_revoked",
					"api_key", str(key_id), {},
				)

	def api_key_history(self, tenant_id: str) -> list[dict[str, Any]]:
		with self.database.connection_for_tenant(tenant_id) as connection:
			rows = connection.execute(
				"""
				SELECT key_id, key_prefix, label, created_at, expires_at, revoked_at, rotated_from
				FROM pamha.commercial_api_keys
				WHERE tenant_id = %s
				ORDER BY created_at DESC
				""",
				(tenant_id,),
			).fetchall()
		return [dict(row) for row in rows]

	def create_pending_subscription(
		self,
		tenant_id: str,
		idempotency_key: str,
		plan_id: str,
		billing_interval: str,
		monthly_credit_allowance: int,
		endpoint_entitlements: Sequence[str],
		*,
		overage_enabled: bool = False,
		allow_credit_rollover: bool = False,
	) -> uuid.UUID:
		if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 200:
			raise ValueError("idempotency_key must contain 1 to 200 characters")
		if billing_interval not in {"monthly", "annual"}:
			raise ValueError("billing_interval must be monthly or annual")
		if not isinstance(endpoint_entitlements, (list, tuple)) or any(
			not isinstance(item, str) or not item for item in endpoint_entitlements
		):
			raise ValueError("endpoint_entitlements must contain non-empty strings")
		subscription_id = uuid.uuid4()
		with self.database.connection_for_tenant(tenant_id) as connection:
			with connection.transaction():
				existing = connection.execute(
					"""
					SELECT subscription_id, plan_id, billing_interval, monthly_credit_allowance,
						endpoint_entitlements, overage_enabled, allow_credit_rollover
					FROM pamha.commercial_subscriptions
					WHERE tenant_id = %s AND request_idempotency_key = %s
					""",
					(tenant_id, idempotency_key),
				).fetchone()
				if existing is not None:
					if (
						existing["plan_id"] != plan_id
						or existing["billing_interval"] != billing_interval
						or existing["monthly_credit_allowance"] != monthly_credit_allowance
						or tuple(existing["endpoint_entitlements"]) != tuple(endpoint_entitlements)
						or existing["overage_enabled"] != overage_enabled
						or existing["allow_credit_rollover"] != allow_credit_rollover
					):
						raise CommercialError("Idempotency key was reused for a different subscription")
					return existing["subscription_id"]
				version_row = connection.execute(
					"""
					SELECT version, catalogue FROM pamha.commercial_pricing_versions
					WHERE tenant_id = %s AND status = 'published'
					FOR SHARE
					""",
					(tenant_id,),
				).fetchone()
				if version_row is None:
					raise CommercialError("There is no approved and published pricing catalogue")
				plans = version_row["catalogue"].get("plans", [])
				plan = next(
					(item for item in plans if item.get("plan_id") == plan_id),
					None,
				)
				if plan is None:
					raise CommercialError("The requested plan is not published")
				if plan.get("monthly_credits") != monthly_credit_allowance:
					raise CommercialError("Subscription allowance must match the published plan")
				if plan_id == "developer" and overage_enabled:
					raise CommercialError("The Developer plan does not permit production overage")
				if allow_credit_rollover and (
					plan_id != "enterprise" or plan.get("monthly_allowance_rollover") is not True
				):
					raise CommercialError(
						"Credit rollover requires explicit enterprise-agreement configuration",
					)
				published_entitlements = plan.get("endpoint_entitlements")
				if not isinstance(published_entitlements, list):
					raise CommercialError("Published plan endpoint entitlements are invalid")
				if (
					EMPLOYER_INSIGHTS_ENTITLEMENT in endpoint_entitlements
					and plan_id != "enterprise"
				):
					raise CommercialError(
						"Employer Insights entitlement is available only to Enterprise subscriptions",
					)
				unlisted_entitlements = (
					set(endpoint_entitlements) - set(published_entitlements)
				)
				if unlisted_entitlements - {EMPLOYER_INSIGHTS_ENTITLEMENT}:
					raise CommercialError("Requested endpoint entitlements are not included in the plan")
				connection.execute(
					"""
					INSERT INTO pamha.commercial_subscriptions (
						tenant_id, subscription_id, request_idempotency_key, plan_id, pricing_version,
						billing_interval, status, period_start, period_end,
						monthly_credit_allowance, endpoint_entitlements,
						allow_credit_rollover, overage_enabled
					)
					VALUES (
						%s, %s, %s, %s, %s, %s, 'pending_payment',
						clock_timestamp(), clock_timestamp() + %s::interval,
						%s, %s, %s, %s
					)
					""",
					(
						tenant_id, subscription_id, idempotency_key, plan_id, version_row["version"],
						billing_interval, "1 year" if billing_interval == "annual" else "1 month",
						monthly_credit_allowance, Jsonb(list(endpoint_entitlements)),
						allow_credit_rollover, overage_enabled,
					),
				)
				return subscription_id

	def activate_subscription(
		self,
		tenant_id: str,
		subscription_id: uuid.UUID,
		actor: str,
		*,
		verified_payment: bool = False,
		authorised_manual_approval: bool = False,
	) -> None:
		if not (verified_payment or authorised_manual_approval):
			raise CommercialError("Subscription activation must be payment-verified or manually approved")
		with self.database.connection_for_tenant(tenant_id) as connection:
			with connection.transaction():
				connection.execute(
					"""
					UPDATE pamha.commercial_subscriptions
					SET status = 'cancelled', updated_at = clock_timestamp()
					WHERE tenant_id = %s AND status = 'active'
						AND subscription_id <> %s
					""",
					(tenant_id, subscription_id),
				)
				result = connection.execute(
					"""
					UPDATE pamha.commercial_subscriptions
					SET status = 'active', approved_by = %s, updated_at = clock_timestamp()
					WHERE tenant_id = %s AND subscription_id = %s
						AND status = 'pending_payment'
					""",
					(actor, tenant_id, subscription_id),
				)
				if result.rowcount != 1:
					raise CommercialError("Subscription is missing or not awaiting activation")
				self._audit(
					connection, tenant_id, actor, "subscription_activated",
					"subscription", str(subscription_id),
					{"activation": "verified_payment" if verified_payment else "manual_approval"},
				)

	def start_authorised_trial(
		self,
		tenant_id: str,
		subscription_id: uuid.UUID,
		actor: str,
		trial_days: int,
	) -> None:
		if isinstance(trial_days, bool) or not isinstance(trial_days, int) or not 1 <= trial_days <= 90:
			raise ValueError("trial_days must be between 1 and 90")
		with self.database.connection_for_tenant(tenant_id) as connection:
			with connection.transaction():
				result = connection.execute(
					"""
					UPDATE pamha.commercial_subscriptions
					SET status = 'trialing', approved_by = %s,
						period_start = clock_timestamp(),
						period_end = clock_timestamp() + (%s * INTERVAL '1 day'),
						updated_at = clock_timestamp()
					WHERE tenant_id = %s AND subscription_id = %s
						AND status = 'pending_payment'
						AND NOT EXISTS (
							SELECT 1 FROM pamha.commercial_subscriptions AS current
							WHERE current.tenant_id = %s
								AND current.status IN ('active', 'trialing')
						)
					""",
					(actor, trial_days, tenant_id, subscription_id, tenant_id),
				)
				if result.rowcount != 1:
					raise CommercialError("Only a pending subscription can enter an authorised trial")
				self._audit(
					connection, tenant_id, actor, "authorised_trial_started",
					"subscription", str(subscription_id), {"trial_days": trial_days},
				)

	def subscription_history(self, tenant_id: str) -> list[dict[str, Any]]:
		with self.database.connection_for_tenant(tenant_id) as connection:
			rows = connection.execute(
				"""
				SELECT subscription_id, plan_id, pricing_version, billing_interval, status,
					period_start, period_end, monthly_credit_allowance,
					endpoint_entitlements, overage_enabled, approved_by, created_at, updated_at
				FROM pamha.commercial_subscriptions
				WHERE tenant_id = %s
				ORDER BY created_at DESC
				""",
				(tenant_id,),
			).fetchall()
		return [dict(row) for row in rows]

	def change_subscription_status(
		self,
		tenant_id: str,
		subscription_id: uuid.UUID,
		target_status: str,
		actor: str,
	) -> None:
		if target_status not in {"suspended", "cancelled", "expired"}:
			raise ValueError("Only suspension, cancellation, or expiry is allowed here")
		with self.database.connection_for_tenant(tenant_id) as connection:
			with connection.transaction():
				result = connection.execute(
					"""
					UPDATE pamha.commercial_subscriptions
					SET status = %s, updated_at = clock_timestamp()
					WHERE tenant_id = %s AND subscription_id = %s
						AND status IN ('pending_payment', 'trialing', 'active', 'past_due')
					""",
					(target_status, tenant_id, subscription_id),
				)
				if result.rowcount != 1:
					raise CommercialError("Subscription not found or cannot transition to this state")
				self._audit(
					connection, tenant_id, actor, f"subscription_{target_status}",
					"subscription", str(subscription_id), {},
				)

	def approve_custom_mau_agreement(
		self,
		tenant_id: str,
		subscription_id: uuid.UUID,
		agreement_ref: str,
		actor: str,
	) -> None:
		if not isinstance(agreement_ref, str) or not agreement_ref.strip():
			raise ValueError("agreement_ref must be a non-empty reference")
		with self.database.connection_for_tenant(tenant_id) as connection:
			with connection.transaction():
				result = connection.execute(
					"""
					UPDATE pamha.commercial_subscriptions
					SET custom_mau_agreement_approved = TRUE,
						custom_mau_agreement_ref = %s,
						updated_at = clock_timestamp()
					WHERE tenant_id = %s AND subscription_id = %s
						AND status IN ('active', 'trialing', 'past_due')
					""",
					(agreement_ref, tenant_id, subscription_id),
				)
				if result.rowcount != 1:
					raise CommercialError("An active subscription is required for a custom MAU agreement")
				self._audit(
					connection, tenant_id, actor, "custom_mau_agreement_approved",
					"subscription", str(subscription_id), {"agreement_ref": agreement_ref},
				)

	def reserve_credits(
		self,
		tenant_id: str,
		idempotency_key: str,
		operation: str,
		credits: int,
		endpoint: str,
		*,
		subject_digest: bytes | None = None,
	) -> CreditReservation:
		if isinstance(credits, bool) or not isinstance(credits, int) or credits < 0:
			raise ValueError("credits must be a non-negative integer")
		if subject_digest is not None and (
			not isinstance(subject_digest, bytes) or len(subject_digest) != 32
		):
			raise ValueError("subject_digest must be a SHA-256 digest")
		event_id = new_event_id()
		with self.database.connection_for_tenant(tenant_id) as connection:
			with connection.transaction():
				subscription = connection.execute(
					"""
					SELECT subscription_id, monthly_credit_allowance, endpoint_entitlements,
						overage_enabled, custom_mau_agreement_approved,
						allow_credit_rollover, plan_id, period_start, period_end
					FROM pamha.commercial_subscriptions
					WHERE tenant_id = %s AND status IN ('active', 'trialing')
						AND clock_timestamp() >= period_start AND clock_timestamp() < period_end
					ORDER BY created_at DESC LIMIT 1 FOR UPDATE
					""",
					(tenant_id,),
				).fetchone()
				if subscription is None:
					raise CommercialError("An active subscription is required")
				if endpoint not in subscription["endpoint_entitlements"]:
					raise CommercialError("Subscription does not include this API endpoint")
				existing = connection.execute(
					"""
					SELECT event_id, status, credits_reserved, operation, subject_digest
					FROM pamha.commercial_usage_events
					WHERE tenant_id = %s AND idempotency_key = %s
					""",
					(tenant_id, idempotency_key),
				).fetchone()
				if existing is not None:
					if (
						existing["operation"] != operation
						or existing["credits_reserved"] != credits
						or existing["subject_digest"] != subject_digest
					):
						raise CommercialError("Idempotency key was reused with different request data")
					return CreditReservation(
						existing["event_id"], existing["status"], existing["credits_reserved"],
					)
				connection.execute(
					"""
					UPDATE pamha.commercial_usage_events
					SET status = 'released', completed_at = clock_timestamp()
					WHERE tenant_id = %s AND subscription_id = %s AND status = 'reserved'
						AND reservation_expires_at <= clock_timestamp()
					""",
					(tenant_id, subscription["subscription_id"]),
				)
				if subject_digest is not None:
					subject_known = connection.execute(
						"""
						SELECT EXISTS (
							SELECT 1 FROM pamha.commercial_active_subjects
							WHERE tenant_id = %s
								AND billing_month = date_trunc('month', clock_timestamp())::date
								AND subject_digest = %s
							UNION ALL
							SELECT 1 FROM pamha.commercial_usage_events
							WHERE tenant_id = %s
								AND monthly_period = date_trunc('month', clock_timestamp())::date
								AND status = 'reserved' AND subject_digest = %s
						) AS known
						""",
						(tenant_id, subject_digest, tenant_id, subject_digest),
					).fetchone()["known"]
					if not subject_known:
						known_count = connection.execute(
							"""
							SELECT COUNT(*) AS count FROM (
								SELECT subject_digest
								FROM pamha.commercial_active_subjects
								WHERE tenant_id = %s
									AND billing_month = date_trunc('month', clock_timestamp())::date
								UNION
								SELECT subject_digest
								FROM pamha.commercial_usage_events
								WHERE tenant_id = %s
									AND monthly_period = date_trunc('month', clock_timestamp())::date
									AND status = 'reserved' AND subject_digest IS NOT NULL
							) AS identified_subjects
							""",
							(tenant_id, tenant_id),
						).fetchone()["count"]
						if known_count >= 50_000 and not subscription["custom_mau_agreement_approved"]:
							raise CommercialError(
								"An approved custom agreement is required above 50,000 MAUs",
							)
				period_month = connection.execute(
					"SELECT date_trunc('month', clock_timestamp())::date AS month",
				).fetchone()["month"]
				usage = connection.execute(
					"""
					SELECT COALESCE(SUM(
						CASE WHEN status = 'consumed' THEN credits_consumed
							WHEN status = 'reserved' THEN credits_reserved ELSE 0 END
					), 0) AS credits
					FROM pamha.commercial_usage_events
					WHERE tenant_id = %s AND subscription_id = %s AND monthly_period = %s
					""",
					(tenant_id, subscription["subscription_id"], period_month),
				).fetchone()["credits"]
				rollover = 0
				if subscription["allow_credit_rollover"]:
					rollover = connection.execute(
						"""
						SELECT GREATEST(
							0,
							(
								(
									(EXTRACT(YEAR FROM date_trunc('month', clock_timestamp()))
										- EXTRACT(YEAR FROM date_trunc('month', %s)))
									* 12
									+ EXTRACT(MONTH FROM date_trunc('month', clock_timestamp()))
									- EXTRACT(MONTH FROM date_trunc('month', %s))
								) * %s
							) - COALESCE((
								SELECT SUM(credits_consumed)
								FROM pamha.commercial_usage_events
								WHERE tenant_id = %s AND subscription_id = %s
									AND monthly_period >= date_trunc('month', %s)::date
									AND monthly_period < date_trunc('month', clock_timestamp())::date
									AND status = 'consumed'
							), 0)
						) AS rollover
						""",
						(
							subscription["period_start"],
							subscription["period_start"],
							subscription["monthly_credit_allowance"],
							tenant_id,
							subscription["subscription_id"],
							subscription["period_start"],
						),
					).fetchone()["rollover"]
				available = subscription["monthly_credit_allowance"] + rollover - usage
				if credits > max(0, available) and (
					not subscription["overage_enabled"] or subscription["plan_id"] == "developer"
				):
					raise CommercialError("Monthly intelligence credit allowance is exhausted")
				connection.execute(
					"""
					INSERT INTO pamha.commercial_usage_events (
						tenant_id, event_id, idempotency_key, subscription_id, operation,
						credits_reserved, monthly_period, subject_digest, status
					)
					VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'reserved')
					""",
					(
						tenant_id, event_id, idempotency_key, subscription["subscription_id"],
						operation, credits, period_month, subject_digest,
					),
				)
		return CreditReservation(event_id, "reserved", credits)

	def complete_usage(
		self,
		tenant_id: str,
		event_id: uuid.UUID,
		credits_consumed: int,
		input_tokens: int,
		output_tokens: int,
		*,
		longitudinal_subject: tuple[str, bytes] | None = None,
	) -> None:
		for name, value in (
			("credits_consumed", credits_consumed),
			("input_tokens", input_tokens),
			("output_tokens", output_tokens),
		):
			if isinstance(value, bool) or not isinstance(value, int) or value < 0:
				raise ValueError(f"{name} must be a non-negative integer")
		subject_digest = None
		if longitudinal_subject is not None:
			if not isinstance(longitudinal_subject, tuple) or len(longitudinal_subject) != 2:
				raise ValueError("longitudinal_subject must be a (subject_ref, tenant_secret) pair")
			subject_ref, tenant_secret = longitudinal_subject
			subject_digest = pseudonymous_subject_digest(tenant_secret, subject_ref)
		with self.database.connection_for_tenant(tenant_id) as connection:
			with connection.transaction():
				row = connection.execute(
					"""
					SELECT credits_reserved, credits_consumed, input_tokens, output_tokens,
						subject_digest,
						status, reservation_expires_at > clock_timestamp() AS reservation_valid
					FROM pamha.commercial_usage_events
					WHERE tenant_id = %s AND event_id = %s FOR UPDATE
					""",
					(tenant_id, event_id),
				).fetchone()
				if row is None:
					raise CommercialError("Credit reservation was not found")
				if row["status"] == "consumed":
					if (row["credits_consumed"], row["input_tokens"], row["output_tokens"]) != (
						credits_consumed, input_tokens, output_tokens,
					):
						raise CommercialError("Usage event completion conflicts with prior consumption")
					return
				if row["status"] != "reserved":
					raise CommercialError("Released credit reservations cannot be consumed")
				if not row["reservation_valid"]:
					raise CommercialError("Credit reservation has expired")
				if credits_consumed > row["credits_reserved"]:
					raise CommercialError("Actual usage exceeds its atomic credit reservation")
				connection.execute(
					"""
					UPDATE pamha.commercial_usage_events
					SET credits_consumed = %s, input_tokens = %s, output_tokens = %s,
						status = 'consumed', completed_at = clock_timestamp()
					WHERE tenant_id = %s AND event_id = %s
					""",
					(credits_consumed, input_tokens, output_tokens, tenant_id, event_id),
				)
				if subject_digest is not None:
					if row["subject_digest"] != subject_digest:
						raise CommercialError("Longitudinal subject differs from the reserved request")
					connection.execute(
						"""
						INSERT INTO pamha.commercial_active_subjects
							(tenant_id, billing_month, subject_digest, first_operation)
						VALUES (
							%s, date_trunc('month', clock_timestamp())::date, %s,
							'longitudinal_wellbeing_analysis'
						)
						ON CONFLICT (tenant_id, billing_month, subject_digest) DO NOTHING
						""",
						(tenant_id, subject_digest),
					)

	def release_credits(self, tenant_id: str, event_id: uuid.UUID) -> None:
		with self.database.connection_for_tenant(tenant_id) as connection:
			with connection.transaction():
				connection.execute(
					"""
					UPDATE pamha.commercial_usage_events
					SET status = 'released', completed_at = clock_timestamp()
					WHERE tenant_id = %s AND event_id = %s AND status = 'reserved'
					""",
					(tenant_id, event_id),
				)

	def metering_settings(self, tenant_id: str) -> dict[str, Any]:
		with self.database.connection_for_tenant(tenant_id) as connection:
			row = connection.execute(
				"""
				SELECT subscription.plan_id, subscription.status,
					subscription.monthly_credit_allowance,
					subscription.endpoint_entitlements, pricing.catalogue
				FROM pamha.commercial_subscriptions AS subscription
				JOIN pamha.commercial_pricing_versions AS pricing
					ON pricing.tenant_id = subscription.tenant_id
					AND pricing.version = subscription.pricing_version
				WHERE subscription.tenant_id = %s
					AND subscription.status IN ('active', 'trialing')
					AND clock_timestamp() >= subscription.period_start
					AND clock_timestamp() < subscription.period_end
				ORDER BY subscription.created_at DESC LIMIT 1
				""",
				(tenant_id,),
			).fetchone()
		if row is None:
			raise CommercialError("An active subscription is required")
		catalogue = row["catalogue"]
		plan_data = next(
			(item for item in catalogue.get("plans", [])
				if item.get("plan_id") == row["plan_id"]),
			None,
		)
		if plan_data is None:
			raise RuntimeError("The subscription references a missing pricing plan")
		plan = Plan(
			plan_id=row["plan_id"],
			monthly_price=_optional_decimal(plan_data.get("monthly_price_usd")),
			annual_price=_optional_decimal(plan_data.get("annual_price_usd")),
			monthly_credits=row["monthly_credit_allowance"],
			overage_per_1000=_optional_decimal(plan_data.get("overage_per_1000_usd")),
			production=bool(plan_data.get("production_access")),
			starting_monthly_price=_optional_decimal(plan_data.get("starting_monthly_price_usd")),
		)
		catalogue_weights = catalogue.get("operation_credit_weights", {})
		if not isinstance(catalogue_weights, dict) or any(
			not isinstance(name, str) or isinstance(value, bool)
			or not isinstance(value, int) or value < 0
			for name, value in catalogue_weights.items()
		):
			raise RuntimeError("Published operation credit weights are invalid")
		weights = {
			**INITIAL_OPERATION_WEIGHTS,
			**catalogue_weights,
			**EMPLOYER_INSIGHTS_OPERATION_WEIGHTS,
		}
		token_rates = catalogue.get("token_credit_rates", {})
		input_rate = _optional_decimal(
			token_rates.get("input_pic_per_1000_tokens", INITIAL_INPUT_PIC_PER_1000_TOKENS),
		)
		output_rate = _optional_decimal(
			token_rates.get("output_pic_per_1000_tokens", INITIAL_OUTPUT_PIC_PER_1000_TOKENS),
		)
		if input_rate is None or output_rate is None:
			raise RuntimeError("Published token credit rates are invalid")
		raw_mau_tiers = catalogue.get(
			"longitudinal_mau_monthly_tiers",
			initial_pricing_catalogue()["longitudinal_mau_monthly_tiers"],
		)
		if not isinstance(raw_mau_tiers, list):
			raise RuntimeError("Published longitudinal MAU tiers are invalid")
		mau_tiers = []
		for tier in raw_mau_tiers:
			if not isinstance(tier, dict):
				raise RuntimeError("Published longitudinal MAU tier is invalid")
			price = _optional_decimal(tier.get("monthly_price_usd"))
			minimum, maximum = tier.get("minimum"), tier.get("maximum")
			if price is None or not isinstance(minimum, int) or not isinstance(maximum, int):
				raise RuntimeError("Published longitudinal MAU tier is invalid")
			mau_tiers.append((minimum, maximum, price))
		return {
			"plan": plan,
			"status": row["status"],
			"endpoint_entitlements": tuple(row["endpoint_entitlements"]),
			"operation_weights": weights,
			"input_pic_per_1000": input_rate,
			"output_pic_per_1000": output_rate,
			"monthly_credit_allowance": row["monthly_credit_allowance"],
			"mau_tiers": tuple(mau_tiers),
			"allow_credit_rollover": row["allow_credit_rollover"],
			"overage_enabled": row["overage_enabled"],
			"custom_mau_agreement_approved": row["custom_mau_agreement_approved"],
		}

	def usage_summary(self, tenant_id: str) -> dict[str, Any]:
		with self.database.connection_for_tenant(tenant_id) as connection:
			return dict(connection.execute(
				"""
				WITH current_subscription AS (
					SELECT subscription_id, plan_id, billing_interval, status,
						period_start, period_end, monthly_credit_allowance,
						allow_credit_rollover, overage_enabled,
						custom_mau_agreement_approved
					FROM pamha.commercial_subscriptions
					WHERE tenant_id = %s AND status IN ('active', 'trialing', 'past_due')
						AND clock_timestamp() >= period_start AND clock_timestamp() < period_end
					ORDER BY created_at DESC LIMIT 1
				), usage AS (
					SELECT COALESCE(SUM(credits_consumed), 0) AS credits_consumed,
						COALESCE(SUM(input_tokens), 0) AS input_tokens,
						COALESCE(SUM(output_tokens), 0) AS output_tokens
					FROM pamha.commercial_usage_events
					WHERE tenant_id = %s AND monthly_period = date_trunc('month', clock_timestamp())::date
						AND status = 'consumed' AND subscription_id = (
							SELECT subscription_id FROM current_subscription
						)
				), subjects AS (
					SELECT COUNT(*) AS longitudinal_active_subjects
					FROM pamha.commercial_active_subjects
					WHERE tenant_id = %s
						AND billing_month = date_trunc('month', clock_timestamp())::date
				)
				SELECT current_subscription.*, usage.*, subjects.longitudinal_active_subjects,
					monthly_credit_allowance + CASE WHEN allow_credit_rollover THEN COALESCE((
						SELECT GREATEST(
							0,
							(
								(
									(EXTRACT(YEAR FROM date_trunc('month', clock_timestamp()))
										- EXTRACT(YEAR FROM date_trunc('month', period_start)))
									* 12
									+ EXTRACT(MONTH FROM date_trunc('month', clock_timestamp()))
									- EXTRACT(MONTH FROM date_trunc('month', period_start))
								) * monthly_credit_allowance
							) - COALESCE((
								SELECT SUM(credits_consumed)
								FROM pamha.commercial_usage_events AS prior_usage
								WHERE prior_usage.tenant_id = %s
									AND prior_usage.subscription_id = current_subscription.subscription_id
									AND prior_usage.monthly_period >= date_trunc('month', period_start)::date
									AND prior_usage.monthly_period < date_trunc('month', clock_timestamp())::date
									AND prior_usage.status = 'consumed'
							), 0)
						)
					), 0) ELSE 0 END AS effective_credit_allowance
				FROM current_subscription CROSS JOIN usage CROSS JOIN subjects
				""",
				(tenant_id, tenant_id, tenant_id, tenant_id),
			).fetchone() or {})

	def invoice_history(self, tenant_id: str) -> list[dict[str, Any]]:
		with self.database.connection_for_tenant(tenant_id) as connection:
			invoices = connection.execute(
				"""
				SELECT invoice_id, invoice_number, currency, period_start, period_end,
					status, subtotal_minor, tax_minor, discount_minor, total_minor,
					issued_at, paid_at, created_at
				FROM pamha.commercial_invoices
				WHERE tenant_id = %s
				ORDER BY created_at DESC
				""",
				(tenant_id,),
			).fetchall()
			result: list[dict[str, Any]] = []
			for invoice in invoices:
				items = connection.execute(
					"""
					SELECT line_number, item_type, description, quantity,
						unit_amount_minor, amount_minor, metadata
					FROM pamha.commercial_invoice_items
					WHERE tenant_id = %s AND invoice_id = %s
					ORDER BY line_number
					""",
					(tenant_id, invoice["invoice_id"]),
				).fetchall()
				result.append({**dict(invoice), "items": [dict(item) for item in items]})
			return result

	def process_payment_event(
		self,
		tenant_id: str,
		provider: str,
		provider_event_id: str,
		event_type: str,
		payload_digest: bytes,
		*,
		verified: bool,
		invoice_id: uuid.UUID | None = None,
		subscription_id: uuid.UUID | None = None,
		amount_minor: int | None = None,
		currency: str | None = None,
	) -> bool:
		if verified is not True:
			raise PermissionError("Payment events must be verified by the configured provider")
		if event_type not in {"payment.succeeded", "payment.failed"}:
			raise ValueError("Unsupported payment event type")
		if len(payload_digest) != 32:
			raise ValueError("payload_digest must be a SHA-256 digest")
		with self.database.connection_for_tenant(tenant_id) as connection:
			with connection.transaction():
				inserted = connection.execute(
					"""
					INSERT INTO pamha.commercial_payment_events
						(tenant_id, provider, provider_event_id, event_type, payload_digest)
					VALUES (%s, %s, %s, %s, %s)
					ON CONFLICT (tenant_id, provider, provider_event_id) DO NOTHING
					RETURNING provider_event_id
					""",
					(tenant_id, provider, provider_event_id, event_type, payload_digest),
				).fetchone()
				if inserted is None:
					prior = connection.execute(
						"""
						SELECT payload_digest FROM pamha.commercial_payment_events
						WHERE tenant_id = %s AND provider = %s AND provider_event_id = %s
						""",
						(tenant_id, provider, provider_event_id),
					).fetchone()
					if prior is None or prior["payload_digest"] != payload_digest:
						raise CommercialError("Duplicate payment event conflicts with its recorded payload")
					return False
				if event_type == "payment.succeeded":
					if (
						invoice_id is None
						or isinstance(amount_minor, bool)
						or not isinstance(amount_minor, int)
						or amount_minor < 0
						or not isinstance(currency, str)
						or len(currency) != 3
					):
						raise ValueError("Successful payment events must reference a priced invoice")
					paid = connection.execute(
						"""
						UPDATE pamha.commercial_invoices
						SET status = 'paid', paid_at = clock_timestamp()
						WHERE tenant_id = %s AND invoice_id = %s
							AND status IN ('issued', 'past_due')
							AND total_minor = %s AND currency = %s
							AND (subscription_id IS NOT DISTINCT FROM %s)
						""",
						(tenant_id, invoice_id, amount_minor, currency.upper(), subscription_id),
					)
					if paid.rowcount != 1:
						raise CommercialError("The payment does not match an unpaid invoice")
					if subscription_id is not None:
						connection.execute(
							"""
							UPDATE pamha.commercial_subscriptions
							SET status = 'cancelled', updated_at = clock_timestamp()
							WHERE tenant_id = %s AND status = 'active'
								AND subscription_id <> %s
							""",
							(tenant_id, subscription_id),
						)
						activated = connection.execute(
							"""
							UPDATE pamha.commercial_subscriptions
							SET status = 'active', approved_by = %s, updated_at = clock_timestamp()
							WHERE tenant_id = %s AND subscription_id = %s
								AND status = 'pending_payment'
							""",
							(f"payment:{provider}", tenant_id, subscription_id),
						)
						if activated.rowcount != 1:
							raise CommercialError("Subscription is missing or not awaiting payment")
				else:
					if invoice_id is not None:
						connection.execute(
							"""
							UPDATE pamha.commercial_invoices
							SET status = 'past_due'
							WHERE tenant_id = %s AND invoice_id = %s AND status = 'issued'
							""",
							(tenant_id, invoice_id),
						)
					if subscription_id is not None:
						connection.execute(
							"""
							UPDATE pamha.commercial_subscriptions
							SET status = 'past_due', updated_at = clock_timestamp()
							WHERE tenant_id = %s AND subscription_id = %s
								AND status = 'active'
							""",
							(tenant_id, subscription_id),
						)
				self._audit(
					connection, tenant_id, f"payment:{provider}", "payment_event_processed",
					"payment_event", provider_event_id,
					{"event_type": event_type},
				)
				return True

	def create_invoice(
		self,
		tenant_id: str,
		idempotency_key: str,
		invoice_number: str,
		period_start: date,
		period_end: date,
		lines: Sequence[InvoiceLine],
		*,
		subscription_id: uuid.UUID | None = None,
		invoice_type: str = "adjustment",
		tax_minor: int = 0,
		discount_minor: int = 0,
	) -> uuid.UUID:
		if not lines:
			raise ValueError("An invoice must contain at least one line item")
		if invoice_type not in {"subscription", "usage", "adjustment"}:
			raise ValueError("invoice_type must be subscription, usage, or adjustment")
		subtotal = sum(line.amount_minor for line in lines if line.amount_minor > 0)
		total = invoice_total(
			subtotal_minor=subtotal,
			tax_minor=tax_minor,
			discount_minor=discount_minor,
		)
		invoice_id = uuid.uuid4()
		with self.database.connection_for_tenant(tenant_id) as connection:
			with connection.transaction():
				existing = connection.execute(
					"""
					SELECT invoice_id, total_minor, invoice_type
					FROM pamha.commercial_invoices
					WHERE tenant_id = %s AND idempotency_key = %s
					""",
					(tenant_id, idempotency_key),
				).fetchone()
				if existing is not None:
					if (
						existing["total_minor"] != total
						or existing["invoice_type"] != invoice_type
					):
						raise CommercialError("Invoice idempotency key was reused with different amounts")
					return existing["invoice_id"]
				connection.execute(
					"""
					INSERT INTO pamha.commercial_invoices (
						tenant_id, invoice_id, subscription_id, idempotency_key,
						invoice_type, invoice_number, period_start,
						period_end, status, subtotal_minor, tax_minor, discount_minor, total_minor
					)
					VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'issued', %s, %s, %s, %s)
					""",
					(
						tenant_id, invoice_id, subscription_id, idempotency_key,
						invoice_type, invoice_number, period_start, period_end,
						subtotal, tax_minor, discount_minor, total,
					),
				)
				for index, line in enumerate(lines, start=1):
					connection.execute(
						"""
						INSERT INTO pamha.commercial_invoice_items (
							tenant_id, invoice_id, line_number, item_type, description,
							quantity, unit_amount_minor, amount_minor, metadata
						)
						VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
						""",
						(
							tenant_id, invoice_id, index, line.item_type, line.description,
							line.quantity, line.unit_amount_minor, line.amount_minor,
							Jsonb(dict(line.metadata)),
						),
					)
		return invoice_id

	def create_subscription_invoice(
		self,
		tenant_id: str,
		subscription_id: uuid.UUID,
	) -> tuple[uuid.UUID, int, str]:
		with self.database.connection_for_tenant(tenant_id) as connection:
			row = connection.execute(
				"""
				SELECT subscription.plan_id, subscription.billing_interval,
					subscription.period_start, subscription.period_end,
					pricing.catalogue
				FROM pamha.commercial_subscriptions AS subscription
				JOIN pamha.commercial_pricing_versions AS pricing
					ON pricing.tenant_id = subscription.tenant_id
					AND pricing.version = subscription.pricing_version
				WHERE subscription.tenant_id = %s
					AND subscription.subscription_id = %s
				""",
				(tenant_id, subscription_id),
			).fetchone()
		if row is None:
			raise CommercialError("Subscription was not found")
		plans = row["catalogue"].get("plans", [])
		plan = next((item for item in plans if item.get("plan_id") == row["plan_id"]), None)
		if plan is None:
			raise RuntimeError("The subscription references a missing pricing plan")
		price_field = (
			"annual_price_usd" if row["billing_interval"] == "annual"
			else "monthly_price_usd"
		)
		price = _optional_decimal(plan.get(price_field))
		if price is None:
			raise CommercialError("A customer-specific contract price is required")
		amount_minor = int((price * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
		invoice_id = self.create_invoice(
			tenant_id,
			f"subscription:{subscription_id}:initial",
			f"PAMHA-{uuid.uuid4().hex.upper()}",
			row["period_start"].date(),
			row["period_end"].date(),
			[InvoiceLine(
				"subscription",
				f"{row['plan_id'].title()} {row['billing_interval']} subscription",
				Decimal("1"),
				amount_minor,
				amount_minor,
				{"pricing_version": int(row["catalogue"].get("catalogue_version", 1))},
			)],
			subscription_id=subscription_id,
			invoice_type="subscription",
		)
		return invoice_id, amount_minor, "USD"

	@staticmethod
	def _audit(
		connection: Any,
		tenant_id: str,
		actor: str,
		action: str,
		resource_type: str,
		resource_ref: str,
		details: Mapping[str, Any],
	) -> None:
		connection.execute(
			"""
			INSERT INTO pamha.commercial_audit_events (
				tenant_id, event_id, actor_ref, action, resource_type, resource_ref, details
			)
			VALUES (%s, %s, %s, %s, %s, %s, %s)
			""",
			(tenant_id, uuid.uuid4(), actor, action, resource_type, resource_ref, Jsonb(dict(details))),
		)


__all__ = ["CreditReservation", "InvoiceLine", "PostgresCommercialStore"]


def _optional_decimal(value: object) -> Decimal | None:
	if value is None:
		return None
	try:
		amount = Decimal(str(value))
	except (TypeError, ValueError, ArithmeticError) as error:
		raise RuntimeError("Published commercial price or rate is invalid") from error
	if not amount.is_finite() or amount < 0:
		raise RuntimeError("Published commercial price or rate is invalid")
	return amount
