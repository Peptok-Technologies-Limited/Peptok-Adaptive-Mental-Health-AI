from __future__ import annotations

import hashlib
import hmac
import json
from decimal import Decimal

import pytest

from pamha_core.commercial import (
	EMPLOYER_INSIGHTS_OPERATION_WEIGHTS,
	INITIAL_OPERATION_WEIGHTS,
	INITIAL_PLANS,
	CommercialError,
	SubscriptionStatus,
	authorize_plan_use,
	credit_overage,
	credit_overage_price,
	generate_api_key,
	hash_api_key,
	initial_pricing_catalogue,
	invoice_total,
	mau_monthly_fee,
	operation_credits,
	pseudonymous_subject_digest,
	public_catalog,
	required_credits,
	subscription_price,
	token_credits,
	validate_subscription_transition,
	verify_api_key,
	verify_hmac_webhook,
)


def test_subscription_pricing_and_unpublished_catalogue():
	plans = {plan.plan_id: plan for plan in INITIAL_PLANS}

	assert subscription_price(plans["developer"], "monthly") == Decimal("0")
	assert subscription_price(plans["startup"], "monthly") == Decimal("99")
	assert subscription_price(plans["startup"], "annual") == Decimal("990")
	assert subscription_price(plans["growth"], "annual") == Decimal("4990")
	assert subscription_price(plans["scale"], "annual") == Decimal("14990")
	assert plans["enterprise"].starting_monthly_price == Decimal("2500")
	assert public_catalog(INITIAL_PLANS, published=False) == ()
	assert len(public_catalog(INITIAL_PLANS, published=True)) == 5
	assert initial_pricing_catalogue()["publication_status"] == "unpublished"

	with pytest.raises(CommercialError, match="negotiated"):
		subscription_price(plans["enterprise"], "monthly")


def test_operation_and_token_credit_rates_are_configurable():
	assert operation_credits("wellbeing_indicator") == 1
	assert operation_credits("complex_intelligence_synthesis") == 15
	assert {
		name: INITIAL_OPERATION_WEIGHTS[name]
		for name in EMPLOYER_INSIGHTS_OPERATION_WEIGHTS
	} == EMPLOYER_INSIGHTS_OPERATION_WEIGHTS
	assert initial_pricing_catalogue()["operation_credit_weights"][
		"employer_insights_report_read"
	] == 3
	assert token_credits(1, 0) == 1
	assert token_credits(1_000, 1_000) == 5
	assert token_credits(1_001, 251) == 4
	assert required_credits("short_descriptive_insight", input_tokens=1_000) == 4
	assert token_credits(
		1_000, 1_000,
		input_pic_per_1000=Decimal("2"),
		output_pic_per_1000=Decimal("3"),
	) == 5

	with pytest.raises(CommercialError, match="no configured"):
		operation_credits("unconfigured")
	with pytest.raises(ValueError):
		token_credits(-1, 0)


def test_credit_overage_uses_configured_per_thousand_price():
	assert credit_overage(2_000, 2_000) == 0
	assert credit_overage(2_001, 2_000) == 1
	assert credit_overage_price(1_000, Decimal("12")) == Decimal("12.00")
	assert credit_overage_price(500, Decimal("8")) == Decimal("4.00")
	assert credit_overage_price(1, Decimal("12")) == Decimal("0.01")


@pytest.mark.parametrize(("subjects", "fee"), [
	(0, Decimal("0")),
	(1, Decimal("49")),
	(1_000, Decimal("49")),
	(1_001, Decimal("149")),
	(5_000, Decimal("149")),
	(5_001, Decimal("299")),
	(10_000, Decimal("299")),
	(10_001, Decimal("599")),
	(25_000, Decimal("599")),
	(25_001, Decimal("999")),
	(50_000, Decimal("999")),
])
def test_longitudinal_mau_flat_monthly_tiers(subjects, fee):
	assert mau_monthly_fee(subjects) == fee


def test_maus_over_50000_require_custom_agreement():
	with pytest.raises(CommercialError, match="custom agreement"):
		mau_monthly_fee(50_001)
	assert mau_monthly_fee(50_001, custom_agreement=True) is None


def test_tenant_scoped_pseudonymous_digest_and_api_key_hashing():
	secret = b"a" * 32
	digest = pseudonymous_subject_digest(secret, "opaque-subject-17")
	assert len(digest) == 32
	assert digest != pseudonymous_subject_digest(b"b" * 32, "opaque-subject-17")
	key, prefix, key_hash = generate_api_key()
	assert key.startswith("pamha_")
	assert prefix == key[:14]
	assert len(key_hash) == 32
	assert verify_api_key(key, key_hash)
	assert not verify_api_key(key + "x", key_hash)
	assert hash_api_key(key) == hashlib.sha256(key.encode("ascii")).digest()


def test_developer_plan_access_and_subscription_activation_are_restricted():
	developer = INITIAL_PLANS[0]
	authorize_plan_use(
		developer,
		subscription_status=SubscriptionStatus.ACTIVE,
		environment="testing",
		data_classification="synthetic",
	)
	with pytest.raises(CommercialError, match="Developer plan"):
		authorize_plan_use(
			developer,
			subscription_status=SubscriptionStatus.ACTIVE,
			environment="production",
			data_classification="synthetic",
		)
	with pytest.raises(CommercialError, match="Developer plan"):
		authorize_plan_use(
			developer,
			subscription_status=SubscriptionStatus.ACTIVE,
			environment="testing",
			data_classification="sensitive",
		)
	with pytest.raises(CommercialError, match="required"):
		authorize_plan_use(
			INITIAL_PLANS[1],
			subscription_status=SubscriptionStatus.PENDING_PAYMENT,
			environment="production",
			data_classification="personal",
		)
	with pytest.raises(CommercialError, match="verified payment"):
		validate_subscription_transition(
			SubscriptionStatus.PENDING_PAYMENT, SubscriptionStatus.ACTIVE,
		)
	validate_subscription_transition(
		SubscriptionStatus.PENDING_PAYMENT,
		SubscriptionStatus.ACTIVE,
		verified_payment=True,
	)


def test_invoice_arithmetic_rejects_negative_totals():
	assert invoice_total(subtotal_minor=10_000, tax_minor=800, discount_minor=500) == 10_300
	with pytest.raises(ValueError, match="cannot exceed"):
		invoice_total(subtotal_minor=1_000, discount_minor=1_001)


def test_payment_webhook_hmac_checks_signature_and_timestamp():
	secret = b"s" * 32
	timestamp = "1800000000"
	body = json.dumps({"event_id": "evt_1"}).encode()
	signature = hmac.new(
		secret,
		timestamp.encode("ascii") + b"." + body,
		hashlib.sha256,
	).hexdigest()

	assert verify_hmac_webhook(
		secret, timestamp, signature, body, now_epoch=1_800_000_000,
	)
	assert not verify_hmac_webhook(
		secret, timestamp, signature, body, now_epoch=1_800_000_301,
	)
	assert not verify_hmac_webhook(
		secret, timestamp, "bad", body, now_epoch=1_800_000_000,
	)
