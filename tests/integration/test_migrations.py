from alembic import command
from alembic.config import Config


def test_migrations_round_trip_and_match_models(alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, "base")
    command.upgrade(alembic_config, "head")
    command.check(alembic_config)  # fails if models changed without a migration
