"""The migrations themselves. The migrated_database fixture has already run every one on an empty database, so a
migration that fails stops the whole run before these tests start."""
from sqlalchemy import text


def test_the_migrations_have_a_single_head(migration_scripts):
    # two PRs that each add a migration on the same parent leave two heads, and `alembic upgrade head` refuses to run
    # (ADR 0008's deploy fails the same way)
    heads = migration_scripts.get_heads()

    assert len(heads) == 1, f"more than one Alembic head: {heads}. Merge them with `alembic merge`"


def test_an_empty_database_migrates_all_the_way_to_head(db, migration_scripts):
    [head] = migration_scripts.get_heads()

    assert db.scalar(text("SELECT version_num FROM alembic_version")) == head
