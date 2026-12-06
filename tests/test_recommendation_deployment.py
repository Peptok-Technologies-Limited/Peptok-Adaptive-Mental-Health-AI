from types import SimpleNamespace

import pytest

from pamha_core.recommendations import create_production_wsgi_app
from pamha_core.recommendations.postgres import PostgresRecommendationRepository


class SharedLimiter:
	distributed = True

	def check(self, _tenant_id):
		return SimpleNamespace(allowed=True, retry_after_seconds=0)


def _production_dependencies():
	repository = PostgresRecommendationRepository.__new__(PostgresRecommendationRepository)
	repository.database = SimpleNamespace(environment="production")
	content = SimpleNamespace(repository=repository)
	coping = SimpleNamespace(repository=repository)
	professionals = SimpleNamespace(repository=repository, verification_lookup=object())
	groups = SimpleNamespace(
		repository=repository, facilitator_eligibility=object(), community_safety=object(),
	)
	feedback = SimpleNamespace(repository=repository)
	audit = SimpleNamespace(repository=repository)
	privacy = SimpleNamespace(repository=repository, deletion_coordinator=object())
	intelligence = SimpleNamespace(
		repository=repository, safety_provider=object(), escalation_router=object(),
	)
	return {
		"repository": repository,
		"content": content,
		"coping": coping,
		"professionals": professionals,
		"groups": groups,
		"feedback": feedback,
		"authenticate": lambda _token: None,
		"audit": audit,
		"privacy": privacy,
		"intelligence": intelligence,
		"rate_limiter": SharedLimiter(),
	}


def test_production_assembly_requires_postgres_and_deployment_dependencies():
	dependencies = _production_dependencies()
	app = create_production_wsgi_app(**dependencies)
	assert callable(app)

	dependencies["intelligence"].escalation_router = None
	with pytest.raises(RuntimeError, match="human escalation router"):
		create_production_wsgi_app(**dependencies)


def test_production_assembly_rejects_process_local_rate_limiters():
	dependencies = _production_dependencies()
	dependencies["rate_limiter"].distributed = False

	with pytest.raises(RuntimeError, match="deployment-wide tenant rate limiter"):
		create_production_wsgi_app(**dependencies)


def test_production_assembly_rejects_sqlite_or_development_storage():
	dependencies = _production_dependencies()
	dependencies["repository"] = object()

	with pytest.raises(TypeError, match="PostgreSQL storage"):
		create_production_wsgi_app(**dependencies)
