from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from enum import Enum
from typing import Protocol

_CENT = Decimal("0.01")
_MILLI = Decimal("1000")


class CommercialError(RuntimeError):
	"""A commercial policy prevents the requested operation."""


class SubscriptionStatus(str, Enum):
	PENDING_PAYMENT = "pending_payment"
	TRIALING = "trialing"
	ACTIVE = "active"
	PAST_DUE = "past_due"
	SUSPENDED = "suspended"
	EXPIRED = "expired"
	CANCELLED = "cancelled"


@dataclass(frozen=True)
class Plan:
	plan_id: str
	monthly_price: Decimal | None
	annual_price: Decimal | None
	monthly_credits: int | None
	overage_per_1000: Decimal | None
	production: bool
	starting_monthly_price: Decimal | None = None


INITIAL_PLANS: tuple[Plan, ...] = (
	Plan("developer", Decimal("0"), Decimal("0"), 2_000, None, False),
	Plan("startup", Decimal("99"), Decimal("990"), 10_000, Decimal("12"), True),
	Plan("growth", Decimal("499"), Decimal("4990"), 75_000, Decimal("8"), True),
	Plan("scale", Decimal("1499"), Decimal("14990"), 300_000, Decimal("6"), True),
	Plan("enterprise", None, None, None, None, True, Decimal("2500")),
)

INITIAL_OPERATION_WEIGHTS: dict[str, int] = {
	"wellbeing_indicator": 1,
	"topic_or_emotion_classification": 1,
	"short_descriptive_insight": 3,
	"personalised_recommendation": 3,
	"assessment_interpretation": 5,
	"longitudinal_wellbeing_analysis": 10,
	"complex_intelligence_synthesis": 15,
	"employer_insights_observation_write": 0,
	"employer_insights_report_read": 3,
	"employer_insights_subject_delete": 0,
}
EMPLOYER_INSIGHTS_ENTITLEMENT = "employer_insights"
EMPLOYER_INSIGHTS_OPERATION_WEIGHTS = {
	"employer_insights_observation_write": 0,
	"employer_insights_report_read": 3,
	"employer_insights_subject_delete": 0,
}

INITIAL_INPUT_PIC_PER_1000_TOKENS = Decimal("1")
INITIAL_OUTPUT_PIC_PER_1000_TOKENS = Decimal("4")

_MAU_TIERS: tuple[tuple[int, int, Decimal], ...] = (
	(1, 1_000, Decimal("49")),
	(1_001, 5_000, Decimal("149")),
	(5_001, 10_000, Decimal("299")),
	(10_001, 25_000, Decimal("599")),
	(25_001, 50_000, Decimal("999")),
)
_SUBSCRIPTION_TRANSITIONS: dict[SubscriptionStatus, frozenset[SubscriptionStatus]] = {
	SubscriptionStatus.PENDING_PAYMENT: frozenset({
		SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIALING,
		SubscriptionStatus.CANCELLED, SubscriptionStatus.EXPIRED,
	}),
	SubscriptionStatus.TRIALING: frozenset({
		SubscriptionStatus.ACTIVE, SubscriptionStatus.PAST_DUE,
		SubscriptionStatus.SUSPENDED, SubscriptionStatus.CANCELLED,
		SubscriptionStatus.EXPIRED,
	}),
	SubscriptionStatus.ACTIVE: frozenset({
		SubscriptionStatus.PAST_DUE, SubscriptionStatus.SUSPENDED,
		SubscriptionStatus.CANCELLED, SubscriptionStatus.EXPIRED,
	}),
	SubscriptionStatus.PAST_DUE: frozenset({
		SubscriptionStatus.ACTIVE, SubscriptionStatus.SUSPENDED,
		SubscriptionStatus.CANCELLED, SubscriptionStatus.EXPIRED,
	}),
	SubscriptionStatus.SUSPENDED: frozenset({
		SubscriptionStatus.ACTIVE, SubscriptionStatus.CANCELLED,
		SubscriptionStatus.EXPIRED,
	}),
	SubscriptionStatus.EXPIRED: frozenset(),
	SubscriptionStatus.CANCELLED: frozenset(),
}


def public_catalog(plans: tuple[Plan, ...], *, published: bool) -> tuple[dict[str, object], ...]:
	"""Return customer-visible plans only after explicit catalogue publication."""
	if not published:
		return ()
	return tuple({
		"plan_id": plan.plan_id,
		"monthly_price_usd": _decimal_or_none(plan.monthly_price),
		"annual_price_usd": _decimal_or_none(plan.annual_price),
		"monthly_credits": plan.monthly_credits,
		"overage_per_1000_usd": _decimal_or_none(plan.overage_per_1000),
		"starting_monthly_price_usd": _decimal_or_none(plan.starting_monthly_price),
		"production_access": plan.production,
	} for plan in plans)


def initial_pricing_catalogue() -> dict[str, object]:
	"""Return the draft-only commercial proposal for an administrator to review."""
	return {
		"catalogue_version": 1,
		"currency": "USD",
		"publication_status": "unpublished",
		"plans": [
			{
				**plan_data,
				"annual_contract": "contract_specific" if plan_data["plan_id"] == "enterprise" else (
					"free_sandbox" if plan_data["plan_id"] == "developer" else "fixed"
				),
				"endpoint_entitlements": [],
				"monthly_allowance_rollover": False,
				"developer_data_restriction": (
					"synthetic_or_deidentified_evaluation_only"
					if plan_data["plan_id"] == "developer" else None
				),
			}
			for plan_data in public_catalog(INITIAL_PLANS, published=True)
		],
		"operation_credit_weights": dict(INITIAL_OPERATION_WEIGHTS),
		"token_credit_rates": {
			"input_pic_per_1000_tokens": str(INITIAL_INPUT_PIC_PER_1000_TOKENS),
			"output_pic_per_1000_tokens": str(INITIAL_OUTPUT_PIC_PER_1000_TOKENS),
			"status": "draft_requires_cost_benchmark",
		},
		"longitudinal_mau_monthly_tiers": [
			{"minimum": minimum, "maximum": maximum, "monthly_price_usd": str(price)}
			for minimum, maximum, price in _MAU_TIERS
		],
		"above_50000_mau": "approved_custom_agreement_required",
	}


def subscription_price(plan: Plan, billing_interval: str) -> Decimal:
	if billing_interval == "monthly":
		price = plan.monthly_price
	elif billing_interval == "annual":
		price = plan.annual_price
	else:
		raise ValueError("billing_interval must be monthly or annual")
	if price is None:
		raise CommercialError("This plan requires a negotiated customer agreement")
	return price


def validate_subscription_transition(
	current: SubscriptionStatus,
	target: SubscriptionStatus,
	*,
	verified_payment: bool = False,
	authorised_manual_approval: bool = False,
) -> None:
	if target not in _SUBSCRIPTION_TRANSITIONS[current]:
		raise CommercialError(f"Subscription cannot transition from {current} to {target}")
	if target == SubscriptionStatus.ACTIVE and not (
		verified_payment or authorised_manual_approval
	):
		raise CommercialError(
			"Subscription activation requires verified payment or authorised manual approval",
		)


def authorize_plan_use(
	plan: Plan,
	*,
	subscription_status: SubscriptionStatus,
	environment: str,
	data_classification: str,
) -> None:
	if subscription_status not in {SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIALING}:
		raise CommercialError("An active or authorised trial subscription is required")
	if plan.plan_id == "developer" and (
		environment == "production"
		or data_classification not in {"synthetic", "deidentified"}
	):
		raise CommercialError(
			"The Developer plan is limited to evaluation with synthetic or de-identified data",
		)


def token_credits(
	input_tokens: int,
	output_tokens: int,
	*,
	input_pic_per_1000: Decimal = INITIAL_INPUT_PIC_PER_1000_TOKENS,
	output_pic_per_1000: Decimal = INITIAL_OUTPUT_PIC_PER_1000_TOKENS,
) -> int:
	"""Convert token counts to whole PICs, rounding each token class up independently."""
	for label, count in (("input_tokens", input_tokens), ("output_tokens", output_tokens)):
		if isinstance(count, bool) or not isinstance(count, int) or count < 0:
			raise ValueError(f"{label} must be a non-negative integer")
	for label, rate in (
		("input_pic_per_1000", input_pic_per_1000),
		("output_pic_per_1000", output_pic_per_1000),
	):
		if not isinstance(rate, Decimal) or not rate.is_finite() or rate < 0:
			raise ValueError(f"{label} must be a finite non-negative Decimal")
	input_cost = (Decimal(input_tokens) * input_pic_per_1000 / _MILLI).to_integral_value(
		rounding=ROUND_CEILING,
	)
	output_cost = (Decimal(output_tokens) * output_pic_per_1000 / _MILLI).to_integral_value(
		rounding=ROUND_CEILING,
	)
	return int(input_cost + output_cost)


def operation_credits(operation: str, weights: dict[str, int] | None = None) -> int:
	weights = INITIAL_OPERATION_WEIGHTS if weights is None else weights
	try:
		credits = weights[operation]
	except (KeyError, TypeError) as error:
		raise CommercialError("The intelligence operation has no configured credit weight") from error
	if isinstance(credits, bool) or not isinstance(credits, int) or credits < 0:
		raise ValueError("operation credit weights must be non-negative integers")
	return credits


def required_credits(
	operation: str,
	*,
	input_tokens: int = 0,
	output_tokens: int = 0,
	weights: dict[str, int] | None = None,
	input_pic_per_1000: Decimal = INITIAL_INPUT_PIC_PER_1000_TOKENS,
	output_pic_per_1000: Decimal = INITIAL_OUTPUT_PIC_PER_1000_TOKENS,
) -> int:
	return operation_credits(operation, weights) + token_credits(
		input_tokens,
		output_tokens,
		input_pic_per_1000=input_pic_per_1000,
		output_pic_per_1000=output_pic_per_1000,
	)


def credit_overage(used: int, allowance: int) -> int:
	for label, value in (("used", used), ("allowance", allowance)):
		if isinstance(value, bool) or not isinstance(value, int) or value < 0:
			raise ValueError(f"{label} must be a non-negative integer")
	return max(0, used - allowance)


def credit_overage_price(overage_credits: int, price_per_1000: Decimal) -> Decimal:
	if isinstance(overage_credits, bool) or not isinstance(overage_credits, int) or overage_credits < 0:
		raise ValueError("overage_credits must be a non-negative integer")
	if not isinstance(price_per_1000, Decimal) or not price_per_1000.is_finite() or price_per_1000 < 0:
		raise ValueError("price_per_1000 must be a finite non-negative Decimal")
	return (Decimal(overage_credits) * price_per_1000 / _MILLI).quantize(
		_CENT,
		rounding=ROUND_HALF_UP,
	)


def mau_monthly_fee(
	active_subjects: int,
	*,
	custom_agreement: bool = False,
	tiers: tuple[tuple[int, int, Decimal], ...] = _MAU_TIERS,
) -> Decimal | None:
	if isinstance(active_subjects, bool) or not isinstance(active_subjects, int) or active_subjects < 0:
		raise ValueError("active_subjects must be a non-negative integer")
	if active_subjects == 0:
		return Decimal("0")
	previous_upper = 0
	for lower, upper, fee in tiers:
		if (
			isinstance(lower, bool) or not isinstance(lower, int)
			or isinstance(upper, bool) or not isinstance(upper, int)
			or lower != previous_upper + 1 or upper < lower
			or not isinstance(fee, Decimal) or not fee.is_finite() or fee < 0
		):
			raise ValueError("MAU tiers must be contiguous, ordered ranges with non-negative prices")
		if lower <= active_subjects <= upper:
			return fee
		previous_upper = upper
	if active_subjects <= previous_upper:
		return Decimal("0")
	if not custom_agreement:
		raise CommercialError("More than 50,000 active subjects requires an approved custom agreement")
	return None


def pseudonymous_subject_digest(tenant_secret: bytes, subject_id: str) -> bytes:
	if not isinstance(tenant_secret, bytes) or len(tenant_secret) < 32:
		raise ValueError("tenant_secret must contain at least 256 bits")
	if not isinstance(subject_id, str) or not subject_id.strip():
		raise ValueError("subject_id must be a non-empty pseudonymous identifier")
	return hmac.new(
		tenant_secret,
		subject_id.strip().encode("utf-8"),
		hashlib.sha256,
	).digest()


def generate_api_key() -> tuple[str, str, bytes]:
	"""Generate a one-time display secret and the lookup data to persist."""
	raw = secrets.token_urlsafe(32)
	key = f"pamha_{raw}"
	prefix = key[:14]
	return key, prefix, hashlib.sha256(key.encode("ascii")).digest()


def hash_api_key(key: str) -> bytes:
	if not isinstance(key, str) or not key.startswith("pamha_"):
		raise ValueError("API key has an invalid format")
	try:
		encoded = key.encode("ascii")
	except UnicodeEncodeError as error:
		raise ValueError("API key has an invalid format") from error
	return hashlib.sha256(encoded).digest()


def verify_api_key(key: str, expected_hash: bytes) -> bool:
	if not isinstance(expected_hash, bytes) or len(expected_hash) != 32:
		raise ValueError("expected_hash must be a SHA-256 digest")
	try:
		return hmac.compare_digest(hash_api_key(key), expected_hash)
	except ValueError:
		return False


def validate_subject_tenant(subject_tenant_id: str, tenant_id: str) -> None:
	if not subject_tenant_id or subject_tenant_id != tenant_id:
		raise PermissionError("Longitudinal subject identifiers must be tenant-bound")


def new_event_id() -> uuid.UUID:
	return uuid.uuid4()


def invoice_total(
	*,
	subtotal_minor: int,
	tax_minor: int = 0,
	discount_minor: int = 0,
) -> int:
	for name, value in (
		("subtotal_minor", subtotal_minor),
		("tax_minor", tax_minor),
		("discount_minor", discount_minor),
	):
		if isinstance(value, bool) or not isinstance(value, int) or value < 0:
			raise ValueError(f"{name} must be a non-negative integer")
	total = subtotal_minor + tax_minor - discount_minor
	if total < 0:
		raise ValueError("discounts cannot exceed subtotal plus tax")
	return total


class PaymentEventVerifier(Protocol):
	def verify(self, headers: dict[str, str], raw_body: bytes) -> dict[str, object]:
		"""Verify authenticity and decode a provider event, or raise on any failure."""


def verify_hmac_webhook(
	secret: bytes,
	timestamp: str,
	signature: str,
	raw_body: bytes,
	*,
	now_epoch: int,
	tolerance_seconds: int = 300,
) -> bool:
	"""Verify a timestamped HMAC-SHA256 signature; callers must still deduplicate event IDs."""
	if not isinstance(secret, bytes) or len(secret) < 32:
		raise ValueError("webhook secret must contain at least 256 bits")
	if not isinstance(raw_body, bytes):
		raise TypeError("raw_body must be bytes")
	try:
		signed_at = int(timestamp)
	except (TypeError, ValueError):
		return False
	if abs(now_epoch - signed_at) > tolerance_seconds:
		return False
	expected = hmac.new(
		secret,
		timestamp.encode("ascii") + b"." + raw_body,
		hashlib.sha256,
	).hexdigest()
	return hmac.compare_digest(expected, signature)


def _decimal_or_none(value: Decimal | None) -> str | None:
	return None if value is None else format(value, "f")


__all__ = [
	"CommercialError",
	"INITIAL_INPUT_PIC_PER_1000_TOKENS",
	"INITIAL_OPERATION_WEIGHTS",
	"EMPLOYER_INSIGHTS_ENTITLEMENT",
	"EMPLOYER_INSIGHTS_OPERATION_WEIGHTS",
	"INITIAL_OUTPUT_PIC_PER_1000_TOKENS",
	"INITIAL_PLANS",
	"PaymentEventVerifier",
	"Plan",
	"SubscriptionStatus",
	"credit_overage",
	"credit_overage_price",
	"authorize_plan_use",
	"generate_api_key",
	"hash_api_key",
	"initial_pricing_catalogue",
	"invoice_total",
	"mau_monthly_fee",
	"new_event_id",
	"operation_credits",
	"public_catalog",
	"pseudonymous_subject_digest",
	"required_credits",
	"subscription_price",
	"token_credits",
	"validate_subject_tenant",
	"validate_subscription_transition",
	"verify_api_key",
	"verify_hmac_webhook",
]
