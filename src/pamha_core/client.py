from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Callable
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .insights.contracts import (
	InsightClassification,
	InsightRecord,
	InsightReport,
	InsightRequest,
)
from .integration import AssessmentRequest, AssessmentResponse, WellnessOutput
from .score.contracts import (
	SCORE_CLINICAL_VALIDATION_STATUS,
	SCORE_LIMITATIONS,
	ScoreStatus,
	WellbeingDimensionScore,
	WellbeingScoreRequest,
	WellbeingScoreResult,
)
from .timeouts import (
	current_request_deadline,
	current_request_time,
	remaining_timeout,
)
from .verification.contracts import (
	OverallDecision,
	ProfessionalCategory,
	VerificationDimension,
	VerificationRequest,
	VerificationResponse,
	VerificationResult,
	VerificationStatus,
)


class PAMHAClientError(RuntimeError):
	def __init__(self, status_code: int):
		self.status_code = status_code
		super().__init__(f"PAMHA API request failed with HTTP {status_code}")


class _NoRedirectHandler(HTTPRedirectHandler):
	def redirect_request(self, req, fp, code, msg, headers, newurl):
		return None


def _urlopen_without_redirects(request: Request, *, timeout: float):
	return build_opener(_NoRedirectHandler()).open(request, timeout=timeout)


class PAMHAClient:
	"""Small synchronous SDK; the integrating application owns token acquisition and refresh."""

	def __init__(self, base_url: str, token_provider: Callable[[], str], timeout: float = 10.0):
		parsed = urlsplit(base_url)
		loopback_http = parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1")
		if not parsed.netloc or (parsed.scheme != "https" and not loopback_http) or parsed.username or parsed.password:
			raise ValueError("base_url must use HTTPS (HTTP is allowed only for loopback development)")
		if timeout <= 0:
			raise ValueError("timeout must be positive")
		self.base_url = base_url.rstrip("/") + "/"
		self.token_provider = token_provider
		self.timeout = timeout

	def assess(self, request: AssessmentRequest) -> AssessmentResponse:
		payload = {
			"contract_version": request.contract_version,
			"subject_ref": request.subject_ref,
			"observed_at": request.observed_at.isoformat(),
			"capabilities": list(request.capabilities),
			"signals": dict(request.signals),
		}
		if request.instrument_id is not None:
			payload["instrument_id"] = request.instrument_id
			payload["instrument_version"] = request.instrument_version
		data = self._post_json("v1/assessments", payload)
		return self._decode_response(data, request.subject_ref)

	def verify_professional(self, request: VerificationRequest) -> VerificationResponse:
		return self._verify_professional("v1/verifications", request, monitoring=False)

	def monitor_professional(self, request: VerificationRequest) -> VerificationResponse:
		return self._verify_professional("v1/verifications/monitor", request, monitoring=True)

	def calculate_score(self, request: WellbeingScoreRequest) -> WellbeingScoreResult:
		payload = {
			"contract_version": request.contract_version,
			"subject_ref": request.subject_ref,
			"consent_ref": request.consent_ref,
			"as_of": request.as_of.isoformat(),
			"period_days": request.period_days,
			"observations": [{
				"observation_id": item.observation_id,
				"indicator_code": item.indicator_code,
				"value": item.value,
				"observed_at": item.observed_at.isoformat(),
				"origin": item.origin.value,
				"evidence_ref": item.evidence_ref,
			} for item in request.observations],
		}
		return self._decode_score_result(self._post_json("v1/scores/calculate", payload))

	def score_history(self, subject_ref: str, consent_ref: str, limit: int = 100) -> tuple[WellbeingScoreResult, ...]:
		data = self._post_json("v1/scores/history", {
			"subject_ref": subject_ref, "consent_ref": consent_ref, "limit": limit,
		})
		try:
			return tuple(self._decode_score_result(item) for item in data["scores"])
		except (KeyError, TypeError) as exc:
			raise ValueError("PAMHA Score API returned an invalid history response") from exc

	def delete_scores(self, subject_ref: str) -> int:
		data = self._post_json("v1/scores/history/delete", {"subject_ref": subject_ref})
		try:
			return int(data["deleted_scores"])
		except (KeyError, TypeError, ValueError) as exc:
			raise ValueError("PAMHA Score API returned an invalid deletion response") from exc

	def generate_insights(self, request: InsightRequest) -> InsightReport:
		payload = {
			"contract_version": request.contract_version,
			"subject_ref": request.subject_ref,
			"consent_ref": request.consent_ref,
			"as_of": request.as_of.isoformat(),
			"period_days": request.period_days,
			"observations": [{
				"observation_id": item.observation_id,
				"indicator_code": item.indicator_code,
				"value": item.value,
				"observed_at": item.observed_at.isoformat(),
				"origin": item.origin.value,
				"evidence_ref": item.evidence_ref,
				"topic_codes": list(item.topic_codes),
			} for item in request.observations],
			"include_journal_analysis": request.include_journal_analysis,
			"include_habit_analysis": request.include_habit_analysis,
		}
		return self._decode_insight_report(self._post_json("v1/insights/generate", payload))

	def _verify_professional(self, path: str, request: VerificationRequest,
							 monitoring: bool) -> VerificationResponse:
		payload = {
			"contract_version": request.contract_version,
			"subject_ref": request.subject_ref,
			"jurisdiction": request.jurisdiction,
			"category_code": request.category_code,
			"claims": [{
				"dimension": claim.dimension.value,
				"claim_ref": claim.claim_ref,
				"issuer": claim.issuer,
				"evidence_refs": list(claim.evidence_refs),
			} for claim in request.claims],
		}
		data = self._post_json(path, payload)
		return self._decode_verification_response(data, request.subject_ref, monitoring)

	def _post_json(self, path: str, payload: dict[str, Any]) -> Any:
		deadline = current_request_time() + self.timeout
		inherited_deadline = current_request_deadline()
		if inherited_deadline is not None:
			deadline = min(deadline, inherited_deadline)
		token = self.token_provider()
		if not isinstance(token, str) or not token.strip():
			raise ValueError("token_provider must return a non-empty bearer token")
		http_request = Request(
			urljoin(self.base_url, path),
			data=json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"),
			headers={"Authorization": f"Bearer {token}", "Accept": "application/json",
					 "Content-Type": "application/json"},
			method="POST",
		)
		try:
			with _urlopen_without_redirects(
				http_request,
				timeout=remaining_timeout(self.timeout, deadline=deadline),
			) as response:
				body = response.read()
			if current_request_time() >= deadline:
				raise TimeoutError("PAMHA request exceeded its deadline")
			return json.loads(body)
		except HTTPError as exc:
			raise PAMHAClientError(exc.code) from None

	@staticmethod
	def _decode_response(data: Any, expected_subject_ref: str) -> AssessmentResponse:
		if not isinstance(data, dict):
			raise ValueError("PAMHA API returned an invalid response")
		try:
			generated_at = data["generated_at"]
			if not isinstance(generated_at, str):
				raise ValueError("generated_at must be an ISO 8601 timestamp")
			outputs = tuple(WellnessOutput(
				capability=item["capability"],
				value=item["value"],
				explanations=tuple(item["explanations"]),
				confidence=item["confidence"],
				safety_flags=tuple(item["safety_flags"]),
			) for item in data["outputs"])
			result = AssessmentResponse(
				assessment_id=data["assessment_id"],
				subject_ref=data["subject_ref"],
				generated_at=datetime.fromisoformat(generated_at.replace("Z", "+00:00")),
				outputs=outputs,
				contract_version=data["contract_version"],
			)
		except (KeyError, TypeError, ValueError) as exc:
			raise ValueError("PAMHA API returned an invalid response") from exc
		if result.subject_ref != expected_subject_ref:
			raise ValueError("PAMHA API response subject_ref does not match the request")
		return result

	@staticmethod
	def _decode_verification_response(data: Any, expected_subject_ref: str,
									 monitoring: bool) -> VerificationResponse:
		if not isinstance(data, dict):
			raise ValueError("PAMHA Verify API returned an invalid response")
		try:
			category_data = data["professional_category"]
			category = ProfessionalCategory(
				code=category_data["code"],
				name=category_data["name"],
				jurisdiction=category_data["jurisdiction"],
				regulated=category_data["regulated"],
				regulator_id=category_data["regulator_id"],
				regulator_name=category_data["regulator_name"],
				registration_required=category_data["registration_required"],
				practising_licence_required=category_data["practising_licence_required"],
				required_dimensions=frozenset(VerificationDimension(value)
					for value in category_data["required_dimensions"]),
			) if category_data is not None else None
			results = tuple(VerificationResult(
				claim_ref=item["claim_ref"],
				dimension=VerificationDimension(item["dimension"]),
				status=VerificationStatus(item["status"]),
				provider_id=item["provider_id"],
				checked_at=_parse_aware_datetime(item["checked_at"]),
				reason_codes=tuple(item["reason_codes"]),
				explanation=item["explanation"],
				expires_at=_parse_aware_datetime(item["expires_at"])
					if item["expires_at"] else None,
				evidence_refs=tuple(item["evidence_refs"]),
				risk_codes=tuple(item["risk_codes"]),
				human_review_required=item["human_review_required"],
				provider_status=VerificationStatus(item["provider_status"])
					if item["provider_status"] else None,
			) for item in data["results"])
			checked_at = data["checked_at"]
			if not isinstance(checked_at, str):
				raise ValueError("checked_at must be an ISO 8601 timestamp")
			response = VerificationResponse(
				request_id=data["request_id"],
				subject_ref=data["subject_ref"],
				checked_at=_parse_aware_datetime(checked_at),
				results=results,
				professional_category=category,
				overall_decision=OverallDecision(data["overall_decision"]),
				monitoring=data["monitoring"],
				contract_version=data["contract_version"],
			)
		except (KeyError, TypeError, ValueError) as exc:
			raise ValueError("PAMHA Verify API returned an invalid response") from exc
		if response.subject_ref != expected_subject_ref or response.monitoring is not monitoring:
			raise ValueError("PAMHA Verify API response does not match the request")
		return response

	@staticmethod
	def _decode_score_result(data: Any) -> WellbeingScoreResult:
		if not isinstance(data, dict):
			raise ValueError("PAMHA Score API returned an invalid response")
		try:
			return WellbeingScoreResult(
				score_id=data["score_id"],
				tenant_id=data["tenant_id"],
				subject_ref=data["subject_ref"],
				consent_ref=data["consent_ref"],
				status=ScoreStatus(data["status"]),
				overall_score=data["overall_score"],
				dimensions=tuple(WellbeingDimensionScore(**item) for item in data["dimensions"]),
				period_start=_parse_aware_datetime(data["period_start"]),
				period_end=_parse_aware_datetime(data["period_end"]),
				period_days=data["period_days"],
				observed_indicators=data["observed_indicators"],
				expected_indicators=data["expected_indicators"],
				observation_days=data["observation_days"],
				data_coverage=data["data_coverage"],
				temporal_coverage=data["temporal_coverage"],
				coverage_confidence=data["coverage_confidence"],
				excluded_non_self_report_count=data["excluded_non_self_report_count"],
				methodology_version=data["methodology_version"],
				calculated_at=_parse_aware_datetime(data["calculated_at"]),
				previous_score_id=data["previous_score_id"],
				previous_overall_score=data["previous_overall_score"],
				overall_change=data["overall_change"],
				contract_version=data["contract_version"],
				clinical_validation_status=data.get(
					"clinical_validation_status", SCORE_CLINICAL_VALIDATION_STATUS,
				),
				limitations=tuple(data.get("limitations", SCORE_LIMITATIONS)),
			)
		except (KeyError, TypeError, ValueError) as exc:
			raise ValueError("PAMHA Score API returned an invalid response") from exc

	@staticmethod
	def _decode_insight_report(data: Any) -> InsightReport:
		if not isinstance(data, dict):
			raise ValueError("PAMHA Insights API returned an invalid response")
		try:
			insights = tuple(InsightRecord(
				insight_id=item["insight_id"],
				category=item["category"],
				observation=item["observation"],
				evidence_summary=item["evidence_summary"],
				evidence_refs=tuple(item["evidence_refs"]),
				period_start=_parse_aware_datetime(item["period_start"]),
				period_end=_parse_aware_datetime(item["period_end"]),
				classification=InsightClassification(item["classification"]),
				confidence=item["confidence"],
				confidence_basis=item["confidence_basis"],
				limitations=tuple(item["limitations"]),
				suggested_next_steps=tuple(item["suggested_next_steps"]),
				methodology_version=item["methodology_version"],
			) for item in data["insights"])
			return InsightReport(
				report_id=data["report_id"],
				tenant_id=data["tenant_id"],
				subject_ref=data["subject_ref"],
				period_start=_parse_aware_datetime(data["period_start"]),
				period_end=_parse_aware_datetime(data["period_end"]),
				insights=insights,
				observed_days=data["observed_days"],
				expected_days=data["expected_days"],
				data_coverage=data["data_coverage"],
				excluded_non_self_report_count=data["excluded_non_self_report_count"],
				methodology_version=data["methodology_version"],
				generated_at=_parse_aware_datetime(data["generated_at"]),
				contract_version=data["contract_version"],
			)
		except (KeyError, TypeError, ValueError) as exc:
			raise ValueError("PAMHA Insights API returned an invalid response") from exc


def _parse_aware_datetime(value: Any) -> datetime:
	if not isinstance(value, str):
		raise ValueError("timestamp must be an ISO 8601 string")
	parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
	if parsed.tzinfo is None or parsed.utcoffset() is None:
		raise ValueError("timestamp must include a timezone")
	return parsed