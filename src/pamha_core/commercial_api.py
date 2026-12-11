from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from collections.abc import Callable, Iterable, Mapping
from datetime import date, datetime, timezone
from decimal import Decimal
from decimal import Decimal
from http import HTTPStatus
from typing import Any

from jwt.exceptions import PyJWTError

from .api import Authenticator, StartResponse
from .api_security import strict_json_loads
from .commercial import (
	CommercialError,
	credit_overage,
	credit_overage_price,
	initial_pricing_catalogue,
	mau_monthly_fee,
)
from .commercial_store import PostgresCommercialStore
from .integration import TenantPrincipal

_LOGGER = logging.getLogger("pamha.commercial.api")
_MAX_REQUEST_BYTES = 1_048_576
_ADMIN_ROLE = "pamha_commercial_admin"
_MFA_REQUIRED = True
_VERSION_PATH = re.compile(r"^/v1/admin/commercial/pricing/([1-9][0-9]*)/(approve|publish)$")
_KEY_PATH = re.compile(r"^/v1/commercial/api-keys/([0-9a-fA-F-]{36})$")
_SUBSCRIPTION_PATH = re.compile(
	r"^/v1/commercial/subscriptions/([0-9a-fA-F-]{36})/(approve|cancel|suspend)$",
)
_CUSTOM_MAU_PATH = re.compile(
	r"^/v1/admin/commercial/subscriptions/([0-9a-fA-F-]{36})/custom-mau-agreement$",
)
_TRIAL_PATH = re.compile(
	r"^/v1/admin/commercial/subscriptions/([0-9a-fA-F-]{36})/trial$",
)


def create_commercial_wsgi_app(
	store: PostgresCommercialStore,
	authenticate: Authenticator,
	*,
	payment_verifiers: Mapping[str, Any] | None = None,
	max_request_bytes: int = _MAX_REQUEST_BYTES,
) -> Callable[[dict[str, Any], StartResponse], Iterable[bytes]]:
	"""Create tenant-scoped customer and administrator commercial APIs."""
	if not isinstance(store, PostgresCommercialStore):
		raise TypeError("store must be a PostgresCommercialStore")
	if not callable(authenticate):
		raise TypeError("authenticate must be callable")
	if isinstance(max_request_bytes, bool) or not isinstance(max_request_bytes, int) or max_request_bytes < 1:
		raise ValueError("max_request_bytes must be a positive integer")
	verifiers = {} if payment_verifiers is None else dict(payment_verifiers)
	if any(not callable(getattr(verifier, "verify", None)) for verifier in verifiers.values()):
		raise TypeError("payment verifiers must implement verify(headers, raw_body)")

	def app(environ: dict[str, Any], start_response: StartResponse) -> Iterable[bytes]:
		path = environ.get("PATH_INFO", "")
		method = environ.get("REQUEST_METHOD", "")
		if path.startswith("/v1/commercial/webhooks/"):
			return _webhook(
				environ, start_response, store, verifiers,
				max_request_bytes=max_request_bytes,
			)

		principal, auth_error = _authenticate(environ, start_response, authenticate)
		if auth_error is not None:
			return auth_error
		assert principal is not None
		try:
			if path == "/v1/commercial/pricing" and method == "GET":
				catalogue = store.published_pricing(principal.tenant_id)
				if catalogue is None:
					return _error(
						start_response, HTTPStatus.NOT_FOUND, "pricing_unavailable",
						"No published pricing catalogue is available",
					)
				return _json(start_response, HTTPStatus.OK, catalogue)

			if path == "/v1/commercial/organisations" and method == "POST":
				_require_scope(principal, "commercial:manage")
				payload = _read_json(environ, max_request_bytes)
				name = payload.get("organisation_name")
				if not isinstance(name, str) or not name.strip():
					raise ValueError("organisation_name is required")
				store.register_organisation(principal.tenant_id, name.strip())
				return _json(start_response, HTTPStatus.CREATED, {
					"tenant_id": principal.tenant_id,
					"organisation_name": name.strip(),
				})

			if path == "/v1/commercial/usage" and method == "GET":
				_require_scope(principal, "commercial:read")
				usage = store.usage_summary(principal.tenant_id)
				if not usage:
					usage = {
						"credits_consumed": 0,
						"input_tokens": 0,
						"output_tokens": 0,
						"longitudinal_active_subjects": 0,
					}
				if "plan_id" in usage:
					settings = store.metering_settings(principal.tenant_id)
					allowance = int(usage["effective_credit_allowance"])
					overage_credits = credit_overage(
						int(usage["credits_consumed"]), allowance,
					)
					overage_rate = settings["plan"].overage_per_1000
					overage_price = (
						credit_overage_price(overage_credits, overage_rate)
						if settings["overage_enabled"] and overage_rate is not None
						else Decimal("0.00")
					)
					mau_fee = mau_monthly_fee(
						int(usage["longitudinal_active_subjects"]),
						custom_agreement=settings["custom_mau_agreement_approved"],
						tiers=settings["mau_tiers"],
					)
					usage["overage_credits"] = overage_credits
					usage["overage_estimate_usd"] = str(overage_price)
					usage["longitudinal_mau_fee_usd"] = (
						None if mau_fee is None else str(mau_fee)
					)
				return _json(start_response, HTTPStatus.OK, {
					"billing_period": _utc_month(),
					"usage": usage,
				})

			if path == "/v1/commercial/invoices" and method == "GET":
				_require_scope(principal, "commercial:read")
				return _json(start_response, HTTPStatus.OK, {
					"invoices": store.invoice_history(principal.tenant_id),
				})

			if path == "/v1/commercial/subscriptions" and method == "GET":
				_require_scope(principal, "commercial:read")
				return _json(start_response, HTTPStatus.OK, {
					"subscriptions": store.subscription_history(principal.tenant_id),
				})

			if path == "/v1/commercial/subscriptions" and method == "POST":
				_require_scope(principal, "commercial:manage")
				payload = _read_json(environ, max_request_bytes)
				catalogue = store.published_pricing(principal.tenant_id)
				if catalogue is None:
					raise CommercialError("There is no approved and published pricing catalogue")
				plan_id = payload.get("plan_id")
				interval = payload.get("billing_interval")
				plan = next(
					(item for item in catalogue["catalogue"].get("plans", [])
						if item.get("plan_id") == plan_id),
					None,
				)
				if plan is None:
					raise CommercialError("The requested plan is not published")
				if interval not in {"monthly", "annual"}:
					raise ValueError("billing_interval must be monthly or annual")
				price_field = "monthly_price_usd" if interval == "monthly" else "annual_price_usd"
				if plan.get(price_field) is None:
					raise CommercialError("This plan requires an approved customer-specific agreement")
				allowance = plan.get("monthly_credits")
				if not isinstance(allowance, int) or isinstance(allowance, bool) or allowance < 0:
					raise CommercialError("The published plan requires a negotiated credit allowance")
				entitlements = payload.get("endpoint_entitlements", [])
				if not isinstance(entitlements, list) or any(
					not isinstance(item, str) for item in entitlements
				):
					raise ValueError("endpoint_entitlements must be an array of strings")
				overage = payload.get("overage_enabled", False)
				if not isinstance(overage, bool):
					raise ValueError("overage_enabled must be a boolean")
				if overage and not plan.get("overage_per_1000_usd"):
					raise CommercialError("This plan has no published credit overage price")
				idempotency_key = environ.get("HTTP_IDEMPOTENCY_KEY")
				if not isinstance(idempotency_key, str) or not re.fullmatch(
					r"[A-Za-z0-9._:-]{1,160}", idempotency_key,
				):
					raise ValueError("A valid Idempotency-Key header is required")
				subscription_id = store.create_pending_subscription(
					principal.tenant_id,
					idempotency_key,
					plan_id,
					interval,
					allowance,
					entitlements,
					overage_enabled=overage,
					allow_credit_rollover=plan.get("monthly_allowance_rollover") is True,
				)
				invoice_id, amount_minor, currency = store.create_subscription_invoice(
					principal.tenant_id, subscription_id,
				)
				return _json(start_response, HTTPStatus.ACCEPTED, {
					"subscription_id": str(subscription_id),
					"status": "pending_payment",
					"invoice_id": str(invoice_id),
					"amount_minor": amount_minor,
					"currency": currency,
				})

			if path == "/v1/commercial/api-keys" and method == "GET":
				_require_scope(principal, "commercial:read")
				return _json(start_response, HTTPStatus.OK, {
					"api_keys": store.api_key_history(principal.tenant_id),
				})

			if path == "/v1/commercial/api-keys" and method == "POST":
				_require_scope(principal, "commercial:manage")
				payload = _read_json(environ, max_request_bytes)
				label = payload.get("label")
				if not isinstance(label, str) or not label.strip():
					raise ValueError("label is required")
				scopes = payload.get("scopes")
				if not isinstance(scopes, list) or not scopes or any(
					not isinstance(scope, str) or not scope for scope in scopes
				):
					raise ValueError("scopes must be a non-empty array of strings")
				if not set(scopes).issubset(principal.scopes):
					raise PermissionError("API keys cannot be granted scopes the caller does not hold")
				key_id, secret = store.create_api_key(
					principal.tenant_id, principal.subject, label.strip(), scopes=scopes,
				)
				return _json(start_response, HTTPStatus.CREATED, {
					"key_id": str(key_id),
					"api_key": secret,
					"warning": "This secret is shown once. Store it securely.",
				})

			key_match = _KEY_PATH.fullmatch(path)
			if key_match and method == "DELETE":
				_require_scope(principal, "commercial:manage")
				store.revoke_api_key(
					principal.tenant_id, principal.subject, uuid.UUID(key_match.group(1)),
				)
				return _json(start_response, HTTPStatus.OK, {"status": "revoked"})

			subscription_match = _SUBSCRIPTION_PATH.fullmatch(path)
			if subscription_match and method == "POST":
				subscription_id = uuid.UUID(subscription_match.group(1))
				action = subscription_match.group(2)
				if action == "cancel":
					_require_scope(principal, "commercial:manage")
					store.change_subscription_status(
						principal.tenant_id, subscription_id, "cancelled", principal.subject,
					)
					return _json(start_response, HTTPStatus.OK, {"status": "cancelled"})
				if action == "approve":
					_require_admin(principal)
					store.activate_subscription(
						principal.tenant_id,
						subscription_id,
						principal.subject,
						authorised_manual_approval=True,
					)
					return _json(start_response, HTTPStatus.OK, {"status": "active"})
				_require_admin(principal)
				store.change_subscription_status(
					principal.tenant_id, subscription_id, "suspended", principal.subject,
				)
				return _json(start_response, HTTPStatus.OK, {"status": "suspended"})

			custom_mau_match = _CUSTOM_MAU_PATH.fullmatch(path)
			if custom_mau_match and method == "POST":
				_require_admin(principal)
				payload = _read_json(environ, max_request_bytes)
				agreement_ref = payload.get("agreement_ref")
				if not isinstance(agreement_ref, str) or not agreement_ref.strip():
					raise ValueError("agreement_ref is required")
				store.approve_custom_mau_agreement(
					principal.tenant_id,
					uuid.UUID(custom_mau_match.group(1)),
					agreement_ref.strip(),
					principal.subject,
				)
				return _json(start_response, HTTPStatus.OK, {
					"status": "custom_mau_agreement_approved",
				})

			trial_match = _TRIAL_PATH.fullmatch(path)
			if trial_match and method == "POST":
				_require_admin(principal)
				payload = _read_json(environ, max_request_bytes)
				trial_days = payload.get("trial_days")
				store.start_authorised_trial(
					principal.tenant_id,
					uuid.UUID(trial_match.group(1)),
					principal.subject,
					trial_days,
				)
				return _json(start_response, HTTPStatus.OK, {"status": "trialing"})

			if path == "/v1/admin/commercial/pricing/draft" and method == "GET":
				_require_admin(principal)
				return _json(start_response, HTTPStatus.OK, initial_pricing_catalogue())

			if path == "/v1/admin/commercial/pricing/drafts" and method == "POST":
				_require_admin(principal)
				payload = _read_json(environ, max_request_bytes)
				version = store.create_pricing_draft(
					principal.tenant_id, principal.subject, payload,
				)
				return _json(start_response, HTTPStatus.CREATED, {
					"version": version,
					"status": "draft",
				})

			version_match = _VERSION_PATH.fullmatch(path)
			if version_match and method == "POST":
				_require_admin(principal)
				version = int(version_match.group(1))
				if version_match.group(2) == "approve":
					store.approve_pricing(principal.tenant_id, principal.subject, version)
					return _json(start_response, HTTPStatus.OK, {"version": version, "status": "approved"})
				store.publish_pricing(principal.tenant_id, principal.subject, version)
				return _json(start_response, HTTPStatus.OK, {"version": version, "status": "published"})

			return _error(
				start_response, HTTPStatus.NOT_FOUND, "not_found",
				"Resource not found",
			)
		except PermissionError:
			return _error(start_response, HTTPStatus.FORBIDDEN, "forbidden", "Request is not authorized")
		except CommercialError as error:
			return _error(start_response, HTTPStatus.PAYMENT_REQUIRED, "commercial_authorization_required", str(error))
		except (KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
			return _error(start_response, HTTPStatus.UNPROCESSABLE_ENTITY, "invalid_request", str(error))
		except Exception as error:  # noqa: BLE001 - prevent internal billing details leaking.
			_LOGGER.error(
				"Commercial operation failed",
				extra={"error_type": type(error).__name__, "tenant_id": principal.tenant_id},
			)
			return _error(
				start_response, HTTPStatus.INTERNAL_SERVER_ERROR,
				"commercial_operation_failed", "Commercial request could not be completed",
			)

	return app


def _webhook(
	environ: dict[str, Any],
	start_response: StartResponse,
	store: PostgresCommercialStore,
	verifiers: Mapping[str, Any],
	*,
	max_request_bytes: int,
) -> Iterable[bytes]:
	provider = environ.get("PATH_INFO", "").removeprefix("/v1/commercial/webhooks/")
	verifier = verifiers.get(provider)
	if verifier is None:
		return _error(
			start_response, HTTPStatus.SERVICE_UNAVAILABLE, "payment_provider_unavailable",
			"No verified payment provider is configured",
		)
	if environ.get("REQUEST_METHOD") != "POST":
		return _error(start_response, HTTPStatus.METHOD_NOT_ALLOWED, "method_not_allowed", "Use POST")
	try:
		content_length = int(environ.get("CONTENT_LENGTH", ""))
		if content_length < 1 or content_length > max_request_bytes:
			raise ValueError("Payment event size is invalid")
		raw_body = environ["wsgi.input"].read(content_length)
		if len(raw_body) != content_length:
			raise ValueError("Payment event body is incomplete")
		headers = {
			name[5:].replace("_", "-").title(): value
			for name, value in environ.items()
			if name.startswith("HTTP_")
		}
		event = verifier.verify(headers, raw_body)
		if not isinstance(event, dict):
			raise ValueError("Payment verifier returned an invalid event")
		tenant_id = event.get("tenant_id")
		event_id = event.get("event_id")
		event_type = event.get("event_type")
		if not all(isinstance(value, str) and value for value in (tenant_id, event_id, event_type)):
			raise ValueError("Verified payment event is missing required identifiers")
		invoice_id = _optional_uuid(event.get("invoice_id"))
		subscription_id = _optional_uuid(event.get("subscription_id"))
		amount_minor = event.get("amount_minor")
		currency = event.get("currency")
	except Exception as error:  # noqa: BLE001 - malformed or unauthentic provider events fail closed.
		_LOGGER.warning(
			"Payment webhook rejected",
			extra={"provider": provider, "error_type": type(error).__name__},
		)
		return _error(
			start_response, HTTPStatus.BAD_REQUEST, "invalid_payment_event",
			"Payment event could not be verified",
		)
	try:
		processed = store.process_payment_event(
			tenant_id,
			provider,
			event_id,
			event_type,
			hashlib.sha256(raw_body).digest(),
			verified=True,
			invoice_id=invoice_id,
			subscription_id=subscription_id,
			amount_minor=amount_minor,
			currency=currency,
		)
	except Exception as error:  # noqa: BLE001 - backend failures must trigger provider retry.
		_LOGGER.warning(
			"Payment webhook processing failed",
			extra={"provider": provider, "error_type": type(error).__name__},
		)
		return _error(
			start_response, HTTPStatus.SERVICE_UNAVAILABLE, "payment_processing_unavailable",
			"Payment event could not be processed",
		)
	return _json(start_response, HTTPStatus.OK, {
		"status": "processed" if processed else "duplicate",
	})


def _authenticate(
	environ: dict[str, Any],
	start_response: StartResponse,
	authenticate: Authenticator,
) -> tuple[TenantPrincipal | None, list[bytes] | None]:
	authorization = environ.get("HTTP_AUTHORIZATION", "").split()
	if len(authorization) != 2 or authorization[0].casefold() != "bearer":
		return None, _error(
			start_response, HTTPStatus.UNAUTHORIZED, "unauthorized",
			"Valid bearer credentials are required",
			[("WWW-Authenticate", "Bearer")],
		)
	try:
		principal = authenticate(authorization[1])
	except (PyJWTError, PermissionError, TypeError, ValueError):
		principal = None
	if not isinstance(principal, TenantPrincipal):
		return None, _error(
			start_response, HTTPStatus.UNAUTHORIZED, "unauthorized",
			"Valid bearer credentials are required",
			[("WWW-Authenticate", "Bearer")],
		)
	return principal, None


def _require_scope(principal: TenantPrincipal, scope: str) -> None:
	if scope not in principal.scopes:
		raise PermissionError("Missing commercial API scope")


def _require_admin(principal: TenantPrincipal) -> None:
	if _ADMIN_ROLE not in principal.roles or (_MFA_REQUIRED and not principal.mfa_verified):
		raise PermissionError("A commercial administrator with verified MFA is required")


def _read_json(environ: dict[str, Any], maximum: int) -> dict[str, Any]:
	try:
		length = int(environ.get("CONTENT_LENGTH", ""))
	except (TypeError, ValueError) as error:
		raise ValueError("A valid Content-Length is required") from error
	if length < 1 or length > maximum:
		raise ValueError("Request body size is invalid")
	if environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != "application/json":
		raise ValueError("Content-Type must be application/json")
	value = strict_json_loads(environ["wsgi.input"].read(length))
	if not isinstance(value, dict):
		raise ValueError("Request body must be a JSON object")
	return value


def _optional_uuid(value: object) -> uuid.UUID | None:
	if value is None:
		return None
	if not isinstance(value, str):
		raise ValueError("Payment resource identifiers must be strings")
	return uuid.UUID(value)


def _utc_month() -> str:
	return datetime.now(timezone.utc).date().replace(day=1).isoformat()


def _json(start_response: StartResponse, status: HTTPStatus, body: Any) -> list[bytes]:
	encoded = json.dumps(
		body,
		ensure_ascii=False,
		allow_nan=False,
		default=_json_default,
	).encode("utf-8")
	return _respond(start_response, status, encoded)


def _respond(
	start_response: StartResponse,
	status: HTTPStatus,
	encoded: bytes,
	headers: list[tuple[str, str]] | None = None,
) -> list[bytes]:
	base_headers = [
		("Content-Type", "application/json; charset=utf-8"),
		("Content-Length", str(len(encoded))),
		("Cache-Control", "no-store"),
		("X-Content-Type-Options", "nosniff"),
	]
	if headers:
		base_headers.extend(headers)
	start_response(f"{status.value} {status.phrase}", base_headers)
	return [encoded]


def _error(
	start_response: StartResponse,
	status: HTTPStatus,
	code: str,
	message: str,
	headers: list[tuple[str, str]] | None = None,
) -> list[bytes]:
	encoded = json.dumps(
		{"error": code, "message": message},
		ensure_ascii=False,
		allow_nan=False,
	).encode("utf-8")
	return _respond(start_response, status, encoded, headers)


def _json_default(value: Any) -> str:
	if isinstance(value, (uuid.UUID, date, datetime, Decimal)):
		return str(value)
	raise TypeError(f"Value of type {type(value).__name__} is not JSON serializable")


__all__ = ["create_commercial_wsgi_app"]
