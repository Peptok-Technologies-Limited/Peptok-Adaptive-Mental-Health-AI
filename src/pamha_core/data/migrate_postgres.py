from __future__ import annotations

import hashlib
import os
from importlib.resources import files

import psycopg
from psycopg.rows import dict_row

from .postgres import PostgresDatabase


def apply_postgres_migrations(dsn: str, *, environment: str) -> tuple[str, ...]:
	PostgresDatabase.validate_dsn(dsn, environment=environment)
	applied: list[str] = []
	migration_root = files("pamha_core.data").joinpath("migrations", "postgresql")
	migrations = sorted(
		(item for item in migration_root.iterdir() if item.name.endswith(".sql")),
		key=lambda item: item.name,
	)
	with psycopg.connect(dsn, row_factory=dict_row) as connection:
		connection.execute("CREATE SCHEMA IF NOT EXISTS pamha")
		connection.execute("""
			CREATE TABLE IF NOT EXISTS pamha.schema_migrations (
				version TEXT PRIMARY KEY,
				checksum_sha256 TEXT NOT NULL,
				applied_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
			)
		""")
		for migration in migrations:
			sql = migration.read_text(encoding="utf-8")
			version = migration.name.removesuffix(".sql")
			checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
			existing = connection.execute(
				"SELECT checksum_sha256 FROM pamha.schema_migrations WHERE version = %s",
				(version,),
			).fetchone()
			if existing is not None:
				if existing["checksum_sha256"] != checksum:
					raise RuntimeError(f"Applied migration {version} has changed")
				continue
			with connection.transaction():
				connection.execute(sql, prepare=False)
				connection.execute(
					"INSERT INTO pamha.schema_migrations(version, checksum_sha256) VALUES (%s, %s)",
					(version, checksum),
				)
			applied.append(version)
	return tuple(applied)


def main() -> None:
	environment = os.environ.get("PAMHA_ENVIRONMENT", "").strip()
	dsn = os.environ.get("PAMHA_MIGRATION_DSN", "").strip()
	if not environment:
		raise RuntimeError("PAMHA_ENVIRONMENT must identify the target database environment")
	if not dsn:
		raise RuntimeError("PAMHA_MIGRATION_DSN must reference the restricted migration credential")
	applied = apply_postgres_migrations(dsn, environment=environment)
	print("Applied PostgreSQL migrations: " + (", ".join(applied) if applied else "none"))


if __name__ == "__main__":
	main()
