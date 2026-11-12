from pathlib import Path

import pytest

from pamha_core.knowledge.repository import KnowledgeRepository
from pamha_core.recommendations.storage import SQLiteRecommendationRepository
from pamha_core.score.storage import SQLiteScoreRepository


@pytest.mark.parametrize("environment", ["production", "prod", "staging"])
def test_sensitive_sqlite_repositories_refuse_nonlocal_environments(
	tmp_path, monkeypatch, environment,
):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", environment)
	with pytest.raises(RuntimeError, match="Sensitive SQLite storage is restricted"):
		SQLiteRecommendationRepository(tmp_path / "recommendations.sqlite")
	with pytest.raises(RuntimeError, match="Sensitive SQLite storage is restricted"):
		SQLiteScoreRepository(tmp_path / "scores.sqlite")
	with pytest.raises(RuntimeError, match="Sensitive SQLite storage is restricted"):
		KnowledgeRepository(
			tmp_path / "knowledge.sqlite",
			tmp_path / "documents",
			Path(__file__).parents[1] / "knowledge",
		)


def test_sensitive_sqlite_repositories_allow_explicit_local_testing(
	tmp_path, monkeypatch,
):
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "testing")
	SQLiteRecommendationRepository(tmp_path / "recommendations.sqlite")
	SQLiteScoreRepository(tmp_path / "scores.sqlite")
	KnowledgeRepository(
		tmp_path / "knowledge.sqlite",
		tmp_path / "documents",
		Path(__file__).parents[1] / "knowledge",
	)


def test_sensitive_sqlite_repositories_require_explicit_environment(
	tmp_path, monkeypatch,
):
	monkeypatch.delenv("PAMHA_ENVIRONMENT", raising=False)
	with pytest.raises(RuntimeError, match="Sensitive SQLite storage is restricted"):
		SQLiteRecommendationRepository(tmp_path / "recommendations.sqlite")
